#include "render.h"

#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

static SoundscapeDSP dsp;
static uint8_t output[DSP_BLOCK * 4], mic[DSP_BLOCK * 2], clip[DSP_BLOCK * 4];

static void put(uint8_t *out, int16_t value)
{
    uint16_t pcm = (uint16_t)value;
    out[0] = (uint8_t)pcm;
    out[1] = (uint8_t)(pcm >> 8);
}

static long measure_tail(unsigned tail, unsigned mix)
{
    dsp_init(&dsp);
    dsp_mix(&dsp, mix * 0.01f);
    dsp_tail(&dsp, tail);
    dsp_reset(&dsp);
    dsp_mic(&dsp, 1, 0);
    memset(mic, 0, sizeof(mic));
    dsp_render(&dsp, output, mic, NULL, 0, 1, 0);
    put(mic, 31000);
    long first = -1, last = -1;
    unsigned dense = 0;
    for (unsigned block = 0; block < 5u * DSP_RATE / DSP_BLOCK + 8; ++block) {
        dsp_render(&dsp, output, block ? NULL : mic, NULL, 0, 1, block * DSP_BLOCK);
        for (unsigned i = 0; i < DSP_BLOCK; ++i) {
            if (dsp_read(output + 4*i) || dsp_read(output + 4*i+2)) {
                last = (long)block * DSP_BLOCK + i;
                if (first < 0)
                    first = last;
                if (last > 4800 && last <= 21600)
                    ++dense;
            }
        }
    }
    assert(first == (mix == 100 ? DSP_PREDELAY : 0));
    if (mix) {
        assert(last > (long)tail * DSP_RATE / 200);
        assert(last <= (long)tail * DSP_RATE / 100);
        for (unsigned i = 0; i < sizeof(output); ++i)
            assert(output[i] == 0);
        if (tail == DSP_DEFAULT_TAIL)
            assert(dense > 10000);
    }
    return last;
}

static void test_playback(void)
{
    dsp_init(&dsp);
    dsp.table_frames = 2;
    for (int i = 0; i < 256; ++i) {
        dsp.table[0][i] = (i < 128 ? i : 255 - i) * 90 - 5500;
        dsp.table[1][i] = dsp.table[0][i] / 2;
    }
    float pitch[] = {220.0f}, volume[] = {0.5f}, adsr[] = {0, 1, 480};
    dsp_voice(&dsp, 0, DSP_VOLUME, volume, 0, 0);
    dsp_voice(&dsp, 0, DSP_PITCH, pitch, 0, 500);
    dsp_voice(&dsp, 0, DSP_ADSR, adsr, 1, 500);
    dsp_voice(&dsp, 0, DSP_ON, NULL, 0, 500);
    dsp_render(&dsp, output, NULL, NULL, 0, 1, 200);
    for (unsigned i = 0; i < 300; ++i)
        assert(!dsp_read(output + 4 * i));
    assert(dsp_read(output + 4 * 300));
    dsp_voice(&dsp, 0, DSP_OFF, NULL, 0, 0);
    dsp_render(&dsp, output, NULL, NULL, 0, 1, 200+DSP_BLOCK);
    assert(dsp_read(output));
    assert(!dsp_read(output + 4 * 480));

    for (unsigned i = 0; i < DSP_BLOCK; ++i) {
        put(mic+2*i, i%223 < 100 ? 10000 : -10000);
        put(clip+4*i, i%324 < 155 ? 14000 : -14000);
        put(clip+4*i+2, i%297 < 111 ? 16000 : -16000);
    }
    dsp_voice(&dsp, 0, DSP_ON, NULL, 0, 0);
    dsp_sample(&dsp, DSP_ON, 1, 0);
    dsp_sample(&dsp, DSP_PITCH, 0.75f, 960);
    dsp_mic(&dsp, 0.58f, 960);
    dsp_filter(&dsp, 0, 5000, 0.72f, 0);
    dsp_filter_enable(&dsp, 0, 1);
    const float notes[] = {261.6256f, 311.127f, 391.995f, 466.164f};
    dsp_resonance_notes(&dsp, notes);
    dsp_resonance_gain(&dsp, 0.35f, 960);
    dsp_mix(&dsp, 0.65f);
    unsigned count = 125u * DSP_RATE / DSP_BLOCK;
    for (unsigned block = 0; block < count; ++block) {
        if (block % 67 == 0)
            dsp_tail(&dsp, block % 2 ? DSP_MAX_TAIL : DSP_MIN_TAIL);
        dsp_render(&dsp, output, mic, clip, DSP_BLOCK, 2, block * DSP_BLOCK);
        unsigned magnitude = 0;
        for (unsigned i = 0; i < DSP_BLOCK * 2; ++i) {
            int value = dsp_read(output + 2*i);
            unsigned absolute = value < 0 ? -value : value;
            if (absolute > magnitude)
                magnitude = absolute;
        }
        assert(magnitude > 25 && magnitude <= 30720);
    }

    dsp_reset(&dsp);
    dsp_render(&dsp, output, NULL, clip, DSP_BLOCK, 2, 0);
    for (unsigned i = 0; i < sizeof(output); ++i)
        assert(!output[i]);
}

