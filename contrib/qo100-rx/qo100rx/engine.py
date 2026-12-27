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
    # the Tune / FT8 / Q65 / FT4 buttons also tune the IC-9700 (one CI-V command;
    # WSJT-X keeps control of the radio and follows)
    tune_radio: bool = True
    rig_port: str = "/dev/cu.usbserial-314220" if sys.platform == "darwin" else ""
    rig_baud: int = 19200
    rig_addr: int = 0xA2
    rig_offset_hz: int = 9_193_500_000        # downlink - IC-9700 (8089.5 MHz + 1104 MHz up-converter), as WSJT-X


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
        self.radio_msg = ""
        self.wsjtx: WsjtxStatus | None = None
        self.listener = None
        self.spectrum = []                     # recent rows of audio spectrum 0..3 kHz (dB)
        self._spec_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._last_save = time.time()
        self.tx = False                        # WSJT-X is transmitting
        self.tx_since = 0.0
        self._gain_pending = None              # (mode, dB) to apply in the receive thread
        self.rf_gain_now = ""

    # ---- lifecycle ------------------------------------------------------
    def start(self):
        self._open_outputs()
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
        for step in (lambda: self.listener and self.listener.stop(),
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
    def set_dial(self, hz: int):
        self.s.dial_hz = int(hz)
        self.rx.set_dial(int(hz))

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

    # ---- tune the IC-9700 (one command; WSJT-X keeps the radio) ---------
    def tune_radio(self, hz: int):
        """Put the IC-9700 on this downlink frequency in the background. Checks
        that WSJT-X reports it, and sends again (up to 3 times) if not."""
        if not self.s.tune_radio or self.sim:
            return
        self.radio_msg = "tuning the IC-9700…"
        threading.Thread(target=self._tune_radio, args=(int(hz),), name="tune-radio", daemon=True).start()

    def _tune_radio(self, hz: int):
        from .quicktune import tune_once
        rig = hz - self.s.rig_offset_hz
        for attempt in range(1, 4):
            ok, msg = tune_once(self.s.rig_port, rig, self.s.rig_baud, self.s.rig_addr)
            if not ok:
                self.radio_msg = f"couldn't tune the IC-9700: {msg}"
                return
            st = self.wsjtx
            if st is None or time.time() - st.seen > 10:
                self.radio_msg = f"{msg} (WSJT-X not running, nothing to check)"
                return
            t0 = time.time()
            while time.time() - t0 < 3.0:              # WSJT-X polls the radio about once a second
                st = self.wsjtx
                if st is not None and st.dial_hz in (hz, rig):
                    self.radio_msg = f"{msg}: WSJT-X followed" + (f" (try {attempt})" if attempt > 1 else "")
                    return
                time.sleep(0.1)
        self.radio_msg = "sent to the IC-9700 3 times but WSJT-X still shows another frequency: is 23 cm on MAIN?"

    def _on_status(self, st: WsjtxStatus):
        self.wsjtx = st
        on_qo100 = TRANSPONDER[0] <= st.dial_hz <= TRANSPONDER[1]
        # follow only when WSJT-X's frequency changes: then a frequency set here
        # (Tune, FT8 button) stays until WSJT-X is actually retuned
        changed = st.dial_hz != getattr(self, "_last_wsjtx_dial", None)
        self._last_wsjtx_dial = st.dial_hz
        if self.s.follow_wsjtx and on_qo100 and changed and st.dial_hz != self.rx.s.dial_hz:
            self.set_dial(st.dial_hz)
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
        n = 4800
        a = audio[-n:]
        s = np.abs(np.fft.rfft(a * np.hanning(len(a)))) ** 2
        power = s[:300] + 1e-12                       # 0..2990 Hz in 10 Hz bins, linear
        with self._spec_lock:
            self.spectrum.append(power.astype(np.float32))
            if len(self.spectrum) > 200:
                del self.spectrum[:-200]

    def take_spectrum(self):
        with self._spec_lock:
            rows, self.spectrum = self.spectrum, []
        return rows

    def snapshot(self):
        lk = self.rx.lock
        return dict(status=self.status, error=self.error, dial_hz=self.rx.s.dial_hz,
                    lock=lk.state, message=lk.message, tx=self.tx, rf_gain=self.rf_gain_now, correction_hz=lk.correction_hz,
                    drift=lk.drift_hz_s, snr=lk.snr_db, level_db=self.rx.level_db,
                    wsjtx=self.wsjtx, listening=self.listener is not None,
                    underruns={k: o.buf.underruns for k, o in self.outputs.items()})
