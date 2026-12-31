"""Kiểm thử Capturing Closures dùng stack environment struct không cần heap — G v0.37.0."""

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

from compiler import backend_llvm, driver, interp, iropt, irverify
from compiler.checker import Checker
from compiler.lexer import Lexer
from compiler.parser import Parser
from tools.glsp.index import DocumentIndex

GC = [sys.executable, os.path.join(G_DIR, "gc")]


def _compile_to_ir(src: str):
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "main.g")
        with open(p, "w", encoding="utf-8") as f:
            f.write(src)
        mod, _ = driver.build_ir(p, optimize=False)
        irverify.verify(mod)
        return mod


class CapturingClosuresTests(unittest.TestCase):
    def _expect_err(self, src: str, substr: str):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "bad.g")
            with open(p, "w", encoding="utf-8") as f:
                f.write(src)
            r = subprocess.run(GC + [p, "--check"], capture_output=True, text=True)
            out = r.stdout + r.stderr
            self.assertNotEqual(r.returncode, 0, f"Kỳ vọng lỗi biên dịch, nhưng thành công:\n{out}")
            self.assertIn(substr, out, f"Không thấy '{substr}' trong:\n{out}")

    def test_closures_integration_hosted_and_interp(self):
        """closures.g vượt qua --verify-ir, chạy đúng với --opt-ir -O2 và trên interp."""
        case = os.path.join(G_DIR, "tests", "cases", "closures.g")
        rv = subprocess.run(GC + [case, "--verify-ir"], capture_output=True, text=True)
        self.assertEqual(rv.returncode, 0, rv.stderr)

        with tempfile.TemporaryDirectory() as td:
            exe = os.path.join(td, "closures_test")
            rb = subprocess.run(GC + [case, "-o", exe, "--opt-ir", "-O2"],
                                capture_output=True, text=True)
            self.assertEqual(rb.returncode, 0, rb.stderr)
            rr = subprocess.run([exe], capture_output=True, text=True)
            self.assertEqual(rr.returncode, 0, rr.stderr)
            self.assertEqual(rr.stdout.strip(), "closures ok")

        # Kiểm tra cả trình thông dịch IR (unopt & opt)
        mod, _ = driver.build_ir(case, optimize=False)
        irverify.verify(mod)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            interp.run(mod)
        self.assertEqual(buf.getvalue().strip(), "closures ok")

        iropt.optimize(mod)
        irverify.verify(mod)
        buf2 = io.StringIO()
        with contextlib.redirect_stdout(buf2):
            interp.run(mod)
        self.assertEqual(buf2.getvalue().strip(), "closures ok")

    def test_freestanding_x86_32_capturing_closures(self):
        """Capturing closure + Option::map + mut capture biên dịch sạch ELF32 freestanding."""
        src = """
import "core/option"

fn apply_op(v: i32, f: Fn(i32) -> i32) -> i32 {
    return f(v);
}

pub fn kmain(seed: i32) -> i32 {
    let mut acc: i32 = seed;
    let delta: i32 = 7;
    let bump = |x: i32| { acc += x + delta; };
    bump(3);
    let o = Option<i32>::Some(acc);
    return apply_op(o.map(|v| v + delta).unwrap_or(0), |z| z * 2 - delta);
}
"""
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "fs_clo.g")
            obj = os.path.join(td, "fs_clo.o")
            with open(p, "w", encoding="utf-8") as f:
                f.write(src)
            r = subprocess.run(
                GC + [p, "-c", "-o", obj, "--freestanding", "--target", "x86_32-none",
                      "--opt-ir", "-O2"],
                capture_output=True, text=True,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(obj, "rb") as f:
                hdr = f.read(20)
            self.assertEqual(hdr[:4], b"\x7fELF")
            self.assertEqual(hdr[4], 1, "Phải là ELF32")
            e_machine = struct.unpack("<H", hdr[18:20])[0]
            self.assertEqual(e_machine, 3, "Phải là EM_386")

    def test_iropt_devirt_and_inline_capturing_closure_in_option_map(self):
        """Option::map(|x| x + k) được SROA + devirt + inline hoàn toàn, không còn callptr."""
        src = """
import "core/option"

fn compute(n: i32, k: i32) -> i32 {
    let o = Option<i32>::Some(n);
    return o.map(|x| x * 2 + k).unwrap_or(0);
}

fn main() -> int {
    println("{}", compute(8, 5));
    return 0;
}
"""
        mod = _compile_to_ir(src)
        st = iropt.optimize(mod)
        irverify.verify(mod)
        self.assertGreaterEqual(st.devirt, 1, f"Kỳ vọng devirt >= 1, thực tế: {st}")

        comp = next(f for f in mod.funcs if f.name == "compute")
        ops = [ins.op for b in comp.blocks for ins in b.instrs]
        self.assertNotIn("callptr", ops, "callptr trong compute phải được devirtualize hết")
        callees = [ins.extra.get("callee", "") for b in comp.blocks for ins in b.instrs if ins.op == "call"]
        self.assertFalse(any(c.startswith("__closure_fn_") for c in callees),
                         f"Closure phải được inline hết vào compute, còn lại: {callees}")

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            interp.run(mod)
        self.assertEqual(buf.getvalue().strip(), "21")

    def test_llvm_backend_emits_valid_closure_ir(self):
        """backend_llvm sinh LLVM IR cho struct môi trường, fat closure Fn(...) và hàm nâng."""
        src = """
fn apply(x: i32, f: Fn(i32) -> i32) -> i32 {
    return f(x);
}
fn main() -> int {
    let k: i32 = 4;
    let mut s: i32 = 1;
    let add = |v: i32| { s += v; };
    add(k);
    return apply(s, |x| x + k) as int;
}
"""
        mod = _compile_to_ir(src)
        ll = backend_llvm.LLVMBackend().emit(mod)
        self.assertIn("%__g_closure_0 = type { i32 (i8*, i32)*, i8* }", ll)
        self.assertIn("%__closure_env_", ll)
        self.assertIn("define void @__closure_fn_", ll)
        self.assertIn("define i32 @__closure_fn_", ll)

    def test_negative_closure_safety_errors(self):
        """Kiểm tra lỗi biên dịch: ép sang fn(...), sửa biến bất biến, trả về stack closure."""
        # 1. Ép capturing closure sang raw fn(...)
        self._expect_err(
            "fn takes_raw(f: fn(i32) -> i32) -> i32 { return f(1); }\n"
            "fn main() -> int {\n"
            "    let k: i32 = 5;\n"
            "    return takes_raw(|x| x + k) as int;\n"
            "}\n",
            "hãy dùng kiểu closure 'Fn(i32) -> i32'",
        )
        # 2. Sửa biến cục bộ bất biến trong closure
        self._expect_err(
            "fn main() -> int {\n"
            "    let x: i32 = 1;\n"
            "    let f = |d: i32| { x = x + d; };\n"
            "    f(2);\n"
            "    return 0;\n"
            "}\n",
            "không thể sửa biến bất biến 'x' trong closure",
        )
        # 3. Trả về trực tiếp Fn(...) bắt biến cục bộ trên stack (dangling pointer)
        self._expect_err(
            "fn make_adder(k: i32) -> Fn(i32) -> i32 {\n"
            "    return |x| x + k;\n"
            "}\n"
            "fn main() -> int { return 0; }\n",
            "không thể trả về closure 'Fn(...)' bắt biến cục bộ trên stack",
        )
        # 4. Trả về biến Fn(...) trỏ env trên stack (dangling pointer)
        self._expect_err(
            "fn make_adder(k: i32) -> Fn(i32) -> i32 {\n"
            "    let f: Fn(i32) -> i32 = |x| x + k;\n"
            "    return f;\n"
            "}\n"
            "fn main() -> int { return 0; }\n",
            "không thể trả về closure 'f' trỏ tới môi trường stack",
        )

    def test_glsp_hides_synthetic_closure_symbols(self):
        """glsp DocumentIndex không làm rò __closure_env_*, __closure_fn_*, __g_closure_* vào outline."""
        src = (
            "fn apply(x: i32, f: Fn(i32) -> i32) -> i32 { return f(x); }\n"
            "fn main() -> int {\n"
            "    let k: i32 = 3;\n"
            "    let r = apply(4, |x| x + k);\n"
            "    return r as int;\n"
            "}\n"
        )
        prog = Parser(Lexer(src).tokenize()).parse()
        Checker(prog).check()
        idx = DocumentIndex.build(prog, "/tmp/t.g", "/tmp/t.g")
        names = [s["name"] for s in idx.doc_symbols]
        self.assertIn("apply", names)
        self.assertIn("main", names)
        self.assertFalse(any(n.startswith(("__closure_", "__g_closure_", "__lambda_")) for n in names),
                         f"Không được rò ký hiệu synthetic vào outline: {names}")


if __name__ == "__main__":
    unittest.main()
