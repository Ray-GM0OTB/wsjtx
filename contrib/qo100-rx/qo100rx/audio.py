"""Audio output: a jitter buffer per device, fed by the receiver thread.

The Pluto's sample clock and the Mac's audio clock differ by a few ppm, so
the buffer is kept between limits by occasionally dropping or repeating a
few milliseconds; FT8 does not notice.
"""
from __future__ import annotations

import threading
from collections import deque

import numpy as np

FS = 48_000


class Jitter:
    def __init__(self, target_s=0.25, high_s=0.6):
        self.q = deque()
        self.n = 0
        self.lock = threading.Lock()
        self.target = int(target_s * FS)
        self.high = int(high_s * FS)
        self.started = False
        self.low = int(0.12 * FS)
        self.soft_high = int(0.40 * FS)
        self.underruns = 0
        self.trimmed = 0
        self.stretched = 0

    def push(self, a: np.ndarray):
        with self.lock:
            if self.started and self.n > self.soft_high and len(a) > 240:
                # producer faster: shorten this block by 2.5 ms
                a = a[:-120]
                self.trimmed += 120
            self.q.append(a)
            self.n += len(a)
            if self.started and self.n < self.low and len(a) > 240:
                # consumer faster: stretch by repeating 2.5 ms of this block
                self.q.append(a[-120:].copy())
                self.n += 120
                self.stretched += 120
            if self.n > self.high:            # producer faster: drop the excess
                drop = self.n - self.target
                self.trimmed += drop
                while drop > 0 and self.q:
                    head = self.q[0]
                    if len(head) <= drop:
                        self.q.popleft(); self.n -= len(head); drop -= len(head)
                    else:
                        self.q[0] = head[drop:]; self.n -= drop; drop = 0

    def pull(self, frames: int) -> np.ndarray:
        out = np.zeros(frames, dtype=np.float32)
        with self.lock:
            if not self.started:
                if self.n < self.target:
                    return out
                self.started = True
            i = 0
            while i < frames and self.q:
                head = self.q[0]
                k = min(len(head), frames - i)
                out[i:i + k] = head[:k]
                i += k
                if k == len(head):
                    self.q.popleft()
                else:
                    self.q[0] = head[k:]
                self.n -= k
            if i < frames:                   # ran dry: refill to target first
                self.underruns += 1
                self.started = False
        return out


class Output:
    """One sounddevice output stream (both channels carry the same audio)."""

    def __init__(self, device_name: str, volume: float = 1.0):
        import sounddevice as sd
        self.sd = sd
        self.name = device_name
        self.volume = volume
        self.buf = Jitter()
        idx = find_device(device_name)
        if idx is None:
            raise RuntimeError(f"audio output '{device_name}' not found")
        ch = min(2, sd.query_devices(idx)["max_output_channels"])
        self.stream = sd.OutputStream(device=idx, samplerate=FS, channels=ch, dtype="float32",
                                      blocksize=960, latency="low", callback=self._cb)
        self.channels = ch
        self.stream.start()

    def _cb(self, outdata, frames, t, status):
        a = self.buf.pull(frames) * self.volume
        outdata[:] = np.repeat(a[:, None], self.channels, axis=1)

    def push(self, a):
        self.buf.push(a)

    def close(self):
        try:
            self.stream.abort()          # stop at once, don't wait for queued audio
            self.stream.close()
        except Exception:
            pass


def output_devices():
    try:
        import sounddevice as sd
        return [d["name"] for d in sd.query_devices() if d["max_output_channels"] > 0]
    except Exception:
        return []


def find_device(name: str):
    import sounddevice as sd
    if not name:                                   # empty: the system's default output
        try:
            d = sd.default.device[1]
            if d is not None and d >= 0:
                return int(d)
        except Exception:
            pass
        for i, d in enumerate(sd.query_devices()):
            if d["max_output_channels"] > 0:
                return i
        return None
    for i, d in enumerate(sd.query_devices()):
        if d["max_output_channels"] > 0 and d["name"] == name:
            return i
    for i, d in enumerate(sd.query_devices()):
        if d["max_output_channels"] > 0 and name.lower() in d["name"].lower():
            return i
    return None
