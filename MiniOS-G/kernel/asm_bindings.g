// Sinh tự động bởi tools/gbind.py từ 'boot/interrupts.asm'
// KIỂM LẠI trước khi dùng: gbind là bộ phân tích thực dụng.
// Chữ ký sai sẽ hỏng ABI lúc chạy.

extern fn isr0()
extern fn isr1()
extern fn isr2()
extern fn isr3()
extern fn isr4()
extern fn isr5()
extern fn isr6()
extern fn isr7()
extern fn isr8()
extern fn isr9()
extern fn isr10()
extern fn isr11()
extern fn isr12()
extern fn isr13()
extern fn isr14()
extern fn isr15()
extern fn isr16()
extern fn isr17()
extern fn isr18()
extern fn isr19()
extern fn isr20()
extern fn isr21()
extern fn isr22()
extern fn isr23()
extern fn isr24()
extern fn isr25()
extern fn isr26()
extern fn isr27()
extern fn isr28()
extern fn isr29()
extern fn isr30()
extern fn isr31()
extern fn irq0()
extern fn irq1()
extern fn irq2()
extern fn irq3()
extern fn irq4()
extern fn irq5()
extern fn irq6()
extern fn irq7()
extern fn irq8()
extern fn irq9()
extern fn irq10()
extern fn irq11()
extern fn irq12()
extern fn irq13()
extern fn irq14()
extern fn irq15()
extern fn syscall_int()
extern fn switch_context(old: *u8, new_ctx: *u8)
extern fn atomic_increment(p: *u32) -> u32
extern fn atomic_decrement(p: *u32) -> u32
extern fn atomic_exchange(p: *u32, v: u32) -> u32
extern fn atomic_compare_exchange(p: *u32, expected: u32, desired: u32) -> bool
extern fn spinlock_acquire(lock: *u32)
extern fn spinlock_release(lock: *u32)
extern fn enable_interrupts()
extern fn disable_interrupts()
extern fn get_eflags() -> u32
extern fn set_eflags(flags: u32)
extern fn cpuid_available() -> bool
extern fn get_cpuid(leaf: u32, out: *u32)
extern fn read_tsc() -> u64
extern fn get_cr0() -> u32
extern fn set_cr0(val: u32)
extern fn get_cr2() -> u32
extern fn get_cr3() -> u32
extern fn set_cr3(val: u32)
extern fn get_cr4() -> u32
extern fn set_cr4(val: u32)
extern fn flush_tlb()
extern fn flush_tlb_single(addr: u32)
extern fn load_gdt(ptr: *u8)
extern fn load_idt(ptr: *u8)
extern fn load_tr(sel: u16)
extern fn fast_memcpy(dst: *u8, src: *u8, n: u32)
extern fn fast_memset(dst: *u8, val: u8, n: u32)

// BỎ QUA 1 khai báo (không chắc chắn hoặc bị lọc):
//   halt: bỏ qua theo @gbind: ignore
