// G Standard Library (hosted) - kế thừa toàn bộ G/lib/core và bổ sung chuỗi heap,
// toán học dấu phẩy động (libm), RNG theo thời gian và nhập xuất chuẩn.

import core

extern fn strcmp(a: str, b: str) -> int

extern fn strlen(s: str) -> usize

// Hai chuỗi bằng nhau?
fn streq(a: str, b: str) -> bool {
    return strcmp(a, b) == 0
}

// Độ dài chuỗi (số byte)
fn str_len(s: str) -> usize {
    return strlen(s)
}

extern fn g_str_dup(s: str) -> str

extern fn g_str_concat(a: str, b: str) -> str

extern fn g_substr(s: str, start: isize, len: isize) -> str

extern fn g_str_eq(a: str, b: str) -> bool

extern fn g_str_index(hay: str, needle: str) -> isize

extern fn g_str_contains(hay: str, needle: str) -> bool

extern fn g_str_starts_with(s: str, pre: str) -> bool

extern fn g_str_ends_with(s: str, suf: str) -> bool

extern fn g_parse_int(s: str) -> i64

extern fn g_parse_float(s: str) -> f64

extern fn g_int_to_str(v: i64) -> str

// Nối hai chuỗi -> chuỗi mới trên heap (nhớ g_free)
fn str_concat(a: str, b: str) -> str { return g_str_concat(a, b) }

// Cắt chuỗi con an toàn (chỉ số/độ dài tự kẹp về biên)
fn substr(s: str, start: int, len: int) -> str {
    return g_substr(s, start as isize, len as isize)
}

// Chuỗi a có chứa b không?
fn str_contains(hay: str, needle: str) -> bool { return g_str_contains(hay, needle) }

// Chuỗi bắt đầu/kết thúc bằng tiền tố/hậu tố?
fn starts_with(s: str, pre: str) -> bool { return g_str_starts_with(s, pre) }

fn ends_with(s: str, suf: str) -> bool { return g_str_ends_with(s, suf) }

// Phân tích số nguyên/thực từ chuỗi (lỗi -> 0)
fn parse_int(s: str) -> i64 { return g_parse_int(s) }

fn parse_float(s: str) -> f64 { return g_parse_float(s) }

// Chuyển số nguyên thành chuỗi mới (heap; nhớ g_free)
fn int_to_str(v: i64) -> str { return g_int_to_str(v) }

extern fn sqrt(x: f64) -> f64

extern fn cbrt(x: f64) -> f64

extern fn pow(base: f64, e: f64) -> f64

extern fn floor(x: f64) -> f64

extern fn ceil(x: f64) -> f64

extern fn round(x: f64) -> f64

extern fn trunc(x: f64) -> f64

extern fn fabs(x: f64) -> f64

extern fn fmod(x: f64, y: f64) -> f64

extern fn sin(x: f64) -> f64

extern fn cos(x: f64) -> f64

extern fn tan(x: f64) -> f64

extern fn atan2(y: f64, x: f64) -> f64

extern fn exp(x: f64) -> f64

extern fn log(x: f64) -> f64

extern fn log2(x: f64) -> f64

extern fn log10(x: f64) -> f64

extern fn hypot(x: f64, y: f64) -> f64

const G_PI: f64 = 3.14159265358979323846

const G_E: f64 = 2.71828182845904523536

// Nội suy tuyến tính giữa a và b theo t∈[0,1]
fn lerp(a: f64, b: f64, t: f64) -> f64 { return a + (b - a) * t }

// Kẹp số thực vào [lo, hi]
fn clampf(x: f64, lo: f64, hi: f64) -> f64 {
    if x < lo { return lo }
    if x > hi { return hi }
    return x
}

// Đổi độ <-> radian
fn deg2rad(d: f64) -> f64 { return d * G_PI / 180.0 }

fn rad2deg(r: f64) -> f64 { return r * 180.0 / G_PI }

extern fn g_str_rev(s: str) -> str

extern fn g_str_upper(s: str) -> str

extern fn g_str_lower(s: str) -> str

extern fn g_str_repeat(s: str, k: isize) -> str

extern fn g_str_count(s: str, c: char) -> isize

// Đảo ngược chuỗi -> chuỗi mới (heap)
fn str_rev(s: str) -> str { return g_str_rev(s) }

// Chuyển HOA / thường -> chuỗi mới (heap)
fn to_upper(s: str) -> str { return g_str_upper(s) }

fn to_lower(s: str) -> str { return g_str_lower(s) }

// Lặp chuỗi k lần -> chuỗi mới (heap)
fn str_repeat(s: str, k: int) -> str { return g_str_repeat(s, k as isize) }