static void test_stereo_loop(void)
{
    dsp_init(&dsp);
    for (unsigned i = 0; i < DSP_BLOCK; ++i) {
        put(clip + 4*i, 15000);
        put(clip + 4*i + 2, -10000);
    }
    dsp_sample(&dsp, DSP_ON, 1, 0);
    dsp_sample(&dsp, DSP_PITCH, 1.5f, 0);
    dsp_render(&dsp, output, NULL, clip, DSP_BLOCK, 2, 0);
    assert(dsp.clip_pos == DSP_BLOCK / 2);
    assert(dsp_read(output + 4*600) == 9000);
    assert(dsp_read(output + 4*600 + 2) == -6000);
    dsp_sample(&dsp, DSP_VOLUME, 0.5f, 100);
    dsp_render(&dsp, output, NULL, clip, DSP_BLOCK, 2, DSP_BLOCK);
    assert(dsp_read(output) > 8900);
    assert(dsp_read(output + 4*100) == 4500);
    assert(dsp_read(output + 4*100 + 2) == -3000);
    dsp_sample(&dsp, DSP_VOLUME, 0, 0);
    dsp_render(&dsp, output, NULL, clip, DSP_BLOCK, 2, DSP_BLOCK*2);
    assert(!dsp_read(output) && dsp.sample_playing);
}

static void test_overload(void)
{
    dsp_init(&dsp);
    dsp.table_frames = 1;
    const float volume[] = {1}, hold[] = {0, 1, 0};
    for (unsigned i = 0; i < DSP_VOICES; ++i) {
        dsp_voice(&dsp, i, DSP_VOLUME, volume, 0, 0);
        dsp_voice(&dsp, i, DSP_ADSR, hold, 0, 0);
        dsp_voice(&dsp, i, DSP_ON, NULL, 0, 0);
    }
    for (int sign = -1; sign <= 1; sign += 2) {
        dsp.table[0][0] = sign * 32767;
        dsp_render(&dsp, output, NULL, NULL, 0, 1, 0);
        int peak = sign * dsp_read(output);
        assert(peak > 30000 && peak <= 30720);
    }
    /* A full-scale mic and a hard-panned loop sum to 1.1 / 0.5.
     * The quiet channel must follow the same attenuation as the loud one. */
    dsp_reset(&dsp);
    for (unsigned i = 0; i < DSP_BLOCK; ++i) {
        put(mic + 2*i, 32767);
        put(clip + 4*i, 32767);
        put(clip + 4*i + 2, 0);
    }
    dsp_mic(&dsp, 1, 0);
    dsp_sample(&dsp, DSP_ON, 1, 0);
    dsp_render(&dsp, output, mic, clip, DSP_BLOCK, 2, 0);
    int left = dsp_read(output + 4*600), right = dsp_read(output + 4*600+2);
    assert(left < 30720 && left > 20480);
    assert(fabsf(left - 2.2f * right) < 3);
}

static float mic_response(float hz, unsigned *frame, unsigned blocks)
{
    for (unsigned block = 0; block < blocks; ++block) {
        for (unsigned i = 0; i < DSP_BLOCK; ++i) {
            float phase = (6.28318530718f * hz / DSP_RATE) * (*frame + i);
            put(mic + 2*i, (int16_t)(4400 * sinf(phase)));
        }
        dsp_render(&dsp, output, mic, NULL, 0, 1, *frame);
        *frame += DSP_BLOCK;
    }
    float energy = 0;
    for (unsigned i = 0; i < DSP_BLOCK; ++i) {
        float sample = dsp_read(output + 4*i);
        energy += sample * sample;
        assert(fabsf(sample) < 28000);
    }
    return sqrtf(energy / DSP_BLOCK);
}

