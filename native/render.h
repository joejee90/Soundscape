#ifndef SOUNDSCAPE_RENDER_H
#define SOUNDSCAPE_RENDER_H

#include <stddef.h>
#include <stdint.h>

enum {
    DSP_RATE = 24000, DSP_BLOCK = 768, DSP_VOICES = 7, DSP_TABLE_FRAMES = 4,
    DSP_RESONATORS = 4,
    DSP_STAGES = 16, DSP_PREDELAY = 384, DSP_HISTORY = 119613 + DSP_STAGES,
    DSP_DEFAULT_TAIL = 185, DSP_MAX_TAIL = 500, DSP_MIN_TAIL = 30,
    DSP_PITCH = 0, DSP_VOLUME, DSP_MORPH, DSP_ADSR, DSP_MOTION, DSP_ON, DSP_OFF, DSP_STOP, DSP_RENOTE
};

typedef struct {
    float value, target, step;
    unsigned left;
} Ramp;

typedef struct {
    unsigned attack, decay, release;
    float sustain;
} Envelope;

typedef struct {
    uint32_t tick;
    unsigned command;
    uint32_t increment;
    Envelope envelope;
} Onset;

typedef struct {
    uint32_t phase, increment, next_pitch;
    Ramp pitch, volume, morph, amp, motion;
    Envelope envelope;
    unsigned motion_frames, stage;
    Onset next;
} Voice;

typedef struct {
    float b0, b1, b2, a1, a2;
} Coefficients;

typedef struct {
    Coefficients current, target, steps, preset;
    float memory[2][2];
    unsigned remaining;
    unsigned active;
} ToneFilter;

typedef struct {
    float hz, b, a1, a2;
    float z1, z2;
} Resonator;

typedef struct {
    Resonator current[DSP_RESONATORS], previous[DSP_RESONATORS];
    float target[DSP_RESONATORS];
    Ramp gain, blend;
    unsigned pending;
} Resonances;

typedef struct {
    float history[DSP_HISTORY], predelay[DSP_PREDELAY][2], damping[2][3];
    unsigned pos[DSP_STAGES], delay[DSP_STAGES], previous[DSP_STAGES];
    unsigned predelay_pos, tail, tail_pending;
    Ramp retime, mix;
} Wash;

typedef struct {
    uint32_t magic;
    Voice voices[DSP_VOICES];
    int16_t table[DSP_TABLE_FRAMES][256];
    unsigned table_frames;
    ToneFilter filters[2];
    Resonances resonances;
    Wash wash;
    Ramp mic_gain, sample_speed, sample_gain;
    float mic_last, mic_envelope, mic_noise_scale, mic_join_from;
    unsigned mic_present, mic_join_remaining, mic_wet_only;
    float clip_pos;
    unsigned sample_playing;
} SoundscapeDSP;

void dsp_init(SoundscapeDSP *dsp);
void dsp_reset(SoundscapeDSP *dsp);
void dsp_tail(SoundscapeDSP *dsp, unsigned hundredths);
void dsp_mix(SoundscapeDSP *dsp, float mix);
void dsp_filter(SoundscapeDSP *dsp, unsigned slot, float hz, float q, unsigned frames);
void dsp_filter_enable(SoundscapeDSP *dsp, unsigned slot, unsigned active);
void dsp_voice(SoundscapeDSP *dsp, unsigned slot, unsigned command, const float *values,
               unsigned frames, uint32_t tick);
void dsp_sample(SoundscapeDSP *dsp, unsigned command, float value, unsigned frames);
void dsp_mic(SoundscapeDSP *dsp, float gain, unsigned frames);
void dsp_mic_wet_only(SoundscapeDSP *dsp, unsigned enabled);
void dsp_mic_noise(SoundscapeDSP *dsp, unsigned setting);
void dsp_resonance_gain(SoundscapeDSP *dsp, float gain, unsigned frames);
void dsp_resonance_notes(SoundscapeDSP *dsp, const float *notes);
void dsp_render(SoundscapeDSP *dsp, uint8_t *output, const uint8_t *mic,
                const uint8_t *clip, size_t clip_frames, unsigned clip_channels, uint32_t tick);
void dsp_render_block(SoundscapeDSP *dsp, uint8_t *output, const uint8_t *mic,
                      const uint8_t *clip, size_t clip_frames, unsigned clip_channels,
                      uint32_t tick, unsigned mic_gap);
void dsp_render_frames(SoundscapeDSP *dsp, uint8_t *output, const uint8_t *mic,
                       const uint8_t *clip, size_t clip_frames, unsigned clip_channels,
                       uint32_t tick, unsigned mic_gap, size_t frames);
int16_t dsp_read(const uint8_t *pcm);

#define DSP_MAGIC UINT32_C(0x53434e44)
#endif
