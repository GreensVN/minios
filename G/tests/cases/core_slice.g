// Kiểm thử G/lib/core/slice.g (find, position, any, all, count, fold với lambda) — G v0.35.0

import core

fn main() -> int {
    let nums: [6]i32 = [3, 8, 12, 5, 20, 7];

    // 1. slice_find & slice_position (truyền trực tiếp mảng và sub-slice, tự suy kiểu lambda)
    let f1 = slice_find(nums, |x| x > 10);
    assert_eq(f1.unwrap(), 12);
    assert(slice_find(nums, |x| x > 100).is_none());
    assert_eq(slice_find(nums[3..6], |x| x > 10).unwrap(), 20);

    let p1 = slice_position(nums, |x| x == 20);
    assert_eq(p1.unwrap() as i32, 4);
    assert(slice_position(nums, |x| x < 0).is_none());

    // 2. slice_any & slice_all
    assert(slice_any(nums, |x| x % 2 == 0));
    assert(!slice_any(nums, |x| x < 0));
    assert(slice_all(nums, |x| x > 0));
    assert(!slice_all(nums, |x| x < 15));

    // Sub-slice rỗng: any = false, all = true, count = 0
    let empty = nums[2..2];
    assert(!slice_any(empty, |_| true));
    assert(slice_all(empty, |_| false));
    assert_eq(slice_count(empty, |_| true) as i32, 0);

    // 3. slice_count & slice_fold
    assert_eq(slice_count(nums, |x| x % 2 == 0) as i32, 3);
    assert_eq(slice_count(nums, |x| x > 10) as i32, 2);

    let total = slice_fold(nums, 0 as i32, |acc, x| acc + x);
    assert_eq(total, 55);

    // Kết hợp slice_find + Option::map + unwrap_or
    let doubled_big = slice_find(nums, |x| x > 15).map(|x| x * 2).unwrap_or(-1);
    assert_eq(doubled_big, 40);

    // 4. Đa kiểu phần tử: slice<str>
    let words: [3]str = ["os", "kernel", "g"];
    assert_eq(slice_find(words, |w| w.len() > 3).unwrap(), "kernel");
    assert_eq(slice_count(words, |w| w.len() <= 2) as i32, 2);
    assert(slice_all(words, |w| w.len() > 0));

    println("core_slice ok");
    return 0;
}
