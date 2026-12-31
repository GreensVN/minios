// Trình điều khiển màn hình văn bản VGA 80x25 (0xB8000) kèm con trỏ phần cứng.

const VGA_MEM: u32 = 0xB8000
const VGA_W: int = 80
const VGA_H: int = 25
const VGA_CRTC_INDEX: u16 = 0x3D4
const VGA_CRTC_DATA: u16 = 0x3D5

let mut vga_row: int = 0
let mut vga_col: int = 0
let mut vga_color: u8 = 0x0F // trắng sáng trên nền đen

fn vga_cell(row: int, col: int) -> *u16 {
    return (VGA_MEM as *u16) + (row * VGA_W + col)
}

fn vga_update_cursor() {
    let pos = (vga_row * VGA_W + vga_col) as u16
    outb(VGA_CRTC_INDEX, 0x0F as u8)
    outb(VGA_CRTC_DATA, (pos & 0xFF) as u8)
    outb(VGA_CRTC_INDEX, 0x0E as u8)
    outb(VGA_CRTC_DATA, ((pos >> 8) & 0xFF) as u8)
}

fn vga_scroll() {
    for r in 1..VGA_H {
        for c in 0..VGA_W {
            vol_write(vga_cell(r - 1, c), vol_read(vga_cell(r, c)))
        }
    }
    let blank = ((vga_color as u16) << 8) | 0x20
    for c in 0..VGA_W {
        vol_write(vga_cell(VGA_H - 1, c), blank)
    }
    vga_row = VGA_H - 1
}

@export
fn vga_set_color(fg: u8, bg: u8) {
    vga_color = ((bg & 0x0F) << 4) | (fg & 0x0F)
}

@export
fn vga_clear() {
    let blank = ((vga_color as u16) << 8) | 0x20
    for r in 0..VGA_H {
        for c in 0..VGA_W {
            vol_write(vga_cell(r, c), blank)
        }
    }
    vga_row = 0
    vga_col = 0
    vga_update_cursor()
}

@export
fn vga_putc(c: char) {
    if c == '\n' {
        vga_col = 0
        vga_row = vga_row + 1
    } else if c == '\r' {
        vga_col = 0
    } else {
        vol_write(vga_cell(vga_row, vga_col), ((vga_color as u16) << 8) | (c as u16))
        vga_col = vga_col + 1
        if vga_col >= VGA_W {
            vga_col = 0
            vga_row = vga_row + 1
        }
    }
    if vga_row >= VGA_H {
        vga_scroll()
    }
    vga_update_cursor()
}

@export
fn vga_puts(s: str) {
    let mut i: usize = 0
    while true {
        let ch = *((s as *u8) + i)
        if ch == 0 {
            break
        }
        vga_putc(ch as char)
        i = i + 1
    }
}

@export
fn vga_put_u32(n: u32) {
    let mut buf: [16]u8 = [0; 16]
    if n == 0 {
        vga_putc('0')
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
        vga_putc(buf[k] as char)
    }
}

@export
fn vga_put_hex32(n: u32) {
    vga_puts("0x")
    let mut shift: int = 28
    while shift >= 0 {
        let nib = (n >> (shift as u32)) & 0xF
        if nib < 10 {
            vga_putc((('0' as u32) + nib) as char)
        } else {
            vga_putc((('A' as u32) + (nib - 10)) as char)
        }
        shift = shift - 4
    }
}
