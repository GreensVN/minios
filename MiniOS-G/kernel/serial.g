// Trình điều khiển cổng nối tiếp COM1 (UART 16550 tại 0x3F8) cho MiniOS-G.

const COM1: u16 = 0x3F8

@export
fn serial_init() {
    outb(COM1 + 1, 0x00 as u8) // tắt ngắt UART
    outb(COM1 + 3, 0x80 as u8) // bật DLAB để cấu hình baud rate
    outb(COM1 + 0, 0x03 as u8) // divisor low = 3 (38400 baud)
    outb(COM1 + 1, 0x00 as u8) // divisor high = 0
    outb(COM1 + 3, 0x03 as u8) // 8N1 (8 bit, không parity, 1 stop bit)
    outb(COM1 + 2, 0xC7 as u8) // bật FIFO, xoá hàng đợi, ngưỡng 14 byte
    outb(COM1 + 4, 0x0B as u8) // bật IRQ, RTS/DSR
}

@export
fn serial_putc(c: char) {
    if c == '\n' {
        while (inb(COM1 + 5) & 0x20) == 0 {
            pause()
        }
        outb(COM1, '\r' as u8)
    }
    while (inb(COM1 + 5) & 0x20) == 0 {
        pause()
    }
    outb(COM1, c as u8)
}

@export
fn serial_puts(s: str) {
    let mut i: usize = 0
    while true {
        let ch = *((s as *u8) + i)
        if ch == 0 {
            break
        }
        serial_putc(ch as char)
        i = i + 1
    }
}

@export
fn serial_put_u32(n: u32) {
    let mut buf: [16]u8 = [0; 16]
    if n == 0 {
        serial_putc('0')
        return
    }
    let mut v = n
    let mut k: int = 0
    while v > 0 {
        buf[k] = (('0' as u32) + (v % 10)) as u8
        v = v / 10
        k = k + 1
    }
    while k > 0 {
        k = k - 1
        serial_putc(buf[k] as char)
    }
}

@export
fn serial_put_hex32(n: u32) {
    serial_puts("0x")
    let mut shift: int = 28
    while shift >= 0 {
        let nib = (n >> (shift as u32)) & 0xF
        if nib < 10 {
            serial_putc((('0' as u32) + nib) as char)
        } else {
            serial_putc((('A' as u32) + (nib - 10)) as char)
        }
        shift = shift - 4
    }
}
