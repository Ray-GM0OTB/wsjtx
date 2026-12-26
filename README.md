# QO-100 RX for macOS

A stand-alone receiver for FT8, FT4 and Q65 on the QO-100 (Es'hail-2)
narrowband transponder, made to run beside WSJT-X. It replaces
OpenHamShack for receiving: a PlutoSDR behind a 9750 MHz LNB receives the
downlink, QO-100 RX locks to the beacon and sends USB audio to WSJT-X, and
the transmitter (for example an IC-9700 on 23 cm into an up-converter) is
controlled by WSJT-X as normal.

By GM0OTB. Free to use and change.

Two apps are included:

* **QO-100 RX**: FT8/FT4/Q65 receive audio for WSJT-X (below).
* **QO-100 SSB**: the whole transponder on screen, USB voice to your
  speakers, and click-to-tune that also tunes your IC-9700 over CAT
  ([QO-100 SSB](#qo-100-ssb-voice-with-the-ic-9700)).

![QO-100 RX locked to the beacon, following WSJT-X on 10489.540 FT8](screenshot.png)

*Locked to the beacon and following WSJT-X on 10489.540 MHz FT8 (the
green and red lines on the waterfall are WSJT-X's Rx and Tx offsets).
Shown here on simulated signals.*

<details><summary>Dark mode</summary>

![QO-100 RX in dark mode](screenshot-dark.png)

</details>

## What it does

* **PlutoSDR receiver**: `ip:192.168.2.1` by default, 2.4 MS/s, covering the
  whole NB transponder (Pluto LO 739.650 MHz with a 9750 MHz LNB).
* **Beacon lock and drift correction**: finds the middle 400 Bd BPSK beacon
  (10489.750 MHz), corrects the LNB error, then follows its drift. The last
  correction is remembered so it locks quickly next time.
* **USB demodulation** to 48 kHz audio (0–3 kHz, slow AGC), sent to
  **BlackHole 2ch**, which WSJT-X uses as its audio input. A second output
  can go to your speakers as a monitor.
* **Follows WSJT-X**: reads WSJT-X's UDP status (port 2237) and retunes when
  you change the WSJT-X dial frequency within the transponder.
* **Protects the receiver**: turns the Pluto's RF gain down to 0 dB while
  WSJT-X transmits on QO-100, and back up afterwards (can be switched off).
* **Resizable window**: drag the corner to make the waterfall bigger.
* **Dark mode** (tick it at the bottom of the window; remembered next time)
  and a **Quit** button. Quit, the window's close button, Cmd-Q and Dock →
  Quit all stop the Pluto and audio cleanly and close the program.
* **Waterfall in WSJT-X's colours**: uses the palette WSJT-X is set to
  (Wide Graph → Palette), all 30 WSJT-X palettes included, with WSJT-X style
  Gain and Zero sliders. WSJT-X's Rx (green) and Tx (red) offsets are marked.

## What you need

* A Mac with macOS 12 or later (Apple Silicon or Intel).
* A PlutoSDR (or Pluto+), connected by USB or network, fed from a QO-100
  LNB with a 9750 MHz LO (a GPSDO- or TCXO-locked LNB is best, but the
  beacon lock copes with ordinary LNB drift).
* WSJT-X 2.6 or later.
* A transmitter for the 2.4 GHz uplink, set up in WSJT-X.
* Two free programs, installed in the steps below: **Miniforge** (Python)
  and **BlackHole 2ch** (a virtual audio cable).

Close OpenHamShack or any other program that uses the Pluto. Only one
program can use it at a time.

## Install

**Quickest (Apple Silicon Macs):** download `QO-100-RX-…-macOS-AppleSilicon.dmg`
and/or `QO-100-SSB-…-macOS-AppleSilicon.dmg` from the
[macos release](https://github.com/Ray-GM0OTB/qo100-rx/releases/tag/macos),
open it and drag the app onto Applications. Python and the PlutoSDR, audio
and serial libraries are inside the app. On first start, if macOS says it
can't check the app, open **System Settings → Privacy & Security** and click
**Open Anyway**. QO-100 RX still needs BlackHole 2ch (step 3 below) for
WSJT-X. The DMGs are rebuilt automatically when the code changes
(`packaging/macos/build_dmg.sh`, run by the "macOS DMGs" workflow).

**Or build from source** (any Mac, also Intel):


1. **Get the program.** Either download it: on
   <https://github.com/Ray-GM0OTB/qo100-rx> click **Code → Download ZIP**,
   double-click the zip, and rename the folder it makes (`qo100-rx-main`) to
   `qo100-rx` in your home folder. Or, in Terminal:

   ```
   git clone https://github.com/Ray-GM0OTB/qo100-rx.git ~/qo100-rx
   ```

   (`git pull` in that folder gets updates later.)

2. **Install Homebrew**, if you don't have it. Open Terminal and paste the
   command from <https://brew.sh>.

3. **Install BlackHole 2ch and Miniforge**:

   ```
   brew install blackhole-2ch miniforge
   conda init "$(basename "$SHELL")"
   ```

   Restart the Mac afterwards so BlackHole appears as a sound device.

4. **Build and install the apps.** In Terminal:

   ```
   bash ~/qo100-rx/setup.sh
   ```

   (Change the path if you put the folder somewhere else.) The first run
   downloads the Python libraries, which takes a few minutes. It then builds
   **QO-100 RX.app** and **QO-100 SSB.app** with their icons and copies them
   to **Applications**. Run the same command again at any time to update or
   repair them.

5. **Start QO-100 RX** from Applications or Launchpad. The first time, macOS
   may say it can't check the app: open **System Settings → Privacy &
   Security** and click **Open Anyway**.

## Set up WSJT-X

In WSJT-X, best as its own configuration (File → Configurations → Clone,
for example "QO-100"):

* **Settings → Audio**: Input **BlackHole 2ch**. Output: your
  transmitter's sound card.
* **Settings → Radio**: your transmitter, as usual.
* **Settings → Reporting**: **Accept UDP requests** is not needed, but the
  UDP Server must be `127.0.0.1` port `2237` (the WSJT-X default). QO-100 RX
  only listens.
* **Settings → Frequencies**: add a 2.4 GHz (13 cm) station offset for your
  up-converter if your transmitter works on 23 cm or an IF. Add working
  frequencies such as FT8 10489.540 MHz, Q65 10489.545 MHz and FT4
  10489.870 MHz.

If you use both programs on the same Mac, they share the same port 2237
without any change.

## Using it

1. Start QO-100 RX and wait for the green dot and **Locked** (normally a few
   seconds; the first time may take up to a minute while it finds the
   beacon).
2. Start WSJT-X with your QO-100 configuration and pick a QO-100 frequency.
   QO-100 RX retunes to it.
3. Set the **Level** with the audio **Gain** slider so WSJT-X shows about
   30 dB on its Rx level meter.
4. Operate as normal in WSJT-X. While it transmits, QO-100 RX shows TX and
   turns the RF gain down.

The window also lets you:

* Tune by hand (type a frequency and press Tune) or untick **Follow WSJT-X**.
* Choose the **To WSJT-X** output (BlackHole 2ch) and a **Monitor** output
  with its volume.
* Change the Pluto **Address** (for example `ip:pluto.local` or a `usb:` URI) and
  the **RF gain** (automatic slow/fast attack or manual).

## Sharing the IC-9700: QO-100 RX leads, WSJT-X follows

Only one program can hold the IC-9700's CAT port, so the radio is shared
through Hamlib's **rigctld** (installed with Hamlib: `brew install hamlib`).
rigctld owns the port and serves it on 127.0.0.1:4532; WSJT-X, QO-100 RX and
QO-100 SSB all talk to the radio through it, at the same time.

* **QO-100 RX leads**: with "Put the IC-9700 on this frequency (WSJT-X
  follows)" ticked, QO-100 RX sets the IC-9700 to its frequency when it
  starts and whenever you tune it (FT8 / Q65 / FT4 buttons or the entry).
  WSJT-X reads the radio and follows within a second or two. So after a
  voice session in QO-100 SSB, starting QO-100 RX brings the radio and
  WSJT-X back to FT8.
* **Follow WSJT-X** ticked: a digital-mode frequency you pick in WSJT-X (or
  on the radio's dial) is followed too: the digimode segments 10489.540–
  10489.650 and FT4 around 10489.870. A move to a voice frequency (QO-100
  SSB, the radio's dial) is never followed: QO-100 RX stays where it is and
  puts the radio back, and says so in its window. Unticked: QO-100 RX
  decides, and puts the radio back if anything moves it.
* Neither app retunes the radio just because its link to it reconnected.
* **WSJT-X must use the shared link too** (setting below). If WSJT-X drives
  the IC-9700 directly while rigctld also has the port, they garble each
  other: WSJT-X keeps losing rig control for a moment ("Rig Control Error",
  Configure/Retry) and stops transmitting. QO-100 RX and QO-100 SSB
  therefore won't start rigctld while another program has the radio's port
  open; they say so in their window instead.
* QO-100 RX and QO-100 SSB start rigctld themselves if it isn't running
  (it keeps running after they quit, for WSJT-X). Its log is
  `~/Library/Logs/rigctld.log`.
* **WSJT-X setting** (once): Settings → Radio → Rig **Hamlib NET rigctl**,
  Network Server **127.0.0.1:4532**; PTT method CAT, Mode Data/Pkt, and
  the 3cm station offset (−9193.5 MHz) as before. If WSJT-X is started
  before either app, start QO-100 RX and click Retry in WSJT-X.
* QO-100 SSB uses the shared link by default ("Link: Shared (rigctld)" in
  its IC-9700 panel), so it no longer needs WSJT-X closed. "Direct CI-V"
  is still there for using it without rigctld.
* QO-100 RX converts with the same numbers as WSJT-X: IC-9700 = downlink −
  9193.5 MHz (8089.5 MHz transponder shift + 1104 MHz up-converter). It also
  understands WSJT-X reporting the 23 cm or 2.4 GHz frequency.

## QO-100 SSB (voice, with the IC-9700)

![QO-100 SSB: whole transponder, zoom and IC-9700 control (dark mode)](screenshot-ssb.png)

*Shown on simulated signals.*

QO-100 SSB receives the whole NB transponder with the PlutoSDR and sends
the IC-9700 to the matching uplink frequency:

* **Whole band at once**: spectrum and waterfall from the lower CW beacon
  (10489.500) to the upper beacon (10490.000), with the AMSAT-DL band plan
  above it (CW, digimodes, SSB, beacons, emergency, mixed/contest).
* **Zoom waterfall**: ±12.7 kHz around where you are tuned, 25 Hz per
  pixel, with the passband (yellow) and carrier (red) marked.
* **Click to tune**: click a signal in the band or the zoom and it lands in
  the middle of the passband. Drag on the zoom to fine-tune.
* **Mouse wheel / trackpad tunes**: 10 Hz a step over the zoom or the big
  frequency read-out, 100 Hz over the band spectrum and waterfall; hold
  Shift for ten times bigger steps. Spinning faster moves further. Works
  whatever has the keyboard focus. Keys: ←/→ 10 Hz (Shift 100 Hz), ↑/↓ 1 kHz. You
  can also type a downlink (10489.xxx), uplink (2400.xxx) or IC-9700
  (1296.xxx) frequency.
* **Beacon lock**: the same lock as QO-100 RX. It finds the middle PSK
  beacon, corrects the LNB error and follows its drift, so the display and
  the frequencies shown are the true downlink.
* **IC-9700 over CAT (CI-V)**: every retune also sets the IC-9700 to
  *downlink − 8089.5 MHz − up-converter LO* (1104 MHz for your 23 cm
  up-converter), in USB. Turning the IC-9700's dial moves the receiver too
  (can be switched off). The window shows the radio's frequency and when
  it transmits.
* **TX correction**: if your own signal comes back off frequency (the
  up-converter or IC-9700 is a little off), set the correction once and
  every transmission is put right.
* **DSP** (in the Pluto and audio panel):
  * **NR** noise reduction, Off / Low / Medium / High: tracks the band hiss
    in each part of the audio and suppresses it by up to 8 / 14 / 20 dB,
    keeping speech clean (decision-directed Wiener filter, so no "watery"
    musical noise). On a quiet frequency High takes the hiss down by about
    18 dB; a station's speech keeps its level.
  * **Auto notch**: finds steady carriers and heterodyne whistles in the
    passband and cuts them by about 25 dB; speech is left alone.
  * Adds 20 ms of delay while on; off, the audio passes straight through.
* **Mute while transmitting** (tick box in the IC-9700 panel): the speaker
  goes quiet while the IC-9700 transmits (seen over CAT within about a
  quarter of a second) and comes back when you stop. Leave it off to hear
  your own signal come back from the satellite.
* **Record**: ● Record saves the received audio as a WAV file (48 kHz mono,
  about 6 MB a minute) named with the date, time (UTC) and frequency, in
  `~/Music/QO-100 SSB Recordings` (the **Recordings** button opens it).
  Recording carries on while the speaker is muted, so your own signal is
  recorded too.
* **Voice receiver**: USB with 1.8, 2.4, 2.7 or 3.0 kHz filters, and an AGC
  made for speech that keeps empty frequencies quiet. Audio goes to the Mac's
  speakers or any output you choose.
* **Smooth, fast waterfalls**: up to 40 lines a second, scrolling evenly.
  **Speed** at the bottom: Fast (40 lines/s), Medium (20) or Slow (10, more
  history on screen).
* **Resizable window**: the spectrum and both waterfalls grow with the window
  (the spectra are computed at 250 Hz and 12.5 Hz resolution, so a bigger
  window shows more detail).
* Dark mode and Quit, as in QO-100 RX. The waterfall uses WSJT-X's palette.

### Before you start

* QO-100 SSB and QO-100 RX both use the Pluto, so run one at a time.
* With the shared link (rigctld, the default) WSJT-X and QO-100 SSB can run
  together. With "Direct CI-V", quit WSJT-X first: they can't share the port.
* On the IC-9700:
  * Put the **23 cm band on MAIN** and switch satellite mode off.
  * Set **CI-V USB Baud Rate** to 19200 (or Auto), and the **CI-V address**
    to A2, the default.
  * Turn **CI-V Transceive** on, so the receiver follows the dial at once
    (it is also checked four times a second).

### Using it

1. Start **QO-100 SSB** from Applications. Wait for the green dot and
   **Locked**.
2. In **IC-9700 (CAT)**, pick the port (`/dev/cu.usbserial-…`; yours is
   already filled in) and click **Connect**. The line under it shows the
   radio's frequency once it answers.
3. Click a station on the waterfall, then refine with the zoom. The IC-9700
   follows, so you can call straight away on the same frequency.

**Calibrating the TX correction** (once): with low power on a clear
frequency in the SSB segment, transmit a steady 1 kHz whistle or tone. On
the zoom it should sit 1 kHz to the right of the red carrier line. If it
is, for example, 300 Hz too far right, set **TX correction** to −300 (the
− and + buttons step 10 Hz). Keep transmissions short and below the
beacon's level, as the band plan asks.

Settings are kept in `~/Library/Application Support/QO-100 SSB/`, and the
log in `~/Library/Logs/QO-100 SSB.log`. To try it without the hardware
(simulated band and simulated IC-9700): `python -m qo100ssb --sim`.

## Troubleshooting

* **"No Pluto"**: check that the Pluto is plugged in and that
  `ping 192.168.2.1` works, or enter its address in the Pluto box. Make sure
  no other program is using it.
* **Not locking**: check the LNB has power and the dish is on the
  satellite. You should see the beacon near the middle of the transponder.
  The beacon search covers about ±58 kHz around 10489.750 MHz; an LNB
  further off than that needs a better (locked) LNB.
* **WSJT-X shows no signal**: WSJT-X's input must be BlackHole 2ch, and the
  QO-100 RX **To WSJT-X** output must also be BlackHole 2ch.
* **Log**: `~/Library/Logs/QO-100 RX.log`.
  **Settings**: `~/Library/Application Support/QO-100 RX/settings.json`
  (delete it to go back to the defaults).

## Try it without a Pluto

```
conda activate qo100rx
cd ~/qo100-rx
python -m qo100rx --sim       # simulated transponder with beacon and FT8 signals
python -m qo100rx --nogui     # status lines only
python tests/test_rx.py       # receiver tests
```

## Source code

All of it is Python, in `qo100rx/`:

| File | What it does |
| --- | --- |
| `dsp.py` | Receiver: decimation, beacon search and tracking, USB demodulator, AGC |
| `engine.py` | Pluto streaming, settings, WSJT-X following, RF gain during TX |
| `audio.py` | Audio output with a small elastic buffer |
| `wsjtx_udp.py` | WSJT-X UDP Status message decoder |
| `palette.py`, `palettes/` | WSJT-X waterfall palettes |
| `gui.py` | The window (Tk) |
| `sim.py` | Simulated Pluto signal for testing |

QO-100 SSB, in `qo100ssb/`, uses the receiver above and adds:

| File | What it does |
| --- | --- |
| `dsp.py` | Voice filter and AGC, whole-band and zoom spectra, band plan |
| `icom.py` | IC-9700 CI-V control (frequency, USB, TX state) and a simulated IC-9700 |
| `engine.py` | Pluto, audio, spectra and two-way frequency sync with the radio |
| `gui.py` | The window |
| `sim.py` | Simulated transponder: beacons, CW, FT8 and SSB stations |

`setup.sh` creates the conda environment `qo100rx` (python 3.12, numpy,
scipy, pyadi-iio, libiio, sounddevice, tk, pyserial from conda-forge) and
builds and installs both apps.

The Windows build files (`packaging/windows`) are used by the Windows
installer workflow in [Ray-GM0OTB/wsjtx](https://github.com/Ray-GM0OTB/wsjtx/tree/qrz-logbook-upload).

QO-100 RX goes with the WSJT-X build that adds QRZ.com Logbook upload and
QO-100 satellite (13 cm uplink) logging, in the same fork.
