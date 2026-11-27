# SPDX-License-Identifier: GPL-2.0

KDIR ?= /lib/modules/$(shell uname -r)/build
MODULE_DIR := $(CURDIR)/net/ipv4
MODULES := $(MODULE_DIR)/tcp_fadctcp.ko $(MODULE_DIR)/tcp_oasis.ko $(MODULE_DIR)/tcp_fate.ko

.PHONY: all modules clean load unload

all: modules

modules:
	$(MAKE) -C $(KDIR) M=$(MODULE_DIR) modules

clean:
	$(MAKE) -C $(KDIR) M=$(MODULE_DIR) clean

load: modules
	sudo insmod $(MODULE_DIR)/tcp_fadctcp.ko
	sudo insmod $(MODULE_DIR)/tcp_oasis.ko
	sudo insmod $(MODULE_DIR)/tcp_fate.ko

unload:
	-sudo rmmod tcp_fate
	-sudo rmmod tcp_oasis
	-sudo rmmod tcp_fadctcp
