"""Simulated QO-100 NB transponder for testing QO-100 SSB without a Pluto:
middle PSK beacon (from QO-100 RX's simulator), CW beacons at the band edges,
the transponder's raised noise floor, CW stations, an FT8 cluster and SSB
stations taking turns with speech-like audio. Everything is offset by a
pretend LNB error, so the beacon lock has something to correct."""
from __future__ import annotations

import numpy as np

from qo100rx import dsp
from qo100rx.sim import SimSource

SSB_STATIONS = [  # carrier (downlink), level, voice pitch
    (10_489_668_000, 0.030, 115), (10_489_702_500, 0.012, 180), (10_489_728_000, 0.045, 135),
    (10_489_771_000, 0.020, 105), (10_489_795_000, 0.060, 150), (10_489_812_300, 0.008, 210),
    (10_489_833_000, 0.025, 125), (10_489_886_000, 0.018, 160), (10_489_931_000, 0.035, 120),
    (10_489_960_500, 0.010, 190),
]
CW_STATIONS = [(10_489_512_300, 0.02), (10_489_521_800, 0.035), (10_489_530_400, 0.012)]
FT8 = [(10_489_540_000 + f, a) for f, a in ((450, .015), (900, .02), (1330, .01), (1720, .03), (2210, .012))]


class Talker:
    """Speech-like USB audio: harmonics of a wandering pitch, shaped by moving
    formants, switched on and off in syllables, overs of 15-30 s."""

    def __init__(self, pitch, seed):
        self.rng = np.random.default_rng(seed)
        self.pitch = pitch
        self.phase = np.zeros(40)
        self.t = 0.0
        self.over = self.rng.uniform(0, 1) > 0.35
        self.next_switch = self.rng.uniform(5, 25)
        self.syll = 0.0
        self.formants = self._formants()

    def _formants(self):
        return [self.rng.uniform(300, 900), self.rng.uniform(1000, 1900), self.rng.uniform(2200, 2800)]

    def block(self, n, fs=dsp.AUDIO_FS):
        t = self.t + np.arange(n) / fs
        if self.t >= self.next_switch:
            self.over = not self.over
            self.next_switch = self.t + (self.rng.uniform(15, 30) if self.over else self.rng.uniform(3, 8))
        self.t += n / fs
        if not self.over:
            return np.zeros(n)
        # syllables: ~4 per second with gaps
        if self.rng.uniform() < 0.45:
            self.formants = self._formants()
        on = 1.0 if self.rng.uniform() > 0.25 else 0.15
        env = np.full(n, on) * (0.7 + 0.3 * np.sin(2 * np.pi * 4.3 * t + self.rng.uniform(0, 6)))
        f0 = self.pitch * (1 + 0.08 * np.sin(2 * np.pi * 0.9 * t) + 0.03 * np.sin(2 * np.pi * 5.1 * t))
        out = np.zeros(n)
        for k in range(1, 40):
            fk = f0 * k
            if fk[0] > 2900:
                break
            amp = sum(np.exp(-((fk[0] - F) / 180.0) ** 2) for F in self.formants) + 0.05
            ph = self.phase[k] + 2 * np.pi * np.cumsum(fk) / fs
            self.phase[k] = ph[-1] % (2 * np.pi)
            out += amp * np.sin(ph)
        return out * env / 3.0


class BandSim(SimSource):
    def __init__(self, lnb_error_hz=18_334.0, seed=3, hump_db=7.0):
        super().__init__(lnb_error_hz=lnb_error_hz, seed=seed,
                         tones=[(10_489_500_000, 0.05), (10_490_000_000, 0.04)] + FT8)
        self.talkers = [(f, a, Talker(p, seed + i)) for i, (f, a, p) in enumerate(SSB_STATIONS)]
        self.cw = [(f, a, np.random.default_rng(seed + 100 + i)) for i, (f, a) in enumerate(CW_STATIONS)]
        self.cw_phase = np.zeros(len(self.cw))
        self.hump = self.noise * 10 ** (hump_db / 20)
        n = dsp.BLOCK
        bins = np.fft.fftfreq(n, 1.0 / dsp.FS)                 # 10 Hz bins, baseband
        lo = 10_489_500_000 - dsp.DL_CENTER + self.err
        hi = 10_490_000_000 - dsp.DL_CENTER + self.err
        self.mask = (bins >= lo) & (bins <= hi)
        self.nbins = int(self.mask.sum())

    def read(self, n=dsp.BLOCK):
        n0 = self.n
        x = super().read(n).astype(np.complex128) / max(self.atten, 1e-9)
        X = np.zeros(n, dtype=np.complex128)
        s = self.hump * np.sqrt(n)
        X[self.mask] += s * (self.rng.standard_normal(self.nbins) + 1j * self.rng.standard_normal(self.nbins))
        na = n // (dsp.FS // dsp.AUDIO_FS)                     # 4800 audio samples, 10 Hz bins too
        for f, a, talker in self.talkers:
            audio = talker.block(na)
            if not audio.any():
                continue
            A = np.fft.rfft(audio)[1:300]                        # 10..2990 Hz
            k0 = int(round((f - dsp.DL_CENTER + self.err) / 10.0))
            idx = (k0 + np.arange(1, 300)) % n
            X[idx] += a * 2 * A * (n / na)
        x += np.fft.ifft(X)
        t = (n0 + np.arange(n)) / dsp.FS
        for i, (f, a, rng) in enumerate(self.cw):
            # keyed at ~20 wpm (60 ms elements), random dits/dahs/gaps
            elems = rng.choice([0, 1, 1, 1], size=n // 144_000 + 3)
            key = np.repeat(elems, 144_000)[:n].astype(float)
            fb = f - dsp.DL_CENTER + self.err
            ph = self.cw_phase[i] + 2 * np.pi * fb * (np.arange(n) / dsp.FS)
            self.cw_phase[i] = (ph[-1] + 2 * np.pi * fb / dsp.FS) % (2 * np.pi)
            x += a * key * np.exp(1j * ph)
        return (x * self.atten).astype(np.complex64)
