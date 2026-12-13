"""Soundscape for the Nunomo Pocket Deck."""

import math
from array import array
import random
import os
import struct
import audio
import sys
import time
from codec_config import codec_config
import json
import pdeck
import esclib

BUILD_VERSION = 'V.2026.12.13.1'


# Wavetable voices

class Movement:
    def __init__(self, colour_ms, colour_depth, swell_ms, swell_depth, swell_shape=1):
        self.colour_ms = colour_ms
        self.colour_depth = colour_depth
        self.swell_ms = swell_ms
        self.swell_depth = swell_depth
        self.swell_shape = swell_shape


DEFAULT_MOVEMENT = Movement(11300, 0.26, 8100, 0.30, 2)
# Give the chord notes distinct cycles so they do not brighten or swell together.
VOICE_COLOUR_SCALE = (100, 137, 173, 211, 157, 127, 191)
VOICE_SWELL_SCALE = (157, 211, 173, 137, 100, 193, 149)


def movement_at(profile, voice, elapsed_ms, centre, depth):
    """Return wavetable position and gain multiplier for one voice."""
    if not depth:
        return centre, 1.0
    colour_ms = profile.colour_ms * VOICE_COLOUR_SCALE[voice] // 100
    swell_ms = profile.swell_ms * VOICE_SWELL_SCALE[voice] // 100
    turn = 2 * math.pi
    colour = math.sin(turn * ((elapsed_ms % colour_ms) / colour_ms + 0.17 * voice))
    swell = 0.5 + 0.5 * math.sin(turn * ((elapsed_ms % swell_ms) / swell_ms + 0.31 * voice + 0.18))
    position = max(0.0, min(1.0, centre + depth * profile.colour_depth * colour))
    gain = 1.0 - depth * profile.swell_depth * (1.0 - swell ** profile.swell_shape)
    return position, gain


class Patch:
    def __init__(self, name, description, dark, bright, attack_ms, decay_ms,
                 sustain, octaves, gains, echo_ms, feedback, morph,
                 motion_ms=0, reverb_mix=0, middle=(), chorus=0.0,
                 movement=DEFAULT_MOVEMENT, movement_amount=0,
                 arp_spectra=(), arp_shape=None, arp_gain=1.0, trim=1.0):
        self.name = name
        self.description = description
        self.attack_ms = attack_ms
        self.decay_ms = decay_ms
        self.sustain = sustain
        self.octaves = octaves
        self.gains = gains
        self.echo_ms = echo_ms
        self.feedback = feedback
        self.morph = morph
        self.motion_ms = motion_ms
        self.reverb_mix = reverb_mix
        self.chorus = chorus
        self.movement = movement
        self.movement_amount = movement_amount
        self.chord_spectra = (dark,) + middle + (bright,)
        self.arp_spectra = arp_spectra
        self.arp_shape = arp_shape
        self.arp_gain = arp_gain
        # Fixed compensation for quieter spectra and shorter envelopes.
        self.trim = trim

    def voice_gain(self, voice):
        return self.gains[voice] if voice < len(self.gains) else 0.065

    def table_position(self, colour, arp_voice):
        chord_count = len(self.chord_spectra)
        arp_count = len(self.arp_spectra)
        if not arp_count:
            return colour
        total_intervals = chord_count + arp_count - 1
        if arp_voice:
            return (chord_count + colour * (arp_count - 1)) / total_intervals
        return colour * (chord_count - 1) / total_intervals


def voiced_saw(centre, q, partials):
    """Keep the edge of a saw and emphasise a band above its fundamental."""
    return tuple((n, (0.28 + 1.4 / math.sqrt(1 + (q * (n / centre - centre / n)) ** 2)) / n)
                 for n in range(1, partials + 1))


def pulse_wave(width, partials):
    # A centred pulse has cosine partials. Omit DC at every pulse width.
    spectrum = []
    for n in range(1, partials + 1):
        weight = math.sin(math.pi * n * width) / n
        if abs(weight) > 1e-8:
            spectrum.append((n, 0.0, weight))
    return tuple(spectrum)


def jump_spectrum(jumps, partials):
    """Fourier partials from the positions and heights of a waveform's jumps."""
    coefficients = []
    for n in range(1, partials + 1):
        sine = cosine = 0.0
        for phase, height in jumps:
            angle = 2 * math.pi * n * phase
            sine += height * math.cos(angle)
            cosine -= height * math.sin(angle)
        coefficients.append((n, sine / (math.pi * n), cosine / (math.pi * n)))
    return tuple(coefficients)


def sync_saw(ratio, partials):
    # A saw that runs at a fixed ratio and resets at each master cycle.
    resets = math.ceil(ratio) - 1
    jumps = [(0.0, -2 * (ratio - resets))]
    jumps.extend((k / ratio, -2.0) for k in range(1, resets + 1))
    return jump_spectrum(jumps, partials)


def stepped_wave(levels, partials):
    return jump_spectrum(tuple((i / len(levels), value - levels[i - 1])
                               for i, value in enumerate(levels)), partials)


# Each spectrum contains (harmonic number, amplitude) pairs.
# Octave offsets and gains describe the base three voices.
PATCHES = (
    Patch('Undertow', 'Low voices brighten at different speeds, like waves in deep water.',
          ((1, 1.0), (2, 0.08)),
          ((1, 0.65), (2, 0.39), (3, 0.28), (5, 0.21)),
          attack_ms=2300, decay_ms=5200, sustain=0.86,
          octaves=(-1, 0, 0), gains=(0.16, 0.115, 0.10),
          echo_ms=520, feedback=0.46, morph=0.49, reverb_mix=36, chorus=0.25,
          middle=(((1, 0.91), (2, 0.34), (4, -0.12)),
                  ((1, 0.78), (2, 0.50), (3, 0.19), (5, -0.10))),
          movement=Movement(14900, 0.45, 11400, 0.30), movement_amount=85),
    Patch('Folded Air', 'Soft reed vowels trade places as the individual notes breathe.',
          ((1, 0.79), (2, 0.12), (3, 0.13)),
          ((1, 0.59), (4, 0.15), (5, 0.36), (6, -0.25), (7, 0.20)),
          attack_ms=1400, decay_ms=4200, sustain=0.79, trim=1.4,
          octaves=(0, 0, 1), gains=(0.13, 0.12, 0.095),
          echo_ms=335, feedback=0.43, morph=0.50, reverb_mix=29, chorus=0.22,
          middle=(((1, 0.66), (2, 0.11), (3, 0.55), (4, 0.13)),
                  ((1, 0.59), (3, 0.12), (4, 0.53), (5, -0.17))),
          movement=Movement(6900, 0.49, 5100, 0.49, 2), movement_amount=90),
    Patch('Chalk Strings', 'Plucked upper harmonics soften into a slowly swelling chord.',
          ((1, 0.85), (2, 0.46), (3, 0.33), (5, -0.23), (7, 0.19), (8, 0.13)),
          ((1, 1.0), (2, 0.12), (4, 0.08)),
          attack_ms=38, decay_ms=1500, sustain=0.48, trim=1.6,
          octaves=(0, 1, 0), gains=(0.14, 0.11, 0.10),
          echo_ms=405, feedback=0.52, morph=0.70, motion_ms=470, reverb_mix=25,
          middle=(((1, 0.89), (2, 0.33), (3, -0.24), (6, 0.16)),),
          movement=Movement(8200, 0.33, 4700, 0.34, 3), movement_amount=75),
    Patch('Rain Lanterns', 'Quiet bell tones rise at different moments inside the chord.',
          ((1, 0.79), (2, 0.19)),
          ((1, 0.61), (3, 0.25), (5, 0.41), (8, -0.22), (9, 0.15)),
          attack_ms=220, decay_ms=2200, sustain=0.67, trim=1.8,
          octaves=(0, 1, 1), gains=(0.16, 0.125, 0.12),
          echo_ms=590, feedback=0.49, morph=0.55, reverb_mix=38, chorus=0.14,
          middle=(((1, 0.79), (2, -0.20), (4, 0.42), (7, 0.16)),
                  ((1, 0.67), (3, 0.26), (6, 0.30), (8, 0.11))),
          movement=Movement(13100, 0.42, 3700, 0.70, 6), movement_amount=96),
    Patch('Rust Sweep', 'Raspy saw chords sweep from a low growl to a sharp mid-band bite.',
          voiced_saw(2.1, 0.95, 14), voiced_saw(7.5, 2.45, 14),
          attack_ms=32, decay_ms=1800, sustain=0.81,
          octaves=(-1, 0, 0), gains=(0.21, 0.16, 0.145, 0.10),
          echo_ms=280, feedback=0.31, morph=0.50, reverb_mix=12, chorus=0.40,
          middle=(voiced_saw(4.3, 1.7, 14),),
          movement=Movement(4300, 0.49, 4100, 0.32, 2), movement_amount=88,
          arp_spectra=(voiced_saw(3.2, 1.35, 10),), arp_shape=(8, 120), arp_gain=1.16),
    Patch('Switchyard', 'Hollow pulse chords with short square-wave blips on the arp.',
          pulse_wave(0.5, 13), pulse_wave(0.29, 13),
          attack_ms=21, decay_ms=550, sustain=0.73,
          octaves=(-1, 0, 0), gains=(0.18, 0.15, 0.13, 0.09),
          echo_ms=188, feedback=0.35, morph=0.65, reverb_mix=9,
          movement=Movement(2300, 0.40, 1740, 0.27, 2), movement_amount=80,
          arp_spectra=(pulse_wave(0.5, 11),), arp_shape=(4, 45), arp_gain=1.5),
    Patch('Fault Line', 'Hard-sync saws tear through the chord as Tone moves.',
          sync_saw(1.34, 15), sync_saw(4.42, 15),
          attack_ms=17, decay_ms=920, sustain=0.71, trim=1.15,
          octaves=(0, 0, -1), gains=(0.19, 0.155, 0.14, 0.095),
          echo_ms=360, feedback=0.34, morph=0.52, reverb_mix=14, chorus=0.51,
          middle=(sync_saw(2.7, 15),), motion_ms=155,
          movement=Movement(1800, 0.47, 2470, 0.43, 3), movement_amount=88,
          arp_spectra=(sync_saw(2.21, 11),), arp_shape=(5, 85), arp_gain=1.28),
    Patch('Relay Garden', 'Stepped waves flicker around a low chord and brittle arp ticks.',
          stepped_wave((0.2, 0.9, 0.2, 0.55, -0.75, -0.32, -0.92, 0.1), 14),
          stepped_wave((0.83, -0.28, 1.0, 0.29, -0.88, 0.30, -0.64, -0.32), 14),
          attack_ms=12, decay_ms=410, sustain=0.67, trim=1.15,
          octaves=(-1, 1, 0), gains=(0.193, 0.14, 0.135, 0.09),
          echo_ms=238, feedback=0.41, morph=0.48, reverb_mix=8,
          movement=Movement(1130, 0.50, 820, 0.72, 4), movement_amount=94,
          arp_spectra=(pulse_wave(0.17, 15),
                       stepped_wave((0.92, 0.2, -0.7, -0.25, 0.0, -0.15), 13)),
          arp_shape=(3, 34), arp_gain=1.48),
)


SINE_CYCLE = None


def waveform_group(spectra, match_peak=False):
    # Use one gain per family so morphing preserves the balance of its spectra.
    gain = 16000 / max(sum(sum(abs(weight) for weight in partial[1:]) for partial in band)
                       for band in spectra)
    frames = []
    peak = 0
    for band in spectra:
        frame = bytearray(512)
        sine = tuple((partial[0], partial[1]) for partial in band if partial[1])
        cosine = tuple((partial[0], partial[2]) for partial in band if len(partial) == 3 and partial[2])
        # Sine is odd and cosine is even, so both halves can share these sums.
        for index in range(129) if cosine else range(1, 128):
            odd = even = 0.0
            for harmonic, amplitude in sine:
                odd += amplitude * SINE_CYCLE[(harmonic * index) & 255]
            for harmonic, amplitude in cosine:
                even += amplitude * SINE_CYCLE[(harmonic * index + 64) & 255]
            value = int((even + odd) * gain)
            frame[index * 2] = value & 255
            frame[index * 2 + 1] = (value >> 8) & 255
            peak = max(peak, abs(value))
            if 0 < index < 128:
                reflected = (256 - index) * 2
                opposite = int((even - odd) * gain)
                frame[reflected] = opposite & 255
                frame[reflected + 1] = (opposite >> 8) & 255
                peak = max(peak, abs(opposite))
        frames.append(frame)
    if match_peak and peak:
        # Phase cancellation can leave complex shapes much quieter than their
        # peak bound. Match the rendered families with ample mixer headroom.
        scale = 12300 / peak
        for frame in frames:
            for i in range(0, len(frame), 2):
                pcm = frame[i] | (frame[i + 1] << 8)
                pcm = int((pcm - 65536 if pcm >= 32768 else pcm) * scale)
                frame[i] = pcm & 255
                frame[i + 1] = (pcm >> 8) & 255
    return frames


def wavetable_frames(patch):
    """Build the oscillator's chord and arp morph frames as PCM16 LE."""
    global SINE_CYCLE
    if SINE_CYCLE is None:
        cycle = array('f')
        for index in range(256):
            cycle.append(math.sin(index * math.pi / 128))
        SINE_CYCLE = cycle
    frames = waveform_group(patch.chord_spectra, bool(patch.arp_spectra))
    if patch.arp_spectra:
        frames.extend(waveform_group(patch.arp_spectra, True))
    return frames


# Performance controls

OFF, TONE, ECHO_TIME, SAMPLE_RATE, ECHO_FEEDBACK, REVERB_MIX, FILTER_CUTOFF, \
    NOTCH_SWEEP, CHORUS, PAN, MIC_MIX, REVERB_TAIL, TIMBRE_MOTION, ARP_BALANCE = range(14)

CONTROL_TARGETS = (
    ('Off', 'Leave this performance control unassigned.'),
    ('Tone', 'Set the colour around which the synth can move.'),
    ('Delay time', 'Change the interval between echo repeats.'),
    ('Sample speed', 'Slow the sample loop down or speed it up.'),
    ('Delay repeats', 'Change how long the echo repeats last.'),
    ('Reverb mix', 'Blend the dry source with the stereo wash.'),
    ('Filter cutoff', 'Move the low-pass cutoff. Paused while the LFO controls it.'),
    ('Notch sweep', 'Move a dip through the sound. Paused while the LFO controls it.'),
    ('Synth chorus', 'Blend in a gently detuned synth voice.'),
    ('Stereo pan', 'Move the output between left and right.'),
    ('Room mix', 'Change the room volume and how much mic signal feeds the reverb.'),
    ('Reverb tail', 'Set how long each sound can ring in the wash.'),
    ('Timbre motion', 'Adjust how far each synth voice swells and changes colour.'),
    ('Arp / chord balance', 'Blend the arp and held chord in Drone + arp or Soundwriter.'),
)

# These keys are saved as explicit overrides. Missing values follow the timbre.
EFFECT_VALUES = (
    ('arp_balance', 'Arp / chord balance', 'At 50 / 50 both play at full level. Move left to fade the arp or right to fade the chord.', 0, 100),
    ('tone', 'Tone', 'Set the synth colour. Set Timbre motion to 0% to keep it steady.', 0, 100),
    ('timbre_motion', 'Timbre motion', 'Set how much individual synth notes swell and change colour.', 0, 100),
    ('delay_ms', 'Delay time', 'Set the gap between repeats in milliseconds.', 70, 740),
    ('delay_feedback', 'Delay repeats', 'Raise for more repeats. At 0% the echo is off.', 0, 75),
    ('reverb_mix', 'Reverb mix', '0% is dry. 100% plays just the wet reverb.', 0, 100),
    ('reverb_tail', 'Reverb tail', 'Set how long the wash can linger after a sound ends.', 30, 500),
    ('filter_cutoff', 'Low-pass cutoff', 'Lower to soften the treble. At 100% the low-pass is off.', 0, 100),
    ('notch_sweep', 'Notch position', 'Move a narrow dip from low to high. At 0% the notch is off.', 0, 100),
    ('chorus', 'Synth chorus', 'Set the strength of the detuned synth voice.', 0, 100),
    ('pan', 'Stereo pan', 'Set the balance from left (-100) to right (+100).', -100, 100),
    ('sample_speed', 'Sample speed', 'Set the loop speed. 100% plays at original speed.', 50, 150),
)
EFFECT_STEPS = {'arp_balance': 5, 'synth_level': 5, 'sample_level': 5,
                'tone': 2, 'timbre_motion': 5, 'delay_ms': 10, 'delay_feedback': 1,
                'reverb_mix': 1, 'reverb_tail': 10, 'filter_cutoff': 2, 'notch_sweep': 2,
                'chorus': 2, 'pan': 5, 'sample_speed': 2}
