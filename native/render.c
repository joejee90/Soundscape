#include "render.h"

#include <math.h>
#include <string.h>

#define PCM_SCALE (1.0f / 32768.0f)
#define FRAME_RAMP 480u
#define SQRT_HALF 0.7071067811865475f
#define WASH_BASE 43934u
#define WASH_LONG (DSP_MAX_TAIL * (DSP_RATE / 100u) - DSP_PREDELAY - 3u)
#define CAPACITY(base) (((base) * WASH_LONG + WASH_BASE - 1) / WASH_BASE)
#define RESONANCE_Q 32.0f
#define RESONANCE_RETUNE (DSP_RATE * 12u / 100u)
#define MIC_JOIN_FRAMES (DSP_RATE / 500u)

enum { D1=11, D2=23, D3=47, D4=97, D5=193, D6=397, D7=797, D8=1297, D9=1999,
       D10=2861, D11=3863, D12=5039, D13=7001, D14=9011, D15=11027, D16=271 };
static const unsigned base[DSP_STAGES] =
    {D1,D2,D3,D4,D5,D6,D7,D8,D9,D10,D11,D12,D13,D14,D15,D16};
static const unsigned capacity[DSP_STAGES] =
    {CAPACITY(D1),CAPACITY(D2),CAPACITY(D3),CAPACITY(D4),CAPACITY(D5),CAPACITY(D6),
     CAPACITY(D7),CAPACITY(D8),CAPACITY(D9),CAPACITY(D10),CAPACITY(D11),CAPACITY(D12),
     CAPACITY(D13),CAPACITY(D14),CAPACITY(D15),CAPACITY(D16)};
_Static_assert(CAPACITY(D1)+CAPACITY(D2)+CAPACITY(D3)+CAPACITY(D4)+CAPACITY(D5)+CAPACITY(D6)+
               CAPACITY(D7)+CAPACITY(D8)+CAPACITY(D9)+CAPACITY(D10)+CAPACITY(D11)+CAPACITY(D12)+
               CAPACITY(D13)+CAPACITY(D14)+CAPACITY(D15)+CAPACITY(D16)<=DSP_HISTORY,
               "Wash history must fit");
static const float gain[DSP_STAGES] = {
    0.9985938542f, 0.9970621319f, 0.9940057322f, 0.9876682912f,
    0.9756134474f, 0.9504831987f, 0.9030716780f, 0.8471190426f,
    0.7743627339f, 0.6935145157f, 0.6100829514f, 0.5248745986f,
    0.4083716225f, 0.3157831037f, 0.2439994733f, 0.9659273083f
};
static const float polarity[DSP_STAGES] = {1,-1,1,1,-1,1,1,-1,1,1,-1,1,1,-1,1,1};
static const Coefficients unity = {1,0,0,0,0};

static void ramp(Ramp *r, float target, unsigned frames)
{
    r->target = target;
    r->left = frames;
    if (frames)
        r->step = (target - r->value) / frames;
    else
        r->value = target;
}

static inline float next(Ramp *r)
{
    if (r->left)
        r->value = --r->left ? r->value + r->step : r->target;
    return r->value;
}

static void set_delays(Wash *wash, unsigned tail)
{
    unsigned total = tail * (DSP_RATE / 100u) - DSP_PREDELAY - 3u;
    unsigned path = 0, previous = 0;
    for (unsigned i = 0; i < DSP_STAGES; ++i) {
        path += base[i];
        /* 64-bit multiplication is confined to this setting change. */
        unsigned end = (uint64_t)path * total / WASH_BASE;
        wash->delay[i] = end - previous;
        previous = end;
    }
}

static void begin_retime(Wash *wash)
{
    for (unsigned i = 0; i < DSP_STAGES; ++i)
        wash->previous[i] = wash->delay[i];
    wash->tail = wash->tail_pending;
    set_delays(wash, wash->tail);
    ramp(&wash->retime, 0, 0);
    ramp(&wash->retime, 1, 960);
}

void dsp_tail(SoundscapeDSP *dsp, unsigned tail)
{
    dsp->wash.tail_pending = tail;
}

void dsp_mix(SoundscapeDSP *dsp, float mix)
{
    if (dsp->wash.mix.target != mix)
        ramp(&dsp->wash.mix, mix, FRAME_RAMP);
}

