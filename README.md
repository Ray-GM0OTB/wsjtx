# QO-100 RX

A small stand-alone receiver for FT8/FT4/Q65 on the QO-100 narrowband
transponder, made to sit beside WSJT-X's **9700 QO-100** configuration
(TX: IC-9700 on 23 cm into an up-converter; RX: this program).

* **PlutoSDR** at `ip:192.168.2.1`, 2.4 MS/s, behind a 9750 MHz LNB
  (Pluto LO 739.650 MHz, covering the whole NB transponder).
* **Beacon lock** on the middle 400 Bd BPSK beacon (10489.750 MHz), the
  method OpenHamShack uses: the squared signal shows a line at twice the
  beacon offset; a 400 Hz line in its envelope confirms it is the beacon.
  It then follows LNB drift (offset and rate), and remembers the last
  correction for a fast start.
* **USB demodulation** of the dial to 48 kHz audio, 0–3 kHz passband, slow
  AGC, sent to **BlackHole 2ch** (WSJT-X's input in the 9700 profile), plus
  an optional monitor output to speakers.
* **Follows WSJT-X**: listens for WSJT-X's UDP Status messages (port 2237)
  and retunes when the WSJT-X dial changes within the NB transponder.
  The window shows WSJT-X's Rx (green) and Tx (red) offsets on a 0–3 kHz
  waterfall.

## Setup

```
bash ~/wsjtx-qrz/qo100-rx/setup.sh
open ~/wsjtx-qrz/qo100-rx/"QO-100 RX.app"
```

Needs Miniforge (already installed) and BlackHole 2ch
(`brew install blackhole-2ch`, then restart). Do not run OpenHamShack at the
same time: both would stream from the Pluto.

## Using it with WSJT-X

1. Start QO-100 RX, wait for the green dot ("Locked").
2. In WSJT-X, switch to the **9700 QO-100** configuration (input BlackHole
   2ch, IC-9700 CAT for TX). Pick 10489.540 FT8 from the band list: QO-100
   RX follows. The WSJT-X Rx level should be about 30 dB; use the Gain
   slider if not.

## Windows

The `Windows installers` workflow (`.github/workflows/windows-installers.yml`)
builds `QO-100-RX-<version>-win64-setup.exe` with PyInstaller and Inno Setup
and publishes it, with the WSJT-X QRZ installer, as the `windows-installers`
release. On Windows QO-100 RX plays into VB-Audio Virtual Cable
("CABLE Input"); install the PlutoSDR USB drivers first.

## Command line

```
python -m qo100rx            # window
python -m qo100rx --sim      # simulated signals, no Pluto
python -m qo100rx --nogui    # status lines only
```

Settings: `~/Library/Application Support/QO-100 RX/settings.json`.
Log: `~/Library/Logs/QO-100 RX.log`.
