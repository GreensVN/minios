// G Core Library - Thuật toán trên mảng/con trỏ và hàm bậc cao.
// 100% freestanding: thao tác tại chỗ, không cấp phát heap.

import "core/math"

// Hoán đổi hai số nguyên qua con trỏ
fn swap_int(a: *int, b: *int) {
    let t: int = *a
    *a = *b
    *b = t
}

// Tổng các phần tử của một mảng động (truyền kèm độ dài)
fn sum_slice(a: *int, n: int) -> i64 {
    let mut s: i64 = 0
    for i in 0..n {
        s = s + (a[i] as i64)
    }
    return s
}

// Hoán đổi hai phần tử trong mảng động
fn swap_at(a: *int, i: int, j: int) {
    let t: int = a[i]
    a[i] = a[j]
    a[j] = t
}

// Sắp xếp nổi bọt mảng động tăng dần (tại chỗ)
fn bubble_sort(a: *int, n: int) {
    let mut i: int = 0
    while i < n {
        let mut j: int = 0
        while j < n - i - 1 {
            if a[j] > a[j + 1] {
                swap_at(a, j, j + 1)
            }
            j += 1
        }
        i += 1
    }
}

// Tìm kiếm nhị phân trên mảng đã sắp xếp; trả về chỉ số hoặc -1
fn binary_search(a: *int, n: int, target: int) -> int {
    let mut lo: int = 0
    let mut hi: int = n - 1
    while lo <= hi {
        let mid: int = lo + (hi - lo) / 2
        if a[mid] == target {
            return mid
        }
        if a[mid] < target {
            lo = mid + 1
        } else {
            hi = mid - 1
        }
    }
    return -1
}

// Tổng tích luỹ lớn nhất của một dãy con liên tiếp (Kadane)
fn max_subarray(a: *int, n: int) -> i64 {
    if n <= 0 { return 0 }
    let mut best: i64 = a[0] as i64
    let mut cur: i64 = a[0] as i64
    for i in 1..n {
        let v: i64 = a[i] as i64
        cur = max(v, cur + v) as i64
        best = max(best, cur) as i64
    }
    return best
}

// Gán mọi phần tử bằng v
fn fill(a: *int, n: int, v: int) {
    for i in 0..n { a[i] = v }
}

// Sao chép n phần tử từ src sang dst
fn array_copy(dst: *int, src: *int, n: int) {
    for i in 0..n { dst[i] = src[i] }
}

// Đảo ngược mảng tại chỗ
fn reverse(a: *int, n: int) {
    let mut i: int = 0
    let mut j: int = n - 1
    while i < j {
        swap_at(a, i, j)
        i += 1
        j -= 1
    }
}

// Phần tử lớn nhất / nhỏ nhất
fn array_max(a: *int, n: int) -> int {
    let mut m: int = a[0]
    for i in 1..n { if a[i] > m { m = a[i] } }
    return m
}

fn array_min(a: *int, n: int) -> int {
    let mut m: int = a[0]
    for i in 1..n { if a[i] < m { m = a[i] } }
    return m
}

// Vị trí xuất hiện đầu tiên của target, hoặc -1
fn index_of(a: *int, n: int, target: int) -> int {
    for i in 0..n { if a[i] == target { return i } }
    return -1
}

// Mảng có chứa target không?
fn contains(a: *int, n: int, target: int) -> bool {
    return index_of(a, n, target) >= 0
}

// Đếm số lần target xuất hiện
fn count_val(a: *int, n: int, target: int) -> int {
    let mut c: int = 0
    for i in 0..n { if a[i] == target { c += 1 } }
    return c
}

// Mảng đã sắp xếp tăng dần chưa?
fn is_sorted(a: *int, n: int) -> bool {
    for i in 1..n { if a[i - 1] > a[i] { return false } }
    return true
}

// Sắp xếp chèn (insertion sort) tăng dần, tại chỗ — ổn định, tốt cho mảng nhỏ
fn insertion_sort(a: *int, n: int) {
    let mut i: int = 1
    while i < n {
        let key: int = a[i]
        let mut j: int = i - 1
        while j >= 0 && a[j] > key {
            a[j + 1] = a[j]
            j -= 1
        }
        a[j + 1] = key
        i += 1
    }
}

// Áp f cho từng phần tử src, ghi vào dst (n phần tử)
fn map_into(dst: *int, src: *int, n: int, f: fn(int) -> int) {
    for i in 0..n { dst[i] = f(src[i]) }
}

