"""Kiểm thử hỗ trợ tagged enum trên interp.py và backend_llvm.py — G v0.36.0 Chặng 1."""

import contextlib
import io
import os
import sys
import tempfile
import unittest

G_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if G_DIR not in sys.path:
    sys.path.insert(0, G_DIR)

from compiler import backend_llvm, driver, interp, irverify  # noqa: E402


def _build_ir_src(src: str, optimize: bool = False):
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "sample.g")
        with open(p, "w", encoding="utf-8") as f:
            f.write(src)
        mod, _ = driver.build_ir(p, optimize=optimize)
        irverify.verify(mod)
        return mod


def _run_interp_src(src: str, optimize: bool = False):
    mod = _build_ir_src(src, optimize=optimize)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = interp.run(mod)
    return rc, buf.getvalue()


class InterpTaggedEnumTests(unittest.TestCase):
    def test_integration_cases_unopt_and_opt(self):
        """4 ca tích hợp tagged enum / generic enum / lambda / core_slice chạy đúng trên interp."""
        for name in ("tagged_enum", "generic_enum", "lambda", "core_slice"):
            path = os.path.join(G_DIR, "tests", "cases", f"{name}.g")
            for opt in (False, True):
                with self.subTest(case=name, opt=opt):
                    mod, _ = driver.build_ir(path, optimize=opt)
                    irverify.verify(mod)
                    buf = io.StringIO()
                    with contextlib.redirect_stdout(buf):
                        rc = interp.run(mod)
                    self.assertEqual(rc, 0, f"{name} (opt={opt}) trả rc={rc}")

    def test_multi_payload_equality_and_nested_struct(self):
        """So sánh == / != và println trên tagged enum nhiều payload + nhúng trong struct."""
        src = """
enum Shape {
    Circle(f64),
    Rect(i32, i32),
    Empty,
}

struct Drawing {
    id: i32,
    shape: Shape,
}

fn main() -> int {
    let r1 = Shape::Rect(3, 4);
    let r2 = Shape::Rect(3, 4);
    let r3 = Shape::Rect(3, 5);
    let e1 = Shape::Empty;
    let e2 = Shape::Empty;
    let d1 = Drawing { id: 1, shape: Shape::Rect(3, 4) };
    let d2 = Drawing { id: 1, shape: Shape::Rect(3, 4) };
    let d3 = Drawing { id: 1, shape: Shape::Rect(3, 9) };
    println("{} {} {} {} {} {}", r1, r1 == r2, r1 == r3, e1 == e2, d1 == d2, d1 == d3);
    return 0;
}
"""
        for opt in (False, True):
            with self.subTest(opt=opt):
                rc, out = _run_interp_src(src, optimize=opt)
                self.assertEqual(rc, 0)
                self.assertEqual(out.strip(), "Rect true false true true false")

    def test_option_result_try_and_lambda_combinators(self):
        """Option<T>, Result<T, E>, toán tử try và Option::map với lambda chạy đúng trên interp."""
        src = """
import "core/option"

fn safe_div(a: i32, b: i32) -> Result<i32, str> {
    if b == 0 {
        return Result<i32, str>::Err("div0");
    }
    return Result<i32, str>::Ok(a / b);
}

fn chain(a: i32, b: i32) -> Result<i32, str> {
    let q = safe_div(a, b) try;
    return Result<i32, str>::Ok(q + 10);
}

fn main() -> int {
    let o = Option<i32>::Some(7);
    let v = o.map(|x| x * 3).filter(|x| x > 10).unwrap_or(0);
    let r1 = chain(20, 4);
    let r2 = chain(20, 0);
    println("{} {} {} {}", o, v, r1.unwrap_or(-1), r2.is_err());
    return 0;
}
"""
        for opt in (False, True):
            with self.subTest(opt=opt):
                rc, out = _run_interp_src(src, optimize=opt)
                self.assertEqual(rc, 0)
                self.assertEqual(out.strip(), "Some 21 15 true")


class LlvmTaggedEnumTests(unittest.TestCase):
    def test_emit_tagged_enum_option_result_and_lambda(self):
        """backend_llvm sinh LLVM IR hợp lệ cho tagged enum, Option<T>, Result<T, E>, try và lambda."""
        src = """
import "core/option"

enum Shape {
    Circle(f64),
    Rect(i32, i32),
    Empty,
}

struct Drawing {
    id: i32,
    shape: Shape,
}

fn area_x10(s: Shape) -> i32 {
    match s {
        Shape::Circle(r) => { return (r * 31.4) as i32; },
        Shape::Rect(w, h) => { return w * h * 10; },
        Shape::Empty => { return 0; },
    }
    return 0;
}

fn safe_div(a: i32, b: i32) -> Result<i32, str> {
    if b == 0 {
        return Result<i32, str>::Err("div0");
    }
    return Result<i32, str>::Ok(a / b);
}

fn chain_div(a: i32, b: i32) -> Result<i32, str> {
    let q = safe_div(a, b) try;
    return Result<i32, str>::Ok(q + 1);
}

fn main() -> int {
    let s1 = Shape::Rect(3, 4);
    let s2 = Shape::Rect(3, 4);
    let d1 = Drawing { id: 1, shape: s1 };
    let d2 = Drawing { id: 1, shape: s2 };
    println("{} {} {}", s1, area_x10(s1), d1 == d2);

    let o = Option<i32>::Some(7);
    let v = o.map(|x| x * 3).unwrap_or(0);
    println("{} {}", o, v);

    let r = chain_div(20, 4);
    match r {
        Result<i32, str>::Ok(x) => { println("ok={}", x); },
        Result<i32, str>::Err(e) => { println("err={}", e); },
    }
    return 0;
}
"""
        for opt in (False, True):
            with self.subTest(opt=opt):
                mod = _build_ir_src(src, optimize=opt)
                ll = backend_llvm.LLVMBackend().emit(mod)
                self.assertIn("%Shape__v_Circle = type { double }", ll)
                self.assertIn("%Shape__v_Rect = type { i32, i32 }", ll)
                self.assertIn("%Shape = type { i32, [", ll)
                self.assertIn("%Option__i32__v_Some = type { i32 }", ll)
                self.assertIn("%Option__i32 = type { i32, [1 x i64] }", ll)
                self.assertIn("define i1 @_g_eq_Shape(%Shape %a, %Shape %b)", ll)
                self.assertIn("define i1 @_g_eq_Drawing(%Drawing %a, %Drawing %b)", ll)
                self.assertIn("define i8* @_g_enum_Shape_name(%Shape %e)", ll)
                self.assertIn("define i8* @_g_enum_Option__i32_name(%Option__i32 %e)", ll)
                self.assertIn("bitcast [", ll)
                self.assertIn("to %Shape__v_Rect*", ll)
                self.assertIn("call i1 @_g_eq_Shape(", ll)
                self.assertIn("declare void @g_panic_ext(i8*)", ll)


if __name__ == "__main__":
    unittest.main()
