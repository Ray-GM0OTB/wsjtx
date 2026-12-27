# QO-100 RX for macOS

A stand-alone receiver for FT8, FT4 and Q65 on the QO-100 (Es'hail-2)
narrowband transponder, made to run beside WSJT-X. It replaces
OpenHamShack for receiving: a PlutoSDR behind a 9750 MHz LNB receives the
downlink, QO-100 RX locks to the beacon and sends USB audio to WSJT-X, and
the transmitter (for example an IC-9700 on 23 cm into an up-converter) is
controlled by WSJT-X as normal.

By GM0OTB. Free to use and change.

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

4. **Build and install the app.** In Terminal:

   ```
   bash ~/qo100-rx/setup.sh
   ```

   (Change the path if you put the folder somewhere else.) The first run
   downloads the Python libraries, which takes a few minutes. It then builds
   **QO-100 RX.app** with its icon and copies it to **Applications**. Run
   the same command again at any time to update or repair it.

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

* **Tune** goes to FT8, 10489.540000 (the box starts with it; type another
  frequency to go elsewhere). **FT8**, **Q65-60A** and **FT4** go to those
  frequencies.
* With **Tune buttons also tune the IC-9700** ticked, those buttons also
  put the IC-9700 on the matching 23 cm frequency (downlink − 9193.5 MHz):
  QO-100 RX opens the radio's port for a moment, sends one CI-V command and
  lets go, so WSJT-X keeps control of the radio and follows it at its next
  poll. The status line says when WSJT-X has followed. (It uses controller
  address E1 and reads nothing back, so it doesn't disturb WSJT-X.)
* QO-100 RX follows WSJT-X when WSJT-X's frequency changes. A frequency you
  set here stays until you change frequency in WSJT-X; if WSJT-X is on
  another frequency the window warns you, because WSJT-X transmits on its
  own frequency. Untick **Follow WSJT-X** to never follow.
* Choose the **To WSJT-X** output (BlackHole 2ch) and a **Monitor** output
  with its volume.
* Change the Pluto **Address** (for example `ip:pluto.local` or a `usb:` URI) and
  the **RF gain** (automatic slow/fast attack or manual).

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

`setup.sh` creates the conda environment `qo100rx` (python 3.12, numpy,
scipy, pyadi-iio, libiio, sounddevice, tk from conda-forge) and builds the
app bundle.

The Windows build files (`packaging/windows`) are used by the Windows
installer workflow in [Ray-GM0OTB/wsjtx](https://github.com/Ray-GM0OTB/wsjtx/tree/qrz-logbook-upload).

QO-100 RX goes with the WSJT-X build that adds QRZ.com Logbook upload and
QO-100 satellite (13 cm uplink) logging, in the same fork.
