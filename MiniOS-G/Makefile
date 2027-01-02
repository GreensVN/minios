# =============================================================================
#  Makefile - MiniOS-G v0.1.0 (Kernel viết bằng ngôn ngữ G v0.32.0)
#
#  make            biên dịch bootloader + kernel G đa tệp + ảnh đĩa output/minios-g.img
#  make test       kiểm tra chữ ký boot, header kernel, Multiboot 1 và bảng ký hiệu ELF
#  make run        chạy ảnh đĩa trên QEMU (có VGA + serial stdio)
#  make run-serial chạy trên terminal (-nographic)
#  make clean      dọn thư mục build/ và output/
# =============================================================================

GC      ?= ../G/gc
GBIND   ?= ../G/tools/gbind.py
ASM     := nasm
LD      := ld
OBJCOPY := objcopy
NM      := nm
QEMU    ?= qemu-system-i386

ASMFLAGS_BIN := -f bin
ASMFLAGS_ELF := -f elf32
GFLAGS       := --target=x86_32-none --freestanding -c -O2 \
                -fno-pic -fno-pie -fno-stack-protector \
                -fno-asynchronous-unwind-tables -mno-red-zone \
                -mno-mmx -mno-sse -mno-sse2
LDFLAGS      := -m elf_i386 -nostdlib -T linker.ld --no-warn-rwx-segments -z noexecstack
QEMUFLAGS    ?= -m 256M -serial stdio -no-reboot

BUILD := build
OUT   := output

BOOT_SRC := boot/Bootloader.asm
BOOT_BIN := $(BUILD)/bootloader.bin

ASM_OBJS     := $(BUILD)/entry.o $(BUILD)/interrupts.o
ASM_BINDINGS := kernel/asm_bindings.g
G_MODS   := vga serial gdt pic_pit idt kmem main
G_OBJS   := $(addprefix $(BUILD)/,$(addsuffix .o,$(G_MODS)))
OBJS     := $(ASM_OBJS) $(G_OBJS)

KERNEL_ELF := $(BUILD)/kernel.elf
KERNEL_BIN := $(BUILD)/kernel.bin
DISK_IMAGE := $(OUT)/minios-g.img

KERNEL_LBA    := 8
IMAGE_SECTORS := 16384

.PHONY: all clean test run run-serial

all: $(DISK_IMAGE)
	@printf "[done] %s  (kernel %s bytes)\n" "$(DISK_IMAGE)" "$$(stat -c %s $(KERNEL_BIN))"

$(BUILD) $(OUT):
	@mkdir -p $@

$(BOOT_BIN): $(BOOT_SRC) | $(BUILD)
	@printf "[asm ] %s\n" $<
	@$(ASM) $(ASMFLAGS_BIN) $< -o $@

$(BUILD)/%.o: boot/%.asm | $(BUILD)
	@printf "[asm ] %s\n" $<
	@$(ASM) $(ASMFLAGS_ELF) $< -o $@

$(ASM_BINDINGS): boot/interrupts.asm $(GBIND)
	@printf "[bind] %s -> %s\n" $< $@
	@python3 $(GBIND) $< -o $@

$(BUILD)/gdt.o $(BUILD)/idt.o: $(ASM_BINDINGS)

$(BUILD)/%.o: kernel/%.g | $(BUILD)
	@printf "[gc  ] %s\n" $<
	@python3 $(GC) $< $(GFLAGS) -o $@

$(KERNEL_ELF): $(OBJS) linker.ld
	@printf "[ld  ] %s\n" $@
	@$(LD) $(LDFLAGS) $(OBJS) -o $@

$(KERNEL_BIN): $(KERNEL_ELF)
	@$(OBJCOPY) -O binary $< $@

$(DISK_IMAGE): $(BOOT_BIN) $(KERNEL_BIN) | $(OUT)
	@printf "[img ] %s\n" $@
	@dd if=/dev/zero of=$@ bs=512 count=$(IMAGE_SECTORS) status=none
	@dd if=$(BOOT_BIN)   of=$@ conv=notrunc status=none
	@dd if=$(KERNEL_BIN) of=$@ bs=512 seek=$(KERNEL_LBA) conv=notrunc status=none

