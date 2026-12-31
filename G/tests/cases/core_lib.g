// Kiểm tra G/lib/core (chạy ở chế độ hosted không cần import std).
import core

fn main() -> int {
    // bits
    println("align={} pop={} log2={}", align_up(4097, 4096), popcount(0xF0F), int_log2(1024))
    // math
    println("gcd={} prime={} fib={}", gcd(48, 18), is_prime(29), fib(10))
    // char
    println("hex={} upper={}", hex_val('f'), to_upper_char('g'))
    // algo
    let xs: [5]int = [42, 7, 19, 3, 11]
    quicksort(xs, 5)
    println("sorted={} idx={}", is_sorted(xs, 5), binary_search(xs, 5, 19))
    // ringbuf
    let mut rb = RingBuf64.new()
    rb.push(65)
    rb.push(66)
    rb.push(67)
    let mut b0: u8 = 0
    let mut b1: u8 = 0
    rb.pop(&b0)
    rb.pop(&b1)
    println("rb len={} b0={} b1={}", rb.len(), b0, b1)
    return 0
}
