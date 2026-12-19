"""Tk window for QO-100 RX."""
from __future__ import annotations

import time
import tkinter as tk
from tkinter import ttk

import numpy as np

from . import dsp
from .audio import output_devices
from .engine import Engine, save_settings
from .palette import wsjtx_colours

PRESETS = [("FT8", 10_489_540_000), ("Q65-60A", 10_489_545_000), ("FT4 / contest", 10_489_870_000)]
W, H = 300, 110            # waterfall: 0..3000 Hz in 10 Hz columns


def fmt_mhz(hz: float) -> str:
    mhz = hz / 1e6
    s = f"{mhz:,.6f}".replace(",", " ")
    whole, frac = s.split(".")
    return f"{whole}.{frac[:3]} {frac[3:]}"


class App:
    def __init__(self, engine: Engine):
        self.e = engine
        self.root = root = tk.Tk()
        root.title("QO-100 RX")
        root.resizable(False, False)
        try:                                       # window and Dock icon
            import os
            self._icon = tk.PhotoImage(file=os.path.join(os.path.dirname(__file__), "icon.png"))
            root.iconphoto(True, self._icon)
        except tk.TclError:
            pass
        self.pal_name, self.pal = wsjtx_colours()     # the palette WSJT-X uses
        self.img = np.zeros((H, W, 3), dtype=np.uint8)
        self.floor = None
        self.pending = []                               # rows waiting to be averaged
        pad = dict(padx=8, pady=4)

        top = ttk.Frame(root); top.pack(fill="x", **pad)
        self.dial_var = tk.StringVar()
        ttk.Label(top, textvariable=self.dial_var, font=("Menlo", 26, "bold")).pack(side="left")
        ttk.Label(top, text=" MHz USB", font=("Menlo", 13)).pack(side="left", anchor="s", pady=6)
        self.up_var = tk.StringVar()
        ttk.Label(root, textvariable=self.up_var, foreground="#666").pack(anchor="w", padx=10)

        tune = ttk.Frame(root); tune.pack(fill="x", **pad)
        self.entry = ttk.Entry(tune, width=14)
        self.entry.pack(side="left")
        self.entry.bind("<Return>", lambda ev: self.tune_entry())
        ttk.Button(tune, text="Tune", command=self.tune_entry).pack(side="left", padx=4)
        for name, hz in PRESETS:
            ttk.Button(tune, text=name, command=lambda h=hz: self.tune(h)).pack(side="left", padx=2)

        fol = ttk.Frame(root); fol.pack(fill="x", **pad)
        self.follow_var = tk.BooleanVar(value=engine.s.follow_wsjtx)
        ttk.Checkbutton(fol, text=f"Follow WSJT-X (UDP {engine.s.udp_port})", variable=self.follow_var,
                        command=lambda: self.e.set_follow(self.follow_var.get())).pack(side="left")
        self.wsjtx_var = tk.StringVar()
        ttk.Label(fol, textvariable=self.wsjtx_var, foreground="#555").pack(side="left", padx=8)

        lk = ttk.Frame(root); lk.pack(fill="x", **pad)
        self.dot = tk.Canvas(lk, width=14, height=14, highlightthickness=0)
        self.dot.pack(side="left")
        self.dot_id = self.dot.create_oval(2, 2, 12, 12, fill="#999", outline="")
        self.lock_var = tk.StringVar()
        ttk.Label(lk, textvariable=self.lock_var).pack(side="left", padx=6)
        self.lock2_var = tk.StringVar()
        ttk.Label(root, textvariable=self.lock2_var, foreground="#555").pack(anchor="w", padx=10)

        wf = ttk.Frame(root); wf.pack(**pad)
        self.wf = tk.Canvas(wf, width=W * 2, height=H, bg="black", highlightthickness=0)
        self.wf.pack()
        self.photo = tk.PhotoImage(width=W, height=H)
        self.photo2 = None
        self.wf_img = self.wf.create_image(0, 0, anchor="nw")
        scale = tk.Canvas(wf, width=W * 2, height=14, highlightthickness=0)
        scale.pack()
        wfc = ttk.Frame(wf); wfc.pack(fill="x")
        ttk.Label(wfc, text="Gain").pack(side="left")
        self.wf_gain = tk.Scale(wfc, from_=-50, to=50, orient="horizontal", length=150, showvalue=True,
                                command=lambda v: setattr(self.e.s, "wf_gain", int(float(v))))
        self.wf_gain.set(engine.s.wf_gain)
        self.wf_gain.pack(side="left")
        ttk.Label(wfc, text="Zero").pack(side="left", padx=(8, 0))
        self.wf_zero = tk.Scale(wfc, from_=-50, to=50, orient="horizontal", length=150, showvalue=True,
                                command=lambda v: setattr(self.e.s, "wf_zero", int(float(v))))
        self.wf_zero.set(engine.s.wf_zero)
        self.wf_zero.pack(side="left")
        ttk.Label(wfc, text=f"Palette: {self.pal_name} (as WSJT-X)", foreground="#666").pack(side="right")
        for f in range(0, 3001, 500):
            x = f / 10 * 2
            scale.create_line(x, 0, x, 4)
            scale.create_text(min(max(x, 10), W * 2 - 14), 9, text=str(f), font=("Menlo", 8))
        self.markers = []

        au = ttk.Frame(root); au.pack(fill="x", **pad)
        ttk.Label(au, text="Level").pack(side="left")
        self.meter = tk.Canvas(au, width=140, height=12, bg="#ddd", highlightthickness=0)
        self.meter.pack(side="left", padx=6)
        self.meter_bar = self.meter.create_rectangle(0, 0, 0, 12, fill="#2a2", outline="")
        ttk.Label(au, text="Gain").pack(side="left", padx=(12, 2))
        self.gain = tk.Scale(au, from_=-20, to=20, orient="horizontal", length=140, showvalue=True,
                             command=lambda v: self.e.set_audio_gain(float(v)))
        self.gain.set(engine.s.audio_gain_db)
        self.gain.pack(side="left")

        dev = ttk.LabelFrame(root, text="Audio"); dev.pack(fill="x", **pad)
        outs = output_devices()
        ttk.Label(dev, text="To WSJT-X").grid(row=0, column=0, sticky="w", padx=4, pady=2)
        self.out_cb = ttk.Combobox(dev, values=outs, width=28)
        self.out_cb.set(engine.s.output_device)
        self.out_cb.grid(row=0, column=1, sticky="w")
        ttk.Label(dev, text="Monitor").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        self.mon_cb = ttk.Combobox(dev, values=["None"] + outs, width=28)
        self.mon_cb.set(engine.s.monitor_device or "None")
        self.mon_cb.grid(row=1, column=1, sticky="w")
        self.mon_vol = tk.Scale(dev, from_=0, to=100, orient="horizontal", length=110, showvalue=False,
                                command=lambda v: self.e.set_monitor_volume(float(v) / 100))
        self.mon_vol.set(int(engine.s.monitor_volume * 100))
        self.mon_vol.grid(row=1, column=2, padx=4)
        ttk.Button(dev, text="Apply", command=self.apply_audio).grid(row=0, column=2, padx=4)

        pl = ttk.LabelFrame(root, text="Pluto"); pl.pack(fill="x", **pad)
        ttk.Label(pl, text="Address").grid(row=0, column=0, sticky="w", padx=4)
        self.uri = ttk.Entry(pl, width=18)
        self.uri.insert(0, engine.s.pluto_uri)
        self.uri.grid(row=0, column=1, sticky="w")
        ttk.Label(pl, text="RF gain").grid(row=1, column=0, sticky="w", padx=4)
        self.gmode = ttk.Combobox(pl, values=["slow_attack", "fast_attack", "manual"], width=11, state="readonly")
        self.gmode.set(engine.s.rf_gain_mode)
        self.gmode.grid(row=1, column=1, sticky="w")
        self.rfgain = tk.Scale(pl, from_=0, to=73, orient="horizontal", length=120)
        self.rfgain.set(engine.s.rf_gain_db)
        self.rfgain.grid(row=1, column=2, padx=4)
        ttk.Button(pl, text="Apply", command=self.apply_rf).grid(row=0, column=2, padx=4, sticky="e")
        self.txzero_var = tk.BooleanVar(value=engine.s.tx_gain_zero)
        ttk.Checkbutton(pl, text="RF gain to 0 dB while WSJT-X transmits on QO-100",
                        variable=self.txzero_var,
                        command=lambda: self.e.set_tx_gain_zero(self.txzero_var.get())
                        ).grid(row=3, column=0, columnspan=3, sticky="w", padx=4, pady=(2, 4))
        ttk.Label(pl, text=f"LNB LO 9750 MHz · Pluto LO {(dsp.DL_CENTER - dsp.LNB_LO) / 1e6:.3f} MHz · "
                           f"{dsp.FS / 1e6:.1f} MS/s", foreground="#666").grid(row=2, column=0, columnspan=3,
                                                                              sticky="w", padx=4, pady=2)

        self.status_var = tk.StringVar()
        self.status_lbl = ttk.Label(root, textvariable=self.status_var, foreground="#444", wraplength=600)
        self.status_lbl.pack(fill="x", padx=10, pady=(2, 8))

        root.protocol("WM_DELETE_WINDOW", self.close)
        self.entry.insert(0, f"{engine.s.dial_hz / 1e6:.6f}")
        self.root.after(200, self.poll)

    # ---- actions --------------------------------------------------------
    def tune(self, hz):
        self.e.set_dial(int(hz))
        self.entry.delete(0, "end")
        self.entry.insert(0, f"{hz / 1e6:.6f}")

    def tune_entry(self):
        try:
            mhz = float(self.entry.get().replace(" ", "").replace(",", "."))
        except ValueError:
            return
        hz = int(round(mhz * 1e6)) if mhz > 1000 else int(round(mhz * 1e3 * 1e3))
        if not (10_489_000_000 <= hz <= 10_490_500_000):
            self.status_var.set("Enter a downlink frequency, e.g. 10489.540")
            return
        self.tune(hz)

    def apply_audio(self):
        mon = self.mon_cb.get()
        self.e.set_outputs(self.out_cb.get(), "" if mon == "None" else mon, self.mon_vol.get() / 100)
        save_settings(self.e.s)

    def apply_rf(self):
        uri = self.uri.get().strip()
        self.e.set_rf_gain(self.gmode.get(), float(self.rfgain.get()))
        if uri != self.e.s.pluto_uri:
            self.e.s.pluto_uri = uri
            if self.e.source and hasattr(self.e.source, "close"):
                try:
                    self.e.source.close()
                except Exception:
                    pass
                self.e.source = None          # receive loop reconnects with the new address
        save_settings(self.e.s)

    def close(self):
        self.e.stop()
        self.root.destroy()

    # ---- periodic refresh ------------------------------------------------
    def poll(self):
        snap = self.e.snapshot()
        dial = snap["dial_hz"]
        self.dial_var.set(fmt_mhz(dial))
        self.up_var.set(f"Uplink {fmt_mhz(dsp.uplink_for(dial))} MHz  ·  IC-9700 "
                        f"{fmt_mhz(dsp.uplink_for(dial) - 1_104_000_000)} MHz")
        st = snap["wsjtx"]
        if not snap["listening"]:
            self.wsjtx_var.set("not following")
        elif st is None or time.time() - st.seen > 30:
            self.wsjtx_var.set("waiting for WSJT-X")
        else:
            on = "TX" if st.transmitting else "RX"
            self.wsjtx_var.set(f"{st.config or 'WSJT-X'} · {st.mode} · {fmt_mhz(st.dial_hz)} · {on}")
        colour = {"locked": "#1a1", "holding": "#d90", "searching": "#c22"}.get(snap["lock"], "#999")
        if snap["tx"]:
            colour = "#06c"
        self.dot.itemconfigure(self.dot_id, fill=colour)
        self.lock_var.set("TRANSMITTING: Pluto RF gain 0 dB, beacon tracking paused" if snap["tx"]
                          else snap["message"])
        self.lock2_var.set(f"LNB correction {snap['correction_hz']:+,.1f} Hz · drift {snap['drift']:+.2f} Hz/s · "
                           f"beacon {snap['snr']:.0f} dB")
        lvl = max(0.0, min(1.0, (snap["level_db"] + 50) / 50))
        self.meter.coords(self.meter_bar, 0, 0, 140 * lvl, 12)
        self.meter.itemconfigure(self.meter_bar, fill="#2a2" if lvl < 0.85 else "#d22")
        msg = snap["status"]
        if snap["rf_gain"]:
            msg += f" · RF gain {snap['rf_gain']}"
        if snap["error"]:
            msg += " — " + snap["error"]
        self.status_var.set(msg)
        self.status_lbl.configure(foreground="#b00" if snap["error"] else "#444")
        self._waterfall(st)
        self.root.after(200, self.poll)

    def _waterfall(self, st):
        rows = self.e.take_spectrum()
        if rows:
            self.pending.extend(rows)
            lines = []
            while len(self.pending) >= 2:
                # as WSJT-X: average two spectra per line, convert to dB, put the
                # black point on the lowest 10 % (its "flatten"), about 7 colour
                # steps per dB at default gain
                p = (self.pending.pop(0) + self.pending.pop(0)) / 2
                db = 10 * np.log10(p)
                floor = float(np.percentile(db, 10))
                self.floor = floor if self.floor is None else 0.5 * self.floor + 0.5 * floor
                # WSJT-X: index = 10 * gain * dB + zero, gain = base * 10^(0.015 * Gain)
                k = 7.3 * 10 ** (0.015 * self.e.s.wf_gain)
                v = np.clip((db - self.floor) * k + self.e.s.wf_zero, 0, 254).astype(np.uint8)
                lines.append(self.pal[v])
            for line in lines[-H:]:
                self.img = np.roll(self.img, 1, axis=0)
                self.img[0] = line
            ppm = b"P6 %d %d 255\n" % (W, H) + self.img.tobytes()
            try:
                self.photo = tk.PhotoImage(data=ppm, format="PPM")
            except tk.TclError:          # older Tk: PPM only as base64
                import base64
                self.photo = tk.PhotoImage(data=base64.b64encode(ppm), format="PPM")
            self.photo2 = self.photo.zoom(2, 1)
            self.wf.itemconfigure(self.wf_img, image=self.photo2)
        for m in self.markers:
            self.wf.delete(m)
        self.markers = []
        if st is not None and time.time() - st.seen < 30 and st.mode:
            for df, col in ((st.rx_df, "#3f3"), (st.tx_df, "#f44")):
                x = df / 10 * 2
                self.markers.append(self.wf.create_line(x, 0, x, H, fill=col, dash=(3, 3)))

    def run(self):
        self.root.mainloop()
