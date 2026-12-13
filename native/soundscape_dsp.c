#include "py/dynruntime.h"
#include "render.h"

static uint32_t native_data_anchor;

void *memset(void *dst, int value, size_t count)
{
    return mp_fun_table.memset_(dst, value, count);
}

void *memcpy(void *dst, const void *src, size_t count)
{
    return mp_fun_table.memmove_(dst, src, count);
}

static SoundscapeDSP *state(mp_obj_t obj, bool initialised)
{
    mp_buffer_info_t buf;
    mp_get_buffer_raise(obj, &buf, MP_BUFFER_WRITE);
    if (buf.len != sizeof(SoundscapeDSP) || (uintptr_t)buf.buf % __alignof__(SoundscapeDSP))
        mp_raise_ValueError("Invalid Soundscape DSP state");
    SoundscapeDSP *dsp = buf.buf;
    if (initialised && dsp->magic != DSP_MAGIC)
        mp_raise_ValueError("Soundscape DSP state is uninitialised");
    return dsp;
}

static bool overlaps(const void *first, size_t first_len, const void *second, size_t second_len)
{
    if (!first_len || !second_len)
        return false;
    uintptr_t a = (uintptr_t)first, b = (uintptr_t)second;
    return a <= b ? b - a < first_len : a - b < second_len;
}

static unsigned get_uint(mp_obj_t obj, unsigned max)
{
    mp_int_t n = mp_obj_get_int(obj);
    if (n < 0 || (mp_uint_t)n > max)
        mp_raise_ValueError("Soundscape DSP control out of range");
    return n;
}

static float get_float(mp_obj_t obj, float low, float high)
{
    float value = mp_obj_get_float_to_f(obj);
    if (!(value >= low && value <= high))
        mp_raise_ValueError("Soundscape DSP control out of range");
    return value;
}

static mp_obj_t state_bytes(void)
{
    return mp_obj_new_int(sizeof(SoundscapeDSP));
}
static MP_DEFINE_CONST_FUN_OBJ_0(state_bytes_obj, state_bytes);