// Lọc phần tử thoả pred vào dst; trả về số phần tử giữ lại
fn filter_into(dst: *int, src: *int, n: int, pred: fn(int) -> bool) -> int {
    let mut k: int = 0
    for i in 0..n {
        if pred(src[i]) {
            dst[k] = src[i]
            k += 1
        }
    }
    return k
}

// Gộp toàn mảng bằng f, bắt đầu từ init: fold(a,n,0,add) = tổng
fn fold(a: *int, n: int, init: int, f: fn(int, int) -> int) -> int {
    let mut acc: int = init
    for i in 0..n { acc = f(acc, a[i]) }
    return acc
}

// Đếm số phần tử thoả pred
fn count_if(a: *int, n: int, pred: fn(int) -> bool) -> int {
    let mut c: int = 0
    for i in 0..n { if pred(a[i]) { c += 1 } }
    return c
}

// Có ít nhất một / tất cả phần tử thoả pred?
fn any(a: *int, n: int, pred: fn(int) -> bool) -> bool {
    for i in 0..n { if pred(a[i]) { return true } }
    return false
}

fn all(a: *int, n: int, pred: fn(int) -> bool) -> bool {
    for i in 0..n { if !pred(a[i]) { return false } }
    return true
}

// Chỉ số phần tử đầu tiên thoả pred, hoặc -1
fn find_first(a: *int, n: int, pred: fn(int) -> bool) -> int {
    for i in 0..n { if pred(a[i]) { return i } }
    return -1
}

// Tổng / tích các phần tử
fn array_sum(a: *int, n: int) -> i64 { return sum_slice(a, n) }

fn array_product(a: *int, n: int) -> i64 {
    let mut p: i64 = 1
    for i in 0..n { p = p * (a[i] as i64) }
    return p
}

// Chỉ số của phần tử nhỏ nhất / lớn nhất
fn min_index(a: *int, n: int) -> int {
    let mut mi: int = 0
    for i in 1..n { if a[i] < a[mi] { mi = i } }
    return mi
}

fn max_index(a: *int, n: int) -> int {
    let mut mi: int = 0
    for i in 1..n { if a[i] > a[mi] { mi = i } }
    return mi
}

// Hai mảng n phần tử có bằng nhau từng phần tử không?
fn array_eq(a: *int, b: *int, n: int) -> bool {
    for i in 0..n { if a[i] != b[i] { return false } }
    return true
}

// Đảo ngược đoạn [lo, hi] tại chỗ
fn reverse_range(a: *int, lo: int, hi: int) {
    let mut i: int = lo
    let mut j: int = hi
    while i < j { swap_at(a, i, j); i += 1; j -= 1 }
}

// Phân hoạch Lomuto quanh chốt a[hi]; trả về vị trí chốt cuối cùng
fn partition(a: *int, lo: int, hi: int) -> int {
    let pivot: int = a[hi]
    let mut i: int = lo - 1
    let mut j: int = lo
    while j < hi {
        if a[j] <= pivot { i += 1; swap_at(a, i, j) }
        j += 1
    }
    swap_at(a, i + 1, hi)
    return i + 1
}

// Sắp xếp nhanh đoạn [lo, hi] (đệ quy)
fn quicksort_range(a: *int, lo: int, hi: int) {
    if lo < hi {
        let p: int = partition(a, lo, hi)
        quicksort_range(a, lo, p - 1)
        quicksort_range(a, p + 1, hi)
    }
}

// Sắp xếp nhanh toàn mảng tăng dần (tại chỗ)
fn quicksort(a: *int, n: int) { quicksort_range(a, 0, n - 1) }

// Cận dưới/trên (mảng đã sắp xếp): chỉ số chèn giữ thứ tự
fn lower_bound(a: *int, n: int, target: int) -> int {
    let mut lo: int = 0
    let mut hi: int = n
    while lo < hi {
        let mid: int = lo + (hi - lo) / 2
        if a[mid] < target { lo = mid + 1 } else { hi = mid }
    }
    return lo
}

fn upper_bound(a: *int, n: int, target: int) -> int {
    let mut lo: int = 0
    let mut hi: int = n
    while lo < hi {
        let mid: int = lo + (hi - lo) / 2
        if a[mid] <= target { lo = mid + 1 } else { hi = mid }
    }
    return lo
}

// Xoay trái k vị trí (tại chỗ, dùng 3 lần đảo ngược)
fn rotate_left(a: *int, n: int, k: int) {
    if n <= 1 { return }
    let s: int = mod_floor(k, n)
    if s == 0 { return }
    reverse_range(a, 0, s - 1)
    reverse_range(a, s, n - 1)
    reverse_range(a, 0, n - 1)
}

