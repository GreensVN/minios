// Kiểm thử lambda không bắt biến cục bộ & combinator Option/Result — G v0.35.0

import "core/option"

const SCALE: i32 = 10;

fn apply_twice(x: i32, f: fn(i32) -> i32) -> i32 {
    return f(f(x));
}

fn make_op(add: bool) -> fn(i32, i32) -> i32 {
    if add {
        return |a, b| a + b;
    }
    return |a, b| a - b;
}

fn checked_half(x: i32) -> Option<i32> {
    if x % 2 == 0 {
        return Option<i32>::Some(x / 2);
    }
    return Option<i32>::None;
}

fn main() -> int {
    // 1. Lambda độc lập: biểu thức, khối lệnh, 0 tham số, gọi trực tiếp, đọc hằng toàn cục
    let sq = |x: i32| x * x;
    assert_eq(sq(6), 36);

    let clamp0 = |x: i32| -> i32 {
        if x < 0 {
            return 0;
        }
        return x;
    };
    assert_eq(clamp0(-5), 0);
    assert_eq(clamp0(9), 9);

    let answer = || 42;
    assert_eq(answer(), 42);

    let direct = (|a: i32, b: i32| a + b)(10, 32);
    assert_eq(direct, 42);

    let scaled = |x: i32| x * SCALE;
    assert_eq(scaled(4), 40);

    // 2. Suy kiểu hai chiều từ let, tham số hàm bậc cao, và return
    let inc: fn(i32) -> i32 = |x| x + 1;
    assert_eq(inc(9), 10);
    assert_eq(apply_twice(3, |x| x * 2), 12);
    assert_eq(make_op(true)(8, 5), 13);
    assert_eq(make_op(false)(8, 5), 3);

    // 3. Combinator Option<T>: map, filter, and_then, unwrap_or_else
    let o1 = Option<i32>::Some(7);
    let o2 = Option<i32>::None;
    assert_eq(o1.map(|x| x * 3).filter(|x| x > 10).unwrap(), 21);
    assert(o1.filter(|x| x > 100).is_none());
    assert_eq(o2.unwrap_or_else(|| 99), 99);
    assert_eq(o1.unwrap_or_else(|| 99), 7);

    let of = o1.map(|x| (x as f64) + 0.5);
    assert_eq((of.unwrap() * 2.0) as i32, 15);

    assert_eq(Option<i32>::Some(20).and_then(|x| checked_half(x)).unwrap(), 10);
    assert(Option<i32>::Some(7).and_then(|x| checked_half(x)).is_none());

    // 4. Combinator Result<T, E>: map, map_err, and_then, unwrap_or_else
    let r1 = Result<i32, str>::Ok(6);
    let r2 = Result<i32, str>::Err("bad");
    assert_eq(r1.map(|x| x + 4).unwrap(), 10);
    assert_eq(r1.and_then(|x| Result<i32, str>::Ok(x * 5)).unwrap(), 30);
    assert_eq(r2.map_err(|e| e.len()).unwrap_err() as i32, 3);
    assert_eq(r2.map_err(|_| 404).unwrap_err(), 404);
    assert_eq(Result<i32, i32>::Err(5).unwrap_or_else(|e| e * 10), 50);
    assert_eq(Result<i32, i32>::Ok(8).unwrap_or_else(|e| e * 10), 8);

    println("lambda ok");
    return 0;
}