static float wet(float *history, float sample)
{
    float value = (sample + 3 * history[0] + 3 * history[1] + history[2]) * 0.25f;
    history[2] = history[1];
    history[1] = history[0];
    history[0] = sample;
    float magnitude = value < 0 ? -value : value;
    if (magnitude <= 0.8f)
        return value;
    float excess = magnitude - 0.8f;
    float limited = 0.8f + excess / (1 + 5 * excess);
    return value < 0 ? -limited : limited;
}

static inline unsigned read_index(unsigned pos, unsigned distance, unsigned size)
{
    return pos >= distance ? pos - distance : pos + size - distance;
}

static void wash_frame(Wash *wash, float *left, float *right, float room_send)
{
    unsigned pos = wash->predelay_pos;
    float x = wash->predelay[pos][0], y = wash->predelay[pos][1];
    wash->predelay[pos][0] = *left + room_send;
    wash->predelay[pos][1] = *right + room_send;
    wash->predelay_pos = ++pos == DSP_PREDELAY ? 0 : pos;
    float transition = next(&wash->retime);
    float *history = wash->history;
    for (unsigned stage = 0; stage < DSP_STAGES; ++stage) {
        unsigned index = wash->pos[stage], size = capacity[stage];
        float delayed = history[read_index(index, wash->delay[stage], size)];
        if (transition < 1) {
            float old = history[read_index(index, wash->previous[stage], size)];
            delayed = old + transition * (delayed - old);
        }
        delayed *= gain[stage];
        history[index] = y;
        wash->pos[stage] = ++index == size ? 0 : index;
        history += size;
        float sign = polarity[stage];
        y = SQRT_HALF * (delayed - sign * x);
        x = SQRT_HALF * (x + sign * delayed);
    }
    float mix = next(&wash->mix), dry = 1 - mix;
    *left = dry * *left + mix * wet(wash->damping[0], x);
    *right = dry * *right + mix * wet(wash->damping[1], y);
}

void dsp_init(SoundscapeDSP *dsp)
{
    memset(dsp, 0, sizeof(*dsp));
    dsp->magic = DSP_MAGIC;
    dsp->sample_speed.value = dsp->sample_speed.target = 1;
    for (unsigned i = 0; i < 2; ++i)
        dsp->filters[i].current = dsp->filters[i].target = dsp->filters[i].preset = unity;
    dsp->wash.tail = dsp->wash.tail_pending = DSP_DEFAULT_TAIL;
    dsp->wash.retime.value = 1;
    set_delays(&dsp->wash, DSP_DEFAULT_TAIL);
}

void dsp_reset(SoundscapeDSP *dsp)
{
    /* Keep authored settings and wavetable; clear all playback and audio history. */
    for (unsigned i = 0; i < DSP_VOICES; ++i) {
        dsp_voice(dsp, i, DSP_STOP, NULL, 0, 0);
        dsp->voices[i].phase = 0;
    }
    dsp_sample(dsp, DSP_STOP, 0, 0);
    memset(dsp->wash.history, 0, sizeof(dsp->wash.history));
    memset(dsp->wash.predelay, 0, sizeof(dsp->wash.predelay));
    memset(dsp->wash.damping, 0, sizeof(dsp->wash.damping));
    memset(dsp->wash.pos, 0, sizeof(dsp->wash.pos));
    dsp->wash.predelay_pos = 0;
    dsp->wash.tail = dsp->wash.tail_pending;
    set_delays(&dsp->wash, dsp->wash.tail);
    ramp(&dsp->wash.retime, 1, 0);
    ramp(&dsp->wash.mix, dsp->wash.mix.target, 0);
    memset(&dsp->resonances, 0, sizeof(dsp->resonances));
    ramp(&dsp->mic_gain, 0, 0);
    dsp->mic_last = dsp->mic_envelope = dsp->mic_join_from = 0;
    dsp->mic_present = dsp->mic_join_remaining = 0;
    for (unsigned i = 0; i < 2; ++i) {
        ToneFilter *filter = &dsp->filters[i];
        memset(filter->memory, 0, sizeof(filter->memory));
        filter->current = filter->target;
        filter->remaining = 0;
    }
}

