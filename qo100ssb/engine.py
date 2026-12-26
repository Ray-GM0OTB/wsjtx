"""QO-100 SSB engine: Pluto receive, beacon lock, USB audio to the speakers,
full-band and zoom spectra, and two-way frequency sync with the IC-9700."""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import wave
from dataclasses import asdict, dataclass

import numpy as np

from qo100rx import dsp as base
from qo100rx.engine import PlutoSource

from . import dsp
from .icom import Icom

DEFAULT_PORT = "/dev/cu.usbserial-314220" if sys.platform == "darwin" else ("COM3" if sys.platform == "win32" else "")


@dataclass
class SsbSettings:
    pluto_uri: str = "ip:192.168.2.1"
    rf_gain_mode: str = "slow_attack"
    rf_gain_db: float = 50.0
    dial_hz: int = 10_489_795_000             # USB carrier frequency on the downlink
    filter: str = "2.7 kHz"
    nr: str = "Off"                           # noise reduction: Off, Low, Medium, High
    notch: bool = False                       # automatic notch for carriers and whistles
    output_device: str = ""                   # empty: the Mac's default output (speakers)
    volume: float = 0.7
    audio_gain_db: float = 0.0
    muted: bool = False
    last_correction_hz: float = 0.0
    wf_gain: int = 0
    wf_zero: int = 0
    wf_speed: str = "Fast"                    # waterfall lines per second: Fast 40, Medium 20, Slow 10
    dark_mode: bool = False
    # IC-9700
    rig_enabled: bool = True
    rig_link: str = "rigctld"                 # "rigctld": shared with WSJT-X and QO-100 RX; "civ": direct CI-V
    rigctld_port: int = 4532
    rig_port: str = DEFAULT_PORT
    rig_baud: int = 19200
    rig_addr: int = 0xA2
    upconverter_lo_hz: int = 1_104_000_000    # IC-9700 on 23 cm + LO = 2.4 GHz uplink
    tx_correction_hz: int = 0                 # added to the radio frequency (up-converter / rig error)
    rig_follow: bool = True                   # turning the radio's dial moves the receiver
    rx_gain_zero_tx: bool = False             # Pluto RF gain 0 dB while the IC-9700 transmits
    mute_tx: bool = False                     # silence the speaker while the IC-9700 transmits
    record_dir: str = ""                      # empty: ~/Music/QO-100 SSB Recordings


def settings_dir():
    if sys.platform == "darwin":
        d = os.path.expanduser("~/Library/Application Support/QO-100 SSB")
    elif sys.platform == "win32":
        d = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "QO-100 SSB")
    else:
        d = os.path.expanduser("~/.config/qo100ssb")
    os.makedirs(d, exist_ok=True)
    return d


def load_settings() -> SsbSettings:
    s = SsbSettings()
    try:
        with open(os.path.join(settings_dir(), "settings.json")) as f:
            for k, v in json.load(f).items():
                if hasattr(s, k):
                    setattr(s, k, type(getattr(s, k))(v))
    except (OSError, ValueError, TypeError):
        pass
    return s


def save_settings(s: SsbSettings):
    p = os.path.join(settings_dir(), "settings.json")
    with open(p + ".tmp", "w") as f:
        json.dump(asdict(s), f, indent=1)
    os.replace(p + ".tmp", p)