// Đếm số lần ký tự c xuất hiện trong chuỗi
fn count_char(s: str, c: char) -> int { return g_str_count(s, c) as int }

// Vị trí xuất hiện đầu tiên của 'needle' trong 'hay', hoặc -1
fn str_index(hay: str, needle: str) -> int { return g_str_index(hay, needle) as int }

extern fn g_time_seed() -> u64

extern fn g_clock_secs() -> f64

// Trạng thái sinh số toàn cục (phải khác 0 để xorshift hoạt động)
let mut G_RNG_STATE: u64 = 0x2545F4914F6CDD1D

// Gieo hạt cố định (tái lập kết quả). seed=0 được nâng lên 1.
fn rng_seed(seed: u64) {
    G_RNG_STATE = seed
    if G_RNG_STATE == 0 { G_RNG_STATE = 1 }
}

// Gieo hạt theo thời gian (khác nhau mỗi lần chạy)
fn rng_seed_time() { rng_seed(g_time_seed()) }

// Số 64-bit giả ngẫu nhiên kế tiếp (xorshift64)
fn rand_u64() -> u64 {
    let mut x: u64 = G_RNG_STATE
    x = x ^ (x << 13)
    x = x ^ (x >> 7)
    x = x ^ (x << 17)
    G_RNG_STATE = x
    return x
}

// Số nguyên ngẫu nhiên trong [lo, hi) (nửa mở). hi<=lo -> lo.
fn rand_range(lo: i64, hi: i64) -> i64 {
    if hi <= lo { return lo }
    let span: u64 = (hi - lo) as u64
    return lo + (rand_u64() % span) as i64
}

// Số nguyên ngẫu nhiên trong [lo, hi)
fn rand_int(lo: int, hi: int) -> int {
    return rand_range(lo as i64, hi as i64) as int
}

// Số thực ngẫu nhiên trong [0.0, 1.0)
fn rand_float() -> f64 {
    return (rand_u64() >> 11) as f64 / 9007199254740992.0
}

// Tung đồng xu
fn coin_flip() -> bool { return (rand_u64() & 1) == 1 }

// Xáo trộn mảng tại chỗ (Fisher–Yates)
fn shuffle(a: *int, n: int) {
    let mut i: int = n - 1
    while i > 0 {
        let j: int = rand_int(0, i + 1)
        swap_at(a, i, j)
        i -= 1
    }
}

// Trung bình cộng (số thực)
fn average(a: *int, n: int) -> f64 {
    if n == 0 { return 0.0 }
    return (sum_slice(a, n) as f64) / (n as f64)
}

extern fn g_str_trim(s: str) -> str

extern fn g_str_replace_char(s: str, from: char, to: char) -> str

// Cắt khoảng trắng đầu/cuối -> chuỗi mới (heap)
fn trim(s: str) -> str { return g_str_trim(s) }

// Thay mọi ký tự 'from' bằng 'to' -> chuỗi mới (heap)
fn replace_char(s: str, from: char, to: char) -> str {
    return g_str_replace_char(s, from, to)
}

const G_TAU: f64 = 6.28318530717958647692

const G_PHI: f64 = 1.61803398874989484820

// Hàm sigmoid logistic
fn sigmoid(x: f64) -> f64 { return 1.0 / (1.0 + exp(-x)) }

// Giai thừa dạng số thực (cho n lớn không tràn i64)
fn factorial_f(n: int) -> f64 {
    let mut r: f64 = 1.0
    for i in 2..=n { r = r * (i as f64) }
    return r
}

// Bình phương / lập phương nhanh
fn sq_f(x: f64) -> f64 { return x * x }

fn cube_f(x: f64) -> f64 { return x * x * x }

extern fn g_read_line() -> str

extern fn g_read_int() -> i64

extern fn g_read_float() -> f64

extern fn g_eof() -> bool

// Đọc một dòng (không gồm '\n') -> chuỗi mới (heap); null khi EOF
fn read_line() -> str { return g_read_line() }

// Đọc một số nguyên / số thực (bỏ qua khoảng trắng dẫn đầu); 0 nếu thất bại
fn read_int() -> i64 { return g_read_int() }

fn read_float() -> f64 { return g_read_float() }

// Đã hết đầu vào (EOF) chưa?
fn at_eof() -> bool { return g_eof() }

// Phương sai tổng thể (chia cho n)
fn variance(a: *int, n: int) -> f64 {
    if n == 0 { return 0.0 }
    let m: f64 = average(a, n)
    let mut s: f64 = 0.0
    for i in 0..n {
        let d: f64 = (a[i] as f64) - m
        s = s + d * d
    }
    return s / (n as f64)
}