EFFECT_BY_TARGET = {TONE: 'tone', ECHO_TIME: 'delay_ms', ECHO_FEEDBACK: 'delay_feedback',
                    REVERB_MIX: 'reverb_mix', FILTER_CUTOFF: 'filter_cutoff',
                    NOTCH_SWEEP: 'notch_sweep', CHORUS: 'chorus', PAN: 'pan',
                    SAMPLE_RATE: 'sample_speed', REVERB_TAIL: 'reverb_tail',
                    TIMBRE_MOTION: 'timbre_motion', ARP_BALANCE: 'arp_balance'}
EFFECT_BOUNDS = {key: (low, high) for key, _, _, low, high in EFFECT_VALUES}
FILTER_LFO_MASKS = {'filter_cutoff': 1, 'notch_sweep': 2}


def effect_value(s, key):
    overrides = s.get('effects')
    if overrides and key in overrides:
        return overrides[key]
    patch = PATCHES[s['patch']]
    if key == 'arp_balance':
        return 50
    if key == 'tone':
        return round(patch.morph * 100)
    if key == 'timbre_motion':
        return patch.movement_amount
    if key == 'delay_ms':
        return patch.echo_ms
    if key == 'delay_feedback':
        return round(patch.feedback * 100)
    if key == 'reverb_mix':
        return patch.reverb_mix
    if key == 'reverb_tail':
        return 185
    if key == 'chorus':
        return round(patch.chorus * 100)
    return 100 if key in ('sample_speed', 'filter_cutoff') else 0


# Harmony and presets

SCALES = ((0, 2, 4, 5, 7, 9, 11), (0, 2, 3, 5, 7, 8, 10), (0, 2, 3, 5, 7, 9, 10))
KEYS = ('C', 'Db', 'D', 'Eb', 'E', 'F', 'Gb', 'G', 'Ab', 'A', 'Bb', 'B')
MODE_DRONE_ARP, MODE_DRONE, MODE_ARP, MODE_SAMPLE, MODE_MIC, MODE_WRITER = range(6)
LAYERED_MODES = (MODE_DRONE_ARP, MODE_WRITER)
DRONE_MODES = (MODE_DRONE,) + LAYERED_MODES
ARP_MODES = (MODE_ARP, MODE_DRONE_ARP)
PRESET_VERSION = 4
GLIDE_TIMES = (0, 50, 100, 150, 200, 250, 350, 500, 750, 1000, 1250, 1500,
               2000, 2500, 3000, 4000, 5000, 6000, 8000, 10000, 12000, 16000, 20000)
GLIDE_MAX_MS = GLIDE_TIMES[-1]
MAX_VOICES = 4
MAX_CHORD_STEPS = 8

# Saved quality indices are stable. The first two build their intervals from the
# selected scale, so older degree-only presets keep their diatonic triads.
QUALITY_SPECS = (
    ('Scale triad', None),
    ('Scale seventh', None),
    ('Major', (0, 4, 7)),
    ('Minor', (0, 3, 7)),
    ('Diminished', (0, 3, 6)),
    ('Augmented', (0, 4, 8)),
    ('Maj7', (0, 4, 7, 11)),
    ('Min7', (0, 3, 7, 10)),
    ('Dom7', (0, 4, 7, 10)),
    ('Half-dim7', (0, 3, 6, 10)),
    ('Dim7', (0, 3, 6, 9)),
    ('Min(maj7)', (0, 3, 7, 11)),
    ('Sus2', (0, 2, 7)),
    ('Sus4', (0, 5, 7)),
    ('Add9', (0, 4, 7, 14)),
)
CHORD_QUALITIES = tuple(name for name, _ in QUALITY_SPECS)

# Each step stores a scale degree and quality. Fixed qualities can borrow notes
# outside the selected scale. Degrees transpose with the root and scale.
PROGRESSIONS = (
    ('Still', ((0, 0),)),
    ('Drifting', ((0, 0), (5, 0), (3, 0), (4, 0))),
    ('Velvet', ((0, 6), (5, 7), (1, 7), (4, 8))),
    ('Blue Hour', ((0, 7), (3, 7), (1, 9), (4, 8))),
    ('Glass Spiral', ((0, 14), (2, 5), (5, 7), (6, 10), (0, 6))),
    ('After Rain', ((0, 6), (1, 8), (4, 13), (4, 8))),
    ('Low Tide', ((0, 11), (5, 6), (3, 7), (6, 10), (4, 5))),
)

ARP_PATTERNS = ('Up', 'Down', 'Pendulum', 'Random')
ARP_RATES = (125, 200, 300, 450, 650, 900)
LFO_CHORD_QUARTERS = (1, 2, 4, 8, 16, 32)

DEFAULT = dict(preset_version=PRESET_VERSION, mode=MODE_DRONE_ARP, patch=0, root=0, scale=1, seconds=8, voicing=0,
               glide_ms=0, level=10, mic_gain=30, mic_mix=58, mic_resonance=35, mic_agc=0, mic_noise=0,
               lfo_enabled=0, lfo_target=1, lfo_sync=0, lfo_period=120, lfo_chords=2, lfo_depth=45,
               layer_sample=0, synth_level=100, sample_level=100,
               raw_rate=24000, raw_ch=1, progression=[0, 5, 3, 4],
               arp_pattern=0, arp_rate=2, arp_octaves=1,
               map_x=1, map_y=2, map_slider=REVERB_MIX)
MODEL_LIMITS = dict(mode=(MODE_DRONE_ARP, MODE_WRITER), patch=(0, len(PATCHES) - 1),
                    root=(0, 11), scale=(0, len(SCALES) - 1), seconds=(2, 60),
                    voicing=(0, 2), glide_ms=(0, GLIDE_MAX_MS), level=(1, 100),
                    mic_gain=(0, 47), mic_mix=(0, 100), mic_resonance=(0, 100), mic_agc=(0, 1), mic_noise=(0, 3),
                    lfo_enabled=(0, 1), lfo_target=(1, 3), lfo_sync=(0, 1), lfo_period=(5, 300),
                    lfo_chords=(0, len(LFO_CHORD_QUARTERS) - 1), lfo_depth=(0, 100),
                    raw_rate=(8000, 48000), raw_ch=(1, 2), layer_sample=(0, 1),
                    synth_level=(0, 100), sample_level=(0, 100),
                    arp_pattern=(0, len(ARP_PATTERNS) - 1),
                    arp_rate=(0, len(ARP_RATES) - 1), arp_octaves=(1, 3))
for mapping in ('map_x', 'map_y', 'map_slider'):
    MODEL_LIMITS[mapping] = (0, len(CONTROL_TARGETS) - 1)


def settings(data=None, stored=False):
    out = dict(DEFAULT)
    out['progression'] = list(DEFAULT['progression'])
    raw_qualities = None
    if isinstance(data, dict):
        for key, (low, high) in MODEL_LIMITS.items():
            value = data.get(key)
            if isinstance(value, int):
                out[key] = max(low, min(high, value))
        if not isinstance(data.get('lfo_enabled'), int):
            # Older presets used target 0 to switch the sweep off.
            target = data.get('lfo_target')
            out['lfo_enabled'] = int(isinstance(target, int) and target > 0)
        if stored:
            version = data.get('preset_version')
            if version != PRESET_VERSION:
                # Old presets can auto-start at 100% with the much quieter mix.
                # Leave the SD file untouched until the user saves a new level.
                out['level'] = min(out['level'], 5)
            if version not in (3, PRESET_VERSION):
                old_modes = (MODE_DRONE, MODE_DRONE_ARP, MODE_DRONE_ARP, MODE_SAMPLE,
                             MODE_MIC, MODE_ARP, MODE_DRONE_ARP)
                old_mode = data.get('mode')
                out['mode'] = old_modes[old_mode] if type(old_mode) is int and 0 <= old_mode < len(old_modes) else MODE_DRONE_ARP
            if version not in (2, 3, PRESET_VERSION):
                # The original four timbres occupied indices 12 through 15 in v0.10.
                old_patch = data.get('patch')
                out['patch'] = old_patch - 12 if type(old_patch) is int and 12 <= old_patch <= 15 else 0
                if 'mic_resonance' not in data and data.get('live_tune') == 0:
                    out['mic_resonance'] = 0
        degrees = data.get('progression')
        if (isinstance(degrees, list) and 1 <= len(degrees) <= MAX_CHORD_STEPS
                and all(isinstance(degree, int) and 0 <= degree <= 6 for degree in degrees)):
            out['progression'] = degrees[:]
            raw_qualities = data.get('qualities')
    qualities = [0] * len(out['progression'])
    if isinstance(raw_qualities, list):
        for index, value in enumerate(raw_qualities[:len(qualities)]):
            if isinstance(value, int) and 0 <= value < len(CHORD_QUALITIES):
                qualities[index] = value
    out['qualities'] = qualities
    out['effects'] = {}
    saved_effects = data.get('effects') if isinstance(data, dict) else None
    if isinstance(saved_effects, dict):
        for key, (low, high) in EFFECT_BOUNDS.items():
            value = saved_effects.get(key)
            if isinstance(value, int):
                out['effects'][key] = max(low, min(high, value))
    # Earlier presets stored bypass independently of the mix.
    if isinstance(data, dict) and data.get('reverb_mode', data.get('plate_mode')) == 1:
        out['effects']['reverb_mix'] = 0
    return out


def filter_lfo_targets(s):
    return s['lfo_target'] if s['lfo_enabled'] else 0


def select_progression(s, index):
    steps = PROGRESSIONS[index][1]
    s['progression'] = [degree for degree, _ in steps]
    s['qualities'] = [quality for _, quality in steps]


def progression_index(s):
    steps = tuple(zip(s['progression'], s['qualities']))
    for index, (_, preset) in enumerate(PROGRESSIONS):
        if preset == steps:
            return index
    return None


