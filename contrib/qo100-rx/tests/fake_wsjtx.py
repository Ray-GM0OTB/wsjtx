import socket, struct, sys, time
def u(s): b=s.encode(); return struct.pack(">I", len(b)) + b
def status(dial, cfg="9700 QO-100", tx=False, rxdf=1234, txdf=1500):
    m = struct.pack(">III", 0xADBCCBDA, 2, 1) + u("WSJT-X")
    m += struct.pack(">Q", dial) + u("FT8") + u("") + u("") + u("FT8")
    m += bytes([1, int(tx), 0]) + struct.pack(">II", rxdf, txdf)
    m += u("GM0OTB") + u("IO75OP") + u("") + bytes([0]) + u("") + bytes([0, 0]) + struct.pack(">II", 10, 15)
    m += u(cfg) + u("")
    return m
if __name__ == "__main__":
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    time.sleep(float(sys.argv[1]))
    t0 = time.time()
    for at, dial, tx in ((0, 10_489_870_000, False), (2, 10_489_870_000, True), (13, 10_489_870_000, False),
                         (16, 1_296_040_000, True), (18, 1_296_040_000, False)):
        time.sleep(max(0, at - (time.time() - t0)))
        s.sendto(status(dial, tx=tx), ("127.0.0.1", 2237))
        print(f"fake WSJT-X t+{at}s: dial {dial/1e6:.3f} {'TX' if tx else 'RX'}", flush=True)
