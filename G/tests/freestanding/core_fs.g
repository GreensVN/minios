// Kiểm tra import G/lib/core ở chế độ freestanding (không libc, không heap).
import "core/bits"
import "core/math"
import "core/char"
import "core/algo"
import "core/ringbuf"
import "core/slice"

@export
fn kernel_core_smoke() -> u32 {
    let aligned = align_up(0x1005, 4096)
    let g = gcd(48, 18)
    let h = hex_val('a')
    let arr: [4]int = [9, 2, 5, 1]
    insertion_sort(arr, 4)
    let mut rb = RingBuf64.new()
    rb.push(0x41)
    let mut out: u8 = 0
    rb.pop(&out)
    let ports: [4]u32 = [22, 80, 443, 8080]
    let hi = slice_find(ports, |p| p > 100).unwrap_or(0)
    let cnt = slice_count(ports, |p| p >= 80) as u32
    let ok = if slice_any(ports, |p| p == 443) && slice_all(ports, |p| p > 0) { 1 as u32 } else { 0 as u32 }
    return (aligned as u32) + (g as u32) + (h as u32) + (arr[0] as u32) + (out as u32) + hi + cnt + ok
}
