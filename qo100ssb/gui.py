"""QO-100 SSB window: whole transponder spectrum and waterfall, zoom waterfall,
click/drag/scroll tuning that follows through to the IC-9700."""
from __future__ import annotations

import os
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk

import numpy as np

from qo100rx import dsp as base
from qo100rx.audio import output_devices
from qo100rx.gui import fmt_mhz
from qo100rx.palette import wsjtx_colours
from qo100rx.waterfall import ScrollingWaterfall

from . import dsp
from .engine import SsbEngine, save_settings
from .icom import list_ports

SPEC_H, BAND_WF_H, ZOOM_WF_H = 110, 170, 110      # starting sizes; the window can be resized
START_W = 1020
PLAN_COLOURS = {"beacon": "#b23b3b", "cw": "#2f62b0", "digi": "#7b3fa8", "ssb": "#2f8a46",
                "special": "#c9731c", "mixed": "#1f8b8f"}
DARK = dict(bg="#1f2023", fg="#e4e4e4", dim="#9da1a8", field="#2c2e33", button="#34373c",
            active="#41454b", trough="#3a3d42", border="#4a4d53", accent="#3b6fb6",
            status="#b9bdc3", error="#ff6b6b")
SCOPE_BG = "#0b0f14"
LINKS = {"Shared (rigctld)": "rigctld", "Direct CI-V": "civ"}   # how the IC-9700 is reached
SPEEDS = {"Fast": 1, "Medium": 2, "Slow": 4}       # spectrum lines averaged per waterfall line (40 / 20 / 10 a second)
TICK_MS = 25


