// G Core Library - Số học nguyên, lý thuyết số và tổ hợp.
// 100% freestanding: không phụ thuộc libc, libm hay FPU/SSE.

// Ước số chung lớn nhất (thuật toán Euclid)
fn gcd(a: int, b: int) -> int {
    let mut x: int = abs(a)
    let mut y: int = abs(b)
    while y != 0 {
        let t: int = y
        y = x % y
        x = t
    }
    return x
}

// Bội số chung nhỏ nhất
fn lcm(a: int, b: int) -> int {
    if a == 0 || b == 0 {
        return 0
    }
    return abs(a / gcd(a, b) * b)
}

// Luỹ thừa số nguyên: base^exp
fn ipow(base: int, exp: int) -> i64 {
    let mut result: i64 = 1
    let mut b: i64 = base as i64
    let mut e: int = exp
    while e > 0 {
        if e % 2 == 1 {
            result = result * b
        }
        b = b * b
        e = e / 2
    }
    return result
}

// Kiểm tra số nguyên tố
fn is_prime(n: int) -> bool {
    if n < 2 {
        return false
    }
    let mut i: int = 2
    while i * i <= n {
        if n % i == 0 {
            return false
        }
        i += 1
    }
    return true
}

// Giai thừa
fn factorial(n: int) -> i64 {
    let mut r: i64 = 1
    for i in 2..=n {
        r = r * (i as i64)
    }
    return r
}

// Dấu của số nguyên: -1, 0, hoặc 1
fn sign(x: int) -> int {
    if x > 0 { return 1 }
    if x < 0 { return -1 }
    return 0
}

fn is_even(n: int) -> bool { return n % 2 == 0 }

fn is_odd(n: int) -> bool { return n % 2 != 0 }

// Căn bậc hai nguyên (làm tròn xuống) — thuật toán Newton
fn isqrt(n: int) -> int {
    if n < 2 { return n }
    let mut x: int = n
    let mut y: int = (x + 1) / 2
    while y < x {
        x = y
        y = (x + n / x) / 2
    }
    return x
}

// Fibonacci lặp (nhanh, không tràn stack như đệ quy)
fn fib(n: int) -> i64 {
    let mut a: i64 = 0
    let mut b: i64 = 1
    for _i in 0..n {
        let t: i64 = a + b
        a = b
        b = t
    }
    return a
}

// Luỹ thừa modulo: (base^exp) mod m — nhanh, tránh tràn cho số vừa phải
fn powmod(base: i64, exp: i64, m: i64) -> i64 {
    if m == 1 { return 0 }
    let mut result: i64 = 1
    let mut b: i64 = base % m
    let mut e: i64 = exp
    while e > 0 {
        if e % 2 == 1 {
            result = (result * b) % m
        }
        e = e / 2
        b = (b * b) % m
    }
    return result
}

// Số lớn nhất trong ba số
fn max3(a: int, b: int, c: int) -> int {
    return max(a, max(b, c))
}

// Số nhỏ nhất trong ba số
fn min3(a: int, b: int, c: int) -> int {
    return min(a, min(b, c))
}

// Tổng các chữ số (theo trị tuyệt đối)
fn sum_digits(n: int) -> int {
    let mut x: int = abs(n)
    let mut s: int = 0
    while x > 0 { s += x % 10; x = x / 10 }
    return s
}

// Số chữ số (0 có 1 chữ số)
fn count_digits(n: int) -> int {
    let mut x: int = abs(n)
    let mut c: int = 1
    while x >= 10 { c += 1; x = x / 10 }
    return c
}

// Đảo ngược các chữ số (giữ dấu): reverse_int(-123) = -321
fn reverse_int(n: int) -> int {
    let mut x: int = abs(n)
    let mut r: int = 0
    while x > 0 { r = r * 10 + x % 10; x = x / 10 }
    return sign(n) * r
}

// Số có đối xứng (palindrome) không? (chỉ xét số không âm)
fn is_palindrome_int(n: int) -> bool {
    return n >= 0 && reverse_int(n) == n
}

// Ước chung lớn nhất của ba số
fn gcd3(a: int, b: int, c: int) -> int { return gcd(gcd(a, b), c) }

// Lấy dư "sàn" (kết quả luôn cùng dấu với m): mod_floor(-1, 3) = 2
fn mod_floor(a: int, m: int) -> int {
    let r: int = a % m
    if r != 0 && (r < 0) != (m < 0) { return r + m }
    return r
}

// Chỉnh hợp P(n, r) = n!/(n-r)!
fn npr(n: int, r: int) -> i64 {
    if r < 0 || r > n { return 0 }
    let mut result: i64 = 1
    for i in 0..r { result = result * ((n - i) as i64) }
    return result
}

// Tổ hợp C(n, r) = n!/(r!(n-r)!) — nhân/chia xen kẽ để tránh tràn sớm
fn ncr(n: int, r: int) -> i64 {
    if r < 0 || r > n { return 0 }
    let mut rr: int = r
    if rr > n - rr { rr = n - rr }
    let mut result: i64 = 1
    for i in 0..rr {
        result = result * ((n - i) as i64)
        result = result / ((i + 1) as i64)
    }
    return result
}

// Tổng 1 + 2 + ... + n (công thức Gauss)
fn sum_to(n: int) -> i64 {
    let nn: i64 = n as i64
    return nn * (nn + 1) / 2
}

// Số ước dương của |n| (0 -> 0)
fn num_divisors(n: int) -> int {
    let m: int = abs(n)
    if m == 0 { return 0 }
    let mut count: int = 0
    let mut i: int = 1
    while i * i <= m {
        if m % i == 0 {
            count += 1
            if i != m / i { count += 1 }
        }
        i += 1
    }
    return count
}

// n có phải số hoàn hảo (tổng ước thực sự = chính nó)?
fn is_perfect(n: int) -> bool {
    if n < 2 { return false }
    let mut s: int = 1
    let mut i: int = 2
    while i * i <= n {
        if n % i == 0 {
            s += i
            if i != n / i { s += n / i }
        }
        i += 1
    }
    return s == n
}

// Hàm Euler phi (đếm số nguyên tố cùng nhau với n trong [1, n])
fn totient(n: int) -> int {
    if n <= 0 { return 0 }
    let mut result: int = n
    let mut m: int = n
    let mut p: int = 2
    while p * p <= m {
        if m % p == 0 {
            while m % p == 0 { m = m / p }
            result = result - result / p
        }
        p += 1
    }
    if m > 1 { result = result - result / m }
    return result
}

// Luỹ thừa nguyên với số mũ không âm (mũ âm -> 0)
fn ipow_nonneg(base: int, exp: int) -> i64 {
    if exp < 0 { return 0 }
    return ipow(base, exp)
}

// Số tam giác thứ n = 1 + 2 + ... + n (alias dễ nhớ của sum_to)
fn triangular(n: int) -> i64 { return sum_to(n) }

// Tổng các số nguyên trong khoảng đóng [lo, hi] (lo > hi -> 0)
fn sum_range(lo: int, hi: int) -> i64 {
    if lo > hi { return 0 }
    return sum_to(hi) - sum_to(lo - 1)
}