static mp_obj_t init(mp_obj_t obj)
{
    dsp_init(state(obj, false));
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_1(init_obj, init);

static mp_obj_t reset(mp_obj_t obj)
{
    dsp_reset(state(obj, true));
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_1(reset_obj, reset);

static mp_obj_t table(size_t n_args, const mp_obj_t *args)
{
    (void)n_args;
    SoundscapeDSP *dsp = state(args[0], true);
    unsigned row = get_uint(args[1], DSP_TABLE_FRAMES - 1);
    unsigned count = get_uint(args[3], DSP_TABLE_FRAMES);
    mp_buffer_info_t data;
    mp_get_buffer_raise(args[2], &data, MP_BUFFER_READ);
    if (row >= count || data.len != 512 || overlaps(dsp, sizeof(*dsp), data.buf, data.len))
        mp_raise_ValueError("Invalid wavetable frame");
    for (unsigned i = 0; i < 256; ++i)
        dsp->table[row][i] = dsp_read((const uint8_t *)data.buf + 2u * i);
    dsp->table_frames = count;
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(table_obj, 4, 4, table);

static mp_obj_t voice(size_t n_args, const mp_obj_t *args)
{
    (void)n_args;
    SoundscapeDSP *dsp = state(args[0], true);
    unsigned slot = get_uint(args[1], DSP_VOICES - 1);
    unsigned command = get_uint(args[2], DSP_RENOTE);
    unsigned frames = get_uint(args[3], DSP_RATE * 60);
    uint32_t tick = mp_obj_get_int_truncated(args[4]);
    float values[3] = {0, 0, 0};
    if (command == DSP_ADSR) {
        values[0] = get_uint(args[5], DSP_RATE * 60);
        values[1] = get_float(args[6], 0, 1);
        values[2] = get_uint(args[7], DSP_RATE * 60);
    } else if (command <= DSP_MORPH || command == DSP_RENOTE) {
        float max = command == DSP_PITCH || command == DSP_RENOTE ? DSP_RATE / 2 : 1;
        values[0] = get_float(args[5], 0, max);
    }
    dsp_voice(dsp, slot, command, values, frames, tick);
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(voice_obj, 8, 8, voice);

static mp_obj_t control(size_t n_args, const mp_obj_t *args)
{
    (void)n_args;
    SoundscapeDSP *dsp = state(args[0], true);
    unsigned frames = get_uint(args[5], DSP_RATE);
    switch (get_uint(args[1], 8)) {
    case 0:
        dsp_mix(dsp, get_float(args[3], 0, 1));
        break;
    case 1: {
        unsigned tail = get_uint(args[3], DSP_MAX_TAIL);
        if (tail < DSP_MIN_TAIL)
            mp_raise_ValueError("Reverb tail is under 0.30 seconds");
        dsp_tail(dsp, tail);
        break;
    }
    case 2:
        dsp_filter(dsp, get_uint(args[2], 1), get_float(args[3], 20, DSP_RATE * 0.48f),
                   get_float(args[4], 0.2f, 20), frames);
        break;
    case 3:
        dsp_filter_enable(dsp, get_uint(args[2], 1), get_uint(args[3], 1));
        break;
    case 4: {
        unsigned command = get_uint(args[2], DSP_STOP);
        if (command != DSP_PITCH && command != DSP_ON && command != DSP_STOP && command != DSP_VOLUME)
            mp_raise_ValueError("Invalid sample command");
        dsp_sample(dsp, command, get_float(args[3], 0, command == DSP_PITCH ? 2 : 1), frames);
        break;
    }
    case 5:
        dsp_mic(dsp, get_float(args[3], 0, 1), frames);
        break;
    case 6:
        dsp_resonance_gain(dsp, get_float(args[3], 0, 1), frames);
        break;
    case 7:
        dsp_mic_noise(dsp, get_uint(args[3], 3));
        break;
    case 8:
        dsp_mic_wet_only(dsp, get_uint(args[3], 1));
        break;
    }
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(control_obj, 6, 6, control);

static mp_obj_t tune(size_t n_args, const mp_obj_t *args)
{
    (void)n_args;
    SoundscapeDSP *dsp = state(args[0], true);
    float notes[DSP_RESONATORS];
    for (unsigned i = 0; i < DSP_RESONATORS; ++i) {
        notes[i] = get_float(args[i + 1], 0, 5000);
        if (notes[i] && notes[i] < 60)
            mp_raise_ValueError("Resonance below 60 Hz");
    }
    dsp_resonance_notes(dsp, notes);
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(tune_obj, 5, 5, tune);

static mp_obj_t render(size_t n_args, const mp_obj_t *args)
{
    (void)n_args;
    SoundscapeDSP *dsp = state(args[0], true);
    mp_buffer_info_t out, mic, clip;
    mp_get_buffer_raise(args[1], &out, MP_BUFFER_WRITE);
    mp_get_buffer_raise(args[2], &mic, MP_BUFFER_READ);
    mp_get_buffer_raise(args[3], &clip, MP_BUFFER_READ);
    unsigned channels = get_uint(args[4], 2);
    size_t frames = DSP_BLOCK;
    if (!channels || out.len != 4u * frames || (mic.len && mic.len != 2u * frames)
        || clip.len > 96000 || clip.len % (2u * channels)
        || overlaps(dsp, sizeof(*dsp), out.buf, out.len)
        || overlaps(dsp, sizeof(*dsp), mic.buf, mic.len)
        || overlaps(dsp, sizeof(*dsp), clip.buf, clip.len)
        || overlaps(out.buf, out.len, mic.buf, mic.len)
        || overlaps(out.buf, out.len, clip.buf, clip.len))
        mp_raise_ValueError("Invalid Soundscape PCM buffers");
    dsp_render_frames(dsp, out.buf, mic.len ? mic.buf : NULL, clip.len ? clip.buf : NULL,
                      clip.len / (2u * channels), channels, mp_obj_get_int_truncated(args[5]),
                      get_uint(args[6], 1), frames);
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(render_obj, 7, 7, render);

mp_obj_t mpy_init(mp_obj_fun_bc_t *self, size_t n_args, size_t n_kw, mp_obj_t *args)
{
    MP_DYNRUNTIME_INIT_ENTRY
    mp_store_global(MP_QSTR__data_owner,
        mp_obj_new_bytearray_by_ref(sizeof(native_data_anchor), &native_data_anchor));
    mp_store_global(MP_QSTR__native_owner, MP_OBJ_FROM_PTR(self));
    mp_store_global(MP_QSTR_API_VERSION, mp_obj_new_int(6));
    mp_store_global(MP_QSTR_state_bytes, MP_OBJ_FROM_PTR(&state_bytes_obj));
    mp_store_global(MP_QSTR_init, MP_OBJ_FROM_PTR(&init_obj));
    mp_store_global(MP_QSTR_reset, MP_OBJ_FROM_PTR(&reset_obj));
    mp_store_global(MP_QSTR_table, MP_OBJ_FROM_PTR(&table_obj));
    mp_store_global(MP_QSTR_voice, MP_OBJ_FROM_PTR(&voice_obj));
    mp_store_global(MP_QSTR_control, MP_OBJ_FROM_PTR(&control_obj));
    mp_store_global(MP_QSTR_tune, MP_OBJ_FROM_PTR(&tune_obj));
    mp_store_global(MP_QSTR_render, MP_OBJ_FROM_PTR(&render_obj));
    MP_DYNRUNTIME_INIT_EXIT
}
