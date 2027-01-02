// G Core Library - Thao tác bit, căn chỉnh địa chỉ và tách/ghép 64-bit.
// 100% freestanding: không phụ thuộc libc, libm hay heap.

fn _popcount32(x: u32) -> int {
    let mut v: u32 = x - ((x >> (1 as u32)) & (0x55555555 as u32))
    v = (v & (0x33333333 as u32)) + ((v >> (2 as u32)) & (0x33333333 as u32))
    v = (v + (v >> (4 as u32))) & (0x0F0F0F0F as u32)
    return (((v * (0x01010101 as u32)) >> (24 as u32)) as int)
}

// Đếm số bit 1 (popcount) — SWAR O(1) 32-bit, không sinh __popcountdi2 trên freestanding x86-32
fn popcount(x: u64) -> int {
    return _popcount32(x as u32) + _popcount32((x >> (32 as u64)) as u32)
}

// n có phải luỹ thừa của hai?
fn is_power_of_two(n: i64) -> bool { return n > 0 && (n & (n - 1)) == 0 }

// Luỹ thừa hai nhỏ nhất >= n
fn next_power_of_two(n: i64) -> i64 {
    if n <= 1 { return 1 }
    let mut p: i64 = 1
    while p < n { p = p << 1 }
    return p
}

// Số bit 0 dẫn đầu / theo sau của một u64 (0 -> 64)
fn leading_zeros(x: u64) -> int {
    if x == 0 { return 64 }
    let mut n: int = 0
    let mut v: u64 = x
    while (v & 0x8000000000000000) == 0 { n += 1; v = v << 1 }
    return n
}

fn trailing_zeros(x: u64) -> int {
    if x == 0 { return 64 }
    let mut n: int = 0
    let mut v: u64 = x
    while (v & 1) == 0 { n += 1; v = v >> 1 }
    return n
}

// Làm tròn LÊN bội số gần nhất của 'align' (luỹ thừa hai): align_up(13, 8) = 16
fn align_up(x: u64, align: u64) -> u64 {
    return (x + align - 1) & ~(align - 1)
}

// Làm tròn XUỐNG bội số gần nhất của 'align': align_down(13, 8) = 8
fn align_down(x: u64, align: u64) -> u64 {
    return x & ~(align - 1)
}

// x đã căn theo 'align' (luỹ thừa hai) chưa?
fn is_aligned(x: u64, align: u64) -> bool {
    return (x & (align - 1)) == 0
}

// Đặt / xoá / lật / kiểm tra bit thứ n (0-based) của một u64
fn bit_set(x: u64, n: int) -> u64 { return x | (1 as u64 << n) }

fn bit_clear(x: u64, n: int) -> u64 { return x & ~(1 as u64 << n) }

fn bit_toggle(x: u64, n: int) -> u64 { return x ^ (1 as u64 << n) }

fn bit_test(x: u64, n: int) -> bool { return ((x >> n) & 1) == 1 }

// log2 sàn của một u64 dương (x == 0 -> -1). Vd: int_log2(8) = 3, int_log2(9) = 3
fn int_log2(x: u64) -> int {
    if x == 0 { return -1 }
    let mut v: u64 = x
    let mut r: int = 0
    while v > 1 { v = v >> 1; r += 1 }
    return r
}

// Trích 'width' bit bắt đầu từ vị trí 'lo' (0-based) của một u64
fn bits_extract(x: u64, lo: int, width: int) -> u64 {
    if width <= 0 { return 0 }
    if width >= 64 { return x >> lo }
    return (x >> lo) & ((1 as u64 << width) - 1)
}

// Đảo ngược thứ tự 64 bit của một u64 (bit 0 <-> bit 63, ...)
fn reverse_bits(x: u64) -> u64 {
    let mut r: u64 = 0
    let mut v: u64 = x
    for _i in 0..64 { r = (r << 1) | (v & 1); v = v >> 1 }
    return r
}

// Chẵn/lẻ của số bit 1: 0 = chẵn, 1 = lẻ
fn parity(x: u64) -> int { return popcount(x) % 2 }

// Ghép hai u32 (cao, thấp) thành một u64
fn make_u64(hi: u32, lo: u32) -> u64 { return (hi as u64 << 32) | (lo as u64) }

// Tách nửa cao / nửa thấp 32 bit của một u64
fn hi32(x: u64) -> u32 { return (x >> 32) as u32 }

fn lo32(x: u64) -> u32 { return x as u32 }