// Khử phần tử trùng liên tiếp (mảng đã sắp xếp) -> độ dài mới
fn dedup_sorted(a: *int, n: int) -> int {
    if n == 0 { return 0 }
    let mut w: int = 1
    for i in 1..n {
        if a[i] != a[w - 1] { a[w] = a[i]; w += 1 }
    }
    return w
}

// Tổng tích luỹ: dst[i] = src[0] + ... + src[i]
fn prefix_sum(dst: *int, src: *int, n: int) {
    let mut acc: int = 0
    for i in 0..n {
        acc = acc + src[i]
        dst[i] = acc
    }
}

// Kẹp mọi phần tử vào [lo, hi] tại chỗ
fn clamp_array(a: *int, n: int, lo: int, hi: int) {
    for i in 0..n { a[i] = clamp(a[i], lo, hi) }
}

// Đếm phần tử PHÂN BIỆT trong mảng ĐÃ SẮP XẾP (a[i] không giảm)
fn count_distinct_sorted(a: *int, n: int) -> int {
    if n == 0 { return 0 }
    let mut c: int = 1
    for i in 1..n { if a[i] != a[i - 1] { c += 1 } }
    return c
}

// Phần tử lớn thứ nhì (n >= 2). Khi mọi phần tử bằng nhau, trả về chính giá trị đó.
fn second_max(a: *int, n: int) -> int {
    let mut m1: int = a[0]
    let mut m2: int = a[0]
    let mut seen: bool = false
    for i in 1..n {
        if a[i] > m1 { m2 = m1; m1 = a[i]; seen = true }
        else if a[i] < m1 { if !seen || a[i] > m2 { m2 = a[i]; seen = true } }
    }
    return m2
}

// ============================================================================
// Thuật toán generic dùng bộ static traits chuẩn (Ord / Eq) — 100% freestanding
// ============================================================================

// Giá trị nhỏ hơn / lớn hơn giữa hai phần tử thoả Ord
pub fn ord_min<T: Ord>(a: T, b: T) -> T {
    if a < b { return a }
    return b
}

pub fn ord_max<T: Ord>(a: T, b: T) -> T {
    if a > b { return a }
    return b
}

// Kẹp giá trị v vào đoạn [lo, hi] theo thứ tự Ord
pub fn ord_clamp<T: Ord>(v: T, lo: T, hi: T) -> T {
    if v < lo { return lo }
    if v > hi { return hi }
    return v
}

// Kiểm tra slice đã sắp xếp không giảm theo Ord chưa
pub fn slice_is_sorted<T: Ord>(s: slice<T>) -> bool {
    let n = len(s)
    let mut i: usize = 1
    while i < n {
        if s[i - 1] > s[i] { return false }
        i += 1
    }
    return true
}

// Sắp xếp chèn (insertion sort) ổn định tại chỗ trên mut slice<T> — không heap, không đệ quy
pub fn sort_slice<T: Ord>(s: mut slice<T>) {
    let n = len(s)
    let mut i: usize = 1
    while i < n {
        let key = s[i]
        let mut j: usize = i
        while j > 0 && s[j - 1] > key {
            s[j] = s[j - 1]
            j -= 1
        }
        s[j] = key
        i += 1
    }
}

// Tìm kiếm nhị phân trên slice đã sắp xếp theo Ord + Eq; trả về chỉ số hoặc -1
pub fn slice_binary_search<T: Ord + Eq>(s: slice<T>, target: T) -> int {
    let mut lo: usize = 0
    let mut hi: usize = len(s)
    while lo < hi {
        let mid: usize = lo + (hi - lo) / 2
        if s[mid] == target {
            return mid as int
        }
        if s[mid] < target {
            lo = mid + 1
        } else {
            hi = mid
        }
    }
    return -1
}

// Vị trí xuất hiện đầu tiên của target trong slice<T> theo Eq, hoặc -1
pub fn slice_index_of<T: Eq>(s: slice<T>, target: T) -> int {
    let n = len(s)
    let mut i: usize = 0
    while i < n {
        if s[i] == target { return i as int }
        i += 1
    }
    return -1
}

// Kiểm tra slice<T> có chứa target theo Eq không
pub fn slice_contains<T: Eq>(s: slice<T>, target: T) -> bool {
    return slice_index_of(s, target) >= 0
}

// So sánh hai slice<T> theo từng phần tử dùng Eq
pub fn slice_eq<T: Eq>(a: slice<T>, b: slice<T>) -> bool {
    let n = len(a)
    if n != len(b) { return false }
    let mut i: usize = 0
    while i < n {
        if a[i] != b[i] { return false }
        i += 1
    }
    return true
}
