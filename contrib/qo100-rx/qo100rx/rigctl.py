"""Shared radio link through Hamlib's rigctld.

rigctld owns the IC-9700's CAT port and serves it on TCP 127.0.0.1:4532, so
WSJT-X ("Hamlib NET rigctl"), QO-100 RX and QO-100 SSB can all use the radio
at the same time. QO-100 RX uses it to put the IC-9700 (and so WSJT-X) on its
frequency; QO-100 SSB to tune the radio when you click.

RigctlClient has the same interface as qo100ssb.icom.Icom: set_freq(),
set_usb(), on_freq (the radio's dial was turned), on_tx, connected, error,
freq_hz, start(), stop().
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import threading
import time

DEFAULT_HOST, DEFAULT_PORT = "127.0.0.1", 4532
IC9700_MODEL = 3081                      # Hamlib model number of the IC-9700
RIGCTLD_PATHS = ["/opt/homebrew/bin/rigctld", "/usr/local/bin/rigctld", "/usr/bin/rigctld"]


def find_rigctld() -> str:
    for p in RIGCTLD_PATHS + [shutil.which("rigctld") or ""]:
        if p and os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return ""


def rigctld_running(host=DEFAULT_HOST, port=DEFAULT_PORT, timeout=0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def port_users(device: str) -> list:
    """Names of programs that have this serial device open (macOS/Linux, via lsof)."""
    lsof = next((p for p in ("/usr/sbin/lsof", "/usr/bin/lsof", shutil.which("lsof") or "") if p and os.path.exists(p)), "")
    if not lsof or not device:
        return []
    try:
        out = subprocess.run([lsof, "-F", "pc", device], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    names, pid = set(), None
    for ln in out.splitlines():
        if ln.startswith("p"):
            pid = int(ln[1:]) if ln[1:].isdigit() else None
        elif ln.startswith("c") and pid != os.getpid() and ln[1:] != "rigctld":
            names.add(ln[1:])
    return sorted(names)


def ensure_rigctld(serial_port: str, baud: int = 19200, model: int = IC9700_MODEL, civ_addr: int = 0xA2,
                   host=DEFAULT_HOST, port=DEFAULT_PORT) -> tuple[bool, str]:
    """Start rigctld for the radio unless something already serves the port.
    It is started on its own (it keeps running after this app quits), so
    WSJT-X can carry on using it."""
    if rigctld_running(host, port):
        return True, "rigctld already running"
    exe = find_rigctld()
    if not exe:
        return False, "rigctld not found (install Hamlib: brew install hamlib)"
    if not serial_port:
        return False, "no radio port set"
    users = port_users(serial_port)
    if users:
        # never open the radio's port alongside another program (WSJT-X set to
        # drive the IC-9700 directly): both would lose contact with the radio
        return False, (f"the radio's port is in use by {', '.join(users)}: set WSJT-X Settings > Radio > "
                       f"Rig to \"Hamlib NET rigctl\", Network Server {host}:{port}")
    log_dir = os.path.expanduser("~/Library/Logs") if sys.platform == "darwin" else os.path.expanduser("~")
    os.makedirs(log_dir, exist_ok=True)
    log = open(os.path.join(log_dir, "rigctld.log"), "a")
    cmd = [exe, "-m", str(model), "-r", serial_port, "-s", str(int(baud)), "-T", host, "-t", str(port),
           "-c", str(int(civ_addr))]
    try:
        subprocess.Popen(cmd, stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True, close_fds=True)
    except OSError as e:
        return False, f"could not start rigctld: {e}"
    for _ in range(30):
        time.sleep(0.1)
        if rigctld_running(host, port):
            return True, "rigctld started"
    return False, f"rigctld did not start (see {os.path.join(log_dir, 'rigctld.log')}; is {serial_port} in use?)"


class RigctlClient:
    POLL_S = 0.5
    QUIET_S = 1.2           # after we set a frequency, ignore the radio's reports this long

    def __init__(self, host=DEFAULT_HOST, port=DEFAULT_PORT, on_freq=None, on_tx=None, initial_freq=None,
                 start_server=None, poll_tx=True):
        self.host, self.port = host, int(port)
        self.on_freq, self.on_tx = on_freq, on_tx
        self.start_server = start_server        # callable that starts rigctld if needed
        self.poll_tx = poll_tx
        self.sock = None
        self.connected = False
        self.error = ""
        self.freq_hz = None
        self.tx = False
        self.refused = 0
        self._want_freq = initial_freq
        self._last_set = initial_freq
        self._first_open = True
        self._want_usb = False
        self._baseline = None
        self._quiet_until = time.time() + self.QUIET_S + 1.0 if initial_freq else 0.0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._buf = b""

    # ---- public ---------------------------------------------------------
    def start(self):
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="rigctl", daemon=True)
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

    # ---- protocol ---------------------------------------------------------
    def _close(self):
        self.connected = False
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None

    def _cmd(self, line: str) -> list[str]:
        """Send one rigctld command, return its answer lines (up to RPRT or the value)."""
        self.sock.sendall((line + "\n").encode())
        want_value = line.split()[0] in ("f", "t", "m")
        lines = []
        deadline = time.time() + 2.0
        while time.time() < deadline:
            while b"\n" in self._buf:
                ln, self._buf = self._buf.split(b"\n", 1)
                s = ln.decode(errors="replace").strip()
                if not s:
                    continue
                lines.append(s)
                if s.startswith("RPRT"):
                    return lines
                if want_value and (line.split()[0] != "m" or len(lines) >= 2):
                    return lines
            try:
                chunk = self.sock.recv(4096)
            except socket.timeout:
                continue
            if not chunk:
                raise ConnectionError("rigctld closed the connection")
            self._buf += chunk
        raise TimeoutError(f"no answer from rigctld to '{line}'")

    def _run(self):
        next_poll = 0.0
        while not self._stop.is_set():
            if self.sock is None:
                if self.start_server is not None:
                    ok, msg = self.start_server()
                    if not ok:
                        self.error = msg
                        self._stop.wait(3.0)
                        continue
                try:
                    self.sock = socket.create_connection((self.host, self.port), timeout=2.0)
                    self.sock.settimeout(0.3)
                    self._buf = b""
                    self.error = ""
                    # a reconnect does not retune the radio (someone else may
                    # have moved it on purpose); the first connection does,
                    # through initial_freq
                    self._baseline = None if not self._first_open else self._baseline
                    self._first_open = False
                    self._quiet_until = time.time() + self.QUIET_S + 1.0
                except OSError as e:
                    self.error = f"rigctld {self.host}:{self.port}: {e}"
                    self._close()
                    self._stop.wait(3.0)
                    continue
            try:
                with self._lock:
                    want_f, self._want_freq = self._want_freq, None
                    want_usb, self._want_usb = self._want_usb, False
                if want_f is not None:
                    r = self._cmd(f"F {want_f}")
                    self._baseline = want_f
                    self._quiet_until = time.time() + self.QUIET_S
                    if r and r[-1] != "RPRT 0":
                        self.refused += 1
                        self.error = f"the radio refused {want_f / 1e6:.6f} MHz ({r[-1]}): is 23 cm on MAIN?"
                if want_usb:
                    self._cmd("M USB 0")
                now = time.time()
                if now >= next_poll:
                    next_poll = now + self.POLL_S
                    r = self._cmd("f")
                    if r and r[0].lstrip("-").isdigit():
                        hz = int(r[0])
                        self.freq_hz = hz
                        if not self.connected:
                            self.connected = True
                            if not self.error.startswith("the radio refused"):
                                self.error = ""
                        if time.time() >= self._quiet_until and self._want_freq is None and hz != self._baseline:
                            first = self._baseline is None and self._last_set is None
                            self._baseline = hz
                            if self.on_freq and not first:
                                self.on_freq(hz)
                    elif r and r[0].startswith("RPRT"):
                        self.connected = False
                        self.error = f"rigctld can't read the radio ({r[0]}): is it on and connected?"
                    if self.poll_tx:
                        r = self._cmd("t")
                        if r and r[0] in ("0", "1"):
                            tx = r[0] == "1"
                            if tx != self.tx:
                                self.tx = tx
                                if self.on_tx:
                                    self.on_tx(tx)
                self._stop.wait(0.05)
            except (OSError, ConnectionError, TimeoutError) as e:
                self.error = f"rigctld: {e}"
                self._close()
                self._stop.wait(2.0)


class FakeRigctld:
    """A pretend rigctld (and radio) on a TCP port, for tests."""

    def __init__(self, freq_hz=1_296_040_000, port=0):
        self.freq_hz, self.tx, self.mode = int(freq_hz), False, "PKTUSB"
        self.sets = []
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", port))
        self.srv.listen(8)
        self.port = self.srv.getsockname()[1]
        self._stop = threading.Event()
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        self.srv.settimeout(0.2)
        while not self._stop.is_set():
            try:
                c, _ = self.srv.accept()
            except (socket.timeout, OSError):
                continue
            threading.Thread(target=self._serve, args=(c,), daemon=True).start()

    def _serve(self, c):
        buf = b""
        c.settimeout(0.2)
        while not self._stop.is_set():
            try:
                d = c.recv(1024)
            except socket.timeout:
                continue
            except OSError:
                return
            if not d:
                return
            buf += d
            while b"\n" in buf:
                ln, buf = buf.split(b"\n", 1)
                p = ln.decode().split()
                if not p:
                    continue
                if p[0] == "f":
                    out = f"{self.freq_hz}\n"
                elif p[0] == "F":
                    self.freq_hz = int(float(p[1])); self.sets.append(self.freq_hz); out = "RPRT 0\n"
                elif p[0] == "t":
                    out = f"{1 if self.tx else 0}\n"
                elif p[0] == "M":
                    self.mode = p[1]; out = "RPRT 0\n"
                elif p[0] == "m":
                    out = f"{self.mode}\n2400\n"
                else:
                    out = "RPRT -11\n"
                try:
                    c.sendall(out.encode())
                except OSError:
                    return

    def turn_dial(self, hz):
        self.freq_hz = int(hz)

    def close(self):
        self._stop.set()
        try:
            self.srv.close()
        except OSError:
            pass