// Độ lệch chuẩn tổng thể
fn stddev(a: *int, n: int) -> f64 { return sqrt(variance(a, n)) }

// Trung vị của mảng ĐÃ SẮP XẾP (n chẵn -> trung bình hai phần tử giữa)
fn median_sorted(a: *int, n: int) -> f64 {
    if n == 0 { return 0.0 }
    if n % 2 == 1 { return a[n / 2] as f64 }
    return ((a[n / 2 - 1] + a[n / 2]) as f64) / 2.0
}

// So sánh xấp xỉ hai số thực trong sai số eps
fn approx_eq(a: f64, b: f64, eps: f64) -> bool {
    let d: f64 = a - b
    let ad: f64 = (d < 0.0)? - d: d
    return ad <= eps
}

// Tổng các phần tử
fn sum_slice_f(a: *f64, n: int) -> f64 {
    let mut s: f64 = 0.0
    for i in 0..n { s = s + a[i] }
    return s
}

// Trung bình cộng (n == 0 -> 0.0)
fn average_f(a: *f64, n: int) -> f64 {
    if n == 0 { return 0.0 }
    return sum_slice_f(a, n) / (n as f64)
}

// Phần tử lớn nhất / nhỏ nhất
fn array_max_f(a: *f64, n: int) -> f64 {
    let mut m: f64 = a[0]
    for i in 1..n { if a[i] > m { m = a[i] } }
    return m
}

fn array_min_f(a: *f64, n: int) -> f64 {
    let mut m: f64 = a[0]
    for i in 1..n { if a[i] < m { m = a[i] } }
    return m
}

// Tích vô hướng hai vector cùng độ dài
fn dot(a: *f64, b: *f64, n: int) -> f64 {
    let mut s: f64 = 0.0
    for i in 0..n { s = s + a[i] * b[i] }
    return s
}

// Chuẩn Euclid (L2) của một vector
fn norm(a: *f64, n: int) -> f64 { return sqrt(dot(a, a, n)) }

// Nhân mọi phần tử với k / gán mọi phần tử bằng v (tại chỗ)
fn scale_f(a: *f64, n: int, k: f64) { for i in 0..n { a[i] = a[i] * k } }

fn fill_f(a: *f64, n: int, v: f64) { for i in 0..n { a[i] = v } }

// Phương sai / độ lệch chuẩn tổng thể (f64)
fn variance_f(a: *f64, n: int) -> f64 {
    if n == 0 { return 0.0 }
    let m: f64 = average_f(a, n)
    let mut s: f64 = 0.0
    for i in 0..n { let d: f64 = a[i] - m; s = s + d * d }
    return s / (n as f64)
}

fn stddev_f(a: *f64, n: int) -> f64 { return sqrt(variance_f(a, n)) }

// Ánh xạ x tuyến tính từ [in_lo, in_hi] sang [out_lo, out_hi]
fn map_range(x: f64, in_lo: f64, in_hi: f64, out_lo: f64, out_hi: f64) -> f64 {
    if in_hi == in_lo { return out_lo }
    return out_lo + (x - in_lo) * (out_hi - out_lo) / (in_hi - in_lo)
}

// Ký tự tại vị trí i của chuỗi (an toàn biên: ngoài [0, len) -> '\0')
fn char_at(s: str, i: int) -> char {
    if i < 0 || i >= (str_len(s) as int) { return '\0' }
    return s[i]
}

// Số nhỏ nhất / lớn nhất của ba số thực
fn max3_f(a: f64, b: f64, c: f64) -> f64 {
    let m: f64 = (a > b)? a: b
    return (m > c)? m: c
}

fn min3_f(a: f64, b: f64, c: f64) -> f64 {
    let m: f64 = (a < b)? a: b
    return (m < c)? m: c
}

fn min_f(a: f64, b: f64) -> f64 { if a < b { return a } return b }

fn max_f(a: f64, b: f64) -> f64 { if a > b { return a } return b }

fn abs_f(x: f64) -> f64 { if x < 0.0 { return -x } return x }

fn sign_f(x: f64) -> f64 {
    if x > 0.0 { return 1.0 }
    if x < 0.0 { return -1.0 }
    return 0.0
}

fn saturate(x: f64) -> f64 { return clampf(x, 0.0, 1.0) }

// Chuỗi rỗng?
fn is_empty(s: str) -> bool { return str_len(s) == 0 }

// Ký tự đầu / cuối của chuỗi (rỗng -> '\0')
fn first_char(s: str) -> char { return char_at(s, 0) }

fn last_char(s: str) -> char {
    let n: int = str_len(s) as int
    if n == 0 { return '\0' }
    return char_at(s, n - 1)
}
