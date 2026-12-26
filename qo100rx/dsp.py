"""QO-100 narrowband receiver DSP.

PlutoSDR IQ at FS (2.4 MS/s) behind a 9750 MHz LNB.  Two channels are cut
out of every block:

* the beacon channel, used to measure the LNB/Pluto frequency error from the
  middle 400 Bd BPSK beacon (10489.750 MHz): squaring a BPSK signal removes
  the modulation and leaves a spectral line at twice its carrier offset;
  a 400 Hz line in the envelope confirms it is the beacon and not speech
  (the same check OpenHamShack makes);
* the audio channel: USB demodulation of the dial frequency to 48 kHz audio,
  corrected by the measured error, so WSJT-X sees an accurate dial.
"""
from __future__ import annotations

import math
import threading
from dataclasses import dataclass, field

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

FS = 2_400_000                 # Pluto sample rate (no FIR needed above 2.083 MS/s)
AUDIO_FS = 48_000
BLOCK = 240_000                # 0.1 s per block; divisible by 50
LNB_LO = 9_750_000_000
DL_CENTER = 10_489_650_000     # downlink frequency placed at the Pluto LO
BEACON = 10_489_750_000        # middle beacon, 400 Bd BPSK
BEACON_BAUD = 400.0
NB_UP_TO_DOWN = 8_089_500_000
SSB_CENTER = 1500.0            # audio passband 0..3000 Hz centred here


class Nco:
    """Phase-continuous complex mixer."""

    def __init__(self, fs: float):
        self.fs = fs
        self.phase = 0.0

    _cache_key = None
    _cache_lo = None

    def mix(self, x: np.ndarray, freq: float) -> np.ndarray:
        step = -2.0 * math.pi * freq / self.fs
        key = (step, len(x))
        if key != self._cache_key:          # the oscillator only changes on retune
            n = np.arange(len(x), dtype=np.float64)
            self._cache_lo = np.exp(1j * step * n).astype(np.complex64)
            self._cache_key = key
        lo = self._cache_lo * np.complex64(np.exp(1j * self.phase))
        self.phase = math.remainder(self.phase + step * len(x), 2.0 * math.pi)
        return x * lo


