// G v0.37.0 Chặng 2: Bộ Traits chuẩn tĩnh (Eq, Ord, Copy, Drop nối defer LIFO)
import "core/option"
import "core/algo"

// --- 1. Eq tùy chỉnh (chỉ so id, bỏ qua tag) ---
struct CaseId { id: int, tag: int }
impl Eq for CaseId {
    fn eq(self, other: Self) -> bool {
        return self.id == other.id
    }
}

fn are_same<T: Eq>(a: T, b: T) -> bool {
    return a == b
}

// --- 2. Ord tùy chỉnh (so phiên bản major.minor) ---
struct Version { major: int, minor: int }
impl Eq for Version {
    fn eq(self, other: Self) -> bool {
        return self.major == other.major && self.minor == other.minor
    }
}
impl Ord for Version {
    fn cmp(self, other: Self) -> int {
        if self.major != other.major {
            return self.major - other.major
        }
        return self.minor - other.minor
    }
}

fn pick_max<T: Ord>(a: T, b: T) -> T {
    if a > b { return a }
    return b
}

// --- 3. Copy marker trait ---
struct Vec2 { x: int, y: int }
impl Copy for Vec2 {}

struct Box2 { a: Vec2, b: Vec2 }
impl Copy for Box2 {}

fn dup_val<T: Copy>(v: T) -> T {
    return v
}

// --- 4. Drop nối vào defer LIFO ---
let mut log_buf: [32]int = [0; 32]
let mut log_len: int = 0

fn push_log(v: int) {
    if log_len < 32 {
        log_buf[log_len] = v
        log_len += 1
    }
}

fn reset_log() {
    log_len = 0
}

fn print_log() {
    for i in 0..log_len {
        if i > 0 { print(" ") }
        print("{}", log_buf[i])
    }
    println("")
}

struct Guard { id: int }
impl Drop for Guard {
    fn drop(self) {
        push_log(self.id)
    }
}

// Struct bọc chứa trường Drop (tự drop đệ quy theo thứ tự ngược)
struct PairGuard { first: Guard, second: Guard }

fn test_lifo_interleave() {
    let g1 = Guard { id: 1 }
    defer push_log(100)
    let g2 = Guard { id: 2 }
    defer push_log(200)
    let _ = g1.id + g2.id
}

fn test_nested_and_early_return(early: bool) -> int {
    let outer = Guard { id: 10 }
    {
        let inner = Guard { id: 20 }
        defer push_log(205)
        if early {
            let _ = inner.id + outer.id
            return 1
        }
    }
    push_log(15)
    return 0
}

fn make_guard(id: int) -> Guard {
    let g = Guard { id: id }
    return g
}

fn test_return_transfer() {
    let g = make_guard(42)
    push_log(40)
    let _ = g.id
}

fn test_loop_break_continue() {
    for i in 1..=3 {
        let g = Guard { id: i }
        if i == 2 {
            push_log(200)
            continue
        }
        if i == 3 {
            push_log(300)
            break
        }
        push_log(i * 10)
        let _ = g.id
    }
}

fn test_reassign_drop() {
    let mut g = Guard { id: 7 }
    push_log(70)
    g = Guard { id: 8 }
    push_log(80)
    let _ = g.id
}

fn test_nested_and_array_drop() {
    let p = PairGuard { first: Guard { id: 11 }, second: Guard { id: 22 } }
    let arr: [2]Guard = [Guard { id: 33 }, Guard { id: 44 }]
    let _ = p.first.id + arr[0].id
}

fn fail_opt() -> Option<int> {
    return Option<int>::None
}

fn test_try_drop() -> Option<int> {
    let g = Guard { id: 99 }
    let x = fail_opt() try
    let _ = g.id + x
    return Option<int>::Some(x)
}

