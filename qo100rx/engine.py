"""Ties the Pluto, the receiver DSP, audio outputs and the WSJT-X listener together."""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from dataclasses import asdict, dataclass, field

import numpy as np

from . import dsp
from .wsjtx_udp import WsjtxListener, WsjtxStatus

TRANSPONDER = (10_489_450_000, 10_490_050_000)
# where QO-100 RX will follow WSJT-X or the radio to: the digimode segments of
# the band plan, and FT4 around 10489.870 (contest/mixed segment)
DIGITAL = [(10_489_540_000, 10_489_650_000), (10_489_860_000, 10_489_880_000)]


def is_digital(hz: int) -> bool:
    return any(a <= hz <= b for a, b in DIGITAL)

# the virtual audio cable WSJT-X listens to
DEFAULT_OUTPUT = "CABLE Input" if sys.platform == "win32" else "BlackHole 2ch"


@dataclass
class Settings:
    pluto_uri: str = "ip:192.168.2.1"
    rf_gain_mode: str = "slow_attack"        # slow_attack | fast_attack | manual
    rf_gain_db: float = 50.0
    dial_hz: int = 10_489_540_000
    follow_wsjtx: bool = True
    udp_port: int = 2237
    output_device: str = DEFAULT_OUTPUT
    monitor_device: str = ""                  # empty: no monitor
    monitor_volume: float = 0.5
    audio_gain_db: float = 0.0
    last_correction_hz: float = 0.0
    tx_gain_zero: bool = True                 # RF gain 0 dB while WSJT-X transmits
    wf_gain: int = 0                          # waterfall Gain and Zero, as in WSJT-X's Wide Graph
    wf_zero: int = 0
    dark_mode: bool = False
    # the IC-9700, shared with WSJT-X through Hamlib rigctld
    lead_radio: bool = True                   # QO-100 RX puts the IC-9700 (and so WSJT-X) on its frequency
    rig_port: str = "/dev/cu.usbserial-314220" if sys.platform == "darwin" else ""
    rig_baud: int = 19200
    rig_addr: int = 0xA2
    rig_offset_hz: int = 9_193_500_000        # downlink - IC-9700 frequency (8089.5 MHz + 1104 MHz up-converter)
    rigctld_port: int = 4532


def settings_dir():
    if sys.platform == "darwin":
        d = os.path.expanduser("~/Library/Application Support/QO-100 RX")
    elif sys.platform == "win32":
        d = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "QO-100 RX")
    else:
        d = os.path.expanduser("~/.config/qo100rx")
    os.makedirs(d, exist_ok=True)
    return d


def settings_path():
    return os.path.join(settings_dir(), "settings.json")


def load_settings() -> Settings:
    s = Settings()
    try:
        with open(settings_path()) as f:
            data = json.load(f)
        for k, v in data.items():
            if hasattr(s, k):
                setattr(s, k, type(getattr(s, k))(v))
    except (OSError, ValueError, TypeError):
        pass
    return s


def save_settings(s: Settings):
    p = settings_path()
    tmp = p + ".tmp"
    with open(tmp, "w") as f:
        json.dump(asdict(s), f, indent=1)
    os.replace(tmp, p)


class PlutoSource:
    def __init__(self, s: Settings):
        import adi                                   # pyadi-iio
        self.sdr = sdr = adi.Pluto(s.pluto_uri)
        sdr.rx_enabled_channels = [0]
        sdr.sample_rate = int(dsp.FS)
        sdr.rx_rf_bandwidth = 1_500_000
        sdr.rx_lo = int(dsp.DL_CENTER - dsp.LNB_LO)
        sdr.gain_control_mode_chan0 = s.rf_gain_mode
        if s.rf_gain_mode == "manual":
            sdr.rx_hardwaregain_chan0 = float(s.rf_gain_db)
        sdr.rx_buffer_size = dsp.BLOCK
        try:
            sdr._rxadc.set_kernel_buffers_count(4)
        except Exception:
            pass
        self.paced = False

    def read(self):
        return (np.asarray(self.sdr.rx()) / 2048.0).astype(np.complex64)

    def set_gain(self, mode: str, db: float):
        self.sdr.gain_control_mode_chan0 = mode
        if mode == "manual":
            self.sdr.rx_hardwaregain_chan0 = float(db)

    def gain_db(self):
        try:
            return float(self.sdr.rx_hardwaregain_chan0)
        except Exception:
            return float("nan")

    def close(self):
        try:
            self.sdr.rx_destroy_buffer()
        except Exception:
            pass


