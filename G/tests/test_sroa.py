"""Kiểm thử gói compiler/irgen/ và pass SROA + gấp hằng tagged enum — G v0.36.0 Chặng 3."""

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

from compiler import backend_llvm, driver, interp, irgen, iropt, irverify  # noqa: E402

GC = [sys.executable, os.path.join(G_DIR, "gc")]


def _compile_ir(src: str, optimize: bool = False):
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "sample.g")
        with open(p, "w", encoding="utf-8") as f:
            f.write(src)
        mod, _ = driver.build_ir(p, optimize=optimize)
        irverify.verify(mod)
        return mod


class IrgenPackageTests(unittest.TestCase):
    def test_irgen_is_modular_package(self):
        """compiler.irgen đã được tách thành package đầy đủ với API tương thích ngược."""
        self.assertTrue(hasattr(irgen, "__path__"), "compiler.irgen phải là package")
        for attr in ("IRGen", "IRGenError", "generate"):
            self.assertTrue(hasattr(irgen, attr), f"Thiếu export {attr} trong compiler.irgen")
        pkg_dir = irgen.__path__[0]
        for sub in ("__init__.py", "common.py", "decls.py", "stmts.py",
                    "match.py", "exprs.py", "fmt.py", "calls.py"):
            self.assertTrue(os.path.isfile(os.path.join(pkg_dir, sub)), f"Thiếu {sub}")


class SroaAndTaggedEnumFoldTests(unittest.TestCase):
    def test_option_map_unwrap_or_constant_folds_completely(self):
        """Option::Some(7).map(|x| x * 3).unwrap_or(0) gấp hằng thành ret 21; None thành ret 99."""
        src = """
import "core/option"

fn compute(n: i32) -> i32 {
    let o = Option<i32>::Some(n);
    return o.map(|x| x * 3).unwrap_or(0);
}

fn const_some() -> i32 {
    let o = Option<i32>::Some(7);
    return o.map(|x| x * 3).unwrap_or(0);
}

fn const_none() -> i32 {
    let o = Option<i32>::None;
    return o.map(|x| x * 3).unwrap_or(99);
}

fn main() -> int {
    println("{} {} {}", compute(7), const_some(), const_none());
    return 0;
}
"""
        mod = _compile_ir(src, optimize=False)
        st = iropt.optimize(mod)
        irverify.verify(mod)
        self.assertGreater(st.sroa, 0, f"Kỳ vọng SROA > 0, thực tế: {st}")

        f_some = next(f for f in mod.funcs if f.name == "const_some")
        self.assertEqual(len(f_some.blocks), 1)
        self.assertEqual(len(f_some.blocks[0].instrs), 0)
        self.assertEqual(f_some.blocks[0].term.op, "ret")
        self.assertEqual(f_some.blocks[0].term.args[0].const, 21)

        f_none = next(f for f in mod.funcs if f.name == "const_none")
        self.assertEqual(len(f_none.blocks), 1)
        self.assertEqual(len(f_none.blocks[0].instrs), 0)
        self.assertEqual(f_none.blocks[0].term.op, "ret")
        self.assertEqual(f_none.blocks[0].term.args[0].const, 99)

        f_comp = next(f for f in mod.funcs if f.name == "compute")
        self.assertEqual(len(f_comp.blocks), 1)
        ops = [ins.op for ins in f_comp.blocks[0].instrs]
        self.assertNotIn("alloca", ops)
        self.assertNotIn("fieldaddr", ops)
        self.assertEqual(ops, ["mul"])

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = interp.run(mod)
        self.assertEqual(rc, 0)
        self.assertEqual(buf.getvalue().strip(), "21 21 99")

        ll = backend_llvm.LLVMBackend().emit(mod)
        self.assertIn("ret i32 21", ll)
        self.assertIn("ret i32 99", ll)

    def test_struct_and_nested_struct_sroa(self):
        """Struct cục bộ và struct lồng nhau không thoát phạm vi bị SROA xoá hết alloca/fieldaddr."""
        src = """
struct Inner { a: i32, b: i32 }
struct Outer { inn: Inner, c: i32 }

fn calc(x: i32) -> i32 {
    let o = Outer { inn: Inner { a: x + 1, b: x + 2 }, c: x + 3 };
    return o.inn.a + o.inn.b + o.c;
}

fn main() -> int {
    println("{}", calc(10));
    return 0;
}
"""
        mod = _compile_ir(src, optimize=False)
        st = iropt.optimize(mod)
        irverify.verify(mod)
        self.assertGreater(st.sroa, 0)

        f_calc = next(f for f in mod.funcs if f.name == "calc")
        self.assertEqual(len(f_calc.blocks), 1)
        ops = [ins.op for ins in f_calc.blocks[0].instrs]
        self.assertNotIn("alloca", ops)
        self.assertNotIn("fieldaddr", ops)

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = interp.run(mod)
        self.assertEqual(rc, 0)
        self.assertEqual(buf.getvalue().strip(), "36")

    def test_escaping_struct_preserved(self):
        """Struct bị lấy địa chỉ truyền sang hàm khác không bị SROA làm sai ngữ nghĩa."""
        src = """
struct Counter { val: i32 }

fn bump(c: *Counter) {
    c.val = c.val + 5;
}

fn main() -> int {
    let mut c = Counter { val: 10 };
    bump(&c);
    println("{}", c.val);
    return 0;
}
"""
        mod = _compile_ir(src, optimize=True)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = interp.run(mod)
        self.assertEqual(rc, 0)
        self.assertEqual(buf.getvalue().strip(), "15")

    def test_freestanding_x86_32_sroa(self):
        """SROA + --opt-ir biên dịch sạch sang ELF32/EM_386 freestanding."""
        src = """
import "core/option"

@export
pub fn port_or_default(p: u32) -> u32 {
    let o = Option<u32>::Some(p);
    return o.map(|x| x + 1).unwrap_or(80);
}
"""
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "fs_sroa.g")
            obj = os.path.join(td, "fs_sroa.o")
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