static void set_coefficients(ToneFilter *filter, Coefficients target, unsigned frames)
{
    filter->target = target;
    filter->remaining = frames;
    if (!frames) {
        filter->current = target;
        return;
    }
    float scale = 1.0f / frames;
    Coefficients old = filter->current;
    filter->steps = (Coefficients) {
        (target.b0-old.b0)*scale, (target.b1-old.b1)*scale, (target.b2-old.b2)*scale,
        (target.a1-old.a1)*scale, (target.a2-old.a2)*scale
    };
}

void dsp_filter(SoundscapeDSP *dsp, unsigned slot, float hz, float q, unsigned frames)
{
    float angle = hz * (6.28318530718f / DSP_RATE);
    float cosine = cosf(angle), alpha = sinf(angle) / (2 * q);
    float scale = 1 / (1 + alpha);
    Coefficients c = {0,0,0,-2 * cosine * scale,(1 - alpha) * scale};
    if (slot == 0) {
        c.b0 = c.b2 = (1 - cosine) * scale * 0.5f;
        c.b1 = 2 * c.b0;
    } else {
        c.b0 = c.b2 = scale;
        c.b1 = c.a1;
    }
    ToneFilter *filter = &dsp->filters[slot];
    filter->preset = c;
    if (filter->active)
        set_coefficients(filter, c, frames);
}

void dsp_filter_enable(SoundscapeDSP *dsp, unsigned slot, unsigned active)
{
    ToneFilter *filter = &dsp->filters[slot];
    filter->active = active;
    set_coefficients(filter, active ? filter->preset : unity, FRAME_RAMP);
}

static inline void advance_filter(ToneFilter *filter)
{
    if (!filter->remaining)
        return;
    if (!--filter->remaining) {
        filter->current = filter->target;
        if (!filter->active)
            memset(filter->memory, 0, sizeof(filter->memory));
        return;
    }
    filter->current.b0 += filter->steps.b0;
    filter->current.b1 += filter->steps.b1;
    filter->current.b2 += filter->steps.b2;
    filter->current.a1 += filter->steps.a1;
    filter->current.a2 += filter->steps.a2;
}

static inline float filtered(ToneFilter *filter, unsigned channel, float input)
{
    Coefficients *c = &filter->current;
    float *memory = filter->memory[channel];
    float value = c->b0 * input + memory[0];
    memory[0] = c->b1 * input - c->a1 * value + memory[1];
    memory[1] = c->b2 * input - c->a2 * value;
    return value;
}

static uint32_t phase_step(float hz)
{
    return (uint32_t)(hz * (4294967296.0f / DSP_RATE));
}

static void note_on(Voice *v)
{
    ramp(&v->amp, 1.0f, v->envelope.attack);
    v->stage = 1;
    ramp(&v->motion, 0, 0);
    ramp(&v->motion, 1, v->motion_frames);
}

void dsp_voice(SoundscapeDSP *dsp, unsigned slot, unsigned command, const float *values,
               unsigned frames, uint32_t tick)
{
    Voice *v = &dsp->voices[slot];
    Onset *event = &v->next;
    if (tick && (command == DSP_PITCH || command == DSP_ADSR || command == DSP_ON)) {
        if (tick != event->tick) {
            event->tick = tick;
            event->command = 0;
        }
        event->command |= 1u << command;
        if (command == DSP_PITCH)
            event->increment = phase_step(values[0]);
        if (command == DSP_ADSR)
            event->envelope = (Envelope){frames,(unsigned)values[0],(unsigned)values[2],values[1]};
        return;
    }
    switch (command) {
    case DSP_PITCH:
        v->increment = phase_step(values[0]);
        ramp(&v->pitch, (float)v->increment, frames);
        break;
    case DSP_VOLUME: ramp(&v->volume, values[0], frames); break;
    case DSP_MORPH: ramp(&v->morph, values[0], frames); break;
    case DSP_ADSR:
        v->envelope = (Envelope){frames,(unsigned)values[0],(unsigned)values[2],values[1]};
        break;
    case DSP_MOTION: v->motion_frames = frames; break;
    case DSP_ON: note_on(v); break;
    case DSP_OFF:
        v->stage = 0;
        ramp(&v->amp, 0, v->envelope.release);
        break;
    case DSP_STOP:
        v->stage = v->next.command = 0;
        ramp(&v->amp, 0, frames);
        break;
    case DSP_RENOTE:
        /* Fade the old pitch to zero before starting the new note's attack. */
        v->next.command = 0;
        v->next_pitch = phase_step(values[0]);
        v->stage = 2;
        ramp(&v->amp, 0, frames);
        break;
    }
}