fn main() -> int {
    // Eq
    let c1 = CaseId { id: 5, tag: 1 }
    let c2 = CaseId { id: 5, tag: 99 }
    let c3 = CaseId { id: 6, tag: 1 }
    assert(c1 == c2)
    assert(c1 != c3)
    assert(are_same(c1, c2))
    assert(!are_same(c1, c3))
    assert(are_same(10, 10))
    assert(CaseId { id: 3, tag: 1 } == CaseId { id: 3, tag: 2 })

    // Ord
    let v1 = Version { major: 1, minor: 9 }
    let v2 = Version { major: 2, minor: 0 }
    let v3 = Version { major: 2, minor: 3 }
    assert(v1 < v2)
    assert(v2 <= v3)
    assert(v3 > v2)
    assert(v3 >= v3)
    let best = pick_max(v1, v3)
    assert_eq(best.major, 2)
    assert_eq(best.minor, 3)
    assert_eq(pick_max(3, 9), 9)

    // Copy
    let p = dup_val(Vec2 { x: 4, y: 5 })
    let bx = dup_val(Box2 { a: p, b: Vec2 { x: 6, y: 7 } })
    assert_eq(bx.a.x + bx.b.y, 11)
    assert_eq(dup_val(123), 123)

    // Drop LIFO + defer
    reset_log()
    test_lifo_interleave()
    print_log()

    reset_log()
    let _ = test_nested_and_early_return(true)
    print_log()

    reset_log()
    let _ = test_nested_and_early_return(false)
    print_log()

    reset_log()
    test_return_transfer()
    print_log()

    reset_log()
    test_loop_break_continue()
    print_log()

    reset_log()
    test_reassign_drop()
    print_log()

    reset_log()
    test_nested_and_array_drop()
    print_log()

    reset_log()
    let _ = test_try_drop()
    print_log()


    // --- 5. Thuật toán generic Ord/Eq trong core/algo ---
    let vmin = ord_min(v2, v1)
    assert_eq(vmin.major, 1)
    assert_eq(vmin.minor, 9)
    let vmax = ord_max(v1, v3)
    assert_eq(vmax.major, 2)
    assert_eq(vmax.minor, 3)
    let vclamped = ord_clamp(Version { major: 5, minor: 0 }, v1, v2)
    assert(vclamped == v2)
    assert_eq(ord_clamp(-5, 0, 10), 0)
    assert_eq(ord_clamp(42, 0, 10), 10)

    let mut nums: [5]int = [40, 10, 50, 20, 30]
    assert(!slice_is_sorted(nums))
    sort_slice(nums)
    assert(slice_is_sorted(nums))
    assert_eq(nums[0], 10)
    assert_eq(nums[4], 50)
    assert_eq(slice_binary_search(nums, 30), 2)
    assert_eq(slice_binary_search(nums, 99), -1)

    let mut vers: [4]Version = [
        Version { major: 2, minor: 3 },
        Version { major: 1, minor: 9 },
        Version { major: 2, minor: 0 },
        Version { major: 1, minor: 2 },
    ]
    assert(!slice_is_sorted(vers))
    sort_slice(vers)
    assert(slice_is_sorted(vers))
    assert(vers[0] == Version { major: 1, minor: 2 })
    assert(vers[1] == Version { major: 1, minor: 9 })
    assert(vers[2] == Version { major: 2, minor: 0 })
    assert(vers[3] == Version { major: 2, minor: 3 })
    assert_eq(slice_binary_search(vers, Version { major: 2, minor: 0 }), 2)
    assert_eq(slice_binary_search(vers, Version { major: 3, minor: 0 }), -1)

    // Custom Eq trong slice_contains / slice_index_of / slice_eq
    let ids_a: [2]CaseId = [CaseId { id: 5, tag: 1 }, CaseId { id: 9, tag: 2 }]
    let ids_b: [2]CaseId = [CaseId { id: 5, tag: 88 }, CaseId { id: 9, tag: 77 }]
    assert(slice_contains(ids_a, CaseId { id: 9, tag: 999 }))
    assert(!slice_contains(ids_a, CaseId { id: 4, tag: 1 }))
    assert_eq(slice_index_of(ids_a, CaseId { id: 9, tag: 0 }), 1)
    assert(slice_eq(ids_a, ids_b))

    println("OK std_traits")
    return 0
}
