"""QO-100 RX: stand-alone PlutoSDR receiver for QO-100 narrowband digital modes.

  python -m qo100rx              window, PlutoSDR, audio to BlackHole 2ch
  python -m qo100rx --sim        simulated signals instead of the Pluto
  python -m qo100rx --nogui      no window, status printed once a second
"""
import argparse
import sys
import time

from .engine import Engine, load_settings


def main(argv=None):
    ap = argparse.ArgumentParser(prog="qo100rx", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sim", action="store_true", help="use simulated signals instead of the Pluto")
    ap.add_argument("--nogui", action="store_true", help="run without a window")
    ap.add_argument("--no-audio", action="store_true", help="do not open audio outputs")
    ap.add_argument("--seconds", type=float, default=0, help="with --nogui, stop after this long")
    ap.add_argument("--selftest", metavar="FILE",
                    help="run 5 s on simulated signals, write the result to FILE, exit 0 if it locked")
    a = ap.parse_args(argv)

    if getattr(sys, "frozen", False) and sys.stderr is None:
        # a windowed build has no console: keep errors in a log file
        import os
        from .engine import settings_dir
        log = open(os.path.join(settings_dir(), "qo100rx.log"), "a", buffering=1)
        sys.stdout = sys.stderr = log

    if a.selftest:
        import threading
        from . import dsp
        from .sim import SimSource
        rx = dsp.Receiver(dsp.RxSettings())
        src = SimSource(lnb_error_hz=18_334.0, tones=[(10_489_541_234, 0.05)])
        for _ in range(50):
            rx.process(src.read())
        ok = rx.lock.state == "locked" and abs(rx.lock.correction_hz - 18_334.0) < 1.0
        from .palette import available, wsjtx_colours
        pal_name, pal = wsjtx_colours()
        npal = len(available())
        ok = ok and npal >= 30 and pal.shape == (256, 3)
        import tkinter, sounddevice, iio, adi  # noqa: F401  (bundled and loadable)
        with open(a.selftest, "w") as f:
            f.write(f"{'PASS' if ok else 'FAIL'} lock={rx.lock.state} corr={rx.lock.correction_hz:.2f} "
                    f"libiio={'.'.join(map(str, iio.version[:2]))} palettes={npal} using={pal_name}\n")
        return 0 if ok else 1

    engine = Engine(load_settings(), sim=a.sim, audio=not a.no_audio)
    engine.start()
    if a.nogui:
        t0 = time.time()
        try:
            while not a.seconds or time.time() - t0 < a.seconds:
                time.sleep(1)
                s = engine.snapshot()
                w = s["wsjtx"]
                print(f"{time.time() - t0:5.0f}s {s['status']:<28} dial {s['dial_hz'] / 1e6:.6f} "
                      f"{s['lock']:<9} corr {s['correction_hz']:+9.1f} Hz drift {s['drift']:+.2f} "
                      f"level {s['level_db']:6.1f} dB" + (" TX" if s["tx"] else "   ")
                      + f" gain {s['rf_gain'] or '-'}"
                      + (f" | WSJT-X {w.config} {w.dial_hz / 1e6:.6f}" if w else "")
                      + (f" | {s['error']}" if s["error"] else ""), flush=True)
        except KeyboardInterrupt:
            pass
        engine.stop()
        return 0
    from .gui import App
    App(engine).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
