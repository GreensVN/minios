"""Kiểm thử biểu thức lambda & combinator Option/Result (hosted, freestanding, lỗi biên dịch) — G v0.35.0."""

import os
import struct
import subprocess
import sys
import tempfile
import unittest

G_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GC = [sys.executable, os.path.join(G_DIR, "gc")]


def _run(cmd, cwd=None):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)


class LambdaTests(unittest.TestCase):
    def _expect_err(self, src: str, substr: str):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "bad.g")
            with open(p, "w", encoding="utf-8") as f:
                f.write(src)
            r = _run(GC + [p, "--check"])
            self.assertNotEqual(r.returncode, 0, f"Kỳ vọng lỗi nhưng pass:\n{src}")
            out = r.stdout + r.stderr
            self.assertIn(substr, out, f"Không thấy '{substr}' trong:\n{out}")

    def test_hosted_verify_ir_and_opt(self):
        """lambda.g vượt qua --verify-ir và chạy đúng với --opt-ir -O2."""
        case = os.path.join(G_DIR, "tests", "cases", "lambda.g")
        rv = _run(GC + [case, "--verify-ir"])
        self.assertEqual(rv.returncode, 0, rv.stderr)
        with tempfile.TemporaryDirectory() as td:
            exe = os.path.join(td, "lambda_test")
            rb = _run(GC + [case, "-o", exe, "--opt-ir", "-O2"])
            self.assertEqual(rb.returncode, 0, rb.stderr)
            rr = _run([exe])
            self.assertEqual(rr.returncode, 0, rr.stderr)
            self.assertEqual(rr.stdout.strip(), "lambda ok")

    def test_freestanding_lambda_combinators_x86_32(self):
        """Lambda + Option::map / Result::map_err biên dịch sạch sang ELF32/EM_386 freestanding."""
        code = """
import "core/option"

@export
pub fn transform_port(v: u32) -> u32 {
    let opt = if v > 0 { Option<u32>::Some(v) } else { Option<u32>::None };
    return opt.map(|x| x + 1).filter(|x| x < 65535).unwrap_or_else(|| 80);
}

@export
pub fn remap_err(v: u32) -> Result<u32, u16> {
    let r = if v > 0 { Result<u32, u8>::Ok(v) } else { Result<u32, u8>::Err(5) };
    return r.map(|x| x * 2).map_err(|e| (e as u16) + (100 as u16));
}
"""
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "fs_lam.g")
            obj = os.path.join(td, "fs_lam.o")
            with open(src, "w", encoding="utf-8") as f:
                f.write(code)
            r = _run(GC + [src, "-c", "--freestanding", "--target=x86_32-none", "-o", obj])
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(obj, "rb") as f:
                hdr = f.read(20)
            self.assertEqual(hdr[:4], b"\x7fELF")
            self.assertEqual(hdr[4], 1, "Phải là ELF32")
            e_machine = struct.unpack("<H", hdr[18:20])[0]
            self.assertEqual(e_machine, 3, "Phải là EM_386")

    def test_negative_lambda_errors(self):
        """Kiểm tra báo lỗi rõ khi bắt biến cục bộ, thiếu kiểu tham số hoặc sai kiểu trả về."""
        # 1. Ép capturing lambda sang con trỏ hàm trần fn(...) -> báo lỗi gợi ý Fn(...)
        self._expect_err(
            "fn main() -> int {\n"
            "    let k: i32 = 10;\n"
            "    let f: fn(i32) -> i32 = |x: i32| x + k;\n"
            "    return f(1) as int;\n"
            "}\n",
            "hãy dùng kiểu closure 'Fn(i32) -> i32'",
        )
        # 2. Thiếu kiểu tham số khi không có ngữ cảnh suy kiểu
        self._expect_err(
            "fn main() -> int {\n"
            "    let f = |x| x + 1;\n"
            "    return 0;\n"
            "}\n",
            "không suy được kiểu cho tham số 'x'",
        )
        # 3. Khai báo sai kiểu trả về trên lambda biểu thức
        self._expect_err(
            "fn main() -> int {\n"
            "    let f = |x: i32| -> str x + 1;\n"
            "    return 0;\n"
            "}\n",
            "lambda khai báo trả về 'str'",
        )


if __name__ == "__main__":
    unittest.main()
