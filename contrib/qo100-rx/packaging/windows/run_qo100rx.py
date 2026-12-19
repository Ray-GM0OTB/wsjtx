"""Entry point for the frozen Windows build."""
import os
import sys

if getattr(sys, "frozen", False) and sys.platform == "win32":
    # let ctypes find libiio.dll and its dependencies next to the program
    here = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    os.environ["PATH"] = here + os.pathsep + os.environ.get("PATH", "")
    try:
        os.add_dll_directory(here)
    except (AttributeError, OSError):
        pass

from qo100rx.__main__ import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
