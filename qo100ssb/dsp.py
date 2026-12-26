"""SSB receive chain and band displays for QO-100 SSB.

Builds on the QO-100 RX receiver (Pluto at 2.4 MS/s, beacon lock and drift
tracking) and adds: a voice AGC and selectable filter, a spectrum of the
whole NB transponder and a zoomed spectrum around the tuned frequency. All
frequencies are true downlink frequencies: the beacon correction is applied.
"""
from __future__ import annotations

import math
import threading

import numpy as np

from qo100rx import dsp as base
from qo100rx.dsp import AUDIO_FS, DL_CENTER, FS, FirDecimator, Nco, lowpass

from .nr import VoiceDsp

BAND = (10_489_495_000, 10_490_005_000)     # displayed: lower beacon .. upper beacon, a little margin
BAND_PX = 2040                               # spectrum points across the band (250 Hz each)
ZOOM_SPAN = 25_500                           # Hz across the zoom display
ZOOM_PX = 2040                               # spectrum points across the zoom (12.5 Hz each)
FILTERS = {"1.8 kHz": (300, 2100), "2.4 kHz": (300, 2700), "2.7 kHz": (200, 2900), "3.0 kHz": (150, 3150)}

# AMSAT-DL NB transponder band plan (downlink, Hz)
BANDPLAN = [
    (10_489_500_000, 10_489_505_000, "beacon", "CW beacon"),
    (10_489_505_000, 10_489_540_000, "cw", "CW"),
    (10_489_540_000, 10_489_580_000, "digi", "Digi 500 Hz"),
    (10_489_580_000, 10_489_650_000, "digi", "Digi 2.7 kHz"),
    (10_489_650_000, 10_489_745_000, "ssb", "SSB"),
    (10_489_745_000, 10_489_755_000, "beacon", "PSK"),
    (10_489_755_000, 10_489_850_000, "ssb", "SSB"),
    (10_489_850_000, 10_489_858_000, "special", "Bcst"),
    (10_489_858_000, 10_489_865_000, "special", "Emerg"),
    (10_489_865_000, 10_489_990_000, "mixed", "Mixed / contest"),
    (10_489_990_000, 10_489_997_000, "beacon", "MM bcn"),
    (10_489_997_000, 10_490_000_000, "beacon", ""),
]
BEACONS = [10_489_500_000, 10_489_750_000, 10_490_000_000]


def band_x(hz: float, width: float = BAND_PX) -> float:
    return (hz - BAND[0]) / (BAND[1] - BAND[0]) * width


def x_band(x: float, width: float = BAND_PX) -> float:
    return BAND[0] + x / width * (BAND[1] - BAND[0])