class SsbEngine:
    def __init__(self, settings: SsbSettings, sim=False, audio=True, rig_factory=None):
        self.s = settings
        self.sim = sim
        self.audio_enabled = audio
        self.rx = dsp.SsbReceiver(base.RxSettings(dial_hz=settings.dial_hz, gain_db=settings.audio_gain_db,
                                                  initial_correction_hz=settings.last_correction_hz,
                                                  muted=False), settings.filter,
                                  nr=settings.nr, notch=settings.notch)
        self.band = dsp.BandSpectrum()
        self.zoom = dsp.ZoomSpectrum()
        self.out = None
        self.source = None
        self.rig: Icom | None = None
        self._rig_factory = rig_factory
        self.status = "Starting"
        self.error = ""
        self.tx = False
        self.rf_gain_now = ""
        self._gain_pending = None
        self._rows_lock = threading.Lock()
        self.band_rows, self.zoom_rows = [], []
        self._stop = threading.Event()
        self._thread = None
        self._last_save = time.time()
        self._spk_gain = 1.0                    # 0..1, ramps for click-free muting
        self._rec_lock = threading.Lock()
        self._rec = None                        # open wave file while recording
        self.rec_path = ""
        self.rec_frames = 0

    # ---- frequency plan ---------------------------------------------------
    def rig_for(self, downlink_hz: int) -> int:
        """IC-9700 frequency that puts our USB signal on this downlink frequency."""
        return int(round(downlink_hz - base.NB_UP_TO_DOWN - self.s.upconverter_lo_hz + self.s.tx_correction_hz))

    def downlink_for(self, rig_hz: int) -> int:
        return int(round(rig_hz - self.s.tx_correction_hz + self.s.upconverter_lo_hz + base.NB_UP_TO_DOWN))

    # ---- lifecycle --------------------------------------------------------
    def start(self):
        self._open_output()
        if self.s.rig_enabled:
            self.connect_rig()
        self._thread = threading.Thread(target=self._run, name="rx", daemon=True)
        self._thread.start()

    def stop(self):
        self.stop_recording()
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        if not self.sim:
            self.s.last_correction_hz = self.rx.lock.correction_hz
            self.s.dial_hz = self.rx.s.dial_hz
            try:
                save_settings(self.s)
            except OSError:
                pass
        for step in (self.disconnect_rig,
                     lambda: self.out and self.out.close(),
                     lambda: self.source and hasattr(self.source, "close") and self.source.close()):
            try:
                step()
            except Exception as e:
                print("stop:", e, flush=True)

    # ---- audio -------------------------------------------------------------
    def _open_output(self):
        if not self.audio_enabled:
            return
        from qo100rx.audio import Output
        if self.out:
            self.out.close()
            self.out = None
        try:
            self.out = Output(self.s.output_device, self.s.volume)
        except Exception as e:
            self.error = f"Audio: {e}"

    def set_output(self, name: str):
        self.s.output_device = name
        self.error = ""
        self._open_output()

    def set_volume(self, v: float):
        self.s.volume = v
        if self.out:
            self.out.volume = v

    def set_mute(self, on: bool):
        self.s.muted = on

    def set_mute_tx(self, on: bool):
        self.s.mute_tx = on

    def speaker_muted(self) -> bool:
        return self.s.muted or (self.s.mute_tx and self.tx)

    def _speaker(self, audio: np.ndarray) -> np.ndarray:
        """Speaker audio: muted (by the Mute box, or while transmitting) with a
        15 ms fade so there is no click."""
        want = 0.0 if self.speaker_muted() else 1.0
        if want == self._spk_gain:
            return audio if want == 1.0 else np.zeros_like(audio)
        n = min(len(audio), int(0.015 * base.AUDIO_FS))
        ramp = np.full(len(audio), want, dtype=np.float32)
        ramp[:n] = np.linspace(self._spk_gain, want, n, dtype=np.float32)
        self._spk_gain = want
        return audio * ramp

    # ---- recording ------------------------------------------------------------
    def recordings_dir(self) -> str:
        d = self.s.record_dir or os.path.join(os.path.expanduser("~/Music"), "QO-100 SSB Recordings")
        os.makedirs(d, exist_ok=True)
        return d

    def start_recording(self) -> str:
        """Record the received audio (48 kHz mono WAV). Name: date, time (UTC) and frequency."""
        self.stop_recording()
        stamp = time.strftime("%Y-%m-%d %H%M%S", time.gmtime())
        name = f"QO-100 {stamp}Z {self.rx.s.dial_hz / 1e6:.4f} MHz USB.wav"
        path = os.path.join(self.recordings_dir(), name)
        w = wave.open(path, "wb")
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(base.AUDIO_FS)
        with self._rec_lock:
            self._rec, self.rec_path, self.rec_frames = w, path, 0
        return path

    def stop_recording(self) -> str:
        with self._rec_lock:
            w, self._rec = self._rec, None
        if w is not None:
            try:
                w.close()
            except Exception as e:
                self.error = f"Recording: {e}"
        return self.rec_path

    @property
    def recording(self) -> bool:
        return self._rec is not None

    def _record(self, audio: np.ndarray):
        with self._rec_lock:
            if self._rec is None:
                return
            try:
                self._rec.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
                self.rec_frames += len(audio)
            except Exception as e:
                self.error = f"Recording stopped: {e}"
                try:
                    self._rec.close()
                except Exception:
                    pass
                self._rec = None

    def set_audio_gain(self, db: float):
        self.s.audio_gain_db = db
        self.rx.s.gain_db = db

    def set_nr(self, level: str):
        self.s.nr = level
        self.rx.vdsp.nr = level

    def set_notch(self, on: bool):
        self.s.notch = on
        self.rx.vdsp.notch = on

    def set_filter(self, name: str):
        self.s.filter = name
        self.rx.set_filter(name)

    # ---- tuning ------------------------------------------------------------
    def set_dial(self, hz: int, from_rig=False):
        hz = int(max(dsp.BAND[0], min(dsp.BAND[1], hz)))
        self.s.dial_hz = hz
        self.rx.set_dial(hz)
        if not from_rig and self.rig is not None:
            self.rig.set_freq(self.rig_for(hz))

    def set_tx_correction(self, hz: int):
        self.s.tx_correction_hz = int(hz)
        if self.rig is not None:
            self.rig.set_freq(self.rig_for(self.s.dial_hz))

    def set_upconverter(self, hz: int):
        self.s.upconverter_lo_hz = int(hz)
        if self.rig is not None:
            self.rig.set_freq(self.rig_for(self.s.dial_hz))

    # ---- IC-9700 -----------------------------------------------------------
    def connect_rig(self):
        self.disconnect_rig()
        self.s.rig_enabled = True
        s = self.s
        if self._rig_factory is None and s.rig_link == "rigctld":
            from qo100rx.rigctl import RigctlClient, ensure_rigctld
            self.rig = RigctlClient(port=s.rigctld_port, on_freq=self._on_rig_freq, on_tx=self._on_rig_tx,
                                    initial_freq=self.rig_for(s.dial_hz),
                                    start_server=lambda: ensure_rigctld(s.rig_port, s.rig_baud, civ_addr=s.rig_addr,
                                                                        port=s.rigctld_port))
            self.rig.set_usb()
        else:
            mk = self._rig_factory or Icom
            self.rig = mk(s.rig_port, s.rig_baud, s.rig_addr, on_freq=self._on_rig_freq, on_tx=self._on_rig_tx,
                          initial_freq=self.rig_for(s.dial_hz))
        self.rig.start()

    def disconnect_rig(self, forget=False):
        if self.rig is not None:
            self.rig.stop()
            self.rig = None
        if forget:
            self.s.rig_enabled = False
        if self.tx:
            self._set_tx(False)

    def _on_rig_freq(self, rig_hz: int):
        """The operator turned the IC-9700's dial."""
        if not self.s.rig_follow:
            return
        dl = self.downlink_for(rig_hz)
        if dsp.BAND[0] <= dl <= dsp.BAND[1]:
            self.set_dial(dl, from_rig=True)

    def _on_rig_tx(self, tx: bool):
        self._set_tx(tx)

    def set_rx_gain_zero_tx(self, on: bool):
        self.s.rx_gain_zero_tx = on
        if self.tx:
            self._gain_pending = ("manual", 0.0) if on else (self.s.rf_gain_mode, self.s.rf_gain_db)
            self.rx.set_hold(on)

    def _set_tx(self, tx: bool):
        if tx == self.tx:
            return
        self.tx = tx
        if self.s.rx_gain_zero_tx:
            self._gain_pending = ("manual", 0.0) if tx else (self.s.rf_gain_mode, self.s.rf_gain_db)
            self.rx.set_hold(tx)

    # ---- Pluto -------------------------------------------------------------
    def set_rf_gain(self, mode: str, db: float):
        self.s.rf_gain_mode, self.s.rf_gain_db = mode, db
        if not (self.tx and self.s.rx_gain_zero_tx):
            self._gain_pending = (mode, db)

    def set_pluto_uri(self, uri: str):
        if uri != self.s.pluto_uri:
            self.s.pluto_uri = uri
            if self.source and hasattr(self.source, "close"):
                try:
                    self.source.close()
                except Exception:
                    pass
            self.source = None

    def _apply_gain(self):
        want, self._gain_pending = self._gain_pending, None
        if want is None or self.source is None or not hasattr(self.source, "set_gain"):
            return
        try:
            self.source.set_gain(*want)
            zero = self.tx and self.s.rx_gain_zero_tx
            self.rf_gain_now = "0 dB (transmitting)" if zero else (
                f"{want[1]:.0f} dB" if want[0] == "manual" else want[0].replace("_", " "))
        except Exception as e:
            self.error = f"Pluto gain: {e}"

    def _open_source(self):
        if self.sim:
            from .sim import BandSim
            src = BandSim()
            src.paced = True
            return src
        return PlutoSource(self.s)

    def _run(self):
        while not self._stop.is_set():
            if self.source is None:
                try:
                    self.status = "Connecting to Pluto"
                    self.source = self._open_source()
                    self.status = "Receiving" if not self.sim else "Receiving (simulated band)"
                    zero = self.tx and self.s.rx_gain_zero_tx
                    self._gain_pending = ("manual", 0.0) if zero else (self.s.rf_gain_mode, self.s.rf_gain_db)
                    self.error = "" if self.error.startswith("Pluto") else self.error
                except Exception as e:
                    self.status = "Pluto not connected"
                    self.error = f"Pluto ({self.s.pluto_uri}): {e}"
                    self._stop.wait(3.0)
                    continue
            t0 = time.time()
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
            self._record(audio)                       # recordings keep going while muted
            if self.out is not None:
                self.out.push(self._speaker(audio))
            corr = self.rx.lock.correction_hz
            brows = self.band.rows(x, corr)                    # 4 lines per 0.1 s block
            zrows = self.zoom.rows(self.rx.last_channel)
            centre = self.rx.channel_center_hz
            with self._rows_lock:
                self.band_rows.extend(brows)
                self.zoom_rows.extend((centre, r) for r in zrows)
                del self.band_rows[:-200]
                del self.zoom_rows[:-200]
            if not self.sim and time.time() - self._last_save > 60:
                self._last_save = time.time()
                self.s.last_correction_hz = corr
                try:
                    save_settings(self.s)
                except OSError:
                    pass
            if getattr(self.source, "paced", False):
                left = len(x) / base.FS - (time.time() - t0)
                if left > 0:
                    self._stop.wait(left)

    def take_rows(self):
        with self._rows_lock:
            b, z = self.band_rows, self.zoom_rows
            self.band_rows, self.zoom_rows = [], []
        return b, z

    def snapshot(self):
        lk = self.rx.lock
        rig = self.rig
        return dict(status=self.status, error=self.error, dial_hz=self.rx.s.dial_hz,
                    lock=lk.state, message=lk.message, correction_hz=lk.correction_hz,
                    drift=lk.drift_hz_s, snr=lk.snr_db, level_db=self.rx.level_db, tx=self.tx,
                    rf_gain=self.rf_gain_now,
                    rig_connected=bool(rig and rig.connected), rig_error=(rig.error if rig else ""),
                    rig_hz=(rig.freq_hz if rig else None), rig_on=rig is not None)
