# Soundscape V.2026.12.13.1

![Soundscape’s moonlit waves on the Pocket Deck](soundscape.gif)

Soundscape is an ambient instrument for the Nunomo Pocket Deck. Blend held chords, arpeggios, recordings and sounds from the room. In Soundwriter, each keystroke plays a note as the letters fall into the water.

## Installation

1. Download the [latest release](https://github.com/joejee90/Soundscape/releases/latest) and unzip it.
2. Copy the **contents** of `sd/` to the root of the microSD card. Replace `py/soundscape.py`, `lib/soundscape_dsp.mpy` and `soundscape/splash.xbmr` if prompted. Merge the folders to keep your presets, recordings and writing.
3. Insert the card, plug in wired headphones and restart the Deck. Run `r soundscape` from the command line.

**Upgrading from V.2026.12.13?** Replace only `/sd/py/soundscape.py` and restart the Deck.

**Upgrading from 1.2.1 or earlier?** The synth and loops are much louder. Older presets open at 5% output or below. Raise it gradually under **Listen**, then save your preset again.

For a Home shortcut, add [the Soundscape entry](launcher-entry.json) to the existing list in `/config/apps.json` on the Deck and restart.

## Controls

| Control | Action |
| --- | --- |
| Bottom left | Switch between the moon-scape and menus |
| Up / down | Move through a list |
| A | Select or apply |
| Left / right | Change the proposed value |
| B | Cancel or go back |
| Touchpad X / Y | Assignable effects adjuster |
| Slider | Assignable effect adjuster |
| Bottom right | Save pending writing and exit |

## Playing

- **Listen** sets the overall output, synth, sample and mic levels. Headphones and the mic start on by default. Selecting speakers switches the mic off. For a clean synth recording, turn **Microphone** off.
- **Sound** sets the mode, timbre and arp settings. At **50 / 50** the arp and chord both play at full level. Moving the balance towards either part fades the other. **Harmony** sets the key, progression and chord length.
- **Effects** lets you reassign the touchpad and slider, adjust effects and switch on the filter LFO.
- **Samples** loads loops from `/sd/soundscape/samples/`. Use 24 kHz, signed 16-bit little-endian WAV or raw PCM, mono or stereo. The first two seconds of mono or one second of stereo will loop.
- **Soundwriter** is under **Sound → Mode**. Return to the moon-scape and type on a connected keyboard. Chords continue between keystrokes. Set **Arp / chord balance** to **100 / 0** for the arp alone. Open `/sd/soundscape/soundwriter.md` in Pem to read your writing.
- **Presets → Save preset** remembers your sound and startup settings, including output and mic state.

[Personal, non-commercial licence](LICENSE)
