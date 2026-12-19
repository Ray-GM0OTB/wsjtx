"""Listen for WSJT-X UDP Status messages (type 1) to follow its dial frequency."""
from __future__ import annotations

import socket
import struct
import threading
import time
from dataclasses import dataclass

MAGIC = 0xADBCCBDA


@dataclass
class WsjtxStatus:
    client_id: str = ""
    dial_hz: int = 0
    mode: str = ""
    transmitting: bool = False
    rx_df: int = 0
    tx_df: int = 0
    config: str = ""
    seen: float = 0.0


class _R:
    def __init__(self, b: bytes):
        self.b, self.p = b, 0

    def take(self, n):
        if self.p + n > len(self.b):
            raise ValueError("short message")
        v = self.b[self.p:self.p + n]
        self.p += n
        return v

    def u8(self): return self.take(1)[0]
    def u32(self): return struct.unpack(">I", self.take(4))[0]
    def u64(self): return struct.unpack(">Q", self.take(8))[0]
    def flag(self): return self.u8() != 0

    def utf8(self):
        n = self.u32()
        if n == 0xFFFFFFFF:
            return ""
        return self.take(n).decode("utf-8", "replace")


def parse(datagram: bytes):
    """Return (type, WsjtxStatus or None)."""
    r = _R(datagram)
    if r.u32() != MAGIC:
        return None, None
    r.u32()                      # schema
    mtype = r.u32()
    cid = r.utf8()
    if mtype != 1:
        return mtype, None
    st = WsjtxStatus(client_id=cid, seen=time.time())
    st.dial_hz = r.u64()
    st.mode = r.utf8()
    r.utf8(); r.utf8(); r.utf8()         # DX call, report, Tx mode
    r.flag()                                # Tx enabled
    st.transmitting = r.flag()
    r.flag()                                # decoding
    st.rx_df = r.u32()
    st.tx_df = r.u32()
    try:
        r.utf8(); r.utf8(); r.utf8()     # DE call, DE grid, DX grid
        r.flag(); r.utf8(); r.flag(); r.u8()   # watchdog, sub-mode, fast, special op
        r.u32(); r.u32()                 # tolerance, T/R period
        st.config = r.utf8()
    except ValueError:
        pass                             # older schema: fields missing
    return mtype, st


class WsjtxListener:
    """Background UDP listener; on_status is called with each Status."""

    def __init__(self, port: int, on_status, host: str = "127.0.0.1"):
        self.port, self.host, self.on_status = port, host, on_status
        self.error = ""
        self.last: WsjtxStatus | None = None
        self._stop = threading.Event()
        self._sock = None
        self._thread = None

    def start(self):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            s.bind((self.host, self.port))
            s.settimeout(0.5)
        except OSError as e:
            self.error = f"cannot listen on UDP {self.port}: {e}"
            return False
        self._sock = s
        self._thread = threading.Thread(target=self._run, name="wsjtx-udp", daemon=True)
        self._thread.start()
        return True

    def _run(self):
        while not self._stop.is_set():
            try:
                data, _ = self._sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                mtype, st = parse(data)
            except ValueError:
                continue
            if st is not None:
                self.last = st
                self.on_status(st)

    def stop(self):
        self._stop.set()
        if self._sock:
            self._sock.close()
