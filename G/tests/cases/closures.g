// Kiểm thử Capturing Closures không dùng heap (stack environment struct + Fn(...)) — G v0.37.0
import "core/option"
import "core/slice"

struct Scale {
    mul: i32,
    add: i32,
}

fn apply1(x: i32, f: Fn(i32) -> i32) -> i32 {
    return f(x);
}

fn apply2(a: i32, b: i32, f: Fn(i32, i32) -> i32) -> i32 {
    return f(a, b);
}

fn run_twice(x: i32, f: Fn(i32)) {
    f(x);
    f(x);
}

fn triple(x: i32) -> i32 {
    return x * 3;
}

fn main() -> int {
    // 1. Bắt biến đọc theo giá trị (snapshot) & gọi trực tiếp không qua callptr
    let mut k: i32 = 10;
    let add_k = |x: i32| x + k;
    k = 99;
    assert_eq(add_k(5), 15);

    // 2. Bắt biến struct theo giá trị
    let sc = Scale { mul: 3, add: 4 };
    let linear = |x: i32| x * sc.mul + sc.add;
    assert_eq(linear(6), 22);

    // 3. Bắt biến khả biến (mut) theo con trỏ stack (*T)
    let mut total: i32 = 0;
    let mut count: i32 = 0;
    let push = |v: i32| {
        total += v;
        count += 1;
    };
    push(10);
    push(25);
    push(5);
    assert_eq(total, 40);
    assert_eq(count, 3);

    // 4. Truyền capturing closure vào hàm bậc cao Fn(...) -> R (zero heap)
    let factor: i32 = 4;
    let bias: i32 = 7;
    assert_eq(apply1(5, |x| x * factor + bias), 27);
    assert_eq(apply2(3, 8, |a, b| a * factor + b - bias), 13);

    // 5. Truyền mut-capturing closure vào Fn(i32)
    run_twice(6, |x| { total += x; });
    assert_eq(total, 52);

    // 6. Ép lambda không bắt biến & hàm thường sang Fn(...)
    assert_eq(apply1(7, |x| x + 2), 9);
    assert_eq(apply1(7, triple), 21);

    // 7. Kết hợp với Option<T> / Result<T, E> / slice_* trong lib/core
    let offset: i32 = 100;
    let o = Option<i32>::Some(23);
    let mapped = o.map(|x| x + offset).filter(|x| x > offset);
    assert_eq(mapped.unwrap_or(0), 123);

    let fallback: i32 = 77;
    let none_opt = Option<i32>::None;
    assert_eq(none_opt.unwrap_or_else(|| fallback + 3), 80);

    let ok_r = Result<i32, i32>::Ok(5);
    assert_eq(ok_r.map(|x| x * factor + offset).unwrap(), 120);

    let arr: [5]i32 = [2, 5, 8, 11, 14];
    let threshold: i32 = 9;
    let found = slice_find<i32>(arr, |x| x > threshold);
    assert_eq(found.unwrap_or(-1), 11);
    let cnt = slice_count<i32>(arr, |x| x >= factor);
    assert_eq(cnt as i32, 4);
    let w: i32 = 2;
    let wsum = slice_fold<i32, i32>(arr, 0, |acc, x| acc + x * w);
    assert_eq(wsum, 80);

    // 8. Closure lồng nhau (2 tầng bắt biến)
    let base: i32 = 1000;
    let outer = |a: i32| -> i32 {
        let inner = |b: i32| base + a * 10 + b;
        return inner(7);
    };
    assert_eq(outer(4), 1047);

    // 9. Gọi trực tiếp biểu thức closure tức thì
    assert_eq((|x: i32| x + offset)(9), 109);

    println("closures ok");
    return 0;
}