static void test_chord_resonances(void)
{
    dsp_init(&dsp);
    unsigned frame = 0;
    const float first[] = {240, 300, 360, 480};
    const float second[] = {261, 330, 392, 0};
    dsp_resonance_notes(&dsp, first);
    dsp_resonance_gain(&dsp, 1, 0);
    float in_tune = mic_response(480, &frame, 10);
    float away = mic_response(600, &frame, 10);
    assert(in_tune > 5 * away);
    dsp_resonance_notes(&dsp, second);
    float released = mic_response(480, &frame, 10);
    assert(in_tune > 4 * released);
    float retuned = mic_response(330, &frame, 10);
    assert(retuned > 4 * released);

    dsp_resonance_gain(&dsp, 0, 240);
    dsp_mic(&dsp, 1, 0);
    float room1 = mic_response(480, &frame, 7);
    float room2 = mic_response(600, &frame, 7);
    assert(room1 > 1400 && room2 > 1400 && fabsf(room1 - room2) < 20);
    dsp_resonance_gain(&dsp, 1, 0);
    float combined = mic_response(330, &frame, 10);
    assert(combined > room1 && combined > retuned);
    for (unsigned block = 0; block < 12; ++block)
        dsp_render(&dsp, output, NULL, NULL, 0, 1, frame + block * DSP_BLOCK);
    for (unsigned i = 0; i < sizeof(output); ++i)
        assert(output[i] == 0);
}

static void test_arp_overlay(void)
{
    dsp_init(&dsp);
    dsp.table_frames = 1;
    for (unsigned i = 0; i < 256; ++i)
        dsp.table[0][i] = 10000;
    const float volume[] = {0.25f}, hold[] = {0, 1, 200}, pluck[] = {96, 0, 200};
    dsp_voice(&dsp, 0, DSP_VOLUME, volume, 0, 0);
    dsp_voice(&dsp, 0, DSP_ADSR, hold, 0, 0);
    dsp_voice(&dsp, 0, DSP_ON, NULL, 0, 0);
    dsp_voice(&dsp, 6, DSP_VOLUME, volume, 0, 0);
    dsp_voice(&dsp, 6, DSP_ADSR, pluck, 0, 256);
    dsp_voice(&dsp, 6, DSP_ON, NULL, 0, 256);
    dsp_render(&dsp, output, NULL, NULL, 0, 1, 0);
    assert(dsp_read(output + 4*255) == 10000);
    assert(dsp_read(output + 4*256) == 20000);
    assert(dsp_read(output + 4*355) == 10000);
}

static void test_no_glide_attack(void)
{
    dsp_init(&dsp);
    dsp.table_frames = 1;
    for (unsigned i = 0; i < 256; ++i)
        dsp.table[0][i] = 10000;
    const float volume[] = {0.25f}, envelope[] = {0, 1, 3600}, pitch[] = {440};
    dsp_voice(&dsp, 0, DSP_VOLUME, volume, 0, 0);
    dsp_voice(&dsp, 0, DSP_ADSR, envelope, 1, 0);
    dsp_voice(&dsp, 0, DSP_ON, NULL, 0, 0);
    dsp_render(&dsp, output, NULL, NULL, 0, 1, 0);
    assert(dsp_read(output) == 10000);
    dsp_voice(&dsp, 0, DSP_ADSR, envelope, 3600, 0);
    dsp_voice(&dsp, 0, DSP_RENOTE, pitch, 288, 0);
    dsp_render(&dsp, output, NULL, NULL, 0, 1, DSP_BLOCK);
    assert(dsp_read(output + 4*287) == 0);
    assert(dsp_read(output + 4*640) > 950 && dsp_read(output + 4*640) < 1000);
    assert(dsp.voices[0].pitch.left == 0);
    assert(dsp.voices[0].amp.left == 3120);
}

