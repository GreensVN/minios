"""Kiểm thử pass tối ưu IR: function inlining & callptr devirtualization — G v0.35.0 Chặng 3."""

import contextlib
import io
import os
import struct
import subprocess
import sys
import tempfile
import unittest

G_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if G_DIR not in sys.path:
    sys.path.insert(0, G_DIR)

from compiler import driver, irgen, iropt, irverify, interp  # noqa: E402

GC = [sys.executable, os.path.join(G_DIR, "gc")]


def _compile_to_ir(src: str):
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "sample.g")
        with open(p, "w", encoding="utf-8") as f:
            f.write(src)
        mod, _ = driver.build_ir(p, optimize=False)
        return mod


class InliningAndDevirtTests(unittest.TestCase):
    def test_inline_small_helper_and_const_fold(self):
        """Hàm nhỏ được inline trực tiếp vào main và gấp hằng thành kết quả cuối."""
        src = """
fn square(x: i32) -> i32 {
    return x * x;
}
fn main() -> int {
    let r = square(6) + square(4);
    println("{}", r);
    return 0;
}
"""
        mod = _compile_to_ir(src)
        st = iropt.optimize(mod)
        self.assertGreaterEqual(st.inlined, 2, f"Kỳ vọng inline >= 2, thực tế: {st}")
        irverify.verify(mod)

        main_fn = next(f for f in mod.funcs if f.name == "main")
        callees = [
            ins.extra.get("callee")
            for b in main_fn.blocks
            for ins in b.instrs
            if ins.op == "call"
        ]
        self.assertNotIn("square", callees, "Lời gọi square phải được inline hết")

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            interp.run(mod)
        self.assertEqual(buf.getvalue().strip(), "52")

    def test_devirt_and_inline_lambda_through_option_map(self):
        """Option::map(|x| x * 3) được inline -> devirtualize callptr -> inline lambda."""
        src = """
import "core/option"

fn compute(n: i32) -> i32 {
    let o = Option<i32>::Some(n);
    return o.map(|x| x * 3).unwrap_or(0);
}

fn main() -> int {
    println("{}", compute(7));
    return 0;
}
"""
        mod = _compile_to_ir(src)
        st = iropt.optimize(mod)
        self.assertGreaterEqual(st.inlined, 2, f"Kỳ vọng inline >= 2, thực tế: {st}")
        self.assertGreaterEqual(st.devirt, 1, f"Kỳ vọng devirt >= 1, thực tế: {st}")
        irverify.verify(mod)

        comp = next(f for f in mod.funcs if f.name == "compute")
        ops = [ins.op for b in comp.blocks for ins in b.instrs]
        self.assertNotIn("callptr", ops, "callptr trong compute phải được devirtualize hết")
        callees = [
            ins.extra.get("callee", "")
            for b in comp.blocks
            for ins in b.instrs
            if ins.op == "call"
        ]
        self.assertFalse(
            any(c.startswith("__lambda_") for c in callees),
            f"Lambda phải được inline hết vào compute, còn lại: {callees}",
        )

        with tempfile.TemporaryDirectory() as td:
            src_p = os.path.join(td, "opt_map.g")
            exe_p = os.path.join(td, "opt_map")
            with open(src_p, "w", encoding="utf-8") as f:
                f.write(src)
            rb = subprocess.run(GC + [src_p, "-o", exe_p, "--opt-ir", "-O2"],
                                capture_output=True, text=True)
            self.assertEqual(rb.returncode, 0, rb.stderr)
            rr = subprocess.run([exe_p], capture_output=True, text=True)
            self.assertEqual(rr.returncode, 0, rr.stderr)
            self.assertEqual(rr.stdout.strip(), "21")

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            interp.run(mod)
        self.assertEqual(buf.getvalue().strip(), "21")

    def test_inline_in_loop_hoists_allocas_to_entry(self):
        """Inline hàm bên trong vòng lặp phải kéo mọi alloca lên entry block."""
        src = """
fn bump(x: i32) -> i32 {
    let t = x + 1;
    return t * 2;
}
fn main() -> int {
    let mut s: i32 = 0;
    for i in 0..5 {
        s += bump(i as i32);
    }
    println("{}", s);
    return 0;
}
"""
        mod = _compile_to_ir(src)
        st = iropt.optimize(mod)
        self.assertGreaterEqual(st.inlined, 1)
        irverify.verify(mod)

        main_fn = next(f for f in mod.funcs if f.name == "main")
        for blk in main_fn.blocks[1:]:
            for ins in blk.instrs:
                self.assertNotEqual(
                    ins.op, "alloca",
                    f"Không được để alloca trong block vòng lặp '{blk.label}'",
                )

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            interp.run(mod)
        self.assertEqual(buf.getvalue().strip(), "30")

    def test_recursive_function_not_inlined_and_preserves_result(self):
        """Hàm đệ quy trực tiếp không bị inline vô hạn và cho kết quả chính xác."""
        src = """
fn fact(n: i32) -> i32 {
    if n <= 1 {
        return 1;
    }
    return n * fact(n - 1);
}
fn main() -> int {
    println("{}", fact(6));
    return 0;
}
"""
        mod = _compile_to_ir(src)
        iropt.optimize(mod)
        irverify.verify(mod)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            interp.run(mod)
        self.assertEqual(buf.getvalue().strip(), "720")

    def test_freestanding_opt_ir_x86_32(self):
        """Biên dịch freestanding x86_32-none với --opt-ir cho Option::map + lambda."""
        src = """
import "core/option"

@export
pub fn scale_port(p: u32) -> u32 {
    let o = if p > 0 { Option<u32>::Some(p) } else { Option<u32>::None };
    return o.map(|x| x * 2).unwrap_or_else(|| 80);
}
"""
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "fs_inl.g")
            obj = os.path.join(td, "fs_inl.o")
            with open(p, "w", encoding="utf-8") as f:
                f.write(src)
            r = subprocess.run(
                GC + [p, "-c", "--freestanding", "--target=x86_32-none", "--opt-ir", "-o", obj],
                capture_output=True, text=True,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(obj, "rb") as f:
                hdr = f.read(20)
            self.assertEqual(hdr[:4], b"\x7fELF")
            self.assertEqual(hdr[4], 1)
            self.assertEqual(struct.unpack("<H", hdr[18:20])[0], 3)


if __name__ == "__main__":
    unittest.main()
