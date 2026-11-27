# SPDX-License-Identifier: GPL-2.0
# Userspace predictor: shared library, static library, and the test/benchmark tools from ../bench that link
# against it. The compiled model is chosen with MODEL_DIR (a directory with fate_model.c / fate_model.h):
#   make                                       legacy GPT model (src/fate_model.*)  -> build/
#   make MODEL_DIR=models/awsgpt-102400        awsGPT model                         -> build/awsgpt-102400/
CC ?= gcc
MODEL_DIR ?= src
ifeq ($(MODEL_DIR),src)
BUILD := build
else
BUILD := build/$(notdir $(MODEL_DIR))
endif
CFLAGS ?= -O2 -g -Wall -Wextra
INC := -I$(MODEL_DIR) -Isrc
SRC := src/libfate.c $(MODEL_DIR)/fate_model.c
HDR := src/libfate.h $(MODEL_DIR)/fate_model.h
BENCH := ../bench

.PHONY: all clean tools
all: $(BUILD)/libfate.so $(BUILD)/libfate.a tools

tools: $(BUILD)/predictor_bench $(BUILD)/fate_tool

$(BUILD)/libfate.so: $(SRC) $(HDR)
	@mkdir -p $(BUILD)
	$(CC) $(CFLAGS) $(INC) -fPIC -shared -o $@ $(SRC) -lm

$(BUILD)/libfate.a: $(SRC) $(HDR)
	@mkdir -p $(BUILD)
	$(CC) $(CFLAGS) $(INC) -c src/libfate.c -o $(BUILD)/libfate.o
	$(CC) $(CFLAGS) $(INC) -c $(MODEL_DIR)/fate_model.c -o $(BUILD)/fate_model.o
	ar rcs $@ $(BUILD)/libfate.o $(BUILD)/fate_model.o

$(BUILD)/predictor_bench: $(BENCH)/predictor_bench.c $(BUILD)/libfate.a
	$(CC) $(CFLAGS) $(INC) -o $@ $< $(BUILD)/libfate.a -lm

$(BUILD)/fate_tool: $(BENCH)/fate_tool.c $(BUILD)/libfate.a
	$(CC) $(CFLAGS) $(INC) -o $@ $< $(BUILD)/libfate.a -lm -lpthread

clean:
	rm -rf build
