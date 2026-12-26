"""Tk window for QO-100 RX."""
from __future__ import annotations

import os
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk

import numpy as np

from . import dsp
from .audio import output_devices
from .engine import Engine, save_settings
from .palette import wsjtx_colours
from .waterfall import ScrollingWaterfall

PRESETS = [("FT8", 10_489_540_000), ("Q65-60A", 10_489_545_000), ("FT4 / contest", 10_489_870_000)]
W, H = 300, 110            # waterfall: 0..3000 Hz in 10 Hz columns; starting height

# dark mode colours (light mode keeps the system look)
DARK = dict(bg="#1f2023", fg="#e4e4e4", dim="#9da1a8", field="#2c2e33", button="#34373c",
            active="#41454b", trough="#3a3d42", border="#4a4d53", accent="#3b6fb6",
            status="#b9bdc3", error="#ff6b6b", meter="#3a3d42")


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
        root.resizable(True, True)
        try:                                       # window and Dock icon
            import os
            self._icon = tk.PhotoImage(file=os.path.join(os.path.dirname(__file__), "icon.png"))
            root.iconphoto(True, self._icon)
        except tk.TclError:
            pass
        self.pal_name, self.pal = wsjtx_colours()     # the palette WSJT-X uses
        self.cw, self.ch = W * 2, H              # waterfall size on screen (follows the window)
        self.floor = None
        self.pending = []                               # rows waiting to be averaged
        self.dim_labels = []                            # grey labels: (widget, light colour)
        self._quitting = False
        pad = dict(padx=8, pady=4)

        top = ttk.Frame(root); top.pack(fill="x", **pad)
        self.dial_var = tk.StringVar()
        ttk.Label(top, textvariable=self.dial_var, font=("Menlo", 26, "bold")).pack(side="left")
        ttk.Label(top, text=" MHz USB", font=("Menlo", 13)).pack(side="left", anchor="s", pady=6)
        self.up_var = tk.StringVar()
        self._dim(ttk.Label(root, textvariable=self.up_var, foreground="#666"), pack=dict(anchor="w", padx=10))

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
        self._dim(ttk.Label(fol, textvariable=self.wsjtx_var, foreground="#555"), pack=dict(side="left", padx=8))
        rad = ttk.Frame(root); rad.pack(fill="x", **pad)
        self.lead_var = tk.BooleanVar(value=engine.s.lead_radio)
        ttk.Checkbutton(rad, text="Put the IC-9700 on this frequency (WSJT-X follows)", variable=self.lead_var,
                        command=self.toggle_lead).pack(side="left")
        self.radio_var = tk.StringVar()
        self._dim(ttk.Label(rad, textvariable=self.radio_var, foreground="#555"), pack=dict(side="left", padx=8))

        lk = ttk.Frame(root); lk.pack(fill="x", **pad)
        self.dot = tk.Canvas(lk, width=14, height=14, highlightthickness=0)
        self.dot.pack(side="left")
        self.dot_id = self.dot.create_oval(2, 2, 12, 12, fill="#999", outline="")
        self.lock_var = tk.StringVar()
        ttk.Label(lk, textvariable=self.lock_var).pack(side="left", padx=6)
        self.lock2_var = tk.StringVar()
        self._dim(ttk.Label(root, textvariable=self.lock2_var, foreground="#555"), pack=dict(anchor="w", padx=10))

        wf = ttk.Frame(root); wf.pack(fill="both", expand=True, **pad)
        self.wf = tk.Canvas(wf, width=W * 2, height=H, bg="black", highlightthickness=0)
        self.wf.pack(fill="both", expand=True)
        self.view = ScrollingWaterfall(self.wf, W * 2, H)
        self.wf_queue = []
        self.scale = scale = tk.Canvas(wf, width=W * 2, height=14, highlightthickness=0)
        scale.pack(fill="x")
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
        self._dim(ttk.Label(wfc, text=f"Palette: {self.pal_name} (as WSJT-X)", foreground="#666"), pack=dict(side="right"))
        self.scale_fg = "black"
        self._draw_scale()
        self.wf.bind("<Configure>", self._wf_resized)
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
        lbl = ttk.Label(pl, text=f"LNB LO 9750 MHz · Pluto LO {(dsp.DL_CENTER - dsp.LNB_LO) / 1e6:.3f} MHz · "
                                 f"{dsp.FS / 1e6:.1f} MS/s", foreground="#666")
        lbl.grid(row=2, column=0, columnspan=3, sticky="w", padx=4, pady=2)
        self.dim_labels.append((lbl, "#666"))

        self.status_var = tk.StringVar()
        self.status_lbl = ttk.Label(root, textvariable=self.status_var, foreground="#444", wraplength=600)
        self.status_lbl.pack(fill="x", padx=10, pady=(2, 4))

        bar = ttk.Frame(root); bar.pack(fill="x", padx=8, pady=(0, 8))
        self.dark_var = tk.BooleanVar(value=engine.s.dark_mode)
        ttk.Checkbutton(bar, text="Dark mode", variable=self.dark_var,
                        command=self.toggle_dark).pack(side="left")
        ttk.Button(bar, text="Quit", command=self.quit).pack(side="right")

        # every way of closing goes through quit(): window close button,
        # Cmd-Q / Dock > Quit on the Mac, Ctrl-Q, and kill/Ctrl-C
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

        root.update_idletasks()
        root.minsize(root.winfo_reqwidth(), root.winfo_reqheight())
        self.status_lbl.bind("<Configure>", lambda ev: self.status_lbl.configure(wraplength=max(300, ev.width - 10)))
        self._light = self._remember_light()
        if engine.s.dark_mode:
            self.apply_theme(True)
        self.entry.insert(0, f"{engine.s.dial_hz / 1e6:.6f}")
        self.root.after(200, self.poll)
        self.root.after(100, self.wf_tick)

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

    def quit(self, *_):
        """Stop the receiver and end the program. If stopping hangs (audio
        device or Pluto not answering), the program still ends after 4 s."""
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
                print("QO-100 RX: error while stopping:", ex, flush=True)
            finally:
                done.set()

        threading.Thread(target=stopper, name="quit", daemon=True).start()
        t0 = time.time()

        def finish():
            if not done.is_set() and time.time() - t0 < 4:
                self.root.after(50, finish)
                return
            if not done.is_set():
                print("QO-100 RX: stopping took too long, closing anyway", flush=True)
            try:
                self.root.destroy()
            except tk.TclError:
                pass
            for f in (sys.stdout, sys.stderr):
                try:
                    f.flush()
                except Exception:
                    pass
            os._exit(0)            # don't wait for audio/libiio clean-up at exit

        finish()

    close = quit

    # ---- dark mode ---------------------------------------------------------
    def _dim(self, widget, pack):
        self.dim_labels.append((widget, str(widget.cget("foreground"))))
        widget.pack(**pack)
        return widget

    def _classic_widgets(self):
        out, todo = [], [self.root]
        while todo:
            w = todo.pop()
            todo.extend(w.winfo_children())
            if isinstance(w, (tk.Scale, tk.Canvas)) and w is not self.wf:
                out.append(w)
        return out

    def _remember_light(self):
        keys = ("background", "foreground", "troughcolor", "activebackground", "highlightbackground")
        saved = {"theme": ttk.Style().theme_use(), "root": self.root.cget("background"), "w": {}}
        for w in self._classic_widgets():
            saved["w"][w] = {k: w.cget(k) for k in keys if k in w.keys()}
        return saved

    def toggle_dark(self):
        on = bool(self.dark_var.get())
        self.e.s.dark_mode = on
        self.apply_theme(on)
        try:
            save_settings(self.e.s)
        except OSError:
            pass

    def apply_theme(self, dark: bool):
        st = ttk.Style()
        c = DARK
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
            st.map("TCombobox", fieldbackground=[("readonly", c["field"])],
                   foreground=[("readonly", c["fg"])], background=[("active", c["active"])],
                   selectbackground=[("readonly", c["field"])], selectforeground=[("readonly", c["fg"])])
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
            for w in self._classic_widgets():
                opts = {"background": c["bg"], "foreground": c["fg"], "troughcolor": c["trough"],
                        "activebackground": c["active"], "highlightbackground": c["bg"]}
                w.configure(**{k: v for k, v in opts.items() if k in w.keys()})
            self.meter.configure(background=c["meter"])
            for lbl, _ in self.dim_labels:
                lbl.configure(foreground=c["dim"])
            self.scale_fg = c["fg"]
            self.scale.itemconfigure("all", fill=c["fg"])
        else:
            st.theme_use(self._light["theme"])
            self.root.option_clear()           # dropdown lists back to normal
            self.root.configure(background=self._light["root"])
            for w, opts in self._light["w"].items():
                try:
                    w.configure(**opts)
                except tk.TclError:
                    pass
            for lbl, col in self.dim_labels:
                lbl.configure(foreground=col)
            self.scale_fg = "black"
            self.scale.itemconfigure("all", fill="black")
        self.dark = dark

    # ---- periodic refresh ------------------------------------------------
    def toggle_lead(self):
        self.e.set_lead_radio(self.lead_var.get())
        save_settings(self.e.s)

    def poll(self):
        if self._quitting:
            return
        snap = self.e.snapshot()
        if not snap.get("radio_on"):
            self.radio_var.set("off" if not self.e.sim else "(not in simulation)")
        elif snap["radio_connected"] and snap["radio_hz"]:
            want = self.e.rig_for(snap["dial_hz"])
            self.radio_var.set(f"IC-9700 {fmt_mhz(snap['radio_hz'])} MHz via rigctld"
                               + (" ✓" if abs(snap["radio_hz"] - want) <= 1 else " · tuning…"))
        else:
            self.radio_var.set(snap["radio_error"] or "connecting to rigctld…")
        if self.e.moved_away:
            self.radio_var.set(self.radio_var.get() + f" · kept off {fmt_mhz(self.e.moved_away)} (voice frequency)")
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
        dark = getattr(self, "dark", False)
        self.status_lbl.configure(foreground=(DARK["error"] if dark else "#b00") if snap["error"]
                                  else (DARK["status"] if dark else "#444"))
        self._waterfall(st)
        self.root.after(200, self.poll)

    def wf_tick(self):
        """Every 50 ms: add the waterfall lines that are due (two spectra are
        averaged per line, as in WSJT-X: 10 lines a second)."""
        if self._quitting:
            return
        self.wf_queue.extend(self.e.take_spectrum())
        n = len(self.wf_queue)
        take = 0 if n < 2 else (2 if n <= 6 else n - (n % 2) - 4)
        for _ in range(take // 2):
            p = (self.wf_queue.pop(0) + self.wf_queue.pop(0)) / 2
            # as WSJT-X: dB, black point on the lowest 10 % ("flatten"),
            # index = 10 * gain * dB + zero, gain = base * 10^(0.015 * Gain)
            db = 10 * np.log10(p)
            floor = float(np.percentile(db, 10))
            self.floor = floor if self.floor is None else 0.8 * self.floor + 0.2 * floor
            k = 7.3 * 10 ** (0.015 * self.e.s.wf_gain)
            v = np.clip((db - self.floor) * k + self.e.s.wf_zero, 0, 254).astype(np.uint8)
            line = self.pal[v]
            cols = np.arange(self.view.w) * W // self.view.w
            self.view.add(line[cols])
        self.root.after(50, self.wf_tick)

    def _waterfall(self, st):
        """WSJT-X's Rx (green) and Tx (red) offsets on the waterfall."""
        for m in self.markers:
            self.wf.delete(m)
        self.markers = []
        if st is not None and time.time() - st.seen < 30 and st.mode:
            for df, col in ((st.rx_df, "#3f3"), (st.tx_df, "#f44")):
                x = df / 10 * self.cw / W
                self.markers.append(self.wf.create_line(x, 0, x, self.ch, fill=col, dash=(3, 3)))

    def _draw_scale(self):
        sc = self.scale
        sc.delete("all")
        w = self.cw
        for f in range(0, 3001, 500):
            x = f / 3000 * w
            sc.create_line(x, 0, x, 4, fill=self.scale_fg)
            sc.create_text(min(max(x, 10), w - 14), 9, text=str(f), font=("Menlo", 8), fill=self.scale_fg)

    def _wf_resized(self, ev):
        self.cw, self.ch = max(ev.width, 10), max(ev.height, 4)
        self.view.resize(self.cw, self.ch)
        self._draw_scale()

    def run(self):
        self.root.mainloop()
