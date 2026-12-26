"""Icom CI-V control of the IC-9700 (or any Icom with CI-V) over its USB serial port.

Only what QO-100 SSB needs: set and read the frequency of the selected
(MAIN) band, set USB mode, and read whether the radio is transmitting.
Frames: FE FE <to> <from> <cmd> [sub] [data] FD, frequency as 5 BCD bytes,
least significant first. The IC-9700's default CI-V address is A2.
"""
from __future__ import annotations

import threading
import time

PRE, END, OK, NG = 0xFE, 0xFD, 0xFB, 0xFA
CONTROLLER = 0xE0
IC9700 = 0xA2
CMD_TRANSCEIVE_FREQ, CMD_READ_FREQ, CMD_SET_FREQ, CMD_SET_MODE = 0x00, 0x03, 0x05, 0x06
CMD_TX = 0x1C
MODE_USB = 0x01


def freq_to_bcd(hz: int, nbytes: int = 5) -> bytes:
    hz = int(round(hz))
    out = bytearray()
    for _ in range(nbytes):
        lo = hz % 10; hz //= 10
        hi = hz % 10; hz //= 10
        out.append((hi << 4) | lo)
    return bytes(out)


def bcd_to_freq(b: bytes) -> int:
    hz, mul = 0, 1
    for byte in b:
        hz += (byte & 0x0F) * mul; mul *= 10
        hz += (byte >> 4) * mul; mul *= 10
    return hz


def frame(to: int, frm: int, *payload: int) -> bytes:
    return bytes([PRE, PRE, to, frm, *payload, END])


class FrameReader:
    """Splits a CI-V byte stream into frames (bytes between FE FE and FD)."""

    def __init__(self):
        self.buf = bytearray()

    def feed(self, data: bytes):
        self.buf.extend(data)
        frames = []
        while True:
            try:
                start = self.buf.index(bytes([PRE, PRE]))
            except ValueError:
                self.buf.clear() if len(self.buf) > 64 else None
                return frames
            try:
                end = self.buf.index(END, start)
            except ValueError:
                if start:
                    del self.buf[:start]
                return frames
            body = bytes(self.buf[start + 2:end])
            del self.buf[:end + 1]
            while body[:1] == bytes([PRE]):          # extra FE padding
                body = body[1:]
            if len(body) >= 3:
                frames.append(body)                    # to, from, cmd, data...


def list_ports():
    try:
        from serial.tools import list_ports as lp
        ports = [p.device for p in lp.comports()]
    except Exception:
        ports = []
    # on a Mac the cu.* device is the one to open
    return sorted(ports, key=lambda p: (0 if "usbserial" in p or "SLAB" in p else 1, p))


