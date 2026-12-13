# Build with MicroPython 1.27.0, pyelftools 0.32 and ar 1.0.0.
# make MPY_DIR=/path/to/micropython CROSS=/path/to/bin/xtensa-esp32s3-elf-
MOD = soundscape_dsp
ARCH = xtensawin
SRC = soundscape_dsp.c render.c
LINK_RUNTIME = 1
CFLAGS_EXTRA += -O2 -fno-tree-loop-distribute-patterns -fno-builtin-memset -fno-builtin-memcpy
include $(MPY_DIR)/py/dynruntime.mk

$(BUILD)/soundscape_dsp.o $(BUILD)/render.o: render.h