static float wavetable(const int16_t *table, unsigned index, float fraction)
{
    float a = table[index], b = table[(index + 1) & 255u];
    return a + fraction * (b - a);
}

static float voice_frame(SoundscapeDSP *dsp, Voice *v, uint32_t tick)
{
    if (v->next.command && (int32_t)(tick - v->next.tick) >= 0) {
        unsigned command = v->next.command;
        if (command & (1u << DSP_PITCH)) {
            v->increment = v->next.increment;
            ramp(&v->pitch, (float)v->increment, 0);
        }
        if (command & (1u << DSP_ADSR))
            v->envelope = v->next.envelope;
        if (command & (1u << DSP_ON))
            note_on(v);
        v->next.command = 0;
    }
    float volume = next(&v->volume), morph = next(&v->morph);
    if (v->pitch.left)
        v->increment = (uint32_t)next(&v->pitch);
    float amp = next(&v->amp);
    if (v->stage && !v->amp.left) {
        if (v->stage == 2) {
            v->phase = 0;
            v->increment = v->next_pitch;
            ramp(&v->pitch, (float)v->next_pitch, 0);
            note_on(v);
        } else {
            v->stage = 0;
            ramp(&v->amp, v->envelope.sustain, v->envelope.decay);
        }
    }
    if (!amp || !volume)
        return 0;
    if (v->motion_frames)
        morph *= next(&v->motion);
    uint32_t phase = v->phase;
    v->phase += v->increment;
    unsigned index = phase >> 24;
    float fraction = ((phase >> 16) & 255u) * (1.0f / 256.0f);
    float position = morph * (dsp->table_frames - 1);
    unsigned frame = (unsigned)position;
    float sample = wavetable(dsp->table[frame], index, fraction);
    if (frame + 1 < dsp->table_frames) {
        float other = wavetable(dsp->table[frame + 1], index, fraction);
        sample += (position - frame) * (other - sample);
    }
    return sample * (PCM_SCALE * volume * amp);
}

int16_t dsp_read(const uint8_t *pcm)
{
    int32_t value = (int32_t)pcm[0] | (int32_t)pcm[1] << 8;
    return value < 32768 ? value : value - 65536;
}

void dsp_sample(SoundscapeDSP *dsp, unsigned command, float value, unsigned frames)
{
    if (command == DSP_PITCH) {
        ramp(&dsp->sample_speed, value, frames);
    } else if (command == DSP_ON || command == DSP_VOLUME) {
        if (command == DSP_VOLUME && !dsp->sample_playing)
            return;
        dsp->sample_playing = 1;
        ramp(&dsp->sample_gain, 0.6f * value, command == DSP_ON ? FRAME_RAMP : frames);
    } else {
        dsp->sample_playing = 0;
        dsp->clip_pos = 0;
        ramp(&dsp->sample_gain, 0, 0);
    }
}

void dsp_mic(SoundscapeDSP *dsp, float gain_value, unsigned frames)
{
    ramp(&dsp->mic_gain, gain_value, frames);
}

void dsp_mic_wet_only(SoundscapeDSP *dsp, unsigned enabled)
{
    dsp->mic_wet_only = enabled;
}

void dsp_mic_noise(SoundscapeDSP *dsp, unsigned setting)
{
    /* Reciprocal thresholds for -60, -52 and -44 dBFS. */
    static const float scale[] = {0, 1000.0f, 398.1072f, 158.4893f};
    dsp->mic_noise_scale = scale[setting];
    dsp->mic_envelope = 0;
}

static inline float trim_mic(SoundscapeDSP *dsp, float sample)
{
    float magnitude = fabsf(sample), envelope = dsp->mic_envelope;
    /* Fast opening, slower closing, with no lookahead audio buffer. */
    envelope += (magnitude - envelope) * (magnitude > envelope ? 0.08f : 0.00055f);
    dsp->mic_envelope = envelope;
    float level = envelope * dsp->mic_noise_scale;
    if (level >= 1)
        return sample;
    return sample * (0.25f + 0.75f * level * level * (3 - 2 * level));
}

