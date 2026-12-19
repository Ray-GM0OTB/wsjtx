"""Simulated Pluto IQ for QO-100 NB: BPSK middle beacon, FT8-like tones, noise,
all shifted by an LNB error, so the receiver can be checked without hardware."""
import math
import numpy as np

from . import dsp


class SimSource:
    def __init__(self, lnb_error_hz=18_334.0, tones=(), seed=1, beacon_db=0.0,
                 noise=0.02, speech_at=None):
        self.err = lnb_error_hz
        self.tones = tones            # list of (downlink_hz, amplitude)
        self.rng = np.random.default_rng(seed)
        self.n = 0
        self.beacon_amp = 10 ** (beacon_db / 20) * 0.2
        self.noise = noise
        self.sym_len = dsp.FS / dsp.BEACON_BAUD          # 6000 samples
        self.symbols = self.rng.choice([-1.0, 1.0], size=200_000)
        self.speech_at = speech_at
        self.gain_log = []
        self.atten = 1.0

    def set_gain(self, mode, db):
        self.gain_log.append((round(self.n / dsp.FS, 1), mode, db))
        self.atten = 1e-3 if (mode == "manual" and db <= 0) else 1.0

    def _bpsk(self, t_idx):
        # raised-cosine transitions between symbols: envelope dips at each change
        k = np.floor(t_idx / self.sym_len).astype(np.int64)
        frac = t_idx / self.sym_len - k
        a0 = self.symbols[k % len(self.symbols)]
        a1 = self.symbols[(k + 1) % len(self.symbols)]
        w = np.clip((frac - 0.5) / 0.5, 0, 1)
        w = 0.5 - 0.5 * np.cos(np.pi * w)
        return a0 * (1 - w) + a1 * w

    def read(self, n=dsp.BLOCK):
        idx = np.arange(self.n, self.n + n, dtype=np.float64)
        t = idx / dsp.FS
        fb = dsp.BEACON - dsp.DL_CENTER + self.err
        x = self.beacon_amp * self._bpsk(idx) * np.exp(2j * np.pi * fb * t)
        for f, a in self.tones:
            x = x + a * np.exp(2j * np.pi * (f - dsp.DL_CENTER + self.err) * t)
        if self.speech_at is not None:
            f0 = self.speech_at - dsp.DL_CENTER + self.err
            env = 0.5 + 0.5 * np.sin(2 * np.pi * 3.1 * t)
            x = x + 0.2 * env * np.exp(2j * np.pi * (f0 + 300 * np.sin(2 * np.pi * 0.7 * t)) * t)
        x = x + self.noise * (self.rng.standard_normal(n) + 1j * self.rng.standard_normal(n))
        self.n += n
        return (x * self.atten).astype(np.complex64)
