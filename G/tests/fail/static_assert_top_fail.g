@packed
struct Desc8 {
    a: u32,
    b: u32,
}

static_assert(sizeof(Desc8) == 16, "sai kich thuoc toan cuc")

fn main() -> int {
    return 0
}
