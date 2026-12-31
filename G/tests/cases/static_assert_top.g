// Kiểm tra static_assert cấp toàn cục (ngoài thân hàm).
const PAGE_SIZE: int = 4096

@packed
struct Desc8 {
    a: u16,
    b: u16,
    c: u8,
    d: u8,
    e: u16,
}

enum Mode {
    Real = 0,
    Protected = 1,
}

static_assert(PAGE_SIZE == 4096, "trang 4 KiB")
static_assert(sizeof(Desc8) == 8, "Desc8 phải đúng 8 byte")
static_assert(alignof(Desc8) == 1, "packed align 1")
static_assert(Mode::Protected == 1)

fn main() -> int {
    println("top_static_assert OK")
    return 0
}