class App:
    def __init__(self, engine: SsbEngine):
        self.e = engine
        self.root = root = tk.Tk()
        root.title("QO-100 SSB")
        root.resizable(True, True)
        try:
            self._icon = tk.PhotoImage(file=os.path.join(os.path.dirname(__file__), "icon.png"))
            root.iconphoto(True, self._icon)
        except tk.TclError:
            pass
        self._quitting = False
        self.dark = False
        self.dim_labels = []
        self.pal_name, self.pal = wsjtx_colours()
        # current display sizes (follow the window)
        self.bw, self.zw = START_W, START_W
        self.spec_h, self.bwf_h, self.zwf_h = SPEC_H, BAND_WF_H, ZOOM_WF_H
        self.band_q, self.zoom_q = [], []           # spectrum lines waiting to be shown
        self.band_acc, self.zoom_acc = [], []       # lines being averaged (Medium/Slow speed)
        self._mk_key = None
        self._ticks = 0
        self.wheel_steps = {}                       # widget -> Hz per wheel step
        self.band_floor = self.zoom_floor = None
        self.spec_db = None
        self.zoom_center = None
        pad = dict(padx=8, pady=3)

        # ---- frequency read-out ------------------------------------------------
        top = ttk.Frame(root); top.pack(fill="x", **pad)
        self.dial_var = tk.StringVar()
        self.readout = ttk.Label(top, textvariable=self.dial_var, font=("Menlo", 26, "bold"), cursor="sb_h_double_arrow")
        self.readout.pack(side="left")
        ttk.Label(top, text=" MHz USB", font=("Menlo", 13)).pack(side="left", anchor="s", pady=6)
        lk = ttk.Frame(top); lk.pack(side="right")
        self.dot = tk.Canvas(lk, width=14, height=14, highlightthickness=0)
        self.dot.pack(side="left")
        self.dot_id = self.dot.create_oval(2, 2, 12, 12, fill="#999", outline="")
        self.lock_var = tk.StringVar()
        ttk.Label(lk, textvariable=self.lock_var).pack(side="left", padx=6)
        self.up_var = tk.StringVar()
        self._dim(ttk.Label(root, textvariable=self.up_var, foreground="#666"), dict(anchor="w", padx=10))

        # ---- whole band ----------------------------------------------------------
        self.scopes = ttk.Frame(root)               # packed last: takes the extra space on resize
        sc = self.scopes
        sc.columnconfigure(0, weight=1)
        self.plan = tk.Canvas(sc, width=START_W, height=16, highlightthickness=0, bg=SCOPE_BG)
        self.plan.grid(row=0, column=0, sticky="ew", pady=(4, 0))
        self.spec = tk.Canvas(sc, width=START_W, height=SPEC_H, highlightthickness=0, bg=SCOPE_BG,
                              cursor="crosshair")
        self.spec.grid(row=1, column=0, sticky="nsew")
        self.bscale = tk.Canvas(sc, width=START_W, height=16, highlightthickness=0)
        self.bscale.grid(row=2, column=0, sticky="ew")
        self.bwf = tk.Canvas(sc, width=START_W, height=BAND_WF_H, highlightthickness=0, bg="black",
                             cursor="crosshair")
        self.bwf.grid(row=3, column=0, sticky="nsew")
        self.bview = ScrollingWaterfall(self.bwf, START_W, BAND_WF_H)
        self._draw_plan()
        self._draw_band_scale()

        # ---- zoom ------------------------------------------------------------------
        self.zwf = tk.Canvas(sc, width=START_W, height=ZOOM_WF_H, highlightthickness=0, bg="black",
                             cursor="sb_h_double_arrow")
        self.zwf.grid(row=4, column=0, sticky="nsew", pady=(6, 0))
        self.zview = ScrollingWaterfall(self.zwf, START_W, ZOOM_WF_H)
        self.zscale = tk.Canvas(sc, width=START_W, height=16, highlightthickness=0)
        self.zscale.grid(row=5, column=0, sticky="ew")
        for row, weight in ((1, SPEC_H), (3, BAND_WF_H), (4, ZOOM_WF_H)):
            sc.rowconfigure(row, weight=weight)           # share space in the starting proportions
        self.hint = self._dim(ttk.Label(root, text="Click a signal to tune it into the passband · drag the zoom · mouse wheel: 10 Hz over the "
                                       "zoom or the frequency, 100 Hz over the band (⇧ ×10) · ←/→ 10 Hz · ↑/↓ 1 kHz",
                            foreground="#666"), dict(anchor="w", padx=10))

        # ---- receiver controls -----------------------------------------------------
        self.rc = rc = ttk.Frame(root); rc.pack(fill="x", **pad)
        self.entry = ttk.Entry(rc, width=14)
        self.entry.pack(side="left")
        self.entry.bind("<Return>", lambda ev: self.tune_entry())
        ttk.Button(rc, text="Tune", command=self.tune_entry).pack(side="left", padx=(4, 10))
        ttk.Label(rc, text="Filter").pack(side="left")
        self.filt = ttk.Combobox(rc, values=list(dsp.FILTERS), width=7, state="readonly")
        self.filt.set(engine.s.filter)
        self.filt.bind("<<ComboboxSelected>>", lambda ev: self.e.set_filter(self.filt.get()))
        self.filt.pack(side="left", padx=(4, 10))
        ttk.Label(rc, text="Volume").pack(side="left")
        self.vol = tk.Scale(rc, from_=0, to=100, orient="horizontal", length=100, showvalue=False,
                            command=lambda v: self.e.set_volume(float(v) / 100))
        self.vol.set(int(engine.s.volume * 100))
        self.vol.pack(side="left")
        ttk.Label(rc, text="AF gain").pack(side="left", padx=(8, 0))
        self.afg = tk.Scale(rc, from_=-20, to=20, orient="horizontal", length=80, showvalue=False,
                            command=lambda v: self.e.set_audio_gain(float(v)))
        self.afg.set(engine.s.audio_gain_db)
        self.afg.pack(side="left")
        self.mute_var = tk.BooleanVar(value=engine.s.muted)
        ttk.Checkbutton(rc, text="Mute", variable=self.mute_var,
                        command=lambda: self.e.set_mute(self.mute_var.get())).pack(side="left", padx=8)
        self.meter = tk.Canvas(rc, width=90, height=12, bg="#ddd", highlightthickness=0)
        self.meter.pack(side="left", padx=4)
        self.meter_bar = self.meter.create_rectangle(0, 0, 0, 12, fill="#2a2", outline="")
        ttk.Button(rc, text="Recordings", command=self.open_recordings).pack(side="right")
        self.rec_var = tk.StringVar(value="")
        self.rec_lbl = tk.Label(rc, textvariable=self.rec_var, fg="#d22", font=("Menlo", 12, "bold"), width=8,
                                anchor="w")
        self.rec_lbl.pack(side="right", padx=(2, 6))
        self.rec_btn = ttk.Button(rc, text="● Record", width=9, command=self.toggle_record)
        self.rec_btn.pack(side="right", padx=(12, 0))

        # ---- IC-9700 and Pluto -----------------------------------------------------
        self.low = low = ttk.Frame(root); low.pack(fill="x", **pad)
        rg = ttk.LabelFrame(low, text="IC-9700 (CAT)"); rg.pack(side="left", fill="both", expand=True)
        ttk.Label(rg, text="Port").grid(row=0, column=0, sticky="w", padx=4, pady=2)
        ports = list_ports()
        if engine.s.rig_port and engine.s.rig_port not in ports:
            ports.insert(0, engine.s.rig_port)
        self.port_cb = ttk.Combobox(rg, values=ports, width=24)
        self.port_cb.set(engine.s.rig_port)
        self.port_cb.grid(row=0, column=1, columnspan=2, sticky="w")
        self.baud_cb = ttk.Combobox(rg, values=["4800", "9600", "19200", "38400", "57600", "115200"], width=7)
        self.baud_cb.set(str(engine.s.rig_baud))
        self.baud_cb.grid(row=0, column=3, sticky="w", padx=4)
        ttk.Label(rg, text="CI-V").grid(row=0, column=4, sticky="e")
        self.addr = ttk.Entry(rg, width=4)
        self.addr.insert(0, f"{engine.s.rig_addr:02X}")
        self.addr.grid(row=0, column=5, sticky="w", padx=(2, 4))
        self.conn_btn = ttk.Button(rg, text="Connect", command=self.toggle_rig, width=11)
        self.conn_btn.grid(row=0, column=6, padx=4)
        self.rig_var = tk.StringVar()
        self.rig_lbl = ttk.Label(rg, textvariable=self.rig_var)
        self.rig_lbl.grid(row=1, column=0, columnspan=7, sticky="w", padx=4, pady=2)
        ttk.Label(rg, text="Up-converter LO (MHz)").grid(row=2, column=0, columnspan=2, sticky="w", padx=4)
        self.lo_entry = ttk.Entry(rg, width=11)
        self.lo_entry.insert(0, f"{engine.s.upconverter_lo_hz / 1e6:.6f}".rstrip("0").rstrip("."))
        self.lo_entry.grid(row=2, column=2, sticky="w")
        self.lo_entry.bind("<Return>", lambda ev: self.apply_lo())
        ttk.Label(rg, text="TX correction (Hz)").grid(row=2, column=3, columnspan=2, sticky="e", padx=4)
        txc = ttk.Frame(rg); txc.grid(row=2, column=5, columnspan=2, sticky="w")
        ttk.Button(txc, text="−", width=2, command=lambda: self.nudge_txc(-10)).pack(side="left")
        self.txc = ttk.Entry(txc, width=7, justify="right")
        self.txc.insert(0, str(engine.s.tx_correction_hz))
        self.txc.bind("<Return>", lambda ev: self.apply_txc())
        self.txc.pack(side="left", padx=2)
        ttk.Button(txc, text="+", width=2, command=lambda: self.nudge_txc(10)).pack(side="left")
        self.follow_var = tk.BooleanVar(value=engine.s.rig_follow)
        ttk.Checkbutton(rg, text="Turning the radio's dial moves the receiver", variable=self.follow_var,
                        command=lambda: setattr(self.e.s, "rig_follow", self.follow_var.get())
                        ).grid(row=3, column=0, columnspan=4, sticky="w", padx=4, pady=(2, 4))
        self.mute_tx_var = tk.BooleanVar(value=engine.s.mute_tx)
        ttk.Checkbutton(rg, text="Mute the speaker while transmitting", variable=self.mute_tx_var,
                        command=self.apply_mute_tx).grid(row=4, column=0, columnspan=4, sticky="w", padx=4, pady=(0, 4))
        ttk.Label(rg, text="Link").grid(row=4, column=4, sticky="e", padx=(4, 2))
        self.link_cb = ttk.Combobox(rg, values=list(LINKS), width=15, state="readonly")
        self.link_cb.set(next((k for k, v in LINKS.items() if v == engine.s.rig_link), "Shared (rigctld)"))
        self.link_cb.bind("<<ComboboxSelected>>", lambda ev: self.change_link())
        self.link_cb.grid(row=4, column=5, columnspan=2, sticky="w", pady=(0, 4))
        self.zero_var = tk.BooleanVar(value=engine.s.rx_gain_zero_tx)
        ttk.Checkbutton(rg, text="Pluto RF gain 0 dB while transmitting", variable=self.zero_var,
                        command=lambda: self.e.set_rx_gain_zero_tx(self.zero_var.get())
                        ).grid(row=3, column=4, columnspan=3, sticky="w", padx=4, pady=(2, 4))

        pl = ttk.LabelFrame(low, text="Pluto and audio"); pl.pack(side="left", fill="both", padx=(8, 0))
        ttk.Label(pl, text="Address").grid(row=0, column=0, sticky="w", padx=4, pady=2)
        self.uri = ttk.Entry(pl, width=16)
        self.uri.insert(0, engine.s.pluto_uri)
        self.uri.grid(row=0, column=1, sticky="w")
        ttk.Button(pl, text="Apply", command=self.apply_pluto).grid(row=0, column=2, padx=4)
        ttk.Label(pl, text="RF gain").grid(row=1, column=0, sticky="w", padx=4)
        self.gmode = ttk.Combobox(pl, values=["slow_attack", "fast_attack", "manual"], width=11, state="readonly")
        self.gmode.set(engine.s.rf_gain_mode)
        self.gmode.grid(row=1, column=1, sticky="w")
        self.rfgain = tk.Scale(pl, from_=0, to=73, orient="horizontal", length=90)
        self.rfgain.set(engine.s.rf_gain_db)
        self.rfgain.grid(row=1, column=2, padx=4)
        ttk.Label(pl, text="Speaker").grid(row=2, column=0, sticky="w", padx=4)
        self.out_cb = ttk.Combobox(pl, values=["System default"] + output_devices(), width=22)
        self.out_cb.set(engine.s.output_device or "System default")
        self.out_cb.grid(row=2, column=1, columnspan=2, sticky="w", pady=(2, 4))
        self.out_cb.bind("<<ComboboxSelected>>", lambda ev: self.apply_output())
        ttk.Label(pl, text="DSP").grid(row=3, column=0, sticky="w", padx=4, pady=(0, 4))
        dsp_row = ttk.Frame(pl); dsp_row.grid(row=3, column=1, columnspan=2, sticky="w", pady=(0, 4))
        ttk.Label(dsp_row, text="NR").pack(side="left")
        self.nr_cb = ttk.Combobox(dsp_row, values=["Off", "Low", "Medium", "High"], width=7, state="readonly")
        self.nr_cb.set(engine.s.nr if engine.s.nr in ("Off", "Low", "Medium", "High") else "Off")
        self.nr_cb.bind("<<ComboboxSelected>>", lambda ev: self.apply_dsp())
        self.nr_cb.pack(side="left", padx=(4, 10))
        self.notch_var = tk.BooleanVar(value=engine.s.notch)
        ttk.Checkbutton(dsp_row, text="Auto notch", variable=self.notch_var,
                        command=self.apply_dsp).pack(side="left")

        # ---- status, dark mode, quit ---------------------------------------------
        self.status_var = tk.StringVar()
        self.status_lbl = ttk.Label(root, textvariable=self.status_var, foreground="#444", wraplength=1000)
        self.status_lbl.pack(fill="x", padx=10, pady=(2, 2))
        self.bar = bar = ttk.Frame(root); bar.pack(fill="x", padx=8, pady=(0, 8))
        self.dark_var = tk.BooleanVar(value=engine.s.dark_mode)
        ttk.Checkbutton(bar, text="Dark mode", variable=self.dark_var, command=self.toggle_dark).pack(side="left")
        ttk.Label(bar, text="Waterfall gain").pack(side="left", padx=(16, 0))
        self.wfg = tk.Scale(bar, from_=-50, to=50, orient="horizontal", length=100, showvalue=False,
                            command=lambda v: setattr(self.e.s, "wf_gain", int(float(v))))
        self.wfg.set(engine.s.wf_gain)
        self.wfg.pack(side="left")
        ttk.Label(bar, text="Zero").pack(side="left", padx=(6, 0))
        self.wfz = tk.Scale(bar, from_=-50, to=50, orient="horizontal", length=100, showvalue=False,
                            command=lambda v: setattr(self.e.s, "wf_zero", int(float(v))))
        self.wfz.set(engine.s.wf_zero)
        self.wfz.pack(side="left")
        ttk.Label(bar, text="Speed").pack(side="left", padx=(10, 2))
        self.speed_cb = ttk.Combobox(bar, values=list(SPEEDS), width=7, state="readonly")
        self.speed_cb.set(engine.s.wf_speed if engine.s.wf_speed in SPEEDS else "Fast")
        self.speed_cb.bind("<<ComboboxSelected>>", lambda ev: self.set_speed(self.speed_cb.get()))
        self.speed_cb.pack(side="left")
        self._dim(ttk.Label(bar, text=f"Palette: {self.pal_name} (as WSJT-X)", foreground="#666"),
                  dict(side="left", padx=10))
        ttk.Button(bar, text="Quit", command=self.quit).pack(side="right")

        # ---- tuning gestures ------------------------------------------------------
        for w in (self.spec, self.bwf, self.plan, self.bscale):
            w.bind("<Button-1>", lambda ev: self.click_band(ev.x))
            self._wheel(w, 100)
        for w in (self.zwf, self.zscale):
            w.bind("<Button-1>", lambda ev: self.click_zoom(ev.x))
            w.bind("<B1-Motion>", lambda ev: self.click_zoom(ev.x))
            self._wheel(w, 10)
        self._wheel(self.readout, 10)
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            root.bind_all(seq, self._on_wheel)
        root.bind("<Left>", lambda ev: self.step(-10)); root.bind("<Right>", lambda ev: self.step(10))
        root.bind("<Shift-Left>", lambda ev: self.step(-100)); root.bind("<Shift-Right>", lambda ev: self.step(100))
        root.bind("<Up>", lambda ev: self.step(1000)); root.bind("<Down>", lambda ev: self.step(-1000))

        root.protocol("WM_DELETE_WINDOW", self.quit)
        try:
            root.createcommand("tk::mac::Quit", self.quit)
        except tk.TclError:
            pass
        root.bind_all("<Command-q>" if sys.platform == "darwin" else "<Control-q>", lambda ev: self.quit())
        try:
            import signal
            for sig in (signal.SIGINT, signal.SIGTERM):
                signal.signal(sig, lambda *a: root.after(0, self.quit))
        except (ValueError, OSError):
            pass

        # layout for resizing: controls stay at the bottom at their natural size,
        # the spectrum and waterfalls take whatever space is left
        for w, opts in ((self.bar, dict(fill="x", padx=8, pady=(0, 8))),
                        (self.status_lbl, dict(fill="x", padx=10, pady=(2, 2))),
                        (self.low, pad | dict(fill="x")), (self.rc, pad | dict(fill="x")),
                        (self.hint, dict(anchor="w", padx=10))):
            w.pack_forget()
            w.pack(side="bottom", **opts)
        self.scopes.pack(side="top", fill="both", expand=True, padx=8)
        for c in (self.plan, self.spec, self.bscale, self.bwf, self.zwf, self.zscale):
            c.bind("<Configure>", self._resized, add="+")
        self.status_lbl.bind("<Configure>", lambda ev: self.status_lbl.configure(wraplength=max(300, ev.width - 10)))
        root.update_idletasks()
        w0, h0 = root.winfo_reqwidth(), root.winfo_reqheight()
        controls_h = sum(x.winfo_reqheight() for x in (self.bar, self.status_lbl, self.low, self.rc, self.hint))
        controls_w = max(x.winfo_reqwidth() for x in (self.bar, self.low, self.rc)) + 16
        root.geometry(f"{w0}x{h0}")
        for c, h in ((self.spec, 40), (self.bwf, 50), (self.zwf, 40)):
            c.configure(height=h, width=200)
        for c in (self.plan, self.bscale, self.zscale):
            c.configure(width=200)
        root.minsize(controls_w, controls_h + 80 + 210)

        self._light = self._remember_light()
        if engine.s.dark_mode:
            self.apply_theme(True)
        self._set_entry(engine.s.dial_hz)
        self.trace = self.spec.create_line(0, 0, 0, 0, fill="#7fd1ff", width=1)
        self.root.after(200, self.poll)
        self.root.after(100, self.tick)

    # ---- helpers -------------------------------------------------------------------
    def _dim(self, w, pack):
        self.dim_labels.append((w, str(w.cget("foreground"))))
        w.pack(**pack)
        return w

    def _wheel(self, w, hz):
        """Scrolling over this widget tunes in steps of hz."""
        self.wheel_steps[str(w)] = hz

    def _on_wheel(self, ev):
        """Mouse wheel or trackpad anywhere in the window: tunes when the pointer
        is over the spectrum, a waterfall, the band plan, a scale or the
        frequency read-out, whatever has the keyboard focus."""
        w = self.root.winfo_containing(ev.x_root, ev.y_root)
        hz = self.wheel_steps.get(str(w)) if w is not None else None
        if hz is None:
            return None
        num = getattr(ev, "num", 0)
        if num in (4, 5):                          # Linux: one notch per event
            n = 1 if num == 4 else -1
        else:
            d = getattr(ev, "delta", 0)
            if d == 0:
                return "break"
            # Windows: 120 per notch; macOS: 1 per notch, more when spun fast
            n = d / 120.0 if abs(d) >= 120 else max(-10, min(10, d))
        if ev.state & 0x1:                         # Shift: ten times bigger steps
            hz *= 10
        steps = int(round(n)) or (1 if n > 0 else -1)
        self.tune(round((self.e.s.dial_hz + steps * hz) / 10.0) * 10)
        return "break"

    def _focus(self):
        """The widget with the keyboard focus. (tkinter's focus_get() raises
        KeyError while a drop-down list is open: treat that as "a list".)"""
        try:
            return self.root.focus_get()
        except (KeyError, tk.TclError):
            return self.filt

    def _set_entry(self, hz):
        self.entry.delete(0, "end")
        self.entry.insert(0, f"{hz / 1e6:.6f}")

    def _passband(self):
        return dsp.FILTERS.get(self.e.rx.filt_name, dsp.FILTERS["2.7 kHz"])

    def bx(self, hz):
        return dsp.band_x(hz, self.bw)

    def zx(self, hz):
        return (hz - self.zoom_center) / dsp.ZOOM_SPAN * self.zw + self.zw / 2

    def _resized(self, ev):
        if not getattr(self, "_relayout_pending", False):
            self._relayout_pending = True
            self.root.after_idle(self._relayout)

    def _relayout(self):
        """The window changed size: take every display's new size, then redraw."""
        self._relayout_pending = False
        bw, bh = max(self.bwf.winfo_width(), 50), max(self.bwf.winfo_height(), 8)
        zw, zh = max(self.zwf.winfo_width(), 50), max(self.zwf.winfo_height(), 8)
        if (bw, bh) != (self.bw, self.bwf_h):
            self.bw, self.bwf_h = bw, bh
            self.bview.resize(bw, bh)
            self.spec_db = None
            self.band_acc = []
        if (zw, zh) != (self.zw, self.zwf_h):
            self.zw, self.zwf_h = zw, zh
            self.zview.resize(zw, zh)
            self.zoom_acc = []
        self._mk_key = None
        self.spec_h = max(self.spec.winfo_height(), 8)
        self._draw_plan()
        self._draw_band_scale()
        self._draw_zoom_scale()

    # ---- tuning --------------------------------------------------------------------
    def tune(self, hz):
        self.e.set_dial(int(hz))
        self._set_entry(self.e.s.dial_hz)

    def click_band(self, x):
        lo, hi = self._passband()
        f = dsp.x_band(x + 0.5, self.bw) - (lo + hi) / 2
        self.tune(round(f / 100.0) * 100)

    def click_zoom(self, x):
        if self.zoom_center is None:
            return
        lo, hi = self._passband()
        f = self.zoom_center + (x + 0.5 - self.zw / 2) * dsp.ZOOM_SPAN / self.zw - (lo + hi) / 2
        self.tune(round(f / 10.0) * 10)

    def step(self, hz):
        if isinstance(self._focus(), (ttk.Entry, tk.Entry, ttk.Combobox)):
            return                                  # arrows edit the text box instead
        self.tune(round((self.e.s.dial_hz + hz) / 10.0) * 10)

    def tune_entry(self):
        try:
            mhz = float(self.entry.get().replace(" ", "").replace(",", "."))
        except ValueError:
            return
        hz = int(round(mhz * 1e6))
        if 1_296_000_000 <= hz <= 1_297_000_000:        # typed the IC-9700 frequency
            hz = self.e.downlink_for(hz)
        elif 2_400_000_000 <= hz <= 2_400_600_000:      # typed the uplink
            hz = int(hz + base.NB_UP_TO_DOWN)
        if not (dsp.BAND[0] <= hz <= dsp.BAND[1]):
            self.status_var.set("Enter a downlink (10489.500–10490.000), uplink (2400.xxx) or IC-9700 (1296.xxx) frequency")
            return
        self.tune(hz)
        self.root.focus_set()

    # ---- radio and Pluto -----------------------------------------------------------
    def toggle_rig(self):
        if self.e.rig is not None:
            self.e.disconnect_rig(forget=True)
            save_settings(self.e.s)
            return
        try:
            self.e.s.rig_addr = int(self.addr.get().strip() or "A2", 16)
            self.e.s.rig_baud = int(self.baud_cb.get())
        except ValueError:
            self.status_var.set("CI-V address is hex (IC-9700: A2), baud a number")
            return
        self.e.s.rig_port = self.port_cb.get().strip()
        self.e.connect_rig()
        save_settings(self.e.s)

    def change_link(self):
        self.e.s.rig_link = LINKS.get(self.link_cb.get(), "rigctld")
        save_settings(self.e.s)
        if self.e.rig is not None:          # reconnect the new way
            self.toggle_rig()
            self.toggle_rig()

    def apply_lo(self):
        try:
            self.e.set_upconverter(int(round(float(self.lo_entry.get().replace(",", ".")) * 1e6)))
            save_settings(self.e.s)
        except ValueError:
            pass

    def apply_txc(self):
        try:
            self.e.set_tx_correction(int(float(self.txc.get())))
            save_settings(self.e.s)
        except ValueError:
            pass

    def nudge_txc(self, d):
        try:
            v = int(float(self.txc.get())) + d
        except ValueError:
            v = d
        self.txc.delete(0, "end"); self.txc.insert(0, str(v))
        self.apply_txc()

    def apply_dsp(self):
        self.e.set_nr(self.nr_cb.get())
        self.e.set_notch(self.notch_var.get())
        save_settings(self.e.s)

    def apply_mute_tx(self):
        self.e.set_mute_tx(self.mute_tx_var.get())
        save_settings(self.e.s)

    def toggle_record(self):
        if self.e.recording:
            path = self.e.stop_recording()
            self.rec_btn.configure(text="● Record")
            self.rec_var.set("")
            self.status_var.set(f"Saved {os.path.basename(path)} in {os.path.dirname(path)}")
        else:
            try:
                path = self.e.start_recording()
            except OSError as ex:
                self.status_var.set(f"Can't record: {ex}")
                return
            self.rec_btn.configure(text="■ Stop")
            self.rec_var.set("● 0:00")

    def open_recordings(self):
        import subprocess
        d = self.e.recordings_dir()
        try:
            if sys.platform == "darwin":
                subprocess.Popen(["open", d])
            elif sys.platform == "win32":
                os.startfile(d)  # noqa: S606
            else:
                subprocess.Popen(["xdg-open", d])
        except OSError:
            self.status_var.set(f"Recordings are in {d}")

    def apply_pluto(self):
        self.e.set_rf_gain(self.gmode.get(), float(self.rfgain.get()))
        self.e.set_pluto_uri(self.uri.get().strip())
        save_settings(self.e.s)

    def apply_output(self):
        name = self.out_cb.get()
        self.e.set_output("" if name == "System default" else name)
        save_settings(self.e.s)

    # ---- drawing -------------------------------------------------------------------
    def _draw_plan(self):
        c = self.plan
        c.delete("all")
        for a, b, kind, label in dsp.BANDPLAN:
            x0, x1 = self.bx(a), self.bx(b)
            c.create_rectangle(x0, 0, x1, 16, fill=PLAN_COLOURS[kind], outline=SCOPE_BG)
            if label and x1 - x0 > 7 * len(label):
                c.create_text((x0 + x1) / 2, 8, text=label, fill="white", font=("Helvetica", 9))

    def _draw_band_scale(self):
        c = self.bscale
        c.delete("all")
        fg = DARK["fg"] if self.dark else "black"
        for khz in range(500, 1001, 10):
            x = self.bx(10_489_000_000 + khz * 1000)
            big = khz % 50 == 0
            c.create_line(x, 0, x, 5 if big else 3, fill=fg)
            if big:
                label = f"{10489 + khz // 1000}.{khz % 1000:03d}" if khz in (500, 1000) else f".{khz % 1000:03d}"
                anchor = "w" if khz == 500 else ("e" if khz == 1000 else "center")
                c.create_text(x + (-3 if anchor == "w" else 3 if anchor == "e" else 0), 11, text=label,
                              fill=fg, font=("Menlo", 9), anchor=anchor)

    def _draw_zoom_scale(self):
        c = self.zscale
        c.delete("all")
        if self.zoom_center is None:
            return
        fg = DARK["fg"] if self.dark else "black"
        f0 = self.zoom_center - dsp.ZOOM_SPAN / 2
        k = int(np.ceil(f0 / 1000.0))
        while k * 1000 <= f0 + dsp.ZOOM_SPAN:
            x = (k * 1000 - f0) / dsp.ZOOM_SPAN * self.zw
            big = k % 5 == 0
            c.create_line(x, 0, x, 5 if big else 3, fill=fg)
            if big:
                c.create_text(min(max(x, 30), self.zw - 30), 11, text=f".{(k % 1000):03d}.0",
                              fill=fg, font=("Menlo", 9))
            k += 1

    def _colour(self, p, floor_attr, width):
        p = dsp.resample(p, width)
        db = 10 * np.log10(p)
        floor = float(np.percentile(db, 20))
        old = getattr(self, floor_attr)
        floor = floor if old is None else 0.9 * old + 0.1 * floor
        setattr(self, floor_attr, floor)
        k = 7.3 * 10 ** (0.015 * self.e.s.wf_gain)
        v = np.clip((db - floor) * k + self.e.s.wf_zero, 0, 254).astype(np.uint8)
        return self.pal[v], db

    def set_speed(self, name):
        self.e.s.wf_speed = name
        self.band_acc, self.zoom_acc = [], []
        try:
            save_settings(self.e.s)
        except OSError:
            pass

    @staticmethod
    def _release(q):
        """How many waiting lines to show this tick: one normally (40 a second,
        matching the receiver), more if they have piled up."""
        n = len(q)
        return 0 if n == 0 else (1 if n <= 4 else n - 3)

    def tick(self):
        """Every 25 ms: move the waterfalls on by the lines that are due."""
        if self._quitting:
            return
        t0 = time.time()
        brows, zrows = self.e.take_rows()
        self.band_q.extend(brows)
        self.zoom_q.extend(zrows)
        k = SPEEDS.get(self.e.s.wf_speed, 1)
        for _ in range(self._release(self.band_q)):
            p = self.band_q.pop(0)
            self.band_acc.append(p)
            if len(self.band_acc) >= k:
                line, db = self._colour(np.mean(self.band_acc, axis=0), "band_floor", self.bw)
                self.band_acc = []
                self.bview.add(line)
            else:
                db = 10 * np.log10(dsp.resample(p, self.bw))
            self.spec_db = db if (self.spec_db is None or len(self.spec_db) != len(db)) \
                else 0.75 * self.spec_db + 0.25 * db
        for _ in range(self._release(self.zoom_q)):
            centre, p = self.zoom_q.pop(0)
            if self.zoom_center is None or centre != self.zoom_center:
                if self.zoom_center is not None:
                    # retuned: slide the history so old signals stay at their frequency
                    self.zview.shift(int(round((self.zoom_center - centre) / dsp.ZOOM_SPAN * self.zw)))
                self.zoom_center = centre
                self.zoom_acc = []
                self._draw_zoom_scale()
                self._mk_key = None
            self.zoom_acc.append(p)
            if len(self.zoom_acc) >= k:
                line, _ = self._colour(np.mean(self.zoom_acc, axis=0), "zoom_floor", self.zw)
                self.zoom_acc = []
                self.zview.add(line)
        self._ticks += 1
        if self._ticks % 2 == 0:
            self._draw_trace()
        self._draw_markers()
        # keep a steady 25 ms rhythm
        self.root.after(max(5, TICK_MS - int((time.time() - t0) * 1000)), self.tick)

    def _draw_trace(self):
        if self.spec_db is None or self.band_floor is None:
            return
        H = self.spec_h
        ys = np.clip(H - (self.spec_db - (self.band_floor - 5)) / 50.0 * H, 1, H)
        pts = np.empty(2 * len(ys))
        pts[0::2] = np.arange(len(ys)) + 0.5
        pts[1::2] = ys
        self.spec.coords(self.trace, *pts.tolist())

    def _draw_markers(self):
        """Passband, beacons and grid: redrawn only when something moves."""
        dial = self.e.s.dial_hz
        lo, hi = self._passband()
        key = (dial, lo, hi, self.bw, self.spec_h, self.bwf_h, self.zw, self.zwf_h, self.zoom_center)
        if key == self._mk_key:
            return
        self._mk_key = key
        s, H, W = self.spec, self.spec_h, self.bw
        s.delete("mk")
        x0, x1 = self.bx(dial + lo), self.bx(dial + hi)
        s.create_rectangle(x0 - 1, 0, x1 + 1, H, fill="#24406b", outline="", tags="mk")
        for d in (10, 20, 30, 40):
            y = H - (d + 5) / 50.0 * H
            s.create_line(0, y, W, y, fill="#1d2733", tags="mk")
        for f in dsp.BEACONS:
            x = self.bx(f)
            s.create_polygon(x - 4, 0, x + 4, 0, x, 7, fill="#ff5a5a", outline="", tags="mk")
        s.create_line((x0 + x1) / 2, 0, (x0 + x1) / 2, H, fill="#ffd24a", tags="mk")
        s.tag_raise(self.trace)
        b = self.bwf
        b.delete("mk")
        for x in (x0, x1):
            b.create_line(x, 0, x, self.bwf_h, fill="#ffd24a", tags="mk")
        z = self.zwf
        z.delete("mk")
        if self.zoom_center is not None:
            zx = self.zx
            z.create_line(zx(dial), 0, zx(dial), self.zwf_h, fill="#ff5a5a", dash=(4, 3), tags="mk")
            for f in (dial + lo, dial + hi):
                z.create_line(zx(f), 0, zx(f), self.zwf_h, fill="#ffd24a", tags="mk")

    # ---- periodic refresh ----------------------------------------------------------
    def poll(self):
        if self._quitting:
            return
        snap = self.e.snapshot()
        dial = snap["dial_hz"]
        self.dial_var.set(fmt_mhz(dial))
        up = base.uplink_for(dial)
        rig_want = self.e.rig_for(dial)
        self.up_var.set(f"Uplink {fmt_mhz(up)} MHz  ·  IC-9700 {fmt_mhz(rig_want)} MHz  "
                        f"(LO {self.e.s.upconverter_lo_hz / 1e6:g} MHz"
                        + (f", TX correction {self.e.s.tx_correction_hz:+d} Hz)" if self.e.s.tx_correction_hz else ")"))
        colour = {"locked": "#1a1", "holding": "#d90", "searching": "#c22"}.get(snap["lock"], "#999")
        self.dot.itemconfigure(self.dot_id, fill="#06c" if snap["tx"] else colour)
        self.lock_var.set(f"{snap['message']} · drift {snap['drift']:+.2f} Hz/s")
        if not snap["rig_on"]:
            self.rig_var.set("Not connected." + (" Close WSJT-X first: direct CI-V can't share the port."
                                                 if self.e.s.rig_link == "civ" else ""))
            self.conn_btn.configure(text="Connect")
        else:
            self.conn_btn.configure(text="Disconnect")
            if snap["rig_connected"] and snap["rig_hz"]:
                ok = abs(snap["rig_hz"] - rig_want) <= 1
                self.rig_var.set(f"Connected{' via rigctld' if self.e.s.rig_link == 'rigctld' else ''} · "
                                 f"radio {fmt_mhz(snap['rig_hz'])} MHz USB · "
                                 + ("TRANSMITTING" if snap["tx"] else "receiving")
                                 + ("" if ok else " · following…"))
            else:
                self.rig_var.set(snap["rig_error"] or f"Connecting to {self.e.s.rig_port}…")
        if self.e.recording:
            secs = int(self.e.rec_frames / base.AUDIO_FS)
            self.rec_var.set(f"● {secs // 60}:{secs % 60:02d}")
        elif self.rec_btn.cget("text") != "● Record":       # stopped by an error
            self.rec_btn.configure(text="● Record")
            self.rec_var.set("")
        lvl = max(0.0, min(1.0, (snap["level_db"] + 40) / 40))
        self.meter.coords(self.meter_bar, 0, 0, 90 * lvl, 12)
        self.meter.itemconfigure(self.meter_bar, fill="#2a2" if lvl < 0.9 else "#d22")
        msg = snap["status"] + (" · speaker muted (transmitting)" if snap["tx"] and self.e.s.mute_tx else "") \
            + (f" · RF gain {snap['rf_gain']}" if snap["rf_gain"] else "") \
            + f" · LNB correction {snap['correction_hz']:+,.1f} Hz · beacon {snap['snr']:.0f} dB"
        err = snap["error"] or (snap["rig_error"] if snap["rig_on"] and not snap["rig_connected"] else "")
        if err:
            msg += " — " + err
        self.status_var.set(msg)
        self.status_lbl.configure(foreground=(DARK["error"] if self.dark else "#b00") if err
                                  else (DARK["status"] if self.dark else "#444"))
        if str(self._focus()) != str(self.entry):
            self._set_entry(dial)
        self.root.after(200, self.poll)

    # ---- quit ----------------------------------------------------------------------
    def quit(self, *_):
        if self._quitting:
            return
        self._quitting = True
        self.status_var.set("Closing…")
        try:
            self.root.update_idletasks()
        except tk.TclError:
            pass
        done = threading.Event()

        def stopper():
            try:
                self.e.stop()
            except Exception as ex:
                print("QO-100 SSB: error while stopping:", ex, flush=True)
            finally:
                done.set()

        threading.Thread(target=stopper, name="quit", daemon=True).start()
        t0 = time.time()

        def finish():
            if not done.is_set() and time.time() - t0 < 4:
                self.root.after(50, finish)
                return
            try:
                self.root.destroy()
            except tk.TclError:
                pass
            for f in (sys.stdout, sys.stderr):
                try:
                    f.flush()
                except Exception:
                    pass
            os._exit(0)

        finish()

    # ---- dark mode -----------------------------------------------------------------
    def _classic(self):
        out, todo = [], [self.root]
        keep = {str(w) for w in (self.spec, self.plan, self.bwf, self.zwf)}
        while todo:
            w = todo.pop()
            todo.extend(w.winfo_children())
            if isinstance(w, (tk.Scale, tk.Canvas)) and str(w) not in keep:
                out.append(w)
        return out

    def _remember_light(self):
        keys = ("background", "foreground", "troughcolor", "activebackground", "highlightbackground")
        saved = {"theme": ttk.Style().theme_use(), "root": self.root.cget("background"), "w": {}}
        for w in self._classic():
            saved["w"][w] = {k: w.cget(k) for k in keys if k in w.keys()}
        return saved

    def toggle_dark(self):
        self.e.s.dark_mode = bool(self.dark_var.get())
        self.apply_theme(self.e.s.dark_mode)
        try:
            save_settings(self.e.s)
        except OSError:
            pass

    def apply_theme(self, dark: bool):
        st = ttk.Style()
        c = DARK
        self.dark = dark
        if dark:
            st.theme_use("clam")
            st.configure(".", background=c["bg"], foreground=c["fg"], fieldbackground=c["field"],
                         bordercolor=c["border"], darkcolor=c["bg"], lightcolor=c["border"],
                         troughcolor=c["trough"], insertcolor=c["fg"], focuscolor=c["accent"],
                         selectbackground=c["accent"], selectforeground="#ffffff")
            st.map(".", background=[("disabled", c["bg"])], foreground=[("disabled", "#6b6f75")])
            st.configure("TButton", background=c["button"], foreground=c["fg"])
            st.map("TButton", background=[("pressed", c["accent"]), ("active", c["active"])])
            st.configure("TEntry", fieldbackground=c["field"], foreground=c["fg"])
            st.configure("TCombobox", fieldbackground=c["field"], foreground=c["fg"],
                         background=c["button"], arrowcolor=c["fg"])
            st.map("TCombobox", fieldbackground=[("readonly", c["field"])], foreground=[("readonly", c["fg"])],
                   background=[("active", c["active"])], selectbackground=[("readonly", c["field"])],
                   selectforeground=[("readonly", c["fg"])])
            st.configure("TCheckbutton", background=c["bg"], foreground=c["fg"],
                         indicatorbackground=c["field"], indicatorforeground=c["fg"])
            st.map("TCheckbutton", background=[("active", c["bg"])],
                   indicatorbackground=[("selected", c["accent"]), ("active", c["active"])])
            st.configure("TLabelframe", background=c["bg"], bordercolor=c["border"])
            st.configure("TLabelframe.Label", background=c["bg"], foreground=c["fg"])
            self.root.option_add("*TCombobox*Listbox.background", c["field"])
            self.root.option_add("*TCombobox*Listbox.foreground", c["fg"])
            self.root.option_add("*TCombobox*Listbox.selectBackground", c["accent"])
            self.root.configure(background=c["bg"])
            for w in self._classic():
                opts = {"background": c["bg"], "foreground": c["fg"], "troughcolor": c["trough"],
                        "activebackground": c["active"], "highlightbackground": c["bg"]}
                w.configure(**{k: v for k, v in opts.items() if k in w.keys()})
            self.meter.configure(background=c["trough"])
            for lbl, _ in self.dim_labels:
                lbl.configure(foreground=c["dim"])
        else:
            st.theme_use(self._light["theme"])
            self.root.option_clear()
            self.root.configure(background=self._light["root"])
            for w, opts in self._light["w"].items():
                try:
                    w.configure(**opts)
                except tk.TclError:
                    pass
            for lbl, col in self.dim_labels:
                lbl.configure(foreground=col)
        self._draw_band_scale()
        self._draw_zoom_scale()

    def run(self):
        self.root.mainloop()
