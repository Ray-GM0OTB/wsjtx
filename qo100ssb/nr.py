"""Receive DSP for SSB voice: noise reduction and an automatic notch.

Works on the demodulated audio (48 kHz) in short overlapping frames
(1024 points, 256-sample hop, root-Hann windows, so the frames add back
together exactly when nothing is changed):

* Noise reduction: the background noise in each frequency bin is tracked
  (its slowly-rising minimum, so speech doesn't count as noise) and each bin
  is scaled by a Wiener gain from a "decision-directed" signal-to-noise
  estimate (Ephraim-Malah). That keeps speech clean without the warbling
  "musical noise" of plain spectral subtraction. Low / Medium / High set how
  far the noise may be pushed down (8 / 14 / 20 dB).
* Auto notch: bins whose long-term level stands well above their
  neighbours (steady carriers, heterodyne whistles, the FT8/beacon tones
  if they fall in the passband) are cut by about 26 dB. Speech moves too
  much to be caught.

Adds 21 ms of delay while either is on; with both off the audio passes
through untouched.
"""
from __future__ import annotations

import numpy as np

FS = 48_000
N = 1024
HOP = 256
LEVELS = {"Off": None, "Low": 8.0, "Medium": 14.0, "High": 20.0}   # dB of noise reduction allowed


class VoiceDsp:
    def __init__(self, nr: str = "Off", notch: bool = False):
        self.nr = nr if nr in LEVELS else "Off"
        self.notch = bool(notch)
        self.win = np.sqrt(np.hanning(N + 1)[:N]).astype(np.float64)      # root-Hann, COLA at 75 % overlap
        self.norm = HOP / np.sum(self.win ** 2)                           # exact reconstruction
        self.inbuf = np.zeros(N)
        self.outbuf = np.zeros(N)
        self.pending = np.zeros(0)
        self.fifo = np.zeros(0)
        nb = N // 2 + 1
        self.P = np.full(nb, 1e-10)          # smoothed power
        self.noise = np.full(nb, 1e-10)      # noise estimate
        self.long = np.full(nb, 1e-10)       # long-term power (notch)
        self.prev_gain2_post = np.zeros(nb)
        self.frames = 0
        self.alpha, self.bias = 0.2, 2.5
        fps = FS / HOP
        # noise = lowest smoothed level over the last ~1.6 s (8 windows of 0.2 s):
        # speech always has gaps that short, and it recovers quickly after a retune
        self.sub_len = int(0.2 * fps)
        self.sub_n = 8
        self.sub_min = np.full(nb, np.inf)
        self.sub_mins = []
        self.sub_count = 0
        self.notch_bins = np.zeros(nb, bool)
        freqs = np.fft.rfftfreq(N, 1 / FS)
        self.voice = (freqs > 150) & (freqs < 3200)

    @property
    def active(self) -> bool:
        return self.nr != "Off" or self.notch

    def reset(self):
        self.__init__(self.nr, self.notch)

    def process(self, a: np.ndarray) -> np.ndarray:
        """Same number of samples out as in (delayed by about 21 ms while active)."""
        if not self.active:
            return a
        x = np.concatenate((self.pending, a.astype(np.float64)))
        n = (len(x) // HOP) * HOP
        out = []
        for pos in range(0, n, HOP):
            self._frame(x[pos:pos + HOP])
            out.append(self.outbuf[:HOP].copy())
            self.outbuf[:-HOP] = self.outbuf[HOP:]
            self.outbuf[-HOP:] = 0.0
        self.pending = x[n:]
        self.fifo = np.concatenate([self.fifo] + out)
        if len(self.fifo) < len(a):                      # only while starting up
            self.fifo = np.concatenate((np.zeros(len(a) - len(self.fifo)), self.fifo))
        y, self.fifo = self.fifo[:len(a)], self.fifo[len(a):]
        return y.astype(np.float32)

    def _frame(self, hop: np.ndarray):
        self.inbuf = np.concatenate((self.inbuf[HOP:], hop))
        X = np.fft.rfft(self.inbuf * self.win)
        p = (X.real ** 2 + X.imag ** 2)
        self.frames += 1
        g = np.ones_like(p)

        # noise floor: smoothed power, minimum that rises slowly
        self.P = (1 - self.alpha) * self.P + self.alpha * p
        self.sub_min = np.minimum(self.sub_min, self.P)
        self.sub_count += 1
        if self.sub_count >= self.sub_len:
            self.sub_mins = (self.sub_mins + [self.sub_min])[-self.sub_n:]
            self.sub_min = np.full_like(self.P, np.inf)
            self.sub_count = 0
        if self.sub_mins:
            self.noise = np.maximum(np.minimum(np.min(self.sub_mins, axis=0), self.sub_min), 1e-14)
        else:
            self.noise = np.maximum(self.sub_min, 1e-14)
        noise = self.noise * self.bias       # a minimum sits below the average: bias up

        if self.nr != "Off":
            floor = 10 ** (-LEVELS[self.nr] / 20)
            post = p / noise
            prio = 0.98 * self.prev_gain2_post + 0.02 * np.maximum(post - 1.0, 0.0)
            gn = prio / (1.0 + prio)
            gn = np.maximum(gn, floor)
            self.prev_gain2_post = gn ** 2 * post
            g *= gn

        if self.notch:
            self.long = 0.985 * self.long + 0.015 * p          # ~0.35 s memory
            lg = 10 * np.log10(self.long + 1e-20)
            k = 12
            pad = np.pad(lg, k, mode="edge")
            win = np.lib.stride_tricks.sliding_window_view(pad, 2 * k + 1)
            neigh = np.median(win, axis=1)
            tone = (lg - neigh > 10.0) & self.voice          # stands well above its neighbours
            for sh in (1, 2):                                 # cover the whole spread of the tone
                tone = tone | np.roll(tone, sh) | np.roll(tone, -sh)
            self.notch_bins = tone
            g[tone] *= 0.05

        y = np.fft.irfft(X * g, N) * self.win * self.norm
        self.outbuf += y