static void test_mic_noise(void)
{
    dsp_init(&dsp);
    dsp_mic(&dsp, 1, 0);
    for (unsigned i = 0; i < DSP_BLOCK; ++i)
        put(mic + 2*i, 20);
    dsp_render(&dsp, output, mic, NULL, 0, 1, 0);
    assert(dsp_read(output + 4*100) == 10);
    dsp_mic_noise(&dsp, 3);
    dsp_render(&dsp, output, mic, NULL, 0, 1, DSP_BLOCK);
    assert(dsp_read(output + 4*100) < 5);
    for (unsigned i = 0; i < DSP_BLOCK; ++i)
        put(mic + 2*i, -800);
    dsp_render_block(&dsp, output, mic, NULL, 0, 1, DSP_BLOCK * 2, 1);
    assert(dsp_read(output) > -30);
    assert(dsp_read(output + 4*100) == -400);
}

static void test_render_partition_invariance(void)
{
    uint8_t expected[sizeof(output)], actual[sizeof(output)];
    size_t minimum = DSP_RATE / 1000u;
    for (unsigned i = 0; i < DSP_BLOCK; ++i)
        put(mic + 2*i, i % 53 < 23 ? 1500 : -1500);

    dsp_init(&dsp);
    dsp_mic(&dsp, 0.6f, 35);
    dsp_mix(&dsp, 0.2f);
    dsp_render_block(&dsp, expected, mic, NULL, 0, 1, 100, 0);
    dsp_init(&dsp);
    dsp_mic(&dsp, 0.6f, 35);
    dsp_mix(&dsp, 0.2f);
    for (size_t i = 0; i < DSP_BLOCK; i += minimum)
        dsp_render_frames(&dsp, actual + 4*i, mic + 2*i, NULL, 0, 1, 100 + i, 0, minimum);
    assert(!memcmp(expected, actual, sizeof(actual)));
}

static void test_direct_room_keeps_wash_and_resonance_without_digital_dry(void)
{
    uint8_t processed[sizeof(output)];
    for (unsigned direct = 0; direct < 2; ++direct) {
        dsp_init(&dsp);
        dsp_mic_wet_only(&dsp, direct);
        dsp_mix(&dsp, 0.5f);
        dsp_reset(&dsp);
        dsp_mic(&dsp, 1, 0);
        memset(mic, 0, sizeof(mic));
        dsp_render(&dsp, output, mic, NULL, 0, 1, 0);
        put(mic, 28000);
        dsp_render(&dsp, direct ? output : processed, mic, NULL, 0, 1, DSP_BLOCK);
    }
    assert(dsp_read(processed) == 7000);
    for (unsigned i = 0; i < DSP_PREDELAY * 4; ++i)
        assert(output[i] == 0);
    assert(dsp_read(output + 4 * DSP_PREDELAY) != 0);
    assert(!memcmp(output + 4 * DSP_PREDELAY, processed + 4 * DSP_PREDELAY,
                   sizeof(output) - 4 * DSP_PREDELAY));

    const float notes[] = {220, 330, 440, 0};
    dsp_mix(&dsp, 0);
    dsp_reset(&dsp);
    dsp_resonance_notes(&dsp, notes);
    dsp_resonance_gain(&dsp, 0.5f, 0);
    for (unsigned i = 0; i < DSP_BLOCK; ++i)
        put(mic + 2*i, i % 109 < 54 ? 18000 : -18000);
    dsp_render(&dsp, output, mic, NULL, 0, 1, 0);
    unsigned audible = 0;
    for (unsigned i = 160; i < DSP_PREDELAY; ++i)
        audible += dsp_read(output + 4*i) != 0;
    assert(audible > 150);
}

int main(void)
{
    long dry = measure_tail(DSP_DEFAULT_TAIL, 0);
    long short_wash = measure_tail(DSP_MIN_TAIL, 100);
    long standard = measure_tail(DSP_DEFAULT_TAIL, 100);
    long long_wash = measure_tail(DSP_MAX_TAIL, 100);
    assert(dry == 0);
    assert(short_wash < standard && standard < long_wash);
    test_stereo_loop();
    test_overload();
    test_chord_resonances();
    test_arp_overlay();
    test_no_glide_attack();
    test_mic_noise();
    test_render_partition_invariance();
    test_direct_room_keeps_wash_and_resonance_without_digital_dry();
    test_playback();
    printf("Last audible PCM impulse samples: %ld / %ld / %ld frames. State: %zu bytes.\n",
           short_wash, standard, long_wash, sizeof(dsp));
}
