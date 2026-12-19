import sys, time, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))
import numpy as np
from qo100rx import dsp
from sim import SimSource


def tone_peaks(audio, fs=dsp.AUDIO_FS, n=3):
    a = audio[-fs * 4:]
    s = np.abs(np.fft.rfft(a * np.hanning(len(a))))
    f = np.fft.rfftfreq(len(a), 1 / fs)
    out = []
    for _ in range(n):
        k = int(np.argmax(s))
        out.append(round(f[k], 2))
        s[max(0, k - 40):k + 40] = 0
    return sorted(out)


def run(err, seconds=12, dial=10_489_540_000, tones=None, start_corr=0.0, label=""):
    tones = tones or [(dial + 1234.0, 0.05), (dial + 2100.0, 0.03)]
    src = SimSource(lnb_error_hz=err, tones=tones)
    rx = dsp.Receiver(dsp.RxSettings(dial_hz=dial, initial_correction_hz=start_corr))
    audio = []
    t0 = time.time()
    locked_at = None
    for i in range(int(seconds * 10)):
        audio.append(rx.process(src.read()))
        if locked_at is None and rx.lock.state == "locked":
            locked_at = (i + 1) / 10
    cpu = time.time() - t0
    a = np.concatenate(audio)
    print(f"{label} err={err:+.1f} Hz -> state={rx.lock.state} corr={rx.lock.correction_hz:+.2f} Hz "
          f"(error {rx.lock.correction_hz - err:+.2f} Hz) locked_at={locked_at}s snr={rx.lock.snr_db:.1f} "
          f"sym={rx.lock.symbol_db:.1f} | tones {tone_peaks(a, n=len(tones))} | "
          f"cpu {cpu / seconds * 100:.0f}% of real time | level {rx.level_db:.1f} dBFS")
    return rx, a


if __name__ == "__main__":
    run(18_334.0, label="LNB +18.3k")
    run(-41_250.5, label="LNB -41.3k")
    run(18_334.0, start_corr=18_000.0, label="warm start")
    rx, _ = run(18_334.0, dial=10_489_870_000, label="FT4 dial")


def robustness():
    print("--- robustness")
    for db in (-14.0, -24.0):
        src = SimSource(lnb_error_hz=-7_777.0, beacon_db=db)
        rx = dsp.Receiver(dsp.RxSettings())
        for _ in range(150): rx.process(src.read())
        print(f"beacon {db:+.0f} dB: state={rx.lock.state} corr error {rx.lock.correction_hz + 7777:+.2f} Hz snr {rx.lock.snr_db:.1f} sym {rx.lock.symbol_db:.1f}")
    src = SimSource(lnb_error_hz=5_000.0, beacon_db=-200.0, speech_at=dsp.BEACON + 1500)
    rx = dsp.Receiver(dsp.RxSettings())
    for _ in range(100): rx.process(src.read())
    print(f"no beacon, speech nearby: state={rx.lock.state} msg='{rx.lock.message}'")
    # drift: LNB warming up 2 Hz/s
    src = SimSource(lnb_error_hz=10_000.0)
    rx = dsp.Receiver(dsp.RxSettings())
    worst = 0.0
    for i in range(300):
        src.err = 10_000.0 + 2.0 * i / 10
        rx.process(src.read())
        if i > 120: worst = max(worst, abs(rx.lock.correction_hz - src.err))
    print(f"drift 2 Hz/s for 30 s: worst tracking error after settling {worst:.2f} Hz, state={rx.lock.state}, rate {rx.lock.drift_hz_s:.2f} Hz/s")
    for seed in (2, 3, 4):
        src = SimSource(lnb_error_hz=5_000.0, beacon_db=-200.0, speech_at=dsp.BEACON + 1500, seed=seed)
        rx = dsp.Receiver(dsp.RxSettings())
        ever = False
        for _ in range(100):
            rx.process(src.read()); ever |= rx.lock.state != "searching"
        print(f"no beacon (seed {seed}): ever locked={ever}")


if __name__ == "__main__":
    robustness()