static void reset_resonance_memory(Resonances *bank)
{
    for (unsigned i = 0; i < DSP_RESONATORS; ++i) {
        bank->current[i].z1 = bank->current[i].z2 = 0;
        bank->previous[i].z1 = bank->previous[i].z2 = 0;
    }
}

void dsp_resonance_gain(SoundscapeDSP *dsp, float amount, unsigned frames)
{
    Resonances *bank = &dsp->resonances;
    if (!bank->gain.value && amount)
        reset_resonance_memory(bank);
    ramp(&bank->gain, amount, frames);
}

void dsp_resonance_notes(SoundscapeDSP *dsp, const float *notes)
{
    Resonances *bank = &dsp->resonances;
    for (unsigned i = 0; i < DSP_RESONATORS; ++i) {
        if (notes[i] != bank->target[i]) {
            bank->target[i] = notes[i];
            bank->pending = 1;
        }
    }
}

static void retune_resonances(Resonances *bank)
{
    unsigned changed = 0;
    for (unsigned i = 0; i < DSP_RESONATORS; ++i) {
        Resonator *current = &bank->current[i];
        bank->previous[i] = *current;
        float hz = bank->target[i];
        if (hz == current->hz)
            continue;
        changed = 1;
        *current = (Resonator){.hz = hz};
        if (hz) {
            float angle = hz * (6.28318530718f / DSP_RATE);
            float alpha = sinf(angle) / (2 * RESONANCE_Q);
            float scale = 1 / (1 + alpha);
            current->b = alpha * scale;
            current->a1 = -2 * cosf(angle) * scale;
            current->a2 = (1 - alpha) * scale;
        }
    }
    bank->pending = 0;
    if (changed && bank->gain.value) {
        ramp(&bank->blend, 0, 0);
        ramp(&bank->blend, 1, RESONANCE_RETUNE);
    }
}

static inline float resonate(Resonator *filter, float input)
{
    float result = filter->b * input + filter->z1;
    filter->z1 = filter->z2 - filter->a1 * result;
    filter->z2 = -filter->b * input - filter->a2 * result;
    return result;
}

static inline float resonance_limit(float value)
{
    float magnitude = fabsf(value);
    if (magnitude <= 0.35f)
        return value;
    float excess = magnitude - 0.35f;
    float limited = 0.35f + excess / (1 + 2.5f * excess);
    return value < 0 ? -limited : limited;
}

static void add_resonances(Resonances *bank, float input, float *left, float *right)
{
    float level = 0.5f * next(&bank->gain);
    if (!level)
        return;
    unsigned fading = bank->blend.left;
    float blend = next(&bank->blend), even = 0, odd = 0;
    for (unsigned i = 0; i < DSP_RESONATORS; ++i) {
        float signal = resonate(&bank->current[i], input);
        if (fading) {
            float old = resonate(&bank->previous[i], input);
            signal = old + blend * (signal - old);
        }
        if (i & 1)
            odd += signal;
        else
            even += signal;
    }
    *left += level * resonance_limit(3.0f * (even + 0.55f * odd));
    *right += level * resonance_limit(3.0f * (odd + 0.55f * even));
}

static void clip_frame(SoundscapeDSP *dsp, const uint8_t *clip, unsigned frames,
                       unsigned channels, float *left, float *right)
{
    if (dsp->clip_pos >= frames)
        dsp->clip_pos = 0;
    unsigned index = (unsigned)dsp->clip_pos;
    float fraction = dsp->clip_pos - index;
    float factor = next(&dsp->sample_gain) * PCM_SCALE;
    unsigned next_index = index + 1 == frames ? 0 : index + 1;
    const uint8_t *a = clip + 2 * index * channels, *b = clip + 2 * next_index * channels;
    float first = dsp_read(a);
    *left += factor * (first + fraction * (dsp_read(b) - first));
    if (channels == 2) {
        first = dsp_read(a + 2);
        *right += factor * (first + fraction * (dsp_read(b + 2) - first));
    } else {
        *right = *left;
    }
    dsp->clip_pos += next(&dsp->sample_speed);
    while (dsp->clip_pos >= frames)
        dsp->clip_pos -= frames;
}

/* Leave normal peaks alone. Round off unusually large peaks before the first
 * PCM16 conversion, preserving the stereo image. No envelope or auto gain. */
