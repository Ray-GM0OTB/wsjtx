"""Tune the IC-9700 with one CI-V command, without taking the radio from WSJT-X.

Opens the radio's serial port for a moment, writes a single "set frequency"
frame (Icom CI-V command 05) and closes it again. WSJT-X keeps its own
connection and simply reads the new frequency at its next poll.

To stay out of WSJT-X's way:
* nothing is read back (WSJT-X may be waiting for a reply from the radio);
* the frame comes from controller address E1, not WSJT-X's E0, so the
  radio's acknowledgement isn't taken as an answer meant for WSJT-X;
* if the port is already set up (WSJT-X has it open) its settings are left
  exactly as they are; they are only set (raw 8N1 at the given speed) when
  nothing has set them.
"""
from __future__ import annotations

import os
import sys

CONTROLLER = 0xE1


def freq_bcd(hz: int, nbytes: int = 5) -> bytes:
    hz = int(round(hz))
    out = bytearray()
    for _ in range(nbytes):
        lo = hz % 10; hz //= 10
        hi = hz % 10; hz //= 10
        out.append((hi << 4) | lo)
    return bytes(out)


def set_freq_frame(hz: int, addr: int = 0xA2, controller: int = CONTROLLER) -> bytes:
    return bytes([0xFE, 0xFE, addr, controller, 0x05]) + freq_bcd(hz) + b"\xFD"


def tune_once(port: str, hz: int, baud: int = 19200, addr: int = 0xA2) -> tuple[bool, str]:
    """Send one set-frequency command to the radio. Returns (sent, message)."""
    if sys.platform == "win32":
        return False, "tuning the radio from QO-100 RX is only available on macOS/Linux"
    import termios
    if not port:
        return False, "no radio port set"
    try:
        fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    except OSError as e:
        return False, f"can't open {port}: {e.strerror}"
    try:
        speed = getattr(termios, f"B{int(baud)}", None)
        attrs = termios.tcgetattr(fd)
        ready = (speed is not None and attrs[5] == speed and not (attrs[3] & termios.ICANON)
                 and (attrs[2] & termios.CSIZE) == termios.CS8)
        if not ready and speed is not None:
            # nobody has set the port up (WSJT-X not running): raw 8N1
            new = list(attrs)
            new[0] = 0                                                    # iflag
            new[1] = 0                                                    # oflag
            new[2] = (attrs[2] & ~(termios.CSIZE | termios.PARENB | termios.CSTOPB)) \
                | termios.CS8 | termios.CREAD | termios.CLOCAL           # cflag
            new[3] = 0                                                    # lflag
            new[4] = new[5] = speed
            termios.tcsetattr(fd, termios.TCSANOW, new)
        frame = set_freq_frame(hz, addr)
        n = os.write(fd, frame)
        try:
            termios.tcdrain(fd)
        except termios.error:
            pass
        if n != len(frame):
            return False, f"only {n} of {len(frame)} bytes sent"
        return True, f"IC-9700 set to {hz / 1e6:.6f} MHz"
    except (OSError, termios.error) as e:
        return False, f"{port}: {e}"
    finally:
        os.close(fd)
