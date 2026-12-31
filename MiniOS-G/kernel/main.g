// MiniOS-G v0.1 — Điểm vào kernel viết hoàn toàn bằng ngôn ngữ G (v0.31.0).
// Được gọi trực tiếp từ boot/entry.asm: kernel_main(magic, info).

const MAGIC_MINIOS: u32 = 0x4D494E49 // 'MINI' từ Bootloader.asm
const MAGIC_MULTIBOOT: u32 = 0x2BADB002 // Multiboot 1 từ GRUB/QEMU -kernel

extern fn serial_init()
extern fn serial_puts(s: str)
extern fn serial_put_hex32(n: u32)

extern fn vga_set_color(fg: u8, bg: u8)
extern fn vga_clear()
extern fn vga_puts(s: str)
extern fn vga_put_hex32(n: u32)

extern fn gdt_init()
extern fn pic_remap()
extern fn idt_init()
extern fn pit_init(hz: u32)

fn log_line(msg: str) {
    vga_puts(msg)
    vga_puts("\n")
    serial_puts(msg)
    serial_puts("\n")
}

@export
@noreturn
fn kernel_main(magic: u32, info: u32) {
    serial_init()
    vga_set_color(0x0F as u8, 0x00 as u8)
    vga_clear()

    vga_set_color(0x0A as u8, 0x00 as u8)
    log_line("==============================================")
    log_line("   MiniOS-G v0.1.0  (Kernel viet bang G)      ")
    log_line("==============================================")
    vga_set_color(0x0F as u8, 0x00 as u8)

    vga_puts("[boot] magic = ")
    vga_put_hex32(magic)
    vga_puts("  info = ")
    vga_put_hex32(info)
    vga_puts("\n")

    serial_puts("[boot] magic = ")
    serial_put_hex32(magic)
    serial_puts("  info = ")
    serial_put_hex32(info)
    serial_puts("\n")

    if magic == MAGIC_MINIOS {
        log_line("[boot] nguon: TreeOS/MiniOS-G Bootloader (2-stage)")
    } else if magic == MAGIC_MULTIBOOT {
        log_line("[boot] nguon: Multiboot 1 (GRUB / QEMU -kernel)")
    } else {
        log_line("[boot] nguon: khong xac dinh")
    }

    gdt_init()
    log_line("[ok]   GDT 5 muc (Kernel/User Ring 0/3)")

    pic_remap()
    log_line("[ok]   8259A PIC remap (IRQ 0..15 -> INT 32..47)")

    idt_init()
    log_line("[ok]   IDT 256 muc (ISR 0..31, IRQ 0..15, INT 0x80)")

    pit_init(100)
    log_line("[ok]   8253 PIT timer (100 Hz)")

    sti()
    log_line("[ready] MiniOS-G v0.1 san sang — cho ngat CPU (hlt)...")

    while true {
        halt()
    }
}
