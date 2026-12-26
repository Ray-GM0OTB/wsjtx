"""QO-100 SSB: PlutoSDR receiver for the whole QO-100 NB transponder, for SSB
voice, with click-to-tune that also tunes the IC-9700 (through a 2.4 GHz
up-converter) over CAT.

  python -m qo100ssb              window, PlutoSDR, IC-9700, audio to the speakers
  python -m qo100ssb --sim        simulated band and a simulated IC-9700
  python -m qo100ssb --selftest F check the receiver and libraries, write the result to F
"""
import argparse
import sys
import time


def main(argv=None):
    ap = argparse.ArgumentParser(prog="qo100ssb", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sim", action="store_true", help="simulated band and IC-9700 instead of the hardware")
    ap.add_argument("--no-audio", action="store_true", help="do not open the audio output")
    ap.add_argument("--nogui", action="store_true", help="run without a window, print status")
    ap.add_argument("--seconds", type=float, default=0, help="with --nogui, stop after this long")
    ap.add_argument("--selftest", metavar="FILE")
    a = ap.parse_args(argv)

    from .engine import SsbEngine, load_settings

    if a.selftest:
        from qo100rx import dsp as base
        from . import dsp
        from .sim import BandSim
        rx = dsp.SsbReceiver(base.RxSettings(dial_hz=10_489_795_000))
        band = dsp.BandSpectrum()
        src = BandSim()
        for _ in range(30):
            x = src.read()
            rx.process(x)
        row = band.row(x, rx.lock.correction_hz)
        ok = rx.lock.state == "locked" and abs(rx.lock.correction_hz - 18_334.0) < 1.0 and len(row) == dsp.BAND_PX
        import tkinter, sounddevice, serial, iio, adi  # noqa: F401  (bundled and loadable)
        from qo100rx.palette import available
        ok = ok and len(available()) >= 30
        with open(a.selftest, "w") as f:
            f.write(f"{'PASS' if ok else 'FAIL'} lock={rx.lock.state} corr={rx.lock.correction_hz:.2f} "
                    f"libiio={'.'.join(map(str, iio.version[:2]))} palettes={len(available())}\n")
        return 0 if ok else 1

    s = load_settings()
    rig_factory = None
    if a.sim:
        from .icom import FakeIc9700, Icom
        fake = FakeIc9700(1_296_295_000)

        def rig_factory(port, baud, addr, **kw):           # noqa: F811
            return Icom(fake.port, baud, addr, **kw)

        s.rig_enabled = True
    engine = SsbEngine(s, sim=a.sim, audio=not a.no_audio, rig_factory=rig_factory)
    engine.start()
    if a.nogui:
        t0 = time.time()
        try:
            while not a.seconds or time.time() - t0 < a.seconds:
                time.sleep(1)
                n = engine.snapshot()
                print(f"{time.time() - t0:5.0f}s {n['status']:<26} {n['dial_hz'] / 1e6:.6f} {n['lock']:<9} "
                      f"corr {n['correction_hz']:+9.1f} rig {n['rig_hz'] or '-'} {'TX' if n['tx'] else 'RX'} "
                      f"{n['error'] or n['rig_error']}", flush=True)
        except KeyboardInterrupt:
            pass
        engine.stop()
        return 0
    from .gui import App
    App(engine).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