def chord(s, step):
    scale = SCALES[s['scale']]
    index = step % len(s['progression'])
    degree = s['progression'][index]
    qualities = s.get('qualities', ())
    quality = qualities[index] if index < len(qualities) else 0
    root_note = 48 + s['root']
    if quality < 2:
        scale_steps = range(degree, degree + 2 * (3 + quality), 2)
        notes = [root_note + scale[d % 7] + 12 * (d // 7) for d in scale_steps]
    else:
        notes = [root_note + scale[degree] + interval for interval in QUALITY_SPECS[quality][1]]
    for voice in range(s['voicing']):
        notes[voice] += 12
    return notes


def arp_pitches(s, notes):
    # Sorted pitches keep an open or extended voicing ascending across octaves.
    pitches = set()
    for octave in range(s['arp_octaves']):
        for note in notes:
            pitches.add(note + 12 * octave)
    return sorted(pitches)


def arp_note(s, notes, index, pitches=None):
    if pitches is None:
        pitches = arp_pitches(s, notes)
    count = len(pitches)
    pattern = s['arp_pattern']
    if pattern == 1:
        index = count - 1 - index % count
    elif pattern == 2 and count > 1:
        cycle = 2 * (count - 1)
        index %= cycle
        if index >= count:
            index = cycle - index
    elif pattern == 3:
        index = random.randrange(count)
    return pitches[index % count]


# SD sample loading

MAX_BYTES = 96000  # <= 48000 mono frames; below sampler's 65535-frame limit
ROOT = '/sd/soundscape/samples'


def _pcm16(data, i):
    sample = data[i] | (data[i + 1] << 8)
    return sample - 65536 if sample >= 32768 else sample


def smooth_loop_edges(data, channels):
    """Soften an abrupt wrap in an owned PCM16 LE clip before native playback."""
    stride = channels * 2
    frames = len(data) // stride
    # At 24 kHz this affects at most 2 ms at either end, once per new clip.
    # Leave very short clips alone and preserve at least 3/4 of longer ones.
    width = min(48, frames // 8)
    if width < 2:
        return
    for offset in range(0, stride, 2):
        end = len(data) - stride + offset
        first = _pcm16(data, offset)
        last = _pcm16(data, end)
        nearby = max(abs(_pcm16(data, offset + stride) - first),
                     abs(last - _pcm16(data, end - stride)))
        if abs(last - first) <= nearby + nearby // 4 + 64:
            continue
        # Blend towards a common endpoint. Interpolation stays inside PCM16
        # even on a hard-panned stereo clip or a full-scale bipolar cut.
        joint = (first + last) // 2
        denominator = width - 1
        for i, step in ((offset, stride), (end, -stride)):
            for frame in range(denominator):
                sample = joint + (_pcm16(data, i) - joint) * frame // denominator
                data[i] = sample & 255
                data[i + 1] = (sample >> 8) & 255
                i += step


def browse():
    result = []
    # Bounded entries and no recursion: use a dedicated sample directory.
    for entry in os.ilistdir(ROOT):
        name = entry[0]
        if entry[1] & 0x8000 and name.lower().endswith(('.wav', '.pcm')):
            result.append(name)
            if len(result) == 64:
                break
    return sorted(result)

READ_BYTES = 8192


def _clip_steps(f, path, rate, channels):
    f.seek(0, 2)
    total = f.tell()
    f.seek(0)
    start, size = 0, total
    if path.lower().endswith('.wav'):
        header = f.read(12)
        if len(header) != 12 or header[:4] != b'RIFF' or header[8:] != b'WAVE':
            raise ValueError('Invalid WAV header')
        end = min(total, struct.unpack_from('<I', header, 4)[0] + 8)
        fmt = data_chunk = None
        for index in range(128):
            if f.tell() + 8 > end:
                break
            header = f.read(8)
            if len(header) != 8:
                raise ValueError('Truncated WAV chunk')
            length = struct.unpack_from('<I', header, 4)[0]
            pos = f.tell()
            if pos + length > end:
                raise ValueError('Truncated WAV chunk')
            if header[:4] == b'fmt ':
                if length < 16:
                    raise ValueError('Invalid WAV format')
                fields = f.read(16)
                if len(fields) != 16:
                    raise ValueError('Invalid WAV format')
                fmt = struct.unpack('<HHIIHH', fields)
            elif header[:4] == b'data':
                data_chunk = (pos, length)
            f.seek(pos + length + (length & 1))
            if index % 4 == 3:
                yield None
        if fmt is None or data_chunk is None:
            raise ValueError('Missing WAV chunks')
        encoding, channels, rate, byte_rate, align, bits = fmt
        if (encoding != 1 or bits != 16 or channels not in (1, 2)
                or align != channels * 2 or byte_rate != rate * align):
            raise ValueError('Use signed 16-bit PCM WAV')
        start, size = data_chunk
    if rate != 24000 or channels not in (1, 2):
        raise ValueError('Use 24000 Hz mono/stereo PCM16 LE')
    frame = channels * 2
    if size < frame or size % frame:
        raise ValueError('Incomplete PCM frame')
    length = min(size, MAX_BYTES)
    f.seek(start)
    data = bytearray(length)
    view = memoryview(data)
    for pos in range(0, length, READ_BYTES):
        stop = min(pos + READ_BYTES, length)
        if f.readinto(view[pos:stop]) != stop - pos:
            raise ValueError('Short sample read')
        if stop < length:
            yield None
    yield data, channels


class ClipReader:
    """Read at most one PCM block or four WAV chunk headers per step."""
    def __init__(self, path, raw_rate=24000, raw_ch=1):
        self.file = open(path, 'rb')
        try:
            self.steps = _clip_steps(self.file, path, raw_rate, raw_ch)
        except Exception:
            self.file.close()
            raise

    def close(self):
        # Explicit ownership also releases a partly filled clip on cancellation.
        f = self.file
        self.steps = self.file = None
        if f is not None:
            f.close()

    def step(self):
        try:
            result = next(self.steps)
        except Exception:
            self.close()
            raise
        if result is not None:
            self.close()
        return result


# Microphone input

RATE = 24000
BLOCK = 768  # 32 ms per RX half
SLOTS = 4


def mic_block_peak(block):
    """Approximate PCM16 level without scanning every sample."""
    peak = 0
    for i in range(0, len(block), 62):
        sample = block[i] | (block[i + 1] << 8)
        magnitude = 65536 - sample if sample >= 32768 else sample
        if magnitude > peak:
            peak = magnitude
    return peak


class LiveInput:
    def __init__(self):
        self.inputs = tuple(bytearray(BLOCK * 2) for _ in range(2))
        self.blocks = tuple(bytearray(BLOCK * 2) for _ in range(SLOTS))
        self.views = tuple(memoryview(block) for block in self.blocks)
        self.pending = [0] * SLOTS
        self.session = 0
        self.running = False
        self.callback_error = None
        self.peak = 0
        self.discontinuous = False
        self.last_index = -1
        self.overrun = False

    def completed(self, index):
        if not self.running or index not in (0, 1):
            return
        slot = self.write_slot
        gap = index == self.last_index or self.overrun
        self.last_index = index
        if self.pending[slot]:
            self.overrun = True
            return
        # The driver owns the RX half again after the next completion.
        self.views[slot][:] = self.inputs[index]
        self.pending[slot] = 2 if gap else 1
        self.write_slot = (slot + 1) % SLOTS
        self.overrun = False

    def prepare(self):
        self.running = False
        self.callback_error = None
        self.read_slot = self.write_slot = self.delivered = 0
        self.peak = 0
        self.discontinuous = self.overrun = False
        self.last_index = -1
        for slot in range(SLOTS):
            self.pending[slot] = 0
        self.session += 1
        session = self.session

        def callback(index):
            if self.session != session or not self.running:
                return
            try:
                self.completed(index)
            except Exception as exc:
                self.callback_error = exc
                self.running = False

        self.callback = callback
        audio.stream_setup(1, RATE, 1, 0x7FFFFFFF, callback)
        for index, buf in enumerate(self.inputs):
            audio.stream_setdata(1, index, buf)

    def start(self):
        self.running = True
        audio.stream_record(True)

    def stop(self):
        self.running = False
        self.callback_error = None
        self.peak = 0

    def restart(self):
        self.running = False
        audio.stream_record(False)
        if audio.stream_record():
            raise RuntimeError('Mic stream did not stop')
        self.stop()
        self.prepare()
        self.start()
        if not audio.stream_record():
            raise RuntimeError('Mic stream did not restart')

    def peek(self):
        slot = self.read_slot
        if not self.running or not self.pending[slot]:
            return b''
        skipped = False
        for _ in range(SLOTS - 1):
            following = (slot + 1) % SLOTS
            if not self.pending[following]:
                break
            self.read_slot = following
            self.pending[slot] = 0
            slot = following
            skipped = True
        self.discontinuous = skipped or self.pending[slot] == 2
        return self.blocks[slot]

    def consume(self):
        slot = self.read_slot
        self.peak = mic_block_peak(self.blocks[slot])
        self.delivered += 1
        self.read_slot = (slot + 1) % SLOTS
        self.pending[slot] = 0


# Stereo playback

PCM_SLOT_GUARD = 256
PCM_MAX_SERVICE = 4
PCM_EMPTY = b''
PCM_MILLISECONDS = RATE // 1000
DSP_PITCH, DSP_VOLUME, DSP_MORPH, DSP_ADSR, DSP_MOTION, DSP_ON, DSP_OFF, DSP_STOP, DSP_RENOTE = range(9)
DSP_MIX, DSP_TAIL, DSP_FILTER, DSP_ACTIVE, DSP_SAMPLE, DSP_MIC, DSP_RESONANCE, DSP_MIC_NOISE, DSP_MIC_WET_ONLY = range(9)


def load_dsp():
    mpy = getattr(sys.implementation, '_mpy', 0)
    if (mpy & 255, (mpy >> 8) & 3, (mpy >> 10) & 15) != (6, 3, 10):
        raise RuntimeError('Soundscape requires ESP32-S3 MicroPython MPY 6.3')
    try:
        import soundscape_dsp
    except ImportError:
        raise RuntimeError('Install soundscape_dsp.mpy in /sd/lib')
    if getattr(soundscape_dsp, 'API_VERSION', None) != 6:
        raise RuntimeError('Update soundscape_dsp.mpy in /sd/lib')
    return soundscape_dsp


class PCMVoices:
    def __init__(self, module, state, count):
        self.module, self.state, self.count = module, state, count

    def command(self, slot, kind, frames=0, tick=0, a=0, b=0, c=0):
        self.module.voice(self.state, slot, kind, frames, tick, a, b, c)

    def set_wavetable(self, frames):
        for row, frame in enumerate(frames):
            self.module.table(self.state, row, frame, len(frames))

    def pitch(self, slot, ratio, milliseconds=0, tick=0):
        self.command(slot, DSP_PITCH, milliseconds * PCM_MILLISECONDS, tick, ratio * 440)

    def volume(self, slot, gain, milliseconds=0):
        self.command(slot, DSP_VOLUME, milliseconds * PCM_MILLISECONDS, a=gain)

    def morph(self, slot, value, milliseconds):
        self.command(slot, DSP_MORPH, milliseconds * PCM_MILLISECONDS, a=value)

    def motion(self, slot, milliseconds):
        self.command(slot, DSP_MOTION, milliseconds * PCM_MILLISECONDS)

    def set_adsr(self, slot, attack, decay, sustain, release, tick=0):
        self.command(slot, DSP_ADSR, attack * PCM_MILLISECONDS, tick,
                     decay * PCM_MILLISECONDS, sustain, release * PCM_MILLISECONDS)

    def note_on(self, slot, tick=0):
        self.command(slot, DSP_ON, tick=tick)

    def renote(self, slot, hz, milliseconds):
        self.command(slot, DSP_RENOTE, milliseconds * PCM_MILLISECONDS, a=hz)

    def note_off(self, slot):
        self.command(slot, DSP_OFF)

    def stop(self, slot, milliseconds=0):
        self.command(slot, DSP_STOP, milliseconds * PCM_MILLISECONDS)

    def stop_all(self):
        for slot in range(self.count):
            self.stop(slot)


class PCMClip:
    def __init__(self, graph):
        self.graph = graph
        self.data, self.channels = PCM_EMPTY, 1
        self.playing = False
        self.level = 1.0

    def set_sample(self, data, channels):
        self.stop_all()
        self.data, self.channels = data, channels

    def play(self):
        self.graph.control(DSP_SAMPLE, DSP_ON, self.level)
        self.playing = True

    def set_level(self, percent):
        self.level = percent / 100
        if self.playing:
            self.graph.control(DSP_SAMPLE, DSP_VOLUME, self.level, milliseconds=90)

    def speed(self, value, milliseconds=0):
        self.graph.control(DSP_SAMPLE, DSP_PITCH, value, milliseconds=milliseconds)

    def stop_all(self):
        self.graph.control(DSP_SAMPLE, DSP_STOP)
        self.playing = False


class PCMFilter:
    def __init__(self, graph, slot):
        self.graph, self.slot = graph, slot

    def set_params(self, hz, q, milliseconds=0):
        self.graph.control(DSP_FILTER, self.slot, hz, q, milliseconds)

    def active(self, flag):
        self.graph.control(DSP_ACTIVE, self.slot, int(flag))


class PCMGraph:
    def __init__(self, bus, voices, module):
        self.module = module
        self.state = bytearray(module.state_bytes())
        module.init(self.state)
        self.w = PCMVoices(module, self.state, voices)
        self.clip = PCMClip(self)
        self.bus = bus
        self.sampler = None
        # Keep six stereo blocks alive until the sampler releases them.
        self.buffers = tuple(bytearray(BLOCK * 4) for _ in range(6))
        self.busy_until = [0] * len(self.buffers)
        self.next_tick = self.next_slot = self.last_tick = 0
        self.changed_at = None

    def control(self, command, slot=0, value=0, q=0, milliseconds=0):
        self.module.control(self.state, command, slot, value, q,
                            milliseconds * PCM_MILLISECONDS)

    def tune(self, notes):
        self.module.tune(self.state, *notes)

    def start(self):
        if self.sampler is not None or getattr(self.module, '_playback_owner', None) is not None:
            raise RuntimeError('Audio buffers still attached. Restart the Deck.')
        self.module.reset(self.state)
        self.sampler = audio.sampler(len(self.buffers))
        self.module._playback_owner = self
        self.sampler.__enter__()
        for index, buffer in enumerate(self.buffers):
            self.sampler.set_sample(index, buffer, 2)
            self.sampler.volume(index, 1.0)
            self.busy_until[index] = 0
        self.bus.add(self.sampler)
        self.next_tick = self.next_slot = self.last_tick = 0
        self.changed_at = None

    def close(self):
        if self.sampler is not None:
            self.bus.clear()
            self.sampler.stop_all()
            self.sampler.__exit__(None, None, None)
            self.sampler = None
            self.module._playback_owner = None

    def event_clock(self, tick):
        return max(tick, self.next_tick - PCM_MILLISECONDS)

    def service(self, now, mic):
        tick = audio.get_current_tick()
        if tick < self.last_tick:
            raise RuntimeError('Audio clock reset. Output muted.')
        if self.changed_at is None or tick != self.last_tick:
            self.last_tick, self.changed_at = tick, now
        elif now - self.changed_at > 600:
            raise RuntimeError('Audio clock stalled. Output muted.')
        for _ in range(PCM_MAX_SERVICE):
            planned = self.next_tick
            if planned > tick + BLOCK:
                return
            slot = self.next_slot
            if tick < self.busy_until[slot] or self.sampler.is_playing(slot):
                if planned and tick > planned + BLOCK * 2:
                    raise RuntimeError('Audio buffers stalled. Output muted.')
                return

            start = max(planned, tick)
            source = mic.peek() if mic is not None else PCM_EMPTY
            if mic is not None and not source and planned > tick:
                # Leave room for fresh input while there is audio already queued.
                return
            gap = int(bool(source) and mic.discontinuous)
            self.module.render(self.state, self.buffers[slot], source, self.clip.data,
                               self.clip.channels, start, gap)

            after = audio.get_current_tick()
            if after < tick:
                raise RuntimeError('Audio clock reset. Output muted.')
            if start <= after:
                start = after
                execute_at = 0
            else:
                execute_at = start
            if execute_at:
                self.sampler.play(slot, False, execute_at)
            else:
                self.sampler.play(slot)
            self.next_tick = start + BLOCK
            self.busy_until[slot] = self.next_tick + PCM_SLOT_GUARD
            self.next_slot = (slot + 1) % len(self.buffers)
            if source:
                mic.consume()
            tick = after


# Audio engine

CHORUS_VOICE = MAX_VOICES
ARP_FIRST = CHORUS_VOICE + 1
OSCILLATORS = ARP_FIRST + 2
MIC_STALL_MS = 1200
MIC_RETRIES = 2
ARP_LEAD = RATE // 40       # Stock Chop leaves 600 frames for the native renderer.
ARP_HORIZON = RATE // 16    # At most one future onset, even at the fastest step.
BASE_HZ = 440
CHORD_ATTACK_MS = 150
CHORD_RELEASE_MS = 150
CHORD_PITCH_FADE_MS = 12
ANALOGUE_MUTE = 0x28
# TLV320AIC3204 page 1 registers 24/25. Values are attenuation in dB.
ANALOGUE_ATTENUATION = (0, 0.4, 0.9, 1.3, 1.8, 2.3, 2.9, 3.3, 3.9, 4.3, 4.8, 5.2, 5.8, 6.3, 6.6,
                        7.2, 7.8, 8.2, 8.5, 9.3, 9.7, 10.1, 10.6, 11.0, 11.5, 12.0, 12.6, 13.2, 13.8,
                        14.5, 15.3, 16.1, 17.0, 18.1, 19.2, 20.6, 22.1, 24.1, 26.6, 30.1)


def frequency(note):
    return 440 * 2 ** ((note - 69) / 12)


def analogue_room_code(gain):
    if gain <= 0:
        return ANALOGUE_MUTE
    # Keep at least 6 dB of headroom for the digital return in the codec mixer.
    attenuation = max(6.0, -20.0 * math.log10(gain))
    for code, db in enumerate(ANALOGUE_ATTENUATION):
        if db >= attenuation:
            return code
    return ANALOGUE_MUTE


class Engine:
    def __init__(self, core=None):
        self.output = self.speaker_route = self.mic = self.live = False
        self.resources = []
        self.core = core
        self.pcm = None
        self.layer_sample = False
        self.input = self.cc = None
        self.room_direct = False
        self.analogue_code = ANALOGUE_MUTE
        self.mic_gain = 30
        self.mic_agc = False
        self.mic_noise = 0
        self.mic_peak = 0
        self.mic_status = ''
        self.mic_retries = 0
        self.mic_mix = 0.58
        self.mic_resonance = 0.35
        self.resonant_notes = None
        self.level = 0.1
        self.pan = 0.0
        self.patch_index = 0
        self.table_index = None
        self.notes = [48, 51, 55]
        self.chorus = 0.0
        self.chorus_anchor = None
        self.mod_due = 0
        self.mod_clock = 0
        self.chorus_glide_until = 0
        self.chorus_playing = False
        self.chord_voices = 0
        self.drone_pitches = [None] * MAX_VOICES
        self.envelopes = [None] * OSCILLATORS
        self.play_mode = None
        self.lfo_target = 0
        self.lfo_period = 12000
        self.lfo_sync = False
        self.lfo_chord_quarters = 4
        self.lfo_depth = 0
        self.chord_start = 0
        self.chord_ms = 8000
        self.chord_phase_start = 0.0
        self.cutoff = 100
        self.notch = 0
        self.filter_states = [None, None]
        self.arp_due = self.arp_index = self.arp_slot = self.arp_last_tick = 0
        self.arp_cache = None
        self.arp_balance = 0.5
        self.arp_level = self.chord_level = self.synth_level = 1.0
        self.tone_state = None
        self.timbre_started = None
        self.echo_state = None
        self.echo_gain = 1.0
        self.sample_speed = None
        self.touch_due = self.touch_pending = 0
        self.touch_settings = None
        try:
            self.setup()
        except Exception:
            # Release any native contexts acquired before setup failed.
            try:
                self.close()
            except Exception:
                pass
            raise

    def setup(self):
        audio.power(False)
        audio.stream_play(False)
        audio.stream_record(False)
        bus = self.make(audio.router())
        self.pcm = PCMGraph(bus, OSCILLATORS, self.core if self.core is not None else load_dsp())
        self.w, self.s = self.pcm.w, self.pcm.clip
        # Prepare factory frames while audio is off, away from playback deadlines.
        self.wavetables = tuple(wavetable_frames(patch) for patch in PATCHES)
        self.echo_input = self.make(audio.mixer())
        self.echo_input.set_params(1.0, 0)
        self.echo = self.make(audio.echo(800))
        self.echo.set_type(audio.ECHO_STEREO)
        self.colour_filter = PCMFilter(self.pcm, 0)
        self.notch_filter = PCMFilter(self.pcm, 1)
        self.comp = self.make(audio.compressor())
        self.mix = self.make(audio.mixer())
        self.comp.set_params(1.2, 2.0)
        self.comp.active(True)
        self.mix.set_params(0, 0)
        self.master = self.make(audio.router())
        for module in (bus, self.echo_input, self.echo, self.comp, self.mix):
            self.master.add(module)

    def make(self, obj):
        obj.__enter__()
        try:
            self.resources.append(obj)
        except MemoryError:
            obj.__exit__(None, None, None)
            raise
        return obj

    def verify_route(self, speaker):
        direct = self.analogue_code != ANALOGUE_MUTE
        if direct and (speaker or not self.live):
            raise RuntimeError('Direct room requires live headphones')
        ic, address = self.cc.ic, self.cc.address
        route = b'\x08\x08' if speaker else b'\x00\x00'
        ic.writeto_mem(address, 0, b'\x01')
        try:
            if ic.readfrom_mem(address, 0x0E, 2) != route:
                raise RuntimeError('Speaker route check failed')
            code = bytes((self.analogue_code, self.analogue_code))
            if ic.readfrom_mem(address, 0x18, 2) != code:
                raise RuntimeError('Mic monitor gain check failed' if direct else 'Mic monitor mute check failed')
            if direct and ic.readfrom_mem(address, 0x0C, 2) != b'\x0a\x0a':
                raise RuntimeError('Direct headphone route check failed')
        finally:
            ic.writeto_mem(address, 0, b'\x00')

    def set_analogue_room(self, gain):
        code = analogue_room_code(gain * self.level)
        if code == self.analogue_code:
            return
        if code != ANALOGUE_MUTE:
            if not self.output or not self.live or self.speaker_route or not audio.stream_record():
                raise RuntimeError('Direct room requires live headphones')
            self.verify_route(False)
        self.cc.set_input_mixer(code)
        self.analogue_code = code
        self.verify_route(False)

    def set_room_direct(self, enabled):
        if self.output or self.live:
            return False
        self.pcm.control(DSP_MIC_WET_ONLY, value=int(enabled))
        self.room_direct = bool(enabled)
        return True

    def configure_route(self, speaker):
        for attempt in range(3):
            try:
                if self.cc is None:
                    self.cc = codec_config()
                self.cc.set_input_mixer(ANALOGUE_MUTE)
                self.analogue_code = ANALOGUE_MUTE
                self.cc.toggle_lo(speaker)
                self.verify_route(speaker)
                return
            except OSError as exc:
                if not exc.args or exc.args[0] != 19:
                    raise
                if attempt == 2:
                    raise RuntimeError('Codec unavailable (ENODEV). Audio off.')
                time.sleep_ms(20)

    def power_muted(self, speaker=False):
        audio.power(True)
        try:
            # Establish a muted headphone route first, then apply the rate.
            self.configure_route(False)
            if audio.stream_record():
                raise RuntimeError('RX did not stop')
            if audio.sample_rate() != RATE:
                audio.sample_rate(RATE)
            self.configure_route(speaker)
        except Exception:
            audio.power(False)
            self.mic = False
            raise

    def power_off(self):
        try:
            if self.analogue_code != ANALOGUE_MUTE and audio.power():
                self.cc.set_input_mixer(ANALOGUE_MUTE)
        except OSError:
            # Power off and release the stream even if the codec is unreachable.
            pass
        finally:
            audio.power(False)
            self.analogue_code = ANALOGUE_MUTE

    def quiet(self):
        self.output = self.speaker_route = self.mic = False
        self.power_off()
        self.stop_mic()
        self.mix.set_params(0, 0)
        self.stop_voices()
        self.timbre_started = None
        self.mic_peak = 0
        self.mic_status = ''
        self.touch_pending = self.touch_due = 0
        self.touch_settings = None
        self.pcm.close()

    def stop_mic(self):
        if not self.live:
            return
        try:
            self.set_monitor_levels(0, 0)
        except Exception:
            self.power_off()
            raise
        finally:
            self.input.stop()
            self.live = False
            self.resonant_notes = None
            audio.stream_record(False)
            audio.stream_setup(1, 0, 0, 0)

    def speakers(self, settings):
        # Retain an armed mic only when deliberately enabling headphone output.
        speaker = bool(settings.get('route', 0))
        armed = self.mic and not speaker
        self.quiet()
        try:
            self.apply_settings(settings, 0)
            self.pcm.start()
            self.power_muted(speaker)
            self.output = True
            self.speaker_route = speaker
            if armed:
                self.arm_mic()
            self.mix.set_params(self.level, self.pan, 500)
            self.sync_clip()
            self.play(settings, 0)
        except Exception:
            self.quiet()
            raise

    def setup_live(self):
        if self.input is None:
            self.input = LiveInput()

    def arm_mic(self):
        if self.speaker_route:
            raise RuntimeError('Select headphones for live mic')
        if self.mic:
            return
        if self.output:
            self.verify_route(False)
            try:
                self.setup_live()
                self.cc.toggle_li(False)
                self.configure_mic_gain()
                self.live = True
                self.input.prepare()
                self.verify_route(False)
                self.tune_resonances()
                self.route_checks = 0
                self.last_buffer_at = None
                self.mic_delivered = 0
                self.input.start()
                if not audio.stream_record():
                    raise RuntimeError('Live mic did not start')
                if self.room_direct:
                    self.set_monitor_levels(self.mic_mix, self.mic_resonance, 35)
            except Exception as exc:
                self.stop_mic()
                self.verify_route(False)
                if isinstance(exc, TypeError):
                    raise
                self.mic_status = 'Mic could not start. Press A to retry.'
                return
        self.mic_retries = 0
        self.mic_status = ''
        self.mic = True

    def disarm_mic(self):
        self.mic = False
        self.mic_peak = 0
        self.mic_status = ''
        if self.output and not self.live:
            return
        if self.output:
            self.stop_mic()
        else:
            self.quiet()

    def poll_live(self, now):
        error = self.input.callback_error
        if error is not None:
            self.input.callback_error = None
            raise error
        if now >= self.route_checks:
            self.verify_route(False)
            self.route_checks = now + 1000
            if not audio.stream_record():
                self.recover_live(now)
                return
        delivered = self.input.delivered
        if self.last_buffer_at is None or delivered != self.mic_delivered:
            if delivered and not self.mic_delivered:
                self.set_monitor_levels(self.mic_mix, self.mic_resonance, 35)
                self.mic_status = ''
                self.live_good_since = now
            self.last_buffer_at = now
            self.mic_peak = self.input.peak
            self.mic_delivered = delivered
        elif now - self.last_buffer_at > MIC_STALL_MS:
            self.recover_live(now)
            return
        if delivered and now - self.live_good_since >= 5000:
            self.mic_retries = 0

    def recover_live(self, now):
        # Reopen the microphone without stopping the synth or sample player.
        self.verify_route(False)
        self.set_monitor_levels(0, 0)
        self.mic_delivered = 0
        self.mic_peak = 0
        if self.mic_retries < MIC_RETRIES:
            self.mic_retries += 1
            self.last_buffer_at = now
            self.mic_status = 'Mic reconnecting...'
            try:
                self.input.restart()
            except (OSError, RuntimeError, MemoryError):
                self.route_checks = now + 1000
            else:
                self.verify_route(False)
            return
        self.stop_mic()
        self.mic = False
        self.mic_status = 'Mic stopped. Select Microphone to retry.'

    def set_clip(self, data, channels):
        smooth_loop_edges(data, channels)
        self.s.set_sample(data, channels)
        self.sync_clip()

    def play_clip(self):
        if self.output and self.s.data and not self.s.playing:
            self.s.play()

    def sync_clip(self):
        if self.play_mode == MODE_SAMPLE or self.layer_sample:
            self.play_clip()
        elif self.s.playing:
            self.s.stop_all()

    def set_layer_sample(self, value):
        self.layer_sample = bool(value)
        self.sync_clip()

    def stop_voices(self):
        self.s.stop_all()
        self.stop_synth()

    def stop_synth(self):
        self.w.stop_all()
        for voice in range(OSCILLATORS):
            self.envelopes[voice] = None
        self.chord_voices = 0
        self.drone_pitches = [None] * MAX_VOICES
        self.chorus_anchor = None
        self.chorus_playing = False
        self.chorus_glide_until = 0
        self.arp_due = self.arp_index = self.arp_slot = self.arp_last_tick = 0

    def stop_arp(self):
        for voice in range(ARP_FIRST, OSCILLATORS):
            self.w.stop(voice, 20)
            self.envelopes[voice] = None
        self.arp_due = self.arp_index = self.arp_slot = self.arp_last_tick = 0

    def apply_settings(self, settings, step):
        self.layer_sample = bool(settings['layer_sample'])
        gain = settings['mic_gain']
        agc = bool(settings['mic_agc'])
        if self.mic_gain != gain or self.mic_agc != agc:
            self.mic_gain, self.mic_agc = gain, agc
            if self.live:
                self.configure_mic_gain()
        self.set_mic_mix(settings['mic_mix'])
        self.set_mic_resonance(settings['mic_resonance'])
        self.set_mic_noise(settings['mic_noise'])
        self.set_level(settings['level'])
        self.s.set_level(settings['sample_level'])
        self.set_synth_level(settings['synth_level'])
        self.change_sound(settings, step)

    def change_sound(self, settings, step):
        mode = settings['mode']
        patch = settings['patch']
        previous = self.play_mode
        synth = mode not in (MODE_SAMPLE, MODE_MIC)
        if previous not in (None, MODE_SAMPLE, MODE_MIC):
            if patch == self.table_index and mode in DRONE_MODES and previous in DRONE_MODES:
                if mode != previous:
                    self.stop_arp()
            elif mode != previous or patch != self.table_index:
                self.stop_synth()
        self.play_mode = mode
        self.patch_index = patch
        if synth:
            self.apply_patch(patch)
            if mode != previous:
                self.tone_state = None
        self.apply_effects(settings)
        if mode != previous and self.chorus_playing:
            self.w.volume(CHORUS_VOICE, self.chorus_level(), 80)
        self.sync_clip()
        self.play(settings, step)

    def set_level(self, percent):
        level = max(0.01, min(1.0, percent / 100))
        if level == self.level:
            return
        self.level = level
        if self.output:
            self.mix.set_params(self.level, self.pan, 150)
            if self.room_direct and self.live:
                self.set_analogue_room(self.mic_mix)

    def configure_mic_gain(self):
        self.cc.set_agc(self.mic_agc, -14)
        if not self.mic_agc:
            self.cc.set_micgain(self.mic_gain * 2)

    def set_mic_gain(self, db):
        self.mic_gain = max(0, min(47, int(db)))
        if self.live and not self.mic_agc:
            self.cc.set_micgain(self.mic_gain * 2)

    def set_mic_agc(self, enabled):
        self.mic_agc = bool(enabled)
        if self.live:
            self.configure_mic_gain()

    def set_mic_mix(self, percent):
        blend = max(0, min(1, percent / 100))
        if blend == self.mic_mix:
            return
        self.mic_mix = blend
        if self.room_direct and self.live:
            self.set_analogue_room(blend)
        if self.live and self.input.delivered:
            self.pcm.control(DSP_MIC, value=blend, milliseconds=100)

    def set_mic_resonance(self, percent):
        blend = max(0, min(1, percent / 100))
        if blend == self.mic_resonance:
            return
        self.mic_resonance = blend
        if self.live and self.input.delivered:
            self.pcm.control(DSP_RESONANCE, value=blend, milliseconds=100)

    def set_mic_noise(self, setting):
        if setting != self.mic_noise:
            self.mic_noise = setting
            self.pcm.control(DSP_MIC_NOISE, value=setting)

    def set_monitor_levels(self, room, resonance, milliseconds=0):
        self.pcm.control(DSP_MIC, value=room, milliseconds=milliseconds)
        self.pcm.control(DSP_RESONANCE, value=resonance, milliseconds=milliseconds)
        if self.room_direct:
            self.set_analogue_room(room)

    def tune_resonances(self):
        notes = tuple(self.notes)
        if notes != self.resonant_notes:
            # One octave up keeps the room's ringing distinct from the bass drone.
            hz = tuple(frequency(note + 12) for note in notes)
            self.pcm.tune(hz + (0,) * (MAX_VOICES - len(hz)))
            self.resonant_notes = notes

    def voice_gain(self, patch, voice):
        layered = self.play_mode in LAYERED_MODES
        scale = patch.trim * self.synth_level
        if voice >= ARP_FIRST:
            gain = patch.voice_gain(voice - ARP_FIRST) * patch.arp_gain * scale
            return gain * self.arp_level if layered else gain
        gain = patch.voice_gain(voice) * scale
        return gain * self.chord_level if layered else gain

    def is_arp_voice(self, voice):
        return voice >= ARP_FIRST or (voice == CHORUS_VOICE and self.play_mode == MODE_ARP)

    def chorus_level(self):
        amount = 0.045 * self.chorus * PATCHES[self.patch_index].trim * self.synth_level
        return amount * self.chord_level if self.play_mode in LAYERED_MODES else amount

    def set_synth_level(self, percent):
        level = percent / 100
        if self.synth_level != level:
            self.synth_level = level
            self.refresh_voice_levels()

    def refresh_voice_levels(self):
        if self.tone_state is None or self.play_mode in (MODE_MIC, MODE_SAMPLE):
            return
        self.update_timbre_movement(self.mod_clock)
        if self.chorus_playing:
            self.w.volume(CHORUS_VOICE, self.chorus_level(), 90)

    def apply_patch(self, index):
        if self.table_index == index:
            return
        patch = PATCHES[index]
        self.hz_limit = RATE * 0.47 / max(partial[0] for spectrum in patch.chord_spectra
                                          for partial in spectrum)
        arp_spectra = patch.arp_spectra or patch.chord_spectra
        self.arp_hz_limit = RATE * 0.47 / max(partial[0] for spectrum in arp_spectra
                                              for partial in spectrum)
        self.w.set_wavetable(self.wavetables[index])
        for voice in range(OSCILLATORS):
            self.envelopes[voice] = None
            self.w.volume(voice, self.voice_gain(patch, voice) if voice != CHORUS_VOICE else 0)
        self.table_index = index
        self.tone_state = None
        self.timbre_started = None

    def apply_effects(self, settings):
        if self.touch_pending & (1 << MIC_MIX):
            self.set_mic_mix(settings['mic_mix'])
        self.touch_pending = 0
        self.touch_settings = None
        for key, _, _, _, _ in EFFECT_VALUES:
            self.update_effect(settings, key)
        self.update_lfo(settings)

    def reset_effects(self, settings):
        settings['effects'].clear()
        self.apply_effects(settings)

    def update_effect(self, settings, key):
        value = effect_value(settings, key)
        if key == 'arp_balance':
            balance = value / 100
            if balance != self.arp_balance:
                self.arp_balance = balance
                # Keep the displayed ratio, with the louder part always at unity.
                maximum = max(value, 100 - value)
                self.arp_level = value / maximum
                self.chord_level = (100 - value) / maximum
                if self.play_mode in LAYERED_MODES:
                    self.refresh_voice_levels()
        elif key in ('tone', 'timbre_motion'):
            if self.table_index is None or self.play_mode in (MODE_MIC, MODE_SAMPLE):
                return
            patch = PATCHES[self.patch_index]
            motion = patch.motion_ms if 'tone' not in settings['effects'] else 0
            centre = effect_value(settings, 'tone')
            depth = effect_value(settings, 'timbre_motion')
            previous = self.tone_state
            state = (self.patch_index, motion, centre, depth)
            if state == previous:
                return
            if previous is None or state[:2] != previous[:2]:
                for voice in range(OSCILLATORS):
                    # The stock onset sweep starts at frame zero. Dedicated arp frames
                    # must stay in their own range all the way through the attack.
                    dedicated = patch.arp_spectra and self.is_arp_voice(voice)
                    self.w.motion(voice, 0 if dedicated else motion)
            self.tone_state = state
            initialise = previous is None and bool(patch.arp_spectra)
            if depth or (previous and previous[3]):
                self.update_timbre_movement(self.mod_clock, 0 if initialise else 90)
            else:
                for voice in range(OSCILLATORS):
                    colour = patch.table_position(centre / 100, self.is_arp_voice(voice))
                    self.w.morph(voice, colour, 0 if initialise else 120)
                    if voice != CHORUS_VOICE:
                        self.w.volume(voice, self.voice_gain(patch, voice), 40)
        elif key == 'sample_speed':
            if value != self.sample_speed:
                self.s.speed(value / 100, 150)
                self.sample_speed = value
        elif key in ('delay_ms', 'delay_feedback'):
            state = (effect_value(settings, 'delay_ms'), effect_value(settings, 'delay_feedback'))
            if state != self.echo_state:
                active = state[1] > 0
                was_active = self.echo_state is not None and self.echo_state[1] > 0
                if active:
                    # A feedback loop at 75% can accumulate roughly four
                    # times a steady input. Add up to 6 dB of headroom.
                    gain = min(1.0, (100 - state[1]) / 50)
                    if gain != self.echo_gain:
                        self.echo_input.set_params(gain, 0, 120 if was_active else 0)
                        self.echo_gain = gain
                    self.echo.set_params(state[0], state[1] / 100, 150 if was_active else 0)
                if active != was_active:
                    self.echo.active(active)
                if not active and self.echo_gain != 1.0:
                    self.echo_input.set_params(1.0, 0, 120)
                    self.echo_gain = 1.0
                self.echo_state = state
        elif key == 'reverb_mix':
            self.pcm.control(DSP_MIX, value=value / 100)
        elif key == 'reverb_tail':
            self.pcm.control(DSP_TAIL, value=value)
        elif key == 'filter_cutoff':
            self.cutoff = value
            if not self.lfo_target & FILTER_LFO_MASKS[key]:
                self.update_filters(self.mod_clock)
        elif key == 'notch_sweep':
            self.notch = value
            if not self.lfo_target & FILTER_LFO_MASKS[key]:
                self.update_filters(self.mod_clock)
        elif key == 'chorus':
            self.set_chorus(value / 100)
        elif key == 'pan':
            pan = value / 100
            if pan == self.pan:
                return
            self.pan = pan
            if self.output:
                self.mix.set_params(self.level, self.pan, 120)

    def update_lfo(self, settings):
        self.lfo_target = filter_lfo_targets(settings)
        self.lfo_period = settings['lfo_period'] * 100
        self.lfo_sync = bool(settings['lfo_sync'])
        self.lfo_chord_quarters = LFO_CHORD_QUARTERS[settings['lfo_chords']]
        self.lfo_depth = settings['lfo_depth']
        self.update_filters(self.mod_clock)

    def begin_chord(self, now, duration, reset=False):
        # Carry phase in chord lengths so variable durations only change speed.
        # Eight lengths cover the longest period and complete all shorter ones.
        self.chord_phase_start = 0.0 if reset else self.chord_phase(now) % 8
        self.chord_start = now
        self.chord_ms = duration * 1000

    def chord_phase(self, now):
        elapsed = max(0, min(self.chord_ms, now - self.chord_start))
        return self.chord_phase_start + elapsed / self.chord_ms

    def lfo_phase(self, now):
        if self.lfo_sync:
            return self.chord_phase(now) * 4 % self.lfo_chord_quarters / self.lfo_chord_quarters
        return (now % self.lfo_period) / self.lfo_period

    def update_filters(self, now):
        cutoff_lfo = self.lfo_target & 1
        notch_lfo = self.lfo_target & 2
        # Sweep in log-frequency space, independently of the manual values.
        # The full range stays inside the filter limits even at maximum depth.
        swing = 0
        if self.lfo_target and self.lfo_depth:
            swing = self.lfo_depth * 0.5 * math.sin(self.lfo_phase(now) * 2 * math.pi)
        low_hz = notch_hz = 0
        if self.cutoff < 100 or cutoff_lfo:
            cutoff = 50 + swing if cutoff_lfo else self.cutoff
            low_hz = int(180 * 43 ** (cutoff / 100))
        if self.notch or notch_lfo:
            notch = 50 - swing if notch_lfo else self.notch
            notch_hz = int(160 * 28 ** (notch / 100))
        self.filter_frequency(0, self.colour_filter, low_hz, 0.72)
        self.filter_frequency(1, self.notch_filter, notch_hz, 1.5)

    def filter_frequency(self, index, node, hz, q):
        previous = self.filter_states[index]
        if hz == previous:
            return
        if hz:
            if previous:
                node.set_params(hz, q, 65)
            else:
                node.set_params(hz, q)
                node.active(True)
        else:
            node.active(False)
        self.filter_states[index] = hz

    def bounded_hz(self, note, arp=False):
        hz = frequency(note)
        limit = self.arp_hz_limit if arp else self.hz_limit
        # Keep authored overtones below Nyquist even on an extended arp.
        while hz > limit:
            hz *= 0.5
        return hz

    def set_envelope(self, voice, envelope, tick=0):
        if self.envelopes[voice] != envelope:
            attack, decay, sustain, release = envelope
            self.w.set_adsr(voice, attack, decay, sustain, release, tick)
            self.envelopes[voice] = envelope

    def play(self, settings, step):
        mode = settings['mode']
        next_notes = chord(settings, step)
        if next_notes != self.notes:
            self.arp_index = 0
            self.arp_cache = None
        self.notes = next_notes
        if self.live:
            self.tune_resonances()
        if not self.output or mode not in DRONE_MODES:
            return

        patch = PATCHES[self.patch_index]
        wanted = [note + 12 * (patch.octaves[i] if i < len(patch.octaves) else 0)
                  for i, note in enumerate(self.notes)]
        pitches = [None] * MAX_VOICES
        remaining = []
        # Keep a common pitch on its current oscillator, even after revoicing.
        for note in wanted:
            for voice, previous in enumerate(self.drone_pitches):
                if previous == note and pitches[voice] is None:
                    pitches[voice] = note
                    break
            else:
                remaining.append(note)
        for note in remaining:
            pitches[pitches.index(None)] = note

        glide = settings['glide_ms']
        envelope = (min(CHORD_ATTACK_MS, patch.attack_ms), patch.decay_ms,
                    patch.sustain, CHORD_RELEASE_MS)
        for voice, note in enumerate(pitches):
            previous = self.drone_pitches[voice]
            if note == previous:
                continue
            if note is None:
                self.w.note_off(voice)
                continue
            self.set_envelope(voice, envelope)
            hz = self.bounded_hz(note)
            if previous is not None and glide:
                self.w.pitch(voice, hz / BASE_HZ, glide)
            elif self.chord_voices:
                self.w.renote(voice, hz, CHORD_PITCH_FADE_MS)
            else:
                self.w.pitch(voice, hz / BASE_HZ)
                self.w.note_on(voice)
        self.drone_pitches = pitches
        self.chord_voices = len(wanted)
        self.chorus_envelope = envelope
        bass = self.bounded_hz(wanted[0])
        if bass != self.chorus_anchor:
            self.chorus_anchor = bass
            self.trigger_chorus(retrigger=False, glide_ms=glide)

    def tick_arp(self, settings, now):
        if not self.output or settings['mode'] not in ARP_MODES:
            return
        tick = audio.get_current_tick()
        if tick < self.arp_last_tick:
            self.stop_arp()
        self.arp_last_tick = tick
        cursor = self.pcm.event_clock(tick)
        onset = max(self.arp_due, cursor + ARP_LEAD)
        if onset > cursor + ARP_HORIZON:
            return
        self.arp_due = onset + ARP_RATES[settings['arp_rate']] * (RATE // 1000)
        self.arp_step(settings, now, onset)

    def writer_step(self, settings, now):
        if self.output and self.play_mode == MODE_WRITER:
            # The next render picks up this attack immediately. The writer
            # dispatches at most one step per block.
            self.arp_step(settings, now, 0)

    def arp_step(self, settings, now, onset):
        period = ARP_RATES[settings['arp_rate']]
        octaves = settings['arp_octaves']
        if self.arp_cache is None or octaves != self.arp_cache[0]:
            self.arp_cache = (octaves, arp_pitches(settings, self.notes))
        note = arp_note(settings, self.notes, self.arp_index, self.arp_cache[1])
        voice = ARP_FIRST + self.arp_slot
        self.arp_slot ^= 1
        self.arp_index += 1
        patch = PATCHES[self.patch_index]
        octave = patch.octaves[0] + (1 if self.play_mode in LAYERED_MODES else 0)
        hz = self.bounded_hz(note + 12 * octave, arp=True)
        attack, decay = patch.arp_shape or (min(32, patch.attack_ms), patch.decay_ms)
        decay = min(decay, period * 3 // 2)
        tail = min(240, period)
        self.w.pitch(voice, hz / BASE_HZ, 0, onset)
        self.set_envelope(voice, (attack, decay, 0.0, tail), onset)
        self.w.note_on(voice, onset)
        if self.play_mode != MODE_ARP:
            return
        self.chorus_anchor = hz
        # The double has one oscillator. Finish before that slot's next onset.
        self.chorus_envelope = (attack, min(decay, period - attack - 10), 0.0, tail)
        self.trigger_chorus(tick=onset, phase_ms=now)

    def chorus_pitch(self, now):
        sweep = math.sin((now % 2350) * 2 * math.pi / 2350)
        cents = 5 + 7 * self.chorus * sweep
        return self.chorus_anchor / BASE_HZ * 2 ** (cents / 1200)

    def trigger_chorus(self, retrigger=True, tick=0, phase_ms=None, glide_ms=0):
        if self.chorus <= 0 or self.chorus_anchor is None:
            return
        ratio = self.chorus_pitch(self.mod_clock if phase_ms is None else phase_ms)
        if self.chorus_playing and not retrigger:
            if glide_ms:
                self.w.pitch(CHORUS_VOICE, ratio, glide_ms)
            else:
                self.set_envelope(CHORUS_VOICE, self.chorus_envelope)
                self.w.renote(CHORUS_VOICE, ratio * BASE_HZ, CHORD_PITCH_FADE_MS)
            self.chorus_glide_until = self.mod_clock + (glide_ms or CHORD_PITCH_FADE_MS)
            return
        self.w.pitch(CHORUS_VOICE, ratio, 0, tick)
        if not self.chorus_playing:
            self.w.volume(CHORUS_VOICE, self.chorus_level(), 35)
        self.set_envelope(CHORUS_VOICE, self.chorus_envelope, tick)
        self.w.note_on(CHORUS_VOICE, tick)
        self.chorus_playing = True
        self.chorus_glide_until = 0

    def set_chorus(self, amount):
        if amount == self.chorus:
            return
        self.chorus = amount
        if self.chorus_anchor is None:
            return
        if amount > 0 and not self.chorus_playing:
            self.trigger_chorus()
        else:
            self.w.volume(CHORUS_VOICE, self.chorus_level(), 90)
            if amount == 0 and self.chorus_playing:
                self.w.note_off(CHORUS_VOICE)
                self.chorus_playing = False

    def update_timbre_movement(self, now, morph_ms=90):
        index, _, centre, depth = self.tone_state
        patch = PATCHES[index]
        elapsed = 0 if self.timbre_started is None else now - self.timbre_started
        centre, depth = centre / 100, depth / 100
        first = CHORUS_VOICE if self.play_mode == MODE_ARP else 0
        end = OSCILLATORS if self.play_mode != MODE_DRONE else ARP_FIRST
        for voice in range(first, end):
            colour, swell = movement_at(patch.movement, voice, elapsed, centre, depth)
            self.w.morph(voice, patch.table_position(colour, self.is_arp_voice(voice)), morph_ms)
            if voice != CHORUS_VOICE:
                self.w.volume(voice, self.voice_gain(patch, voice) * swell, 90)

    def tick_modulation(self, now):
        self.mod_clock = now
        if not self.output or now < self.mod_due:
            return
        self.mod_due = now + 50
        if (self.play_mode not in (MODE_MIC, MODE_SAMPLE)
                and self.tone_state is not None and self.tone_state[3]):
            if self.timbre_started is None:
                self.timbre_started = now
            self.update_timbre_movement(now)
        if self.lfo_target and self.lfo_depth:
            self.update_filters(now)
        if self.chorus_playing and self.play_mode != MODE_ARP and now >= self.chorus_glide_until:
            self.w.pitch(CHORUS_VOICE, self.chorus_pitch(now), 50)

    def service_touch(self, now):
        if not self.output or not self.touch_pending or now < self.touch_due:
            return
        state = self.touch_settings
        for target in range(1, len(CONTROL_TARGETS)):
            if self.touch_pending & (1 << target):
                if target == MIC_MIX:
                    self.set_mic_mix(state['mic_mix'])
                else:
                    self.update_effect(state, EFFECT_BY_TARGET[target])
        self.touch_pending = 0
        self.touch_settings = None
        self.touch_due = now + 40

    def render(self, now):
        self.pcm.service(now, self.input if self.live else None)

    def gesture(self, settings, x, y, slider):
        if not self.output:
            return False
        slider_target = settings['map_slider'] if 0 <= slider <= 40 else 0
        changed = self.map_control(settings, slider_target, slider, 40)
        # Partial XY release frames must leave both latched values intact.
        if 0 <= x <= 100 and 0 <= y <= 80:
            x_target, y_target = settings['map_x'], settings['map_y']
            if y_target != slider_target:
                changed = self.map_control(settings, y_target, y, 80) or changed
            if x_target != slider_target and x_target != y_target:
                changed = self.map_control(settings, x_target, x, 100) or changed
        return changed

    def map_control(self, settings, target, raw, span):
        if target == OFF:
            return False
        position = (raw * 40 + span // 2) // span
        if target == MIC_MIX:
            value = (position * 100 + 20) // 40
            if settings['mic_mix'] == value:
                return False
            settings['mic_mix'] = value
        else:
            key = EFFECT_BY_TARGET[target]
            if self.lfo_target & FILTER_LFO_MASKS.get(key, 0):
                return False
            low, high = EFFECT_BOUNDS[key]
            value = low + (position * (high - low) + 20) // 40
            if settings['effects'].get(key) == value:
                return False
            settings['effects'][key] = value
        self.touch_settings = settings
        self.touch_pending |= 1 << target
        return True

    def release_resources(self, start=0):
        while len(self.resources) > start:
            obj = self.resources.pop()
            try:
                obj.__exit__(None, None, None)
            except Exception:
                pass

    def close(self):
        try:
            self.power_off()
            self.stop_mic()
            audio.stream_record(False)
            audio.stream_play(False)
            if self.pcm is not None:
                self.pcm.close()
        finally:
            self.release_resources()


# Moon-scape animation

SCENE_PATH = '/sd/soundscape/moon-scape.xbmr'
SCENE_FRAME_MS = 125
SCENE_WIDTH = 400
SCENE_HEIGHT = 240
SCENE_MAX_FRAMES = 24


def read_scene(path):
    with open(path, 'rb') as source:
        header = source.read(8)
        if len(header) != 8:
            raise ValueError('Incomplete moon-scape header')
        reserved, frames, width, height = struct.unpack('<hhhh', header)
        if (reserved or (width, height) != (SCENE_WIDTH, SCENE_HEIGHT)
                or not 1 <= frames <= SCENE_MAX_FRAMES):
            raise ValueError('Use a 400 x 240 XBMR with 1 to 24 frames')
        length = ((width + 7) // 8) * height * frames
        pixels = source.read(length)
        if len(pixels) != length or source.read(1):
            raise ValueError('Moon-scape frame data is incomplete or invalid')
    return 'Moon-scape', width, height, memoryview(pixels), frames


# Soundwriter

WRITER_PATH = '/sd/soundscape/soundwriter.md'
SPLASH_PATH = '/sd/soundscape/splash.xbmr'
DROP_FRAME_MS = 40
DROP_LIMIT = 24
LETTER_FADE_MS = 800
SPLASH_FRAME_MS = 80
SPLASH_WIDTHS = (32, 40, 48, 56, 64)
GLYPH_MAP = array('h', [0, 24, 24, 0, 0, 0, 32, 32])
FADE_BITS = (0x88, 0x22, 0x44, 0x11)


def writer_timestamp():
    try:
        import pdeck_utils
        offset = pdeck_utils.timezone * 900
    except (ImportError, AttributeError):
        offset = 0
    stamp = time.gmtime(time.time() + offset)
    return '## %04d-%02d-%02d %02d:%02d:%02d\n\n' % stamp[:6]


class SoundDocument:
    """Keep a short editable tail and protect all earlier sessions."""

    def __init__(self, path):
        self.path = path
        self.start = self.offset = self.size = self.written = 0
        self.tail = b''
        self.due = None

    def begin(self, char):
        # Continue the v1.1 document on first use. Prefer an existing Markdown file.
        if self.path.endswith('.md'):
            try:
                os.stat(self.path)
            except OSError as exc:
                if exc.args[0] != 2:
                    raise
                try:
                    os.rename(self.path[:-3] + '.txt', self.path)
                except OSError as exc:
                    if exc.args[0] != 2:
                        raise
        with open(self.path, 'ab') as f:
            f.seek(0, 2)
            size = f.tell()
            heading = (('\n\n' if size else '') + writer_timestamp()).encode()
            entry = heading + char.encode()
            if f.write(entry) != len(entry):
                raise OSError('Short header write')
            f.flush()
        self.start = self.offset = size + len(heading)
        self.size = self.written = size + len(entry)
        self.tail = char.encode()

    def edit(self, char, now):
        if char == '\b':
            if not self.tail:
                if self.offset == self.start:
                    return
                # Read back at most one UTF-8 character from the saved prefix.
                pos = max(self.start, self.offset - 4)
                with open(self.path, 'rb') as f:
                    f.seek(pos)
                    chunk = f.read(self.offset - pos)
                if len(chunk) != self.offset - pos:
                    raise OSError('Document changed')
                self.offset = pos + self.previous(chunk)
            else:
                self.tail = self.tail[:self.previous(self.tail)]
        else:
            if not self.start:
                if char in (' ', '\n', '\t'):
                    return
                self.begin(char)
                return
            self.tail += char.encode()
        if self.due is None:
            self.due = now + 1000
        if len(self.tail) >= 256 or char == '\n' or self.written - self.offset > 288:
            self.flush()

    @staticmethod
    def previous(data):
        index = len(data) - 1
        while index and data[index] & 0xc0 == 0x80:
            index -= 1
        return index

    def flush(self):
        if self.due is None:
            return
        end = self.offset + len(self.tail)
        with open(self.path, 'r+b') as f:
            f.seek(0, 2)
            if f.tell() != self.size:
                raise OSError('Document changed')
            f.seek(self.offset)
            if self.tail and f.write(self.tail) != len(self.tail):
                raise OSError('Short document write')
            size = end
            if end < self.size:
                if hasattr(f, 'truncate'):
                    f.truncate()
                else:
                    # FAT MicroPython lacks truncate. Blank the erased bytes
                    # and reuse this space on the next edit.
                    padding = b' ' * max(0, self.written - end)
                    if f.write(padding) != len(padding):
                        raise OSError('Short erase')
                    size = self.size
            f.flush()
        self.size = size
        self.written = end
        self.due = None
        if len(self.tail) >= 256:
            self.offset = end
            self.tail = b''


class WriterKeys:
    """Interpret a stream, including split CSI/SS3 sequences and UTF-8."""

    def __init__(self):
        self.escape = 0
        self.partial = b''
        self.cr = False

    def feed(self, byte):
        if byte == 27:
            self.escape = 1
            self.partial = b''
            return
        if self.escape:
            if self.escape == 1:
                self.escape = 2 if byte in (91, 79) else 0
            elif 64 <= byte <= 126:
                self.escape = 0
            return
        if byte < 128:
            self.partial = b''
            skip = byte == 10 and self.cr
            self.cr = byte == 13
            if skip:
                return
            if byte in (8, 127):
                return '\b'
            if byte in (10, 13):
                return '\n'
            if byte == 9 or byte >= 32:
                return chr(byte)
            return
        self.cr = False
        if 194 <= byte <= 244:
            self.partial = bytes((byte,))
        elif byte < 192 and self.partial:
            self.partial += bytes((byte,))
            lead = self.partial[0]
            if len(self.partial) == (2 if lead < 224 else 3 if lead < 240 else 4):
                data, self.partial = self.partial, b''
                try:
                    return data.decode()
                except UnicodeError:
                    return
        else:
            self.partial = b''


def scale_splash(pixels, frames, width):
    # Prepare integer-pixel sprites before playback, outside the display callback.
    height = width // 2
    if width == 32:
        return 'Splash', width, height, memoryview(pixels), frames
    stride = width // 8
    scaled = bytearray(stride * height * frames)
    columns = bytearray(width)
    for x in range(width):
        columns[x] = (2 * x + 1) * 16 // width
    for row in range(height * frames):
        source = ((2 * row + 1) * 8 // height) * 4
        dest = row * stride
        for x, column in enumerate(columns):
            if pixels[source + column // 8] & (128 >> (column % 8)):
                scaled[dest + x // 8] |= 128 >> (x % 8)
    return 'Splash', width, height, memoryview(scaled), frames


def read_splash(path):
    try:
        with open(path, 'rb') as source:
            header = source.read(8)
            if len(header) != 8:
                return None
            reserved, frames, width, height = struct.unpack('<hhhh', header)
            if reserved or not 1 <= frames <= 12 or (width, height) != (32, 16):
                return None
            pixels = source.read(64 * frames + 1)
            if len(pixels) != 64 * frames:
                return None
    except OSError:
        return None
    # Avoid nested generator bytecode here and in the per-frame expiry check.
    sprites = []
    for width in SPLASH_WIDTHS:
        sprites.append(scale_splash(pixels, frames, width))
    return tuple(sprites)


class LetterDrop:
    def __init__(self, char, now):
        self.char = char
        height = random.randrange(16, 33)
        self.splash_index = (height - 16 + 2) // 4
        half_width = SPLASH_WIDTHS[self.splash_index] // 2
        self.x = random.randrange(half_width, 401 - half_width)
        margin = (height * 3 + 4) // 5
        self.margin = margin
        self.top = random.randrange(margin, 48 - margin)
        self.stop = random.randrange(192 + margin, 240 - margin)
        self.born = now
        self.fall = random.randrange(1250, 1951)
        self.impact = now + self.fall
        angle = random.randrange(-15, 16) * math.pi / 180
        c, s = math.cos(angle) * height / 32, math.sin(angle) * height / 32
        self.points = array('h', [0] * 8)
        for i, (x, y) in enumerate(((-12, -16), (12, -16), (12, 16), (-12, 16))):
            self.points[i] = 16 + round(x * c - y * s)
            self.points[4 + i] = margin + round(x * s + y * c)
        self.water = min(236, self.stop + height // 4)
        self.texture = None
        self.fade = 0

    def position(self, now):
        if now >= self.impact:
            return self.stop
        elapsed = now - self.born
        return self.top + (self.stop - self.top) * elapsed * elapsed // (self.fall * self.fall)

    def capture(self, v):
        # As in Zen Chamber, use the spare buffer only inside the display callback.
        glyph = bytearray(96)
        bits = bytearray(8 * self.margin)
        v.switch_buffer(1)
        try:
            v.clear_buffer()
            v.set_draw_color(1)
            v.set_dither(16)
            v.set_font('u8g2_font_profont29_mf')
            v.draw_utf8(4, 25, self.char)
            v.capture_as_xbm(0, 0, 24, 32, glyph)
            # Bake the angle and scale once. Moving a letter then takes a
            # single transparent bitmap draw per frame.
            v.clear_buffer()
            v.draw_polygon_texture(self.points, GLYPH_MAP,
                                   ('Glyph', 24, 32, memoryview(glyph), 1))
            v.capture_as_xbm(0, 0, 32, 2 * self.margin, bits)
        finally:
            v.switch_buffer(0)
        self.texture = ('Letter', 32, 2 * self.margin, memoryview(bits), 1)

    def draw(self, v, now, splash):
        if self.texture is None:
            self.capture(v)
        age = now - self.impact
        y = self.position(now)
        # Draw in reverse video so the same letter crosses sky, moon and waves.
        v.set_draw_color(2)
        if age < LETTER_FADE_MS:
            # Dissolve the glyph in eight interleaved pixel patterns.
            while self.fade < age // 100:
                bits = self.texture[3]
                mask = 255 ^ FADE_BITS[self.fade // 2]
                for start in range((self.fade % 2) * 4, len(bits), 8):
                    bits[start] &= mask
                    bits[start + 1] &= mask
                    bits[start + 2] &= mask
                    bits[start + 3] &= mask
                self.fade += 1
            v.draw_image(self.x - 16, y - self.margin, self.texture, 0)
        if age >= 0:
            frame = age // SPLASH_FRAME_MS
            v.set_dither(16)
            if splash:
                sprite = splash[self.splash_index]
                if frame < sprite[4]:
                    x = self.x - sprite[1] // 2
                    y = self.water + 1 - sprite[2]
                    # A dark edge keeps the white droplets visible over moonlight.
                    v.set_draw_color(0)
                    v.draw_image(x, y + 1, sprite, frame)
                    v.set_draw_color(1)
                    v.draw_image(x, y, sprite, frame)
            elif frame < 8:
                v.set_draw_color(1)
                self.ripple(v, frame)

    def ripple(self, v, frame):
        x, y = self.x, self.water
        scale = SPLASH_WIDTHS[self.splash_index]
        radius = (2 + frame * 2) * scale // 32 - 1
        for side in (-1, 1):
            edge = x + side * radius
            v.draw_line(edge, y, edge - side * (5 if frame < 6 else 2), y + 1)
            if frame < 5:
                dx = side * (3 + frame * 2) * scale // 32
                dy = (3, 7, 9, 7, 4)[frame] * scale // 32
                v.draw_line(x + dx, y - dy, x + dx - side, y - dy + 1)
                v.draw_pixel(x + dx + 3 * side, y - dy // 2)
        if frame < 4:
            v.draw_h_line(x - radius // 2, y + 2, radius)


class Soundwriter:
    def __init__(self, v):
        self.v = v
        self.document = SoundDocument(WRITER_PATH)
        self.keys = WriterKeys()
        self.drops = ()
        try:
            self.splash = read_splash(SPLASH_PATH)
        except (MemoryError, NotImplementedError, TypeError):
            # The built-in ripple needs no sprite buffers.
            self.splash = None
        self.lifetime = LETTER_FADE_MS
        if self.splash:
            self.lifetime = max(self.lifetime, self.splash[0][4] * SPLASH_FRAME_MS)
        self.animate = True
        self.steps = 0
        self.last_block = None

    def leave(self):
        self.drops = ()
        self.steps = 0
        self.last_block = None
        self.document.flush()

    def poll(self, active, now, output):
        if not self.v.poll():
            return
        read = getattr(self.v, 'read_nb_bytes', None)
        result = read(29) if read else self.v.read_nb(29)
        if not result or not result[0]:
            return
        data = result[1] if read else result[1].encode()
        for byte in data:
            char = self.keys.feed(byte)
            if not active or not char:
                continue
            self.document.edit(char, now)
            if output:
                self.steps += 1
            if self.animate and char not in (' ', '\t', '\n', '\b'):
                drop = LetterDrop(char, now)
                self.drops = self.drops[-(DROP_LIMIT - 1):] + (drop,)
        if not active:
            # Consume escape sequences across reads, but never finish a menu
            # character later on the writing screen.
            self.keys.partial = b''

    def step(self, engine, settings, now):
        if self.steps and self.last_block != engine.pcm.next_tick:
            self.last_block = engine.pcm.next_tick
            self.steps -= 1
            engine.writer_step(settings, now)

    def visible(self, now):
        # The display callback may still be drawing the previous tuple. Publish
        # a new one only on expiry. Random fall times can reorder the landings.
        cutoff = now - self.lifetime
        for drop in self.drops:
            if drop.impact <= cutoff:
                remaining = []
                for candidate in self.drops:
                    if candidate.impact > cutoff:
                        remaining.append(candidate)
                self.drops = tuple(remaining)
                break
        return self.drops


# Menus and application lifecycle

STATE = '/sd/soundscape/preset.json'
ERROR_LOG = '/sd/soundscape/last-error.log'
MODES = ('Drone + arp', 'Drone', 'Arpeggiator', 'Sample loop', 'Mic soundscape', 'Soundwriter')
MODE_HELP = (
    'Play a held chord with an arpeggio over it.',
    'Sustain the current chord with the selected timbre.',
    'Play the current chord one note at a time with the selected pattern.',
    'Loop the loaded WAV or PCM.',
    'Hear the room with effects and chord resonances. Turn on the mic and use headphones.',
    'Type over held chords to play the arp and write to soundwriter.md.',
)
MIC_NOISE_NAMES = ('Off', 'Low', 'Medium', 'High')
SCALE_NAMES = ('Major', 'Minor', 'Dorian')
TOGGLES = ('Off', 'On')
VISIBLE_ROWS = 7
MENU_FRAME_MS = 70
CURSOR_HEIGHTS = (5, 5, 4, 2, 1, 2, 4, 5, 5, 4, 2, 1, 2, 4)
FONT = 'u8g2_font_profont11_mf'
TITLE = 'Soundscape ' + BUILD_VERSION
LFO_TARGET_NAMES = ('Low-pass', 'Notch', 'Both')
LFO_TIMING_NAMES = ('Seconds', 'Chord length')
LFO_CHORD_NAMES = ('1/4', '1/2', '1', '2', '4', '8')
LFO_TIMING_ROWS = (
    ('lfo_period', 'Sweep period', 'Set how long one full sweep takes, in seconds.', 5, 300),
    ('lfo_chords', 'Chord lengths', 'Set how many chord lengths one full sweep takes.', 0, len(LFO_CHORD_NAMES) - 1),
)
FILTER_LFO_MENUS = tuple((
    ('lfo_enabled', 'LFO', '', 0, 1),
    ('lfo_target', 'Sweep target', '', 1, 3),
    ('lfo_sync', 'Timing', '', 0, 1),
    row,
    ('lfo_depth', 'Sweep depth', 'Set how far the filter moves. At 0% it stays at the centre of the sweep.', 0, 100),
) for row in LFO_TIMING_ROWS)
EFFECT_KEYS = tuple(row[0] for row in EFFECT_VALUES)
TIMBRE_MOTION_ROW = next(row for row in EFFECT_VALUES if row[0] == 'timbre_motion')
ARP_BALANCE_ROW = next(row for row in EFFECT_VALUES if row[0] == 'arp_balance')
INPUT_METER_STEPS = (80, 160, 320, 640, 1280, 2560, 5120, 10240)
CHOICE_HELP = {
    'route': (
        'Play through wired headphones. This route can also use the live mic.',
        'Play through the built-in speakers. Applying this mutes output and disarms the mic.',
    ),
    'room_path': (
        'Run the whole mic signal through the digital effects. Switch Output off to apply.',
        'Hear the room immediately, with digital reverb and tuning. Switch Output off to apply.',
    ),
    'mode': MODE_HELP,
    'mic_agc': (
        'Keep the input gain at the Mic gain setting.',
        'Raise gain automatically for quiet sounds. This can also raise the noise floor.',
    ),
    'mic_noise': (
        'Keep faint room sounds at their original level.',
        'Gently reduce low-level noise on the digital mic path.',
        'Reduce more quiet mic noise. Faint room sounds may also get softer.',
        'Apply the strongest trim. Quiet details can become harder to hear.',
    ),
    'arp_pattern': (
        'Play the chord notes from low to high.',
        'Play the chord notes from high to low.',
        'Climb to the highest note and back down again.',
        'Choose a chord note at random for each step.',
    ),
    'scale': (
        'Use the major scale to choose the chord roots and build scale chords.',
        'Use the natural minor scale for chord roots and scale chords.',
        'Use the Dorian scale, like natural minor with a raised sixth.',
    ),
    'voicing': (
        'Keep chord notes in their original register.',
        'Raise the first note of the chord by one octave.',
        'Raise the first two notes of the chord by one octave.',
    ),
    'progression_preset': (
        'Hold one scale triad. In an arp mode, the arp keeps playing.',
        'Four scale triads that move away from home and back.',
        'Four soft seventh chords with a dominant seventh at the end.',
        'Minor sevenths lead through a half-diminished chord to a dominant seventh.',
        'An added ninth and angular chords resolve to a major seventh.',
        'A major seventh opens into a suspended chord and a dominant seventh.',
        'An unsettled minor-major seventh leads to an augmented chord.',
    ),
    'chord_quality': (
        'Build a three-note chord using the selected scale.',
        'Build a four-note chord using the selected scale.',
        'Play a major triad with a bright third.',
        'Play a minor triad with a lowered third.',
        'Play a diminished triad with a lowered third and fifth.',
        'Play a major triad with a raised fifth.',
        'Add a major seventh to a major triad.',
        'Add a minor seventh to a minor triad.',
        'Add a minor seventh to a major triad.',
        'Add a minor seventh to a diminished triad.',
        'Add a diminished seventh to a diminished triad.',
        'Add a major seventh to a minor triad.',
        'Replace the third with a second.',
        'Replace the third with a fourth.',
        'Add a ninth to a major triad.',
    ),
    'lfo_enabled': (
        'Use the manual filter values. The sweep settings are kept.',
        'Sweep the chosen filter automatically, taking over from its manual control.',
    ),
    'lfo_target': (
        'Sweep the low-pass between dark and bright.',
        'Sweep a narrow dip through the frequencies.',
        'Sweep the low-pass and notch in opposite directions.',
    ),
    'lfo_sync': (
        'Run on a clock. Set the length of a full sweep in seconds.',
        'Follow the chord timing. The sweep carries on as the chords change.',
    ),
    'lfo_chords': (
        'Four full sweeps per chord length.',
        'Two full sweeps per chord length.',
        'One full sweep per chord length.',
        'One sweep every two chord lengths.',
        'One sweep every four chord lengths.',
        'One sweep every eight chord lengths.',
    ),
    'layer_sample': (
        'Play a loaded recording in Sample loop mode.',
        'Keep the loaded loop playing alongside the current mode.',
    ),
    'raw_ch': (
        'Read raw PCM as one channel. WAV files use their own channel count.',
        'Read raw PCM as interleaved left and right. WAV files use their own channel count.',
    ),
}

# An item with bounds opens a dialogue. Other items open a submenu or perform an action.
SECTIONS = (
    ('Listen', (
        ('output', 'Output', 'Turn playback on or off. Turning it off also switches off the mic.'),
        ('route', 'Output route', '', 0, 1),
        ('mic', 'Microphone', 'Turn on live mic for headphones. With Output off, this arms it for later.'),
        ('room_path', 'Room path', '', 0, 1),
        ('mic_gain', 'Mic gain', 'Set input gain with Auto gain off. Lower the gain if the input shows CLIP.', 0, 47),
        ('mic_agc', 'Auto gain', '', 0, 1),
        ('mic_noise', 'Mic noise trim', '', 0, 3),
        ('mic_mix', 'Room mix', 'Set the room volume and how much mic signal feeds the reverb.', 0, 100),
        ('mic_resonance', 'Mic resonance', 'Blend in tones tuned to the current chord. Sounds near the mic bring them out.', 0, 100),
        ('level', 'Output level', 'Set the overall listening level for the selected output.', 1, 100),
        ('synth_level', 'Synth level', 'Turn down chords and arp together to hear more of the room or sample.', 0, 100),
        ('sample_level', 'Sample level', 'Adjust the loop without changing the synth or mic.', 0, 100),
    )),
    ('Sound', (
        ('mode', 'Mode', '', 0, len(MODES) - 1),
        ('patch', 'Timbre', '', 0, len(PATCHES) - 1),
        TIMBRE_MOTION_ROW,
        ARP_BALANCE_ROW,
        ('arp_pattern', 'Arp pattern', '', 0, len(ARP_PATTERNS) - 1),
        ('arp_rate', 'Arp step time', 'Set the gap between arp notes. A shorter gap plays faster.', 0, len(ARP_RATES) - 1),
        ('arp_octaves', 'Arp octaves', 'Set how many octaves the arpeggio covers.', 1, 3),
    )),
    ('Harmony', (
        ('root', 'Root', 'Choose the home note. The whole chord sequence moves with it.', 0, 11),
        ('scale', 'Scale', '', 0, 2),
        ('seconds', 'Chord length', 'Set how long each chord lasts. Use Still to stay on one chord.', 2, 60),
        ('voicing', 'Voicing', '', 0, 2),
        ('glide_ms', 'Chord glide', 'Set how long drone notes take to slide to new pitches. Off gives them a fresh attack.', 0, GLIDE_MAX_MS),
        ('progression_preset', 'Progression', 'Your custom chord sequence. Applying a preset replaces it.', 0, len(PROGRESSIONS) - 1),
        ('chords', 'Edit sequence', 'Build up to eight chords. Choose the root within the scale and the type for each.'),
    )),
    ('Effects', (
        ('map_x', 'Touch X', '', 0, len(CONTROL_TARGETS) - 1),
        ('map_y', 'Touch Y', '', 0, len(CONTROL_TARGETS) - 1),
        ('map_slider', 'Slider', '', 0, len(CONTROL_TARGETS) - 1),
        ('effect_values', 'Effect values', 'Check or set the manual effect values.'),
        ('filter_lfo', 'Filter LFO', 'Automatically sweep the low-pass, the notch, or both.'),
        ('reset_fx', 'Reset effects', 'Restore the default effects for this timbre and clear manual changes.'),
    )),
    ('Samples', (
        ('layer_sample', 'Layer sample', '', 0, 1),
        ('browse', 'Browse samples', 'Choose a 24 kHz, 16-bit WAV or PCM recording from the SD card.'),
        ('raw_ch', 'Raw PCM channels', '', 1, 2),
    )),
    ('Presets', (
        ('save', 'Save preset', 'Save the sound, output and mic settings for the next launch.'),
        ('load', 'Load preset', 'Restore the saved sound settings. The current audio route and on/off states stay as they are.'),
        ('exit', 'Exit', 'Close Soundscape and switch off its audio.'),
    )),
)
SECTION_HELP = (
    'Choose an output, set the mic path and adjust listening levels.',
    'Choose a timbre and set the playing style.',
    'Set the key, progression and chord timing.',
    'Set effects, assign the touch controls or turn on a filter sweep.',
    'Browse recordings and set how they play.',
    'Save or load the current settings.',
)
MENU_ITEMS = (('scene', 'Return to main screen', 'Show the moon-scape while audio continues.'),) + tuple(
    ('section_%d' % i, label, SECTION_HELP[i]) for i, (label, _) in enumerate(SECTIONS)
)
CHORD_FIELDS = (
    ('chord_degree', 'Degree', 'Choose the scale note the chord starts on. Degree 1 is the home note.', 0, 6),
    ('chord_quality', 'Quality', '', 0, len(CHORD_QUALITIES) - 1),
)
SUBMENU_KEYS = ('browse', 'chords', 'filter_lfo', 'effect_values')


def startup_options(data=None):
    data = data if isinstance(data, dict) else {}
    speaker = data.get('route') == 1
    return (data.get('output', True) in (True, 1),
            not speaker and data.get('mic', True) in (True, 1),
            int(speaker), data.get('direct') in (True, 1))


def wrap_help(text, width=61, limit=2):
    lines = ['']
    for word in text.split():
        if len(lines[-1]) + len(word) + 1 > width:
            if len(lines) == limit:
                lines[-1] = lines[-1][:width - 3].rstrip() + '...'
                break
            lines.append(word)
        else:
            lines[-1] = (lines[-1] + ' ' + word).strip()
    return lines


class App:
    def __init__(self, vs, e):
        self.v, self.e = vs.v, e
        self.s = settings()
        self.s['route'] = 0
        self.startup = startup_options()
        self.row = self.section = self.chord_index = 0
        self.page = 'scene'
        self.trail = []
        self.dialog = None
        self.frame = self.drawn_frame = None
        self.menu_background = None
        # The Deck has a second framebuffer for cached, offscreen drawing.
        self.cache_menu = sys.platform == 'esp32' and hasattr(self.v, 'copy_buffer')
        self.prev = (0, 0, 0)
        self.ready = self.done = False
        self.repeat_at = self.clock = self.step = self.chord_due = 0
        self.sample_rows = ()
        self.message = ''
        self.file_reader = None
        self.writer = Soundwriter(self.v) if hasattr(self.v, 'poll') else None
        self.key_due = 0
        self.last = time.ticks_ms()
        self.ui_due = 0
        self.menu_dirty = True
        self.view_state = None
        try:
            loaded = self.read_preset()
        except (OSError, ValueError):
            pass
        else:
            self.startup = startup_options(loaded.get('startup'))
            self.apply_preset(loaded)
        try:
            self.scene = read_scene(SCENE_PATH)
        except OSError:
            self.scene = None
            self.message = 'Install moon-scape.xbmr in /sd/soundscape.'
        except (ValueError, MemoryError) as exc:
            self.scene = None
            self.message = str(exc) or 'Not enough memory for moon-scape'
        if self.scene is None:
            self.page = 'menu'

    def start_audio(self):
        output, mic, route, direct = self.startup
        self.s['route'] = route
        try:
            if direct:
                if not self.e.set_room_direct(True):
                    raise RuntimeError('Room path could not be restored')
            if mic:
                self.e.arm_mic()
            if output:
                self.enable_output()
        except Exception as exc:
            self.handle_runtime_error('Startup', exc)
        self.menu_dirty = True
        self.ui_due = 0

    def enable_output(self):
        self.e.speakers(self.s)
        self.step = 0
        self.schedule_chord(reset=True)

    def read_preset(self):
        with open(STATE) as f:
            text = f.read(4097)
        if len(text) > 4096:
            raise ValueError('Preset too large')
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError('Invalid preset')
        loaded = settings(data, stored=True)
        if data.get('preset_version') != PRESET_VERSION and data.get('level') != loaded['level']:
            self.message = 'Older preset. Check Output level before saving again.'
        loaded['startup'] = data.get('startup')
        return loaded

    def preset_data(self):
        saved = settings(self.s)
        saved['startup'] = dict(output=bool(self.e.output), mic=bool(self.e.mic),
                                route=self.s['route'], direct=bool(self.e.room_direct))
        return saved

    def apply_preset(self, loaded):
        self.cancel_file()
        loaded.pop('startup', None)
        loaded['route'] = self.s['route']
        self.e.apply_settings(loaded, 0)
        self.s = loaded
        self.step = 0

    def schedule_chord(self, reset=False):
        duration = self.s['seconds']
        self.e.begin_chord(self.clock, duration, reset)
        self.chord_due = self.clock + duration * 1000

    def cancel_file(self):
        if self.file_reader is not None:
            reader, self.file_reader = self.file_reader, None
            self.message = 'Sample read cancelled'
            reader.close()

    def start_file(self, name):
        self.cancel_file()
        try:
            self.file_reader = ClipReader(ROOT + '/' + name, self.s['raw_rate'], self.s['raw_ch'])
        except (OSError, ValueError, MemoryError) as exc:
            self.message = str(exc)[:64] or 'Could not open sample'
            return False
        self.message = 'Reading sample from SD...'
        return True

    def service_file(self):
        # Run after mic/arp service and the mute/exit keys on every app tick.
        try:
            result = self.file_reader.step()
        except (OSError, ValueError, MemoryError) as exc:
            self.cancel_file()
            self.message = str(exc)[:64] or 'Could not read sample into memory'
            return
        if result is None:
            return
        self.e.set_clip(*result)
        self.file_reader = None
        if not self.s['layer_sample']:
            self.s['mode'] = MODE_SAMPLE
            if self.e.output:
                self.e.change_sound(self.s, self.step)
        if self.page == 'files':
            self.back()
        self.menu_dirty = True
        self.message = 'File loaded' if self.e.output else 'File loaded. Enable Output to hear it.'

    def action(self, action):
        self.message = ''
        if action in ('output', 'mic', 'exit'):
            self.cancel_file()
        if action == 'scene':
            self.show_scene()
        elif isinstance(action, int):
            self.chord_index = action
            self.enter('chord_fields')
        elif action.startswith('section_'):
            self.enter('section', int(action[8:]))
        elif action == 'output':
            if self.e.output:
                self.e.quiet()
                self.e.mic = False
            else:
                self.enable_output()
        elif action == 'mic':
            if self.e.mic:
                self.e.disarm_mic()
            elif self.s['route'] == 1:
                self.message = 'Select headphones for live mic'
            else:
                self.e.arm_mic()
        elif action == 'browse':
            try:
                self.sample_rows = tuple(('sample', name, 'Load this recording from the SD card.')
                                         for name in browse())
            except (OSError, ValueError) as exc:
                self.message = str(exc)[:64]
                return
            self.enter('files')
        elif action in ('chords', 'effect_values', 'filter_lfo'):
            self.enter(action)
        elif action == 'add_chord' and len(self.s['progression']) < MAX_CHORD_STEPS:
            self.s['progression'].append(0)
            self.s['qualities'].append(0)
            self.row = len(self.s['progression']) - 1
            self.update_chord()
        elif action == 'remove_chord' and len(self.s['progression']) > 1:
            self.s['progression'].pop()
            self.s['qualities'].pop()
            self.row = len(self.s['progression']) - 1
            self.update_chord()
        elif action == 'reset_fx':
            self.e.reset_effects(self.s)
            self.message = 'Effects reset'
        elif action == 'save':
            try:
                path = STATE
                with open(path + '.tmp', 'w') as f:
                    json.dump(self.preset_data(), f)
                os.rename(path + '.tmp', path)
            except OSError as exc:
                self.message = str(exc)[:64]
                return
            self.message = 'Preset and startup options saved'
        elif action == 'load':
            try:
                loaded = self.read_preset()
            except (OSError, ValueError) as exc:
                self.message = str(exc)[:64]
                return
            self.apply_preset(loaded)
            self.schedule_chord()
            if not self.message:
                self.message = 'Preset loaded'
        elif action == 'exit':
            self.done = True

    def setting_value(self, key):
        if key == 'room_path':
            return int(self.e.room_direct)
        if key == 'progression_preset':
            return progression_index(self.s)
        if key == 'chord_degree':
            return self.s['progression'][self.chord_index]
        if key == 'chord_quality':
            return self.s['qualities'][self.chord_index]
        if key in EFFECT_KEYS:
            return effect_value(self.s, key)
        return self.s.get(key)

    def nudge(self, item, old, delta):
        key, _, _, low, high = item
        if old is None:
            return low if delta > 0 else high
        if key == 'glide_ms':
            if delta > 0:
                return next((ms for ms in GLIDE_TIMES if ms > old), high)
            return next((ms for ms in reversed(GLIDE_TIMES) if ms < old), low)
        return max(low, min(high, old + delta * EFFECT_STEPS.get(key, 1)))

    def update_chord(self):
        if self.e.output:
            self.e.play(self.s, self.step)
            self.schedule_chord()

    def commit_setting(self, key, value):
        if value == self.setting_value(key):
            return
        if key == 'room_path':
            if not self.e.set_room_direct(bool(value)):
                self.message = 'Switch Output off before changing Room path'
            return
        if key == 'progression_preset':
            select_progression(self.s, value)
            self.step = 0
            self.update_chord()
            return
        if key in ('chord_degree', 'chord_quality'):
            field = 'progression' if key == 'chord_degree' else 'qualities'
            self.s[field][self.chord_index] = value
            self.update_chord()
            return
        if key in EFFECT_KEYS:
            self.s['effects'][key] = value
            self.e.update_effect(self.s, key)
            return
        previous_mode = self.s['mode']
        self.s[key] = value
        if key in ('route', 'mode'):
            self.cancel_file()
        if key == 'route':
            self.e.quiet()
            self.message = 'Route selected. Enable Output to listen.'
        elif key in ('mode', 'patch') and self.e.output:
            self.e.change_sound(self.s, self.step)
            # Keep the current chord and its deadline when switching the arp clock.
            if key == 'patch' or previous_mode not in DRONE_MODES or value not in DRONE_MODES:
                self.schedule_chord()
        elif key in ('root', 'scale', 'voicing'):
            self.update_chord()
        elif key == 'mic_gain':
            self.e.set_mic_gain(value)
        elif key == 'mic_agc':
            self.e.set_mic_agc(bool(value))
        elif key == 'mic_noise':
            self.e.set_mic_noise(value)
        elif key == 'mic_mix':
            self.e.set_mic_mix(value)
        elif key == 'mic_resonance':
            self.e.set_mic_resonance(value)
        elif key == 'level':
            self.e.set_level(value)
        elif key == 'synth_level':
            self.e.set_synth_level(value)
        elif key == 'sample_level':
            self.e.s.set_level(value)
        elif key == 'layer_sample':
            self.e.set_layer_sample(value)
        elif key in ('lfo_enabled', 'lfo_target', 'lfo_sync', 'lfo_period', 'lfo_chords', 'lfo_depth'):
            self.e.update_lfo(self.s)

    def menu(self):
        if self.page == 'menu':
            return 'Menu', MENU_ITEMS
        title = 'Menu / ' + SECTIONS[self.section][0]
        if self.page == 'effect_values':
            return title + ' / Effect values', EFFECT_VALUES
        if self.page == 'filter_lfo':
            return title + ' / Filter LFO', FILTER_LFO_MENUS[self.s['lfo_sync']]
        if self.page == 'chord_fields':
            return title + ' / Chord %d' % (self.chord_index + 1), CHORD_FIELDS
        if self.page == 'chords':
            chords = tuple((i, 'Chord %d' % (i + 1), 'Edit the degree and quality of this chord.')
                           for i in range(len(self.s['progression'])))
            return title + ' / Edit sequence', chords + (
                ('add_chord', 'Add chord', 'Add a chord. The sequence can hold up to eight.'),
                ('remove_chord', 'Remove last chord', 'Remove the last chord. Keep at least one chord.'),
            )
        if self.page == 'files':
            return title + ' / Browse', self.sample_rows
        return title, SECTIONS[self.section][1]

    def changed_view(self):
        self.menu_dirty = True
        self.ui_due = 0

    def enter(self, page, section=None):
        self.trail.append((self.page, self.section, self.row))
        self.page, self.row = page, 0
        if section is not None:
            self.section = section
        self.changed_view()

    def show_scene(self):
        if self.scene is None:
            self.message = 'The moon-scape is unavailable.'
            self.changed_view()
            return
        self.page = 'scene'
        self.trail.clear()
        self.dialog = None
        self.changed_view()

    def show_menu(self):
        self.page, self.row = 'menu', 0
        self.trail.clear()
        self.dialog = None
        self.changed_view()
        self.pause_writer()

    def pause_writer(self):
        if self.writer is not None:
            try:
                self.writer.leave()
            except OSError as exc:
                self.message = 'Could not save soundwriter.md. Check SD card. ' + str(exc)

    def keyboard(self, was_scene):
        writer = self.writer
        if not writer or (self.clock < self.key_due and was_scene == (self.page == 'scene')):
            return
        self.key_due = self.clock + 8
        writing = was_scene and self.page == 'scene' and self.s['mode'] == MODE_WRITER
        try:
            before = writer.drops
            writer.poll(writing, self.clock, self.e.output)
            if before is not writer.drops:
                self.ui_due = 0
        except (OSError, UnicodeError) as exc:
            self.show_menu()
            self.message = 'Writing stopped. Check soundwriter.md on the SD card. ' + str(exc)

    def back(self):
        if self.dialog is not None:
            self.dialog = None
            self.ui_due = 0
            return
        else:
            if self.page == 'files':
                self.cancel_file()
            if self.trail:
                self.page, self.section, self.row = self.trail.pop()
            else:
                self.show_scene()
        self.changed_view()

    def input(self, tp):
        if not tp or len(tp) < 7:
            return
        previous = self.prev
        if (self.ready and previous == (0, 0, 0) and not tp[3] & 3
                and not tp[5] and not tp[6] & 3):
            if self.dialog is None:
                self.touch(tp)
            return
        buttons = (tp[3] & 3, tp[5], tp[6] & 3)
        self.prev = buttons
        # The menu and exit buttons respond only once they have been released.
        if not self.ready:
            self.ready = buttons == (0, 0, 0)
            return
        bottom = buttons[0] & ~previous[0]
        ab = buttons[2] & ~previous[2]
        if bottom & 2:
            self.action('exit')
            return
        if bottom & 1:
            if self.page == 'scene' or self.scene is None:
                self.show_menu()
            else:
                self.show_scene()
            return
        if self.page == 'scene':
            self.touch(tp)
            return
        if ab & 2:
            self.back()
            return

        # Adjacent D-pad sectors count as one direction in a list. A shift
        # between them while a finger is held down should not move a row.
        left, right = (0x40, 0x04) if self.dialog is not None else (0x83, 0x38)
        direction = int(bool(buttons[1] & right)) - int(bool(buttons[1] & left))
        old_direction = int(bool(previous[1] & right)) - int(bool(previous[1] & left))
        if direction != old_direction:
            self.repeat_at = self.clock + 420
        elif direction and self.clock >= self.repeat_at:
            self.repeat_at = self.clock + 130
        else:
            direction = 0
        if self.dialog is not None:
            item, draft = self.dialog
            if direction:
                value = self.nudge(item, draft, direction)
                if value != draft:
                    self.dialog = item, value
                    self.ui_due = 0
            if ab & 1:
                item, draft = self.dialog
                self.dialog = None
                self.commit_setting(item[0], draft)
                self.changed_view()
            return
        if direction or ab & 1:
            _, items = self.menu()
            if items:
                row = max(0, min(len(items) - 1, self.row + direction))
                if row != self.row:
                    self.row = row
                    self.message = ''
                    self.changed_view()
                if ab & 1:
                    item = items[self.row]
                    if self.page == 'files':
                        self.start_file(item[1])
                    elif len(item) == 5:
                        self.dialog = item, self.setting_value(item[0])
                        self.message = ''
                        self.ui_due = 0
                    else:
                        self.action(item[0])
                        self.changed_view()
        if self.dialog is None:
            self.touch(tp)

    def touch(self, tp):
        if tp[0] != 255 or (tp[1] != 255 and tp[2] != 255):
            if self.e.gesture(self.s, tp[2], tp[1], tp[0]) and self.page != 'scene':
                self.menu_dirty = True

    def value(self, key):
        return self.format_value(key, self.setting_value(key))

    def format_value(self, key, value):
        if isinstance(key, int):
            return '%d / %s' % (self.s['progression'][key] + 1, CHORD_QUALITIES[self.s['qualities'][key]])
        if key == 'chord_degree':
            return str(value + 1)
        if key == 'chord_quality':
            return CHORD_QUALITIES[value]
        if key in EFFECT_KEYS:
            if key == 'arp_balance':
                return '%d / %d' % (value, 100 - value)
            if key == 'reverb_tail':
                return '%d.%02d s' % (value // 100, value % 100)
            if key == 'delay_ms':
                return '%d ms' % value
            if key == 'notch_sweep' and value == 0:
                return 'Off'
            if key == 'pan':
                return ('%d%% %s' % (abs(value), 'L' if value < 0 else 'R')) if value else 'Centre'
            return '%d%%' % value
        if key == 'output':
            return 'On' if self.e.output else 'Off'
        if key == 'mic':
            return 'Live' if self.e.live else 'Armed' if self.e.mic else 'Off'
        if key == 'route':
            return 'Speakers' if value == 1 else 'Headphones'
        if key == 'room_path':
            return 'Direct + FX' if value else 'Processed'
        if key == 'mode':
            return MODES[value]
        if key == 'patch':
            return PATCHES[value].name
        if key == 'arp_pattern':
            return ARP_PATTERNS[value]
        if key == 'arp_rate':
            return '%d ms' % ARP_RATES[value]
        if key == 'arp_octaves':
            return str(value)
        if key == 'progression_preset':
            return 'Custom' if value is None else PROGRESSIONS[value][0]
        if key in ('map_x', 'map_y', 'map_slider'):
            return CONTROL_TARGETS[value][0]
        if key == 'root':
            return KEYS[value]
        if key == 'scale':
            return SCALE_NAMES[value]
        if key in ('mic_agc', 'layer_sample', 'lfo_enabled'):
            return TOGGLES[value]
        if key == 'raw_ch':
            return 'Mono' if value == 1 else 'Stereo'
        if key == 'voicing':
            return ('Closed', 'Open', 'Wide')[value]
        if key == 'mic_gain':
            return '%d dB' % value
        if key == 'mic_noise':
            return MIC_NOISE_NAMES[value]
        if key == 'glide_ms':
            return '%d.%02d s' % (value // 1000, value % 1000 // 10) if value else 'Off'
        if key == 'lfo_target':
            return LFO_TARGET_NAMES[value - 1]
        if key == 'lfo_sync':
            return LFO_TIMING_NAMES[value]
        if key == 'lfo_chords':
            return LFO_CHORD_NAMES[value]
        if key == 'lfo_period':
            return '%d.%d s' % (value // 10, value % 10)
        if key in ('mic_mix', 'mic_resonance', 'level', 'synth_level', 'sample_level', 'lfo_depth'):
            return '%d%%' % value
        return '%d s' % value if value is not None else ''

    def item_help(self, item, value, draft=False):
        key, _, text = item[:3]
        if key == 'patch':
            return PATCHES[value].description
        if key in ('map_x', 'map_y', 'map_slider'):
            return CONTROL_TARGETS[value][1]
        if key in CHOICE_HELP and value is not None:
            info = CHOICE_HELP[key][value - 1 if key in ('lfo_target', 'raw_ch') else value]
            if draft and key == 'progression_preset':
                info += ' Applying replaces your sequence.'
            return info
        if filter_lfo_targets(self.s) & FILTER_LFO_MASKS.get(key, 0):
            return 'The LFO controls this filter. This manual value takes effect when the sweep stops.'
        return text

    def prepare_menu(self):
        title, items = self.menu()
        count = len(items)
        first = max(0, min(self.row - 3, count - VISIBLE_ROWS))
        active_filters = filter_lfo_targets(self.s)
        shown = tuple((key, label, 'LFO' if active_filters & FILTER_LFO_MASKS.get(key, 0)
                       else self.value(key)) for key, label, *_ in items[first:first + VISIBLE_ROWS])
        if count:
            item = items[self.row]
            text = self.item_help(item, self.setting_value(item[0]))
        else:
            text = 'Put 24 kHz, 16-bit WAV or PCM files in /sd/soundscape/samples.'
        return title, shown, self.row - first, first, count, wrap_help(text)

    def prepare(self):
        if self.page == 'scene':
            index = self.clock // SCENE_FRAME_MS % self.scene[4]
            drops = ()
            if self.writer and self.writer.animate and self.writer.drops:
                try:
                    drops = self.writer.visible(self.clock)
                except (MemoryError, NotImplementedError, TypeError) as exc:
                    # An animation failure must not abandon unsaved text.
                    self.writer.animate = False
                    self.writer.drops = ()
                    self.report_runtime_error('Letter animation', exc, self.e.live)
            if (drops or self.frame is None or self.frame[0] != 'scene'
                    or self.frame[1] != index or self.frame[3]):
                self.frame = ('scene', index, self.scene, drops, self.clock)
            return

        output = bool(self.e.output)
        mic = self.value('mic')
        meter = -1
        if self.e.live and isinstance(self.e.mic_peak, int):
            peak = self.e.mic_peak
            meter = 9 if peak >= 32500 else sum(peak >= threshold for threshold in INPUT_METER_STEPS)
        notice = self.e.mic_status
        message = notice if isinstance(notice, str) and notice else self.message
        state = output, mic, meter, message, self.dialog
        previous = self.view_state
        cursor = CURSOR_HEIGHTS[self.clock // MENU_FRAME_MS % len(CURSOR_HEIGHTS)]
        if self.dialog is not None:
            cursor = 0
        if not self.menu_dirty and state == previous and self.frame is not None:
            if self.frame[0] == 'menu' and self.frame[-1] != cursor:
                self.frame = self.frame[:-1] + (cursor,)
            return
        if self.menu_dirty or previous is None or state[:2] != previous[:2]:
            self.menu_snapshot = self.prepare_menu()
        self.menu_dirty = False
        self.view_state = state
        status = '%s %s   MIC %s' % (self.value('route').upper(), 'ON' if output else 'OFF', mic.upper())
        if meter >= 0:
            status += '   ' + ('CLIP' if meter == 9 else 'IN [' + '#' * meter + '-' * (8 - meter) + ']')
        dialog = None
        if self.dialog is not None:
            item, draft = self.dialog
            if previous and previous[-1] == self.dialog and self.frame[0] == 'menu':
                dialog = self.frame[4]
            else:
                help_text = self.item_help(item, draft, True)
                dialog = item[1], self.format_value(item[0], draft), wrap_help(help_text, 43, 3)
        self.frame = ('menu', self.menu_snapshot, status, wrap_help(message) if message else None,
                      dialog, cursor)

    def draw(self, event=None):
        frame, v = self.frame, self.v
        try:
            if frame is None or (not event and frame is self.drawn_frame):
                return
            v.set_draw_color(1)
            v.set_dither(16)
            if frame[0] == 'scene':
                self.menu_background = None
                v.set_bitmap_mode(0)
                v.draw_image(0, 0, frame[2], frame[1])
                if frame[3]:
                    v.set_bitmap_mode(1)
                    try:
                        for drop in frame[3]:
                            drop.draw(v, frame[4], self.writer.splash)
                    finally:
                        v.set_draw_color(1)
                        v.set_dither(16)
                        v.set_bitmap_mode(0)
            else:
                if event:
                    self.menu_background = None
                self.draw_menu(*frame[1:])
            self.drawn_frame = frame
        finally:
            v.finished()

    def draw_menu(self, menu, status, message, dialog, cursor):
        v = self.v
        title, rows, selected, first, count, help_lines = menu
        label = dialog[0] if dialog else None
        background = title, rows, first, count, label
        if self.cache_menu:
            # Cursor, meter, help and draft changes only draw their own layer.
            if background != self.menu_background:
                v.switch_buffer(1)
                try:
                    v.clear_buffer()
                    self.draw_menu_background(*background)
                finally:
                    v.switch_buffer(0)
                self.menu_background = background
            v.copy_buffer(0, 1)
        else:
            self.draw_menu_background(*background)

        v.set_font(FONT)
        v.draw_str(388 - v.get_str_width(status), 20, status)
        if count > VISIBLE_ROWS:
            v.draw_str(350, 50, '%d/%d' % (first + selected + 1, count))
        if count and cursor:
            y = 71 + selected * 18
            v.draw_triangle(17, y-cursor, 28, y, 17, y+cursor)
        for index, line in enumerate(message or (() if dialog else help_lines)):
            v.draw_str(12, 214 + index * 12, line)
        if dialog:
            self.draw_dialog_value(*dialog[1:])

    def draw_menu_background(self, title, rows, first, count, dialog_label):
        v = self.v
        v.set_draw_color(1)
        v.set_dither(16)
        v.set_font('u8g2_font_profont22_mf')
        v.draw_str(12, 22, 'Soundscape')
        v.draw_h_line(12, 32, 376)
        v.set_font('u8g2_font_profont15_mf')
        v.draw_str(12, 51, title)
        v.set_dither(7)
        v.draw_h_line(12, 58, 376)
        for index, (key, label, value) in enumerate(rows):
            y = 75 + index * 18
            v.set_dither(16)
            submenu = isinstance(key, int) or key in SUBMENU_KEYS or key.startswith('section_')
            if key == 'sample':
                v.draw_utf8(38, y, label[:42])
            else:
                v.draw_str(38, y, label[:43] if not value else label[:24])
            if value:
                v.draw_str((355 if submenu else 374) - v.get_str_width(value), y, value)
            if submenu:
                v.draw_str(372, y, '>')
            v.set_dither(5)
            v.draw_h_line(12, y + 5, 362)
        v.set_dither(16)
        if count > VISIBLE_ROWS:
            v.set_dither(6)
            v.draw_v_line(385, 63, 123)
            v.set_dither(16)
            v.draw_box(384, 63 + first * 123 // count, 2, VISIBLE_ROWS * 123 // count)
        v.draw_h_line(12, 200, 376)
        if dialog_label is not None:
            self.draw_dialog_background(dialog_label)

    def draw_dialog_background(self, label):
        v = self.v
        v.set_draw_color(0)
        v.draw_rbox(55, 55, 290, 139, 5)
        v.set_draw_color(1)
        v.draw_rframe(55, 55, 290, 139, 5)
        v.set_font('u8g2_font_profont15_mf')
        v.draw_str(69, 75, label)
        v.draw_h_line(69, 84, 262)
        v.set_font('u8g2_font_profont22_mf')
        v.draw_str(72, 114, '<')
        v.draw_str(318, 114, '>')
        v.draw_h_line(69, 124, 262)
        v.set_font(FONT)
        v.draw_rframe(198, 166, 62, 21, 3)
        v.draw_str(205, 180, 'B Cancel')
        v.draw_rbox(267, 166, 64, 21, 3)
        v.set_draw_color(0)
        v.draw_str(276, 180, 'A Apply')
        v.set_draw_color(1)

    def draw_dialog_value(self, value, lines):
        v = self.v
        v.set_font('u8g2_font_profont22_mf')
        # Keep long effect names clear of the arrows.
        if v.get_str_width(value) > 216:
            v.set_font('u8g2_font_profont15_mf')
        v.draw_str(200 - v.get_str_width(value) // 2, 114, value)
        v.set_font(FONT)
        for index, line in enumerate(lines):
            v.draw_str(69, 137 + index * 11, line)

    def tick(self):
        now = time.ticks_ms()
        elapsed = max(0, time.ticks_diff(now, self.last))
        self.clock += elapsed
        self.last = now
        if not self.v.active:
            if self.ready:
                self.pause_writer()
            if self.e.output or self.e.mic:
                self.e.quiet()
                self.e.mic = False
            if self.file_reader is not None:
                self.cancel_file()
            self.ready = False
            return
        stage = 'Touch'
        try:
            tp = self.v.get_tp_keys()
            # Service the mic before menu actions that can read the SD card.
            # Exit takes priority over audio work. Opening the menu keeps audio running.
            urgent = tp and len(tp) >= 7 and tp[3] & ~self.prev[0] & 2
            if not urgent and self.e.live:
                stage = 'Mic'
                self.e.poll_live(self.clock)
            stage = 'Controls'
            was_scene = self.page == 'scene'
            self.input(tp)
            if self.done:
                return
            if self.e.output and self.clock >= self.chord_due:
                stage = 'Chord'
                self.step += 1
                self.e.play(self.s, self.step)
                self.schedule_chord()
            stage = 'Soundwriter'
            self.keyboard(was_scene)
            if self.e.output:
                stage = 'Effects'
                self.e.service_touch(self.clock)
                stage = 'Arp'
                self.e.tick_arp(self.s, self.clock)
                if self.writer and self.writer.steps:
                    self.writer.step(self.e, self.s, self.clock)
                stage = 'Modulation'
                self.e.tick_modulation(self.clock)
                stage = 'Playback'
                self.e.render(self.clock)
            if self.writer and self.page == 'scene' and self.writer.document.due is not None:
                if self.clock >= self.writer.document.due:
                    stage = 'Saving soundwriter.md'
                    try:
                        self.writer.document.flush()
                    except OSError as exc:
                        self.show_menu()
                        self.message = 'Could not save soundwriter.md. Check SD card. ' + str(exc)
            if self.file_reader is not None:
                stage = 'Samples'
                self.service_file()
        except Exception as exc:
            self.handle_runtime_error(stage, exc)
        if self.clock >= self.ui_due:
            self.prepare()
            interval = MENU_FRAME_MS
            if self.page == 'scene':
                interval = DROP_FRAME_MS if self.writer and self.writer.drops else SCENE_FRAME_MS
            self.ui_due = self.clock + interval - self.clock % interval

    def handle_runtime_error(self, stage, error):
        monitoring = self.e.live
        try:
            self.e.quiet()
        finally:
            try:
                self.cancel_file()
            finally:
                self.show_menu()
                self.report_runtime_error(stage, error, monitoring)

    def report_runtime_error(self, stage, error, monitoring):
        self.message = '%s: %s' % (stage, error)
        self.ui_due = 0
        printer = getattr(sys, 'print_exception', None)
        if printer is None:
            return
        try:
            with open(ERROR_LOG, 'w') as log:
                log.write('%s / %s / %s / Mic %s\n' % (
                    TITLE, stage, self.value('room_path'), 'Live' if monitoring else 'Off'))
                printer(error, log)
        except OSError:
            printer(error)

def main(vs, args):
    el = esclib.esclib()
    e = app = None
    try:
        e = Engine()
        app = App(vs, e)
        vs.v.print(el.display_mode(False))
        app.prepare()
        vs.v.callback(app.draw)
        startup_pending = True
        while not app.done and vs.v.callback_exists():
            if startup_pending and vs.v.active:
                startup_pending = False
                app.start_audio()
            app.tick()
            time.sleep_ms(1 if e.output else 30)
    finally:
        try:
            if e is not None:
                e.power_off()
            else:
                audio.power(False)
        finally:
            try:
                vs.v.callback(None)
            finally:
                try:
                    if app:
                        app.cancel_file()
                        if app.writer:
                            app.writer.leave()
                finally:
                    try:
                        if e:
                            e.close()
                    finally:
                        vs.v.print(el.display_mode(True))


if __name__ == '__main__':
    main(pdeck.VirtualScreen(), None)