static inline void limit_pair(float *left, float *right)
{
    float l = fabsf(*left), r = fabsf(*right);
    float peak = l > r ? l : r;
    if (peak <= 0.625f)
        return;
    float excess = peak - 0.625f;
    float scale = (0.625f + excess / (1.0f + 3.2f * excess)) / peak;
    *left *= scale;
    *right *= scale;
}

static void write_pcm(uint8_t *bytes, float value)
{
    float scaled = value * 32768.0f;
    if (scaled > 32767)
        scaled = 32767;
    else if (scaled < -32768)
        scaled = -32768;
    uint16_t pcm = (uint16_t)(int32_t)scaled;
    bytes[0] = (uint8_t)pcm;
    bytes[1] = (uint8_t)(pcm >> 8);
}

void dsp_render_frames(SoundscapeDSP *dsp, uint8_t *output, const uint8_t *mic,
                       const uint8_t *clip, size_t clip_frames, unsigned clip_channels,
                       uint32_t tick, unsigned mic_gap, size_t frames)
{
    if (!dsp->wash.retime.left && dsp->wash.tail != dsp->wash.tail_pending)
        begin_retime(&dsp->wash);
    Resonances *bank = &dsp->resonances;
    if (!bank->gain.value && !bank->gain.target)
        bank->blend.left = 0;
    if (bank->pending && !bank->blend.left)
        retune_resonances(bank);
    if (mic_gap || (mic != NULL) != dsp->mic_present) {
        dsp->mic_join_from = dsp->mic_last;
        dsp->mic_join_remaining = MIC_JOIN_FRAMES;
    }
    dsp->mic_present = mic != NULL;
    unsigned join_remaining = dsp->mic_join_remaining;
    unsigned wet_only = dsp->mic_wet_only;
    float last_mic = dsp->mic_last;
    for (size_t frame = 0; frame < frames; ++frame, ++tick) {
        float left = 0, right;
        if (dsp->table_frames) {
            for (unsigned slot = 0; slot < DSP_VOICES; ++slot)
                left += voice_frame(dsp, &dsp->voices[slot], tick);
            /* Bring the quiet oscillator sum up before adding the loop and mic. */
            left *= 4.0f;
        }
        right = left;
        if (clip && clip_frames && dsp->sample_playing)
            clip_frame(dsp, clip, clip_frames, clip_channels, &left, &right);
        float input = mic ? dsp_read(mic + 2u * frame) * PCM_SCALE : 0;
        if (join_remaining) {
            --join_remaining;
            float blend = (MIC_JOIN_FRAMES - join_remaining) * (1.0f / MIC_JOIN_FRAMES);
            input = dsp->mic_join_from + blend * (input - dsp->mic_join_from);
        }
        last_mic = input;
        if (dsp->mic_noise_scale)
            input = trim_mic(dsp, input);
        /* Keep the original headroom on both mic paths, including the FX send. */
        float room = 0.5f * input * next(&dsp->mic_gain);
        if (!wet_only) {
            left += room;
            right += room;
        }
        if (bank->gain.value || bank->gain.left)
            add_resonances(bank, input, &left, &right);
        for (unsigned slot = 0; slot < 2; ++slot) {
            ToneFilter *filter = &dsp->filters[slot];
            if (filter->active || filter->remaining) {
                advance_filter(filter);
                left = filtered(filter, 0, left);
                right = filtered(filter, 1, right);
            }
        }
        wash_frame(&dsp->wash, &left, &right, wet_only ? room : 0);
        limit_pair(&left, &right);
        write_pcm(output + 4u * frame, left);
        write_pcm(output + 4u * frame + 2, right);
    }
    dsp->mic_join_remaining = join_remaining;
    dsp->mic_last = last_mic;
}

void dsp_render_block(SoundscapeDSP *dsp, uint8_t *output, const uint8_t *mic,
                      const uint8_t *clip, size_t clip_frames, unsigned clip_channels,
                      uint32_t tick, unsigned mic_gap)
{
    dsp_render_frames(dsp, output, mic, clip, clip_frames, clip_channels, tick, mic_gap, DSP_BLOCK);
}

void dsp_render(SoundscapeDSP *dsp, uint8_t *output, const uint8_t *mic,
                const uint8_t *clip, size_t clip_frames, unsigned clip_channels, uint32_t tick)
{
    dsp_render_block(dsp, output, mic, clip, clip_frames, clip_channels, tick, 0);
}
