//! accept x86_32-none
//! reject x86_64-linux static_assert thất bại lúc biên dịch: chi 32-bit
//! reject aarch64-none không có cổng I/O riêng biệt
struct PtrPair {
    p: *u8,
    n: usize,
}

static_assert(sizeof(usize) == 4, "chi 32-bit")
static_assert(sizeof(PtrPair) == 8, "PtrPair 32-bit")

fn uart_putc(c: u8) {
    outb(0x3F8, c)
    halt()
}