class FirDecimator:
    """Streaming FIR filter + decimate-by-D, computing only the kept outputs."""

    def __init__(self, taps: np.ndarray, d: int):
        self.h = np.asarray(taps[::-1], dtype=np.complex64)
        self.d = d
        self.hist = np.zeros(len(taps) - 1, dtype=np.complex64)

    def process(self, x: np.ndarray) -> np.ndarray:
        assert len(x) % self.d == 0, "block length must be a multiple of D"
        xp = np.concatenate((self.hist, x.astype(np.complex64, copy=False)))
        w = sliding_window_view(xp, len(self.h))[:: self.d][: len(x) // self.d]
        y = w @ self.h
        self.hist = xp[len(xp) - (len(self.h) - 1):]
        return y


def firwin(numtaps: int, cutoff: float, fs: float, beta: float) -> np.ndarray:
    """Kaiser-window low-pass FIR, scaled to unity gain at 0 Hz: the same
    taps as scipy.signal.firwin(numtaps, cutoff, fs=fs, window=("kaiser", beta)),
    so the app needs no SciPy."""
    fc = cutoff / (fs / 2.0)
    m = np.arange(numtaps) - (numtaps - 1) / 2.0
    h = fc * np.sinc(fc * m) * np.kaiser(numtaps, beta)
    return h / h.sum()


def lowpass(numtaps: int, cutoff: float, fs: float, beta: float = 8.0) -> np.ndarray:
    return firwin(numtaps, cutoff, fs, beta).astype(np.float32)


class Channel:
    """Mix a frequency to 0 Hz and decimate 2.4 MS/s -> 240 kS/s -> 48 kS/s."""

    def __init__(self):
        self.nco = Nco(FS)
        self.d1 = FirDecimator(lowpass(48, 60_000, FS), 10)
        self.d2 = FirDecimator(lowpass(40, 20_000, FS / 10), 5)

    def process(self, x: np.ndarray, freq: float):
        y1 = self.d1.process(self.nco.mix(x, freq))      # 240 kS/s, +-60 kHz
        y2 = self.d2.process(y1)                         # 48 kS/s, +-20 kHz
        return y1, y2


class Ring:
    def __init__(self, n: int):
        self.buf = np.zeros(n, dtype=np.complex64)
        self.n = n
        self.filled = 0

    def push(self, x: np.ndarray):
        if len(x) >= self.n:
            self.buf[:] = x[-self.n:]
        else:
            self.buf = np.roll(self.buf, -len(x))
            self.buf[-len(x):] = x
        self.filled = min(self.n, self.filled + len(x))

    def full(self) -> bool:
        return self.filled >= self.n


def squared_line(x: np.ndarray, fs: float, lo: float, hi: float):
    """Frequency (Hz) and SNR (dB) of the strongest line of x**2 between lo..hi,
    returned as the carrier offset (half the line frequency)."""
    x = x - x.mean()
    n = len(x)
    win = np.hanning(n).astype(np.float32)
    s = np.abs(np.fft.fftshift(np.fft.fft((x * x) * win))) ** 2
    f = np.fft.fftshift(np.fft.fftfreq(n, 1.0 / fs))
    sel = np.where((f >= 2 * lo) & (f <= 2 * hi))[0]
    if len(sel) < 8:
        return None, -99.0
    k = sel[np.argmax(s[sel])]
    noise = np.median(s[sel]) + 1e-30
    snr = 10.0 * math.log10(s[k] / noise)
    # parabolic interpolation on log power
    if 0 < k < n - 1:
        a, b, c = (math.log(s[k - 1] + 1e-30), math.log(s[k] + 1e-30), math.log(s[k + 1] + 1e-30))
        den = a - 2 * b + c
        delta = 0.5 * (a - c) / den if den != 0 else 0.0
    else:
        delta = 0.0
    return (f[k] + delta * fs / n) / 2.0, snr


def symbol_line_db(y: np.ndarray, fs: float, baud: float = BEACON_BAUD) -> float:
    """How far (dB) the envelope spectrum at the symbol rate stands above its
    neighbourhood: a BPSK beacon shows a clear line, speech or noise does not."""
    e = np.abs(y) ** 2
    e = e - e.mean()
    n = len(e)
    s = np.abs(np.fft.rfft(e * np.hanning(n))) ** 2
    f = np.fft.rfftfreq(n, 1.0 / fs)
    k = int(round(baud * n / fs))
    peak = s[max(k - 1, 0):k + 2].max()
    band = np.where((f > baud * 0.6) & (f < baud * 1.4) & (np.abs(f - baud) > 10))[0]
    noise = np.median(s[band]) + 1e-30
    return 10.0 * math.log10(peak / noise + 1e-30)


@dataclass
class LockState:
    state: str = "searching"           # searching | locked | holding
    correction_hz: float = 0.0         # measured minus nominal frequency (LNB + Pluto error)
    snr_db: float = 0.0
    symbol_db: float = 0.0
    message: str = "Looking for the middle beacon"
    misses: int = 0
    drift_hz_s: float = 0.0            # LNB drift rate being followed


@dataclass
class RxSettings:
    dial_hz: int = 10_489_540_000      # WSJT-X dial (USB) on the downlink
    search_hz: float = 60_000.0        # acquisition range around the nominal beacon
    agc_target: float = 0.08           # audio RMS the slow AGC aims for
    gain_db: float = 0.0               # extra audio gain on top of the AGC
    initial_correction_hz: float = 0.0  # start from the last known LNB error
    muted: bool = False


class Receiver:
    """Feed IQ blocks with process(); audio blocks come out of the callback."""

    def __init__(self, settings: RxSettings, audio_out=None):
        self.s = settings
        self.lock = LockState(correction_hz=settings.initial_correction_hz)
        self.audio_out = audio_out
        self._lock = threading.Lock()
        self.audio = Channel()
        self.ssb = FirDecimator(lowpass(481, SSB_CENTER, AUDIO_FS, 7.0), 1)
        self.shift_up = Nco(AUDIO_FS)
        self.beacon = Channel()
        self.beacon_center = 0.0           # baseband frequency the beacon channel is tuned to
        self.acq = Ring(2 ** 17)          # 240 kS/s, 0.55 s
        self.trk = Ring(120_000)          # 48 kS/s, 2.5 s
        self.since_acq = 0
        self.t = 0.0
        self.est_x = settings.initial_correction_hz
        self.est_v = 0.0
        self.est_t = 0.0
        self.trk_center = self.nominal_baseband(BEACON) + settings.initial_correction_hz
        self.agc = 1.0
        self.hold = False                  # True while our station transmits
        self.resume_blocks = 0
        self.level_db = -120.0
        self.blocks = 0

    # ---- frequency plan -------------------------------------------------
    @staticmethod
    def nominal_baseband(downlink_hz: float) -> float:
        return downlink_hz - DL_CENTER

    def set_dial(self, dial_hz: int):
        with self._lock:
            self.s.dial_hz = int(dial_hz)

    # ---- main entry -----------------------------------------------------
    def process(self, x: np.ndarray):
        with self._lock:
            dial = self.s.dial_hz
        self.t += len(x) / FS
        if self.lock.state == "locked":
            # follow the estimated drift continuously between measurements
            self.lock.correction_hz = self.est_x + self.est_v * (self.t - self.est_t)
        if self.hold or self.resume_blocks > 0:
            # transmitting (RF gain down) or just after: measure nothing, send silence
            if not self.hold:
                self.resume_blocks -= 1
            self.level_db = -120.0
            self.blocks += 1
            out = np.zeros(len(x) // (FS // AUDIO_FS), dtype=np.float32)
            if self.audio_out is not None:
                self.audio_out(out)
            return out
        self._beacon(x)
        audio = self._audio(x, dial, self.lock.correction_hz)
        self.blocks += 1
        if self.audio_out is not None:
            self.audio_out(audio)
        return audio

    # ---- audio ----------------------------------------------------------
    def _audio(self, x, dial, corr):
        f = self.nominal_baseband(dial + SSB_CENTER) + corr
        _, y = self.audio.process(x, f)
        y = self.ssb.process(y)
        a = self.shift_up.mix(y, -SSB_CENTER).real.astype(np.float32)
        rms = float(np.sqrt(np.mean(a * a)) + 1e-12)
        want = self.s.agc_target / rms
        # slow AGC: about 3 s time constant, never more than 60 dB of gain
        self.agc = min(1e3, self.agc * (want / self.agc) ** 0.033)
        g = self.agc * 10 ** (self.s.gain_db / 20.0)
        out = np.tanh(a * g)               # soft limit instead of hard clipping
        lvl = float(np.sqrt(np.mean(out * out)) + 1e-12)
        self.level_db = 20 * math.log10(lvl)
        if self.s.muted:
            out[:] = 0
        return out

    # ---- beacon ---------------------------------------------------------
    def _beacon(self, x):
        nominal = self.nominal_baseband(BEACON)
        if self.lock.state == "searching":
            center = nominal
        else:
            center = self.trk_center        # held fixed for a whole measurement window
        y1, y2 = self.beacon.process(x, center)
        self.beacon_center = center
        if self.lock.state == "searching":
            self.acq.push(y1)
            self.since_acq += 1
            if self.acq.full() and self.since_acq >= 5:
                self.since_acq = 0
                self._acquire()
        else:
            self.trk.push(y2)
            if self.trk.full():
                self._track()

    def _start_window(self):
        self.trk_center = self.nominal_baseband(BEACON) + self.lock.correction_hz
        self.trk.filled = 0

    def _acquire(self):
        lim = min(self.s.search_hz, 58_000.0)
        df, snr = squared_line(self.acq.buf, FS / 10, -lim, lim)
        if df is None or snr < 20.0:
            self.lock.message = f"No beacon found within ±{lim / 1e3:.0f} kHz (best {snr:.0f} dB)"
            return
        # confirm with the 400 Bd symbol line at the candidate frequency
        cand = self.acq.buf * np.exp(-2j * np.pi * df * np.arange(len(self.acq.buf)) / (FS / 10)).astype(np.complex64)
        narrow = FirDecimator(lowpass(255, 700, FS / 10), 50).process(cand[: len(cand) // 50 * 50])
        sym = symbol_line_db(narrow, FS / 10 / 50)
        if sym < 12.0:
            self.lock.message = f"Signal at {df / 1e3:+.1f} kHz has no 400 Hz symbol line ({sym:.0f} dB), still searching"
            return
        corr = (self.beacon_center + df) - self.nominal_baseband(BEACON)
        self._reset_estimate(corr)
        self.lock.snr_db = snr
        self.lock.symbol_db = sym
        self.lock.state = "locked"
        self.lock.misses = 0
        self.lock.message = f"Locked to middle beacon, LNB error {corr:+.1f} Hz"
        self._start_window()

    def _reset_estimate(self, corr):
        self.est_x, self.est_v, self.est_t = corr, 0.0, self.t
        self.lock.correction_hz = corr
        self.lock.drift_hz_s = 0.0

    def _track(self):
        # keep only the beacon itself (+-700 Hz), 2.4 kS/s, 2.5 s
        narrow = FirDecimator(lowpass(255, 700, AUDIO_FS), 20).process(self.trk.buf)
        fsn = AUDIO_FS / 20
        df, snr = squared_line(narrow, fsn, -550.0, 550.0)
        sym = symbol_line_db(narrow, fsn) if df is not None else -99.0
        window = self.trk.n / AUDIO_FS
        if df is None or snr < 15.0 or sym < 8.0:
            self.lock.misses += 1
            self.lock.snr_db = snr
            if self.lock.misses >= 4:
                self.lock.state = "searching"
                self.lock.message = "Beacon lost, searching (holding last correction)"
                self.acq.filled = 0
                self.since_acq = 0
                # keep est_x/est_v frozen at the current correction
                self._reset_estimate(self.lock.correction_hz)
            else:
                self.lock.message = f"Beacon weak ({snr:.0f} dB), holding correction"
                self._start_window()
            return
        self.lock.misses = 0
        # measured offset applies to the middle of the window
        t_mid = self.t - window / 2
        m = (self.trk_center - self.nominal_baseband(BEACON)) + df
        dt = t_mid - self.est_t
        pred = self.est_x + self.est_v * dt
        r = m - pred
        if abs(r) > 20.0 or dt <= 0:
            self.est_x, self.est_v, self.est_t = m, 0.0, t_mid
        else:
            # alpha-beta tracker: offset and drift rate of the LNB
            self.est_x = pred + 0.6 * r
            self.est_v = max(-20.0, min(20.0, self.est_v + 0.3 * r / dt))
            self.est_t = t_mid
        self.lock.correction_hz = self.est_x + self.est_v * (self.t - self.est_t)
        self.lock.drift_hz_s = self.est_v
        self.lock.snr_db = snr
        self.lock.symbol_db = sym
        self.lock.state = "locked"
        self.lock.message = f"Locked, LNB error {self.lock.correction_hz:+.1f} Hz"
        self._start_window()

    def set_hold(self, on: bool):
        """Freeze beacon tracking and AGC while transmitting; resume cleanly."""
        if on == self.hold:
            return
        self.hold = on
        if not on:
            # discard measurements that straddle the transmission
            if self.lock.state == "searching":
                self.acq.filled = 0
                self.since_acq = 0
            else:
                self._start_window()
            self.resume_blocks = 3        # let the Pluto AGC settle before using audio

    # ---- helpers for the UI --------------------------------------------
    def pluto_lo_hz(self) -> int:
        return DL_CENTER - LNB_LO


def uplink_for(downlink_hz: float) -> float:
    return downlink_hz - NB_UP_TO_DOWN