class Icom:
    """Background CI-V link. Tell it a frequency with set_freq(); it reports the
    radio's own frequency changes (dial turned on the radio) through on_freq,
    and transmit/receive through on_tx."""

    POLL_S = 0.25
    QUIET_S = 0.8           # after we set a frequency, ignore the radio's reports this long

    def __init__(self, port: str, baud: int = 19200, addr: int = IC9700,
                 on_freq=None, on_tx=None, serial_factory=None, initial_freq=None):
        self.port, self.baud, self.addr = port, int(baud), int(addr)
        self.on_freq, self.on_tx = on_freq, on_tx
        self._serial_factory = serial_factory
        self.ser = None
        self.connected = False
        self.error = ""
        self.freq_hz = None            # last frequency the radio reported
        self._baseline = None          # what we believe the radio is set to (ours or the knob's)
        self.tx = False
        self.mode_set = False
        self._want_freq = initial_freq      # sent as soon as the port opens
        self._last_set = initial_freq
        self._first_open = True
        self._want_usb = True
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._quiet_until = time.time() + self.QUIET_S + 1.0 if initial_freq else 0.0
        self._last_rx = 0.0
        self.refused = 0               # NG answers (e.g. 23 cm not on the MAIN band)

    # ---- public ---------------------------------------------------------
    def start(self):
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="civ", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1.5)
        self._close()

    def set_freq(self, hz: int):
        with self._lock:
            self._want_freq = self._last_set = int(round(hz))
        self._quiet_until = time.time() + self.QUIET_S

    def set_usb(self):
        with self._lock:
            self._want_usb = True

    # ---- link -----------------------------------------------------------
    def _open(self):
        if self._serial_factory:
            self.ser = self._serial_factory(self.port, self.baud)
        else:
            import serial
            self.ser = serial.Serial(self.port, self.baud, timeout=0.05, write_timeout=1.0)
        self.reader = FrameReader()

    def _close(self):
        self.connected = False
        if self.ser is not None:
            try:
                self.ser.close()
            except Exception:
                pass
            self.ser = None

    def _send(self, *payload):
        self.ser.write(frame(self.addr, CONTROLLER, *payload))

    def _run(self):
        next_poll, which = 0.0, 0
        while not self._stop.is_set():
            if self.ser is None:
                try:
                    self._open()
                    self.error = ""
                    self._last_rx = time.time()
                    # a reconnect does not retune the radio (someone else may
                    # have moved it on purpose); the first connection does,
                    # through initial_freq
                    with self._lock:
                        self._want_usb = self._want_usb or self._first_open
                    self._first_open = False
                    self._quiet_until = time.time() + self.QUIET_S + 1.0
                except Exception as e:
                    self.connected = False
                    self.error = f"{self.port}: {e}"
                    self._stop.wait(3.0)
                    continue
            try:
                with self._lock:
                    want_f, self._want_freq = self._want_freq, None
                    want_usb, self._want_usb = self._want_usb, False
                if want_f is not None:
                    self._send(CMD_SET_FREQ, *freq_to_bcd(want_f))
                    self._baseline = want_f
                    self._quiet_until = time.time() + self.QUIET_S
                if want_usb:
                    self._send(CMD_SET_MODE, MODE_USB, 0x01)
                now = time.time()
                if now >= next_poll:
                    next_poll = now + self.POLL_S / 2
                    which ^= 1
                    if which:
                        self._send(CMD_READ_FREQ)
                    else:
                        self._send(CMD_TX, 0x00)
                data = self.ser.read(256)
                if data:
                    for f in self.reader.feed(data):
                        self._handle(f)
                if time.time() - self._last_rx > 3.0:
                    self.connected = False
                    self.error = f"no answer from the radio on {self.port} (CI-V address {self.addr:02X}h, {self.baud} baud?)"
            except Exception as e:
                msg = str(e)
                if "multiple access" in msg or "readiness to read" in msg:
                    msg = ("another program is using this port too (WSJT-X?): use Link "
                           "\"Shared (rigctld)\" or close the other program")
                self.error = f"{self.port}: {msg}"
                self._close()
                self._stop.wait(2.0)

    def _handle(self, f: bytes):
        to, frm, cmd, data = f[0], f[1], f[2], f[3:]
        if frm == CONTROLLER:              # our own command echoed back
            return
        if frm != self.addr or to not in (CONTROLLER, 0x00):
            return
        self._last_rx = time.time()
        if not self.connected:
            self.connected = True
            self.error = ""
        if cmd in (CMD_READ_FREQ, CMD_TRANSCEIVE_FREQ) and len(data) >= 5:
            hz = bcd_to_freq(data[:5])
            self.freq_hz = hz
            # a difference from what we last set (once the radio has had time to
            # take our command) means the operator turned the dial
            if time.time() >= self._quiet_until and self._want_freq is None and hz != self._baseline:
                first = self._baseline is None and self._last_set is None
                self._baseline = hz
                if self.on_freq and not first:
                    self.on_freq(hz)
        elif cmd == CMD_TX and data[:1] == b"\x00" and len(data) >= 2:
            tx = data[1] != 0
            if tx != self.tx:
                self.tx = tx
                if self.on_tx:
                    self.on_tx(tx)
        elif cmd == NG:
            self.refused += 1
            self.error = ("the radio refused a command: put the 23 cm band on MAIN "
                          "and switch satellite mode off")
        elif cmd == OK:
            if self.error.startswith("the radio refused"):
                self.error = ""


class FakeIc9700:
    """A pretend IC-9700 on a pseudo-terminal, for tests and the --sim mode."""

    def __init__(self, freq_hz=1_296_290_000, addr=IC9700, echo=False):
        import os
        import pty
        self.freq_hz, self.addr, self.echo = int(freq_hz), addr, echo
        self.mode = None
        self.tx = False
        self.master, slave = pty.openpty()
        self.port = os.ttyname(slave)
        self._slave = slave
        try:
            import termios
            attrs = termios.tcgetattr(slave)
            attrs[3] &= ~(termios.ECHO | termios.ICANON)   # raw
            attrs[1] &= ~termios.OPOST
            termios.tcsetattr(slave, termios.TCSANOW, attrs)
        except Exception:
            pass
        self.sets = []
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, name="fake-ic9700", daemon=True)
        self._t.start()

    def _write(self, b: bytes):
        import os
        os.write(self.master, b)

    def turn_dial(self, hz: int):
        """Pretend the operator turned the radio's knob (CI-V transceive on)."""
        self.freq_hz = int(hz)
        self._write(frame(0x00, self.addr, CMD_TRANSCEIVE_FREQ, *freq_to_bcd(self.freq_hz)))

    def _run(self):
        import os
        import select
        rd = FrameReader()
        while not self._stop.is_set():
            r, _, _ = select.select([self.master], [], [], 0.05)
            if not r:
                continue
            try:
                data = os.read(self.master, 1024)
            except OSError:
                return
            for f in rd.feed(data):
                to, frm, cmd, d = f[0], f[1], f[2], f[3:]
                if to != self.addr:
                    continue
                if self.echo:
                    self._write(frame(to, frm, cmd, *d))
                if cmd == CMD_READ_FREQ:
                    self._write(frame(frm, self.addr, CMD_READ_FREQ, *freq_to_bcd(self.freq_hz)))
                elif cmd == CMD_SET_FREQ:
                    self.freq_hz = bcd_to_freq(d[:5])
                    self.sets.append(self.freq_hz)
                    self._write(frame(frm, self.addr, OK))
                elif cmd == CMD_SET_MODE:
                    self.mode = d[0]
                    self._write(frame(frm, self.addr, OK))
                elif cmd == CMD_TX and d[:1] == b"\x00":
                    self._write(frame(frm, self.addr, CMD_TX, 0x00, 1 if self.tx else 0))

    def close(self):
        import os
        self._stop.set()
        self._t.join(timeout=1.0)            # before the descriptors can be reused
        for fd in (self.master, self._slave):
            try:
                os.close(fd)
            except OSError:
                pass