test: $(DISK_IMAGE)
	@sig=$$(od -An -tx1 -j510 -N2 $(BOOT_BIN) | tr -d ' \n'); \
	 [ "$$sig" = "55aa" ] && printf "[ok  ] boot signature 0x55AA\n" || { printf "[fail] boot signature $$sig\n"; exit 1; }
	@sz=$$(stat -c %s $(BOOT_BIN)); \
	 [ "$$sz" = 4096 ] && printf "[ok  ] bootloader = 4096 bytes\n" || { printf "[fail] bootloader size $$sz\n"; exit 1; }
	@magic=$$(od -An -tx4 -j8 -N4 $(KERNEL_BIN) | tr -d ' \n'); \
	 [ "$$magic" = "deadbeef" ] && printf "[ok  ] kernel magic 0xDEADBEEF\n" || { printf "[fail] kernel magic $$magic\n"; exit 1; }
	@ver=$$(od -An -tx4 -j12 -N4 $(KERNEL_BIN) | tr -d ' \n'); \
	 [ "$$ver" = "00000100" ] && printf "[ok  ] kernel version v0.1.0\n" || { printf "[fail] kernel version $$ver\n"; exit 1; }
	@mb=$$(od -An -tx4 -j24 -N4 $(KERNEL_BIN) | tr -d ' \n'); \
	 [ "$$mb" = "1badb002" ] && printf "[ok  ] Multiboot 1 header 0x1BADB002\n" || { printf "[fail] multiboot header $$mb\n"; exit 1; }
	@sz=$$(stat -c %s $(KERNEL_BIN)); \
	 [ $$sz -le 458752 ] && printf "[ok  ] kernel fits bootloader window (%s bytes <= 448 KiB)\n" $$sz || { printf "[fail] kernel too big\n"; exit 1; }
	@$(NM) -g $(KERNEL_ELF) | grep -q " T kernel_main$$" && printf "[ok  ] symbol kernel_main\n" || { printf "[fail] missing kernel_main\n"; exit 1; }
	@$(NM) -g $(KERNEL_ELF) | grep -q " T isr_handler$$" && printf "[ok  ] symbol isr_handler\n" || { printf "[fail] missing isr_handler\n"; exit 1; }
	@$(NM) -g $(KERNEL_ELF) | grep -q " T irq_handler$$" && printf "[ok  ] symbol irq_handler\n" || { printf "[fail] missing irq_handler\n"; exit 1; }
	@$(NM) -g $(KERNEL_ELF) | grep -q " T syscall_handler$$" && printf "[ok  ] symbol syscall_handler\n" || { printf "[fail] missing syscall_handler\n"; exit 1; }
	@$(NM) -g $(KERNEL_ELF) | grep -q " T kmem_init$$" && printf "[ok  ] symbol kmem_init\n" || { printf "[fail] missing kmem_init\n"; exit 1; }
	@$(NM) -g $(KERNEL_ELF) | grep -q " T kmem_alloc$$" && printf "[ok  ] symbol kmem_alloc\n" || { printf "[fail] missing kmem_alloc\n"; exit 1; }
	@$(NM) -g $(KERNEL_ELF) | grep -q " T kmem_alloc_count$$" && printf "[ok  ] symbol kmem_alloc_count\n" || { printf "[fail] missing kmem_alloc_count\n"; exit 1; }
	@$(NM) -g $(KERNEL_ELF) | grep -q " T kmem_is_locked$$" && printf "[ok  ] symbol kmem_is_locked\n" || { printf "[fail] missing kmem_is_locked\n"; exit 1; }
	@$(NM) -g $(KERNEL_ELF) | grep -q " T kmem_alloc_frame$$" && printf "[ok  ] symbol kmem_alloc_frame\n" || { printf "[fail] missing kmem_alloc_frame\n"; exit 1; }
	@$(NM) -g $(KERNEL_ELF) | grep -q " T kmem_free_frame$$" && printf "[ok  ] symbol kmem_free_frame\n" || { printf "[fail] missing kmem_free_frame\n"; exit 1; }

run: $(DISK_IMAGE)
	$(QEMU) -drive file=$(DISK_IMAGE),format=raw $(QEMUFLAGS)

run-serial: $(DISK_IMAGE)
	$(QEMU) -drive file=$(DISK_IMAGE),format=raw -m 256M -nographic -no-reboot

clean:
	rm -rf $(BUILD) $(OUT)