class Engine:
    def __init__(self, settings: Settings, sim=False, audio=True):
        self.s = settings
        self.sim = sim
        self.audio_enabled = audio
        self.rx = dsp.Receiver(dsp.RxSettings(dial_hz=settings.dial_hz, gain_db=settings.audio_gain_db,
                                              initial_correction_hz=settings.last_correction_hz))
        self.outputs = {}
        self.source = None
        self.status = "Starting"
        self.error = ""
        self.wsjtx: WsjtxStatus | None = None
        self.listener = None
        self.spectrum = []                     # recent rows of audio spectrum 0..3 kHz (linear)
        self._spec_tail = np.zeros(4800, dtype=np.float32)
        self._spec_win = np.hanning(4800).astype(np.float32)
        self._spec_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._last_save = time.time()
        self.tx = False                        # WSJT-X is transmitting
        self.tx_since = 0.0
        self._gain_pending = None              # (mode, dB) to apply in the receive thread
        self.rf_gain_now = ""
        self.radio = None                      # RigctlClient while leading the IC-9700
        self._lead_hz = None                   # frequency we just sent to the radio...
        self._lead_until = 0.0                 # ...and until when WSJT-X may still report the old one
        self._last_push = 0.0
        self.moved_away = None                 # voice frequency WSJT-X/the radio went to, which we ignored

    # ---- lifecycle ------------------------------------------------------
    def start(self):
        self._open_outputs()
        if self.s.lead_radio and not self.sim:
            self.connect_radio()
        if self.s.follow_wsjtx or self.s.tx_gain_zero:
            self.start_listener()
        self._thread = threading.Thread(target=self._run, name="rx", daemon=True)
        self._thread.start()

    def stop(self):
        """Stop receiving. Settings are saved first, so they are kept even if
        closing the audio or the Pluto connection hangs."""
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        if not self.sim:                     # never store a simulated LNB error
            self.s.last_correction_hz = self.rx.lock.correction_hz
            self.s.dial_hz = self.rx.s.dial_hz
            try:
                save_settings(self.s)
            except OSError:
                pass
        for step in (self.disconnect_radio, lambda: self.listener and self.listener.stop(),
                     *[o.close for o in self.outputs.values()],
                     lambda: self.source and hasattr(self.source, "close") and self.source.close()):
            try:
                step()
            except Exception as e:
                print("stop:", e, flush=True)

    # ---- audio ----------------------------------------------------------
    def _open_outputs(self):
        if not self.audio_enabled:
            return
        from .audio import Output
        for o in self.outputs.values():
            o.close()
        self.outputs = {}
        try:
            self.outputs["main"] = Output(self.s.output_device)
        except Exception as e:
            cable = "VB-Audio Virtual Cable" if sys.platform == "win32" else "BlackHole 2ch"
            self.error = f"Audio: {e}. Install {cable} or pick another output."
        if self.s.monitor_device:
            try:
                self.outputs["monitor"] = Output(self.s.monitor_device, self.s.monitor_volume)
            except Exception as e:
                self.error = f"Monitor audio: {e}"

    def set_outputs(self, main: str, monitor: str, volume: float):
        self.s.output_device, self.s.monitor_device, self.s.monitor_volume = main, monitor, volume
        self.error = ""
        self._open_outputs()

    def set_monitor_volume(self, v: float):
        self.s.monitor_volume = v
        if "monitor" in self.outputs:
            self.outputs["monitor"].volume = v

    # ---- tuning ---------------------------------------------------------
    def set_dial(self, hz: int, source: str = "user"):
        """source: "user" (QO-100 RX was tuned: the radio and WSJT-X follow),
        "wsjtx" or "radio" (they changed: the receiver follows)."""
        self.s.dial_hz = int(hz)
        self.rx.set_dial(int(hz))
        if source == "user":
            self._push_radio(int(hz))

    # ---- the IC-9700 (through rigctld, shared with WSJT-X) -------------
    def rig_for(self, downlink_hz: int) -> int:
        return int(downlink_hz - self.s.rig_offset_hz)

    def to_downlink(self, hz: int):
        """A frequency WSJT-X or the radio reports, as the QO-100 downlink:
        already the downlink, the IC-9700's 23 cm frequency, or the uplink."""
        if TRANSPONDER[0] <= hz <= TRANSPONDER[1]:
            return int(hz)
        for dl in (hz + self.s.rig_offset_hz, hz + dsp.NB_UP_TO_DOWN):
            if TRANSPONDER[0] <= dl <= TRANSPONDER[1]:
                return int(dl)
        return None

    def connect_radio(self):
        from .rigctl import RigctlClient, ensure_rigctld
        self.disconnect_radio()
        s = self.s
        self.radio = RigctlClient(port=s.rigctld_port, on_freq=self._on_radio_freq,
                                  initial_freq=self.rig_for(self.rx.s.dial_hz), poll_tx=False,
                                  start_server=lambda: ensure_rigctld(s.rig_port, s.rig_baud, civ_addr=s.rig_addr,
                                                                      port=s.rigctld_port))
        self._lead_hz, self._lead_until = self.rx.s.dial_hz, time.time() + 8.0
        self.radio.start()

    def disconnect_radio(self):
        if self.radio is not None:
            self.radio.stop()
            self.radio = None

    def set_lead_radio(self, on: bool):
        self.s.lead_radio = on
        if on and not self.sim:
            self.connect_radio()
        else:
            self.disconnect_radio()

    def _push_radio(self, hz: int):
        if self.radio is None:
            return
        self.radio.set_freq(self.rig_for(hz))
        self._lead_hz, self._lead_until = hz, time.time() + 5.0
        self._last_push = time.time()

    def _changed_elsewhere(self, dl: int, who: str):
        """WSJT-X or the radio is on another QO-100 frequency than we are."""
        if dl == self.rx.s.dial_hz:
            if dl == self._lead_hz:
                self._lead_until = 0.0            # they have caught up
            return
        if self.radio is not None and time.time() < self._lead_until:
            return                                # still catching up with our last change
        if not is_digital(dl):
            # moved to a voice frequency (QO-100 SSB, the radio's dial, ...):
            # QO-100 RX stays on its digital frequency and puts the radio back
            self.moved_away = dl
            if self.radio is not None and time.time() - self._last_push > 3.0:
                self._push_radio(self.rx.s.dial_hz)
            return
        self.moved_away = None
        if self.s.follow_wsjtx:
            self.set_dial(dl, source=who)         # changed there on purpose: follow
        elif self.radio is not None and time.time() - self._last_push > 3.0:
            self._push_radio(self.rx.s.dial_hz)   # QO-100 RX decides: put it back

    def _on_radio_freq(self, rig_hz: int):
        dl = self.to_downlink(rig_hz)
        if dl is not None:
            self._changed_elsewhere(dl, "radio")

    def set_audio_gain(self, db: float):
        self.s.audio_gain_db = db
        self.rx.s.gain_db = db

    def set_rf_gain(self, mode: str, db: float):
        self.s.rf_gain_mode, self.s.rf_gain_db = mode, db
        if not self.tx:
            self._gain_pending = (mode, db)

    def _apply_gain(self):
        """Runs in the receive thread, between buffers."""
        want, self._gain_pending = self._gain_pending, None
        if want is None or self.source is None or not hasattr(self.source, "set_gain"):
            return
        try:
            self.source.set_gain(*want)
            self.rf_gain_now = "0 dB (transmitting)" if self.tx else (
                f"{want[1]:.0f} dB" if want[0] == "manual" else want[0].replace("_", " "))
        except Exception as e:
            self.error = f"Pluto gain: {e}"

    def set_tx_gain_zero(self, on: bool):
        self.s.tx_gain_zero = on
        if on:
            self.start_listener()
        elif self.tx:
            self._set_tx(False)
        if not on and not self.s.follow_wsjtx:
            self.stop_listener()

    def _set_tx(self, tx: bool):
        if tx == self.tx:
            return
        self.tx = tx
        self.tx_since = time.time()
        if tx:
            self._gain_pending = ("manual", 0.0)
        else:
            self._gain_pending = (self.s.rf_gain_mode, self.s.rf_gain_db)
        self.rx.set_hold(tx)

    # ---- WSJT-X ---------------------------------------------------------
    def start_listener(self):
        if self.listener:
            return True
        self.listener = WsjtxListener(self.s.udp_port, self._on_status)
        if not self.listener.start():
            self.error = self.listener.error + " (is another program using it?)"
            self.listener = None
            return False
        return True

    def stop_listener(self):
        if self.listener:
            self.listener.stop()
            self.listener = None

    def set_follow(self, on: bool):
        self.s.follow_wsjtx = on
        if on:
            self.start_listener()
        elif not self.s.tx_gain_zero:
            self.stop_listener()

    def _on_status(self, st: WsjtxStatus):
        self.wsjtx = st
        dl = self.to_downlink(st.dial_hz)
        on_qo100 = dl is not None
        if on_qo100:
            self._changed_elsewhere(dl, "wsjtx")
        if self.s.tx_gain_zero:
            # only a QO-100 transmission from WSJT-X lowers the gain
            self._set_tx(st.transmitting and on_qo100)

    def _tx_watchdog(self):
        # WSJT-X sends a Status at the end of every transmission; if it goes
        # quiet (closed or crashed mid-over) restore the gain after 3 minutes
        if self.tx and time.time() - self.tx_since > 180:
            self._set_tx(False)

    # ---- receive loop ---------------------------------------------------
    def _open_source(self):
        if self.sim:
            from .sim import SimSource
            src = SimSource(lnb_error_hz=18_334.0,
                            tones=[(10_489_541_234, 0.05), (10_489_542_100, 0.03), (10_489_871_500, 0.05)])
            src.paced = True
            return src
        return PlutoSource(self.s)

    def _run(self):
        while not self._stop.is_set():
            if self.source is None:
                try:
                    self.status = "Connecting to Pluto"
                    self.source = self._open_source()
                    self.status = "Receiving" if not self.sim else "Receiving (simulated signals)"
                    self._gain_pending = ("manual", 0.0) if self.tx else (self.s.rf_gain_mode, self.s.rf_gain_db)
                    self.error = "" if self.error.startswith("Pluto") else self.error
                except Exception as e:
                    self.status = "Pluto not connected"
                    self.error = f"Pluto ({self.s.pluto_uri}): {e}"
                    self._stop.wait(3.0)
                    continue
            t0 = time.time()
            self._tx_watchdog()
            if self._gain_pending is not None:
                self._apply_gain()
            try:
                x = self.source.read()
            except Exception as e:
                self.status = "Pluto connection lost, reconnecting"
                self.error = f"Pluto: {e}"
                try:
                    if hasattr(self.source, "close"):
                        self.source.close()
                except Exception:
                    pass
                self.source = None
                self._stop.wait(2.0)
                continue
            audio = self.rx.process(x)
            for o in list(self.outputs.values()):
                o.push(audio)
            self._spectrum_row(audio)
            if not self.sim and time.time() - self._last_save > 60:
                self._last_save = time.time()
                self.s.last_correction_hz = self.rx.lock.correction_hz
                try:
                    save_settings(self.s)
                except OSError:
                    pass
            if getattr(self.source, "paced", False):
                left = len(x) / dsp.FS - (time.time() - t0)
                if left > 0:
                    self._stop.wait(left)

    def _spectrum_row(self, audio):
        """0..3 kHz in 10 Hz bins, a 0.1 s window every 0.05 s (two lines per block)."""
        n = 4800
        buf = np.concatenate((self._spec_tail, audio))
        rows = []
        for end in range(len(self._spec_tail) + n // 2, len(buf) + 1, n // 2):
            a = buf[end - n:end]
            s = np.abs(np.fft.rfft(a * self._spec_win)) ** 2
            rows.append((s[:300] + 1e-12).astype(np.float32))
        self._spec_tail = buf[-n:]
        with self._spec_lock:
            self.spectrum.extend(rows)
            if len(self.spectrum) > 400:
                del self.spectrum[:-400]

    def take_spectrum(self):
        with self._spec_lock:
            rows, self.spectrum = self.spectrum, []
        return rows

    def snapshot(self):
        lk = self.rx.lock
        radio = self.radio
        return dict(radio_on=radio is not None, radio_connected=bool(radio and radio.connected),
                    radio_hz=(radio.freq_hz if radio else None), radio_error=(radio.error if radio else ""),
                    status=self.status, error=self.error, dial_hz=self.rx.s.dial_hz,
                    lock=lk.state, message=lk.message, tx=self.tx, rf_gain=self.rf_gain_now, correction_hz=lk.correction_hz,
                    drift=lk.drift_hz_s, snr=lk.snr_db, level_db=self.rx.level_db,
                    wsjtx=self.wsjtx, listening=self.listener is not None,
                    underruns={k: o.buf.underruns for k, o in self.outputs.items()})