def resample(power: np.ndarray, width: int) -> np.ndarray:
    """Spectrum points to display pixels: average when shrinking, repeat when
    the window is wider than the spectrum."""
    n = len(power)
    if width == n:
        return power
    if width < n:
        edges = np.linspace(0, n, width + 1).astype(int)
        sums = np.add.reduceat(power, edges[:-1])
        return sums / np.maximum(np.diff(edges), 1)
    return power[(np.arange(width) * n // width)]


def pooled(power: np.ndarray, bin0_hz: float, bin_hz: float, edges_hz: np.ndarray) -> np.ndarray:
    """Average linear power over each display pixel (edges in Hz, len = px + 1)."""
    c = np.concatenate(([0.0], np.cumsum(power, dtype=np.float64)))
    pos = (edges_hz - bin0_hz) / bin_hz
    pos = np.clip(pos, 0, len(power))
    ci = np.interp(pos, np.arange(len(c)), c)
    width = np.maximum(np.diff(pos), 1e-6)
    return (np.diff(ci) / width).astype(np.float32)


class BandSpectrum:
    """Whole transponder: 16k-point FFTs (146 Hz bins) pooled to 250 Hz points.
    Each 0.1 s Pluto block gives ROWS lines (each the average of 3 FFTs), so the
    waterfall can scroll at 40 lines a second."""

    N = 16384
    ROWS = 4
    PER_ROW = 3

    def __init__(self):
        self.win = np.hanning(self.N).astype(np.float32)
        self.norm = 1.0 / (self.win.sum() ** 2)
        self.edges_dl = np.linspace(BAND[0], BAND[1], BAND_PX + 1)

    def rows(self, x: np.ndarray, correction_hz: float) -> list:
        bin_hz = FS / self.N
        bin0 = -FS / 2 - bin_hz / 2                 # lower edge of bin 0, baseband
        # a signal at downlink f sits at baseband f - DL_CENTER + correction
        edges = self.edges_dl - DL_CENTER + correction_hz
        q = len(x) // self.ROWS
        step = (q - self.N) // max(self.PER_ROW - 1, 1)
        out = []
        for r in range(self.ROWS):
            acc = np.zeros(self.N, dtype=np.float32)
            for k in range(self.PER_ROW):
                seg = x[r * q + k * step:r * q + k * step + self.N]
                acc += np.abs(np.fft.fft(seg * self.win)) ** 2
            p = np.fft.fftshift(acc) * (self.norm / self.PER_ROW)
            out.append(pooled(p, bin0, bin_hz, edges) + 1e-14)
        return out

    def row(self, x: np.ndarray, correction_hz: float) -> np.ndarray:
        return np.mean(self.rows(x, correction_hz), axis=0)


class ZoomSpectrum:
    """Around the tuned frequency, from the 48 kS/s channel: 4096-point FFTs
    (12 Hz bins) every 1200 samples (75 % overlap), 40 lines a second."""

    N = 4096
    HOP = 1200

    def __init__(self):
        self.win = np.hanning(self.N).astype(np.float32)
        self.norm = 1.0 / (self.win.sum() ** 2)
        self.rel_edges = np.linspace(-ZOOM_SPAN / 2, ZOOM_SPAN / 2, ZOOM_PX + 1)
        self.tail = np.zeros(self.N, dtype=np.complex64)

    def _one(self, seg):
        p = np.fft.fftshift(np.abs(np.fft.fft(seg * self.win)) ** 2) * self.norm
        bin_hz = AUDIO_FS / self.N
        return pooled(p, -AUDIO_FS / 2 - bin_hz / 2, bin_hz, self.rel_edges) + 1e-14

    def rows(self, y48: np.ndarray) -> list:
        buf = np.concatenate((self.tail, y48))
        out = [self._one(buf[e - self.N:e]) for e in range(len(self.tail) + self.HOP, len(buf) + 1, self.HOP)]
        self.tail = buf[-self.N:]
        return out

    def row(self, y48: np.ndarray) -> np.ndarray:
        return self._one(y48[-self.N:])


class SsbReceiver(base.Receiver):
    """QO-100 RX's receiver (beacon lock, drift tracking) with voice audio:
    selectable filter, fast-attack/slow-release AGC, and the 48 kS/s channel
    kept for the zoom display."""

    def __init__(self, settings: base.RxSettings, filt="2.7 kHz", audio_out=None, nr="Off", notch=False):
        super().__init__(settings, audio_out)
        self.vdsp = VoiceDsp(nr, notch)                  # noise reduction and auto notch
        self._filt_lock = threading.Lock()
        self.pre = Nco(AUDIO_FS)                         # passband centre to 0 Hz
        self.set_filter(filt)
        self.gain = 1.0
        self.hang = 0
        self.noise = None                                 # band noise estimate (AGC floor)
        self.last_channel = np.zeros(4800, dtype=np.complex64)
        self.channel_center_hz = settings.dial_hz        # downlink frequency at 0 Hz of last_channel
        self.zoom_center_offset = 1500.0

    def set_filter(self, name: str):
        lo, hi = FILTERS.get(name, FILTERS["2.7 kHz"])
        with self._filt_lock:
            self.filt_name = name if name in FILTERS else "2.7 kHz"
            self.lo, self.hi = lo, hi
            self.center = (lo + hi) / 2.0
            self.bp = FirDecimator(lowpass(481, (hi - lo) / 2.0, AUDIO_FS, 7.0), 1)
            self.shift = Nco(AUDIO_FS)

    def _audio(self, x, dial, corr):
        with self._filt_lock:
            center, bp, shift = self.center, self.bp, self.shift
        # zoom display is centred on the middle of a 2.7 kHz passband
        self.zoom_center_offset = 1550.0
        f = self.nominal_baseband(dial + self.zoom_center_offset) + corr
        _, y = self.audio.process(x, f)                 # 48 kS/s, 0 Hz = dial + 1550 Hz
        self.last_channel = y
        self.channel_center_hz = dial + self.zoom_center_offset
        # move the passband centre to 0 Hz, filter, then back up to audio
        z = bp.process(self.pre.mix(y, center - self.zoom_center_offset))
        a = shift.mix(z, -center).real.astype(np.float32)
        cleaned = self.vdsp.process(a)
        # the AGC measures the band noise before the DSP, so it doesn't turn
        # the reduced noise back up again
        out = self._agc(cleaned, ref=a if self.vdsp.active else None)
        lvl = float(np.sqrt(np.mean(out * out)) + 1e-12)
        self.level_db = 20 * math.log10(lvl)
        return out

    def _agc(self, a: np.ndarray, ref: np.ndarray = None) -> np.ndarray:
        """Per 10 ms: gain drops at once on a louder signal, holds 0.4 s, then
        rises 6 dB/s. The gain is capped so the band noise sits about 20 dB
        below speech peaks: an empty frequency hisses quietly instead of being
        turned up to full volume."""
        target, noise_out = 0.25, 0.022
        out = np.empty_like(a)
        n = 480
        up = 10 ** (6.0 / 20 * n / AUDIO_FS)
        noise_rise = 10 ** (1.0 / 20 * n / AUDIO_FS)      # noise estimate may rise 1 dB/s
        user = 10 ** (self.s.gain_db / 20.0)
        for i in range(0, len(a), n):
            c = a[i:i + n]
            r = c if ref is None else ref[i:i + n]
            pk = float(np.max(np.abs(c))) + 1e-9
            rms = float(np.sqrt(np.mean(r * r))) + 1e-9
            self.noise = rms if self.noise is None else min(self.noise * noise_rise, max(rms, self.noise * 0.5))
            cap = min(3e3, noise_out / self.noise)
            want = min(target / pk, cap)
            if want < self.gain:
                self.gain = want
                self.hang = 40
            elif self.hang > 0:
                self.hang -= 1
            else:
                self.gain = min(want, self.gain * up)
            out[i:i + n] = np.tanh(c * self.gain * user)
        return out
