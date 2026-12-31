// Kiểm thử generic tagged enum (Option<T>, Result<T, E>, Either<L, R>) — G v0.35.0

import "core/option"

enum Either<L, R> {
    Left(L),
    Right(R),
}

impl<L, R> Either<L, R> {
    fn is_left(self) -> bool {
        return match self {
            Left(_) => true,
            Right(_) => false,
        };
    }
}

fn safe_div(a: i32, b: i32) -> Result<i32, str> {
    if b == 0 {
        return Result<i32, str>::Err("div0");
    }
    return Result<i32, str>::Ok(a / b);
}

fn checked_pos(x: i32) -> Option<i32> {
    if x > 0 {
        return Option<i32>::Some(x * 2);
    }
    return Option<i32>::None;
}

fn div_chain(a: i32, b: i32, c: i32) -> Result<i32, str> {
    let x = safe_div(a, b) try;
    let y = safe_div(x, c) try;
    return Result<i32, str>::Ok(y + 1);
}

fn div_as_f64(a: i32, b: i32, flag: *i32) -> Result<f64, str> {
    defer * flag = 1;
    let q = safe_div(a, b) try;
    return Result<f64, str>::Ok((q as f64) + 0.5);
}

fn opt_chain(a: i32, b: i32) -> Option<i32> {
    let x = checked_pos(a) try;
    let y = checked_pos(b) try;
    return Option<i32>::Some(x + y);
}

fn opt_to_str(a: i32) -> Option<str> {
    let x = checked_pos(a) try;
    if x >= 20 {
        return Option<str>::Some("big");
    }
    return Option<str>::Some("small");
}

fn opt_via_ok_or(a: i32, b: i32) -> Result<i32, str> {
    let x = checked_pos(a).ok_or("a<=0") try;
    let y = safe_div(x, b) try;
    return Result<i32, str>::Ok(y);
}

fn main() -> int {
    // 1. Option<i32> và Option<f64> cùng tồn tại không xung đột biến thể Some/None
    let o1 = checked_pos(21);
    let o2 = checked_pos(-3);
    assert(o1.is_some());
    assert(!o1.is_none());
    assert(o2.is_none());
    assert_eq(o1.unwrap(), 42);
    assert_eq(o1.expect("phải có giá trị"), 42);
    assert_eq(o1.unwrap_or(0), 42);
    assert_eq(o2.unwrap_or(99), 99);
    assert_eq(o1, Option<i32>::Some(42));
    assert_ne(o1, o2);

    let of1 = Option<f64>::Some(3.5);
    let of2 = Option<f64>::None;
    assert(of1.is_some());
    assert(of2.is_none());
    assert_eq(of1.unwrap() as i32, 3);
    let fval = match of1 {
        Some(v) => v,
        None => 0.0,
    };
    assert_eq(fval as i32, 3);

    // 2. Result<i32, str> và Result<u32, i32> + unwrap/expect/unwrap_err/expect_err/ok/err
    let r1 = safe_div(20, 4);
    let r2 = safe_div(20, 0);
    assert(r1.is_ok());
    assert(r2.is_err());
    assert_eq(r1.unwrap(), 5);
    assert_eq(r1.expect("chia hợp lệ"), 5);
    assert_eq(r2.unwrap_err(), "div0");
    assert_eq(r2.expect_err("phải lỗi chia 0"), "div0");
    assert_eq(r1.unwrap_or(-1), 5);
    assert_eq(r2.unwrap_or(-1), -1);
    assert_eq(r1.ok().unwrap(), 5);
    assert(r1.err().is_none());
    assert(r2.ok().is_none());
    assert_eq(r2.err().unwrap(), "div0");

    let r3 = Result<u32, i32>::Ok(77);
    let r4 = Result<u32, i32>::Err(-2);
    assert_eq(r3.unwrap(), 77);
    assert_eq(r4.unwrap_err(), -2);
    assert_eq(r3.unwrap_or(0), 77);
    assert_eq(r4.unwrap_or(10), 10);

    // 3. Option::ok_or<E> (suy kiểu tự động và chỉ định tường minh) + nối với 'try'
    let okr1 = o1.ok_or("missing");
    let okr2 = o2.ok_or("missing");
    assert_eq(okr1.unwrap(), 42);
    assert_eq(okr2.unwrap_err(), "missing");
    let okr3 = o2.ok_or < i32 > (-9);
    assert_eq(okr3.unwrap_err(), -9);
    assert_eq(opt_via_ok_or(10, 4).unwrap(), 5);
    assert_eq(opt_via_ok_or(-1, 4).unwrap_err(), "a<=0");
    assert_eq(opt_via_ok_or(10, 0).unwrap_err(), "div0");

    // 4. Generic enum tự định nghĩa + impl<L, R>
    let e1 = Either<i32, str>::Left(15);
    let e2 = Either<i32, str>::Right("hi");
    assert(e1.is_left());
    assert(!e2.is_left());
    let ev = match e1 {
        Left(n) => n + 5,
        Right(_) => 0,
    };
    assert_eq(ev, 20);

    // 5. Toán tử 'try' trên tagged enum Result<T, E> (cùng kiểu T, khác kiểu T, và defer)
    assert_eq(div_chain(100, 2, 5).unwrap_or(-1), 11);
    assert(div_chain(100, 0, 5).is_err());
    assert(div_chain(100, 2, 0).is_err());

    let mut cleaned: i32 = 0;
    let rf_err = div_as_f64(10, 0, &cleaned);
    assert(rf_err.is_err());
    assert_eq(cleaned, 1);
    let rf_ok = div_as_f64(10, 2, &cleaned);
    assert(rf_ok.is_ok());
    assert_eq(rf_ok.unwrap_or(0.0) as i32, 5);

    // 6. Toán tử 'try' trên tagged enum Option<T> (cùng kiểu T và khác kiểu T)
    assert_eq(opt_chain(3, 4).unwrap_or(-1), 14);
    assert(opt_chain(-1, 4).is_none());
    assert(opt_chain(3, -2).is_none());
    assert_eq(opt_to_str(12).unwrap_or("none"), "big");
    assert_eq(opt_to_str(3).unwrap_or("none"), "small");
    assert(opt_to_str(-5).is_none());

    println("{} {} {} {}", o1, of2, r1, e2);
    return 0;
}
