// Bộ điều khiển ngắt 8259A PIC (remap IRQ 0..15 -> vector 32..47)
// và bộ đếm thời gian 8253/8254 PIT (tần số 100 Hz mặc định).

const PIC1_CMD: u16 = 0x20
const PIC1_DATA: u16 = 0x21
const PIC2_CMD: u16 = 0xA0
const PIC2_DATA: u16 = 0xA1
const PIC_EOI: u8 = 0x20

const PIT_CH0_DATA: u16 = 0x40
const PIT_CMD: u16 = 0x43
const PIT_BASE_HZ: u32 = 1193182

@export
let mut pit_ticks: u32 = 0

fn io_wait() {
    outb(0x80 as u16, 0x00 as u8)
}

@export
fn pic_remap() {
    // Khởi tạo chuỗi ICW1..ICW4 cho Master PIC (vector 32..39) và Slave PIC (40..47)
    outb(PIC1_CMD, 0x11 as u8)
    io_wait()
    outb(PIC2_CMD, 0x11 as u8)
    io_wait()

    outb(PIC1_DATA, 0x20 as u8) // Master offset = 32
    io_wait()
    outb(PIC2_DATA, 0x28 as u8) // Slave offset = 40
    io_wait()

    outb(PIC1_DATA, 0x04 as u8) // Slave nối vào IRQ2
    io_wait()
    outb(PIC2_DATA, 0x02 as u8) // Cascade identity = 2
    io_wait()

    outb(PIC1_DATA, 0x01 as u8) // Chế độ 8086/88
    io_wait()
    outb(PIC2_DATA, 0x01 as u8)
    io_wait()

    // Tạm che toàn bộ IRQ trừ IRQ0 (PIT timer) và IRQ2 (cascade)
    outb(PIC1_DATA, 0xFA as u8) // 1111_1010 -> mở IRQ0 & IRQ2
    outb(PIC2_DATA, 0xFF as u8) // che toàn bộ IRQ8..15
}

@export
fn pic_unmask(irq: u8) {
    if irq < 8 {
        let mask = inb(PIC1_DATA) & (~((1 as u8) << irq))
        outb(PIC1_DATA, mask)
    } else {
        let line = irq - 8
        let mask = inb(PIC2_DATA) & (~((1 as u8) << line))
        outb(PIC2_DATA, mask)
    }
}

@export
fn pic_send_eoi(irq: u8) {
    if irq >= 8 {
        outb(PIC2_CMD, PIC_EOI)
    }
    outb(PIC1_CMD, PIC_EOI)
}

@export
fn pit_init(hz: u32) {
    let freq = if hz == 0 { 100 } else { hz }
    let divisor = PIT_BASE_HZ / freq
    outb(PIT_CMD, 0x36 as u8) // Channel 0, lobyte/hibyte, mode 3 (square wave)
    outb(PIT_CH0_DATA, (divisor & 0xFF) as u8)
    outb(PIT_CH0_DATA, ((divisor >> 8) & 0xFF) as u8)
    pit_ticks = 0
}

@export
fn pit_on_tick() {
    pit_ticks = pit_ticks + 1
}
