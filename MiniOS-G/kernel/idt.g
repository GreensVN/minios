// Bảng mô tả ngắt IDT 256 mục và bộ định tuyến ISR/IRQ/Syscall cho MiniOS-G.
// Khớp tuyệt đối bố cục khung ngăn xếp SAVE_CONTEXT trong boot/interrupts.asm.

@packed
struct IdtEntry {
    base_low: u16,
    sel: u16,
    always0: u8,
    flags: u8,
    base_high: u16,
}

@packed
struct IdtPtr {
    limit: u16,
    base: u32,
}

@packed
struct InterruptFrame {
    gs: u32,
    fs: u32,
    es: u32,
    ds: u32,
    edi: u32,
    esi: u32,
    ebp: u32,
    esp: u32,
    ebx: u32,
    edx: u32,
    ecx: u32,
    eax: u32,
    int_no: u32,
    err_code: u32,
    eip: u32,
    cs: u32,
    eflags: u32,
}

const KERNEL_CS: u16 = 0x08
const IDT_GATE_INT32: u8 = 0x8E
const IDT_GATE_SYSCALL: u8 = 0xEE

extern fn load_idt(ptr: *IdtPtr)
extern fn pic_send_eoi(irq: u8)
extern fn pit_on_tick()
extern fn serial_puts(s: str)
extern fn serial_put_u32(n: u32)
extern fn serial_put_hex32(n: u32)
extern fn vga_set_color(fg: u8, bg: u8)
extern fn vga_puts(s: str)
extern fn vga_put_u32(n: u32)
extern fn vga_put_hex32(n: u32)

// Các stub Assembly từ boot/interrupts.asm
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

let mut idt_entries: [256]IdtEntry = [
    IdtEntry { base_low: 0, sel: 0, always0: 0, flags: 0, base_high: 0 };
    256
]
let mut idt_ptr: IdtPtr = IdtPtr { limit: 0, base: 0 }

fn idt_set_gate(num: int, handler: fn(), flags: u8) {
    let addr = (handler as usize) as u32
    idt_entries[num] = IdtEntry {
        base_low: (addr & 0xFFFF) as u16,
        sel: KERNEL_CS,
        always0: 0 as u8,
        flags: flags,
        base_high: ((addr >> 16) & 0xFFFF) as u16,
    }
}

@export
fn idt_init() {
    static_assert(sizeof(IdtEntry) == 8, "IdtEntry phải đúng 8 byte")
    static_assert(sizeof(IdtPtr) == 6, "IdtPtr phải đúng 6 byte")
    idt_set_gate(0, isr0, IDT_GATE_INT32)
    idt_set_gate(1, isr1, IDT_GATE_INT32)
    idt_set_gate(2, isr2, IDT_GATE_INT32)
    idt_set_gate(3, isr3, IDT_GATE_INT32)
    idt_set_gate(4, isr4, IDT_GATE_INT32)
    idt_set_gate(5, isr5, IDT_GATE_INT32)
    idt_set_gate(6, isr6, IDT_GATE_INT32)
    idt_set_gate(7, isr7, IDT_GATE_INT32)
    idt_set_gate(8, isr8, IDT_GATE_INT32)
    idt_set_gate(9, isr9, IDT_GATE_INT32)
    idt_set_gate(10, isr10, IDT_GATE_INT32)
    idt_set_gate(11, isr11, IDT_GATE_INT32)
    idt_set_gate(12, isr12, IDT_GATE_INT32)
    idt_set_gate(13, isr13, IDT_GATE_INT32)
    idt_set_gate(14, isr14, IDT_GATE_INT32)
    idt_set_gate(15, isr15, IDT_GATE_INT32)
    idt_set_gate(16, isr16, IDT_GATE_INT32)
    idt_set_gate(17, isr17, IDT_GATE_INT32)
    idt_set_gate(18, isr18, IDT_GATE_INT32)
    idt_set_gate(19, isr19, IDT_GATE_INT32)
    idt_set_gate(20, isr20, IDT_GATE_INT32)
    idt_set_gate(21, isr21, IDT_GATE_INT32)
    idt_set_gate(22, isr22, IDT_GATE_INT32)
    idt_set_gate(23, isr23, IDT_GATE_INT32)
    idt_set_gate(24, isr24, IDT_GATE_INT32)
    idt_set_gate(25, isr25, IDT_GATE_INT32)
    idt_set_gate(26, isr26, IDT_GATE_INT32)
    idt_set_gate(27, isr27, IDT_GATE_INT32)
    idt_set_gate(28, isr28, IDT_GATE_INT32)
    idt_set_gate(29, isr29, IDT_GATE_INT32)
    idt_set_gate(30, isr30, IDT_GATE_INT32)
    idt_set_gate(31, isr31, IDT_GATE_INT32)

    idt_set_gate(32, irq0, IDT_GATE_INT32)
    idt_set_gate(33, irq1, IDT_GATE_INT32)
    idt_set_gate(34, irq2, IDT_GATE_INT32)
    idt_set_gate(35, irq3, IDT_GATE_INT32)
    idt_set_gate(36, irq4, IDT_GATE_INT32)
    idt_set_gate(37, irq5, IDT_GATE_INT32)
    idt_set_gate(38, irq6, IDT_GATE_INT32)
    idt_set_gate(39, irq7, IDT_GATE_INT32)
    idt_set_gate(40, irq8, IDT_GATE_INT32)
    idt_set_gate(41, irq9, IDT_GATE_INT32)
    idt_set_gate(42, irq10, IDT_GATE_INT32)
    idt_set_gate(43, irq11, IDT_GATE_INT32)
    idt_set_gate(44, irq12, IDT_GATE_INT32)
    idt_set_gate(45, irq13, IDT_GATE_INT32)
    idt_set_gate(46, irq14, IDT_GATE_INT32)
    idt_set_gate(47, irq15, IDT_GATE_INT32)

    idt_set_gate(128, syscall_int, IDT_GATE_SYSCALL)

    idt_ptr = IdtPtr {
        limit: ((256 * 8) - 1) as u16,
        base: (&idt_entries[0] as usize) as u32,
    }
    load_idt(&idt_ptr)
}

@export
fn isr_handler(frame: *InterruptFrame) {
    vga_set_color(0x0F as u8, 0x04 as u8)
    vga_puts("\n[PANIC] CPU Exception #")
    vga_put_u32(frame.int_no)
    vga_puts(" err=")
    vga_put_hex32(frame.err_code)
    vga_puts(" eip=")
    vga_put_hex32(frame.eip)
    vga_puts("\n")

    serial_puts("\n[PANIC] CPU Exception #")
    serial_put_u32(frame.int_no)
    serial_puts(" err=")
    serial_put_hex32(frame.err_code)
    serial_puts(" eip=")
    serial_put_hex32(frame.eip)
    serial_puts("\n")

    cli()
    while true {
        halt()
    }
}

@export
fn irq_handler(frame: *InterruptFrame) {
    let irq = (frame.int_no - 32) as u8
    if irq == 0 {
        pit_on_tick()
    }
    pic_send_eoi(irq)
}

@export
fn syscall_handler(frame: *InterruptFrame) {
    // Khung syscall INT 0x80 cho Chặng 3; trả về -1 (ENOSYS) ở v0.1
    frame.eax = 0xFFFFFFFF
}
