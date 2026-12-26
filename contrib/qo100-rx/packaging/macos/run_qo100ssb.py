"""Entry point for the bundled macOS app (QO-100 SSB.app)."""
import os
import sys

if getattr(sys, "frozen", False):
    # libiio (PlutoSDR) is bundled inside the app: let ctypes find it there
    here = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    os.environ["DYLD_LIBRARY_PATH"] = here + os.pathsep + os.environ.get("DYLD_LIBRARY_PATH", "")
    if "--selftest" not in sys.argv:
        # a Finder-launched app has no terminal: keep messages in a log file
        log_dir = os.path.expanduser("~/Library/Logs")
        os.makedirs(log_dir, exist_ok=True)
        log = open(os.path.join(log_dir, "QO-100 SSB.log"), "a", buffering=1)
        sys.stdout = sys.stderr = log

from qo100ssb.__main__ import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
