"""Kiểm thử generic tagged enum (Option<T>, Result<T, E>, impl<T>, try, unwrap/expect/ok_or) — G v0.35.0."""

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


class GenericEnumTests(unittest.TestCase):
    def _expect_err(self, src: str, substr: str):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "bad.g")
            with open(p, "w", encoding="utf-8") as f:
                f.write(src)
            r = _run(GC + [p, "--check"])
            self.assertNotEqual(r.returncode, 0, f"Kỳ vọng lỗi nhưng pass:\n{src}")
            out = r.stdout + r.stderr
            self.assertIn(substr, out, f"Không thấy '{substr}' trong:\n{out}")

    def _expect_panic(self, src: str, substr: str):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "panic_case.g")
            exe = os.path.join(td, "panic_case")
            with open(p, "w", encoding="utf-8") as f:
                f.write(src)
            rb = _run(GC + [p, "-o", exe])
            self.assertEqual(rb.returncode, 0, rb.stderr)
            rr = _run([exe])
            self.assertNotEqual(rr.returncode, 0, f"Kỳ vọng panic nhưng exit 0:\n{src}")
            out = rr.stdout + rr.stderr
            self.assertIn(substr, out, f"Không thấy '{substr}' trong:\n{out}")

    def test_hosted_verify_ir_and_opt(self):
        """generic_enum.g vượt qua --verify-ir và chạy đúng với --opt-ir -O2."""
        case = os.path.join(G_DIR, "tests", "cases", "generic_enum.g")
        rv = _run(GC + [case, "--verify-ir"])
        self.assertEqual(rv.returncode, 0, rv.stderr)
        with tempfile.TemporaryDirectory() as td:
            exe = os.path.join(td, "generic_enum")
            rb = _run(GC + [case, "-o", exe, "--opt-ir", "-O2"])
            self.assertEqual(rb.returncode, 0, rb.stderr)
            rr = _run([exe])
            self.assertEqual(rr.returncode, 0, rr.stderr)
            self.assertEqual(rr.stdout.strip(), "Some None Ok Right")

    def test_freestanding_core_option_result_x86_32(self):
        """import 'core/option' + unwrap/expect/ok_or/ok/err/try biên dịch sạch sang ELF32/EM_386."""
        code = """
import "core/option"

@export
pub fn parse_port(v: u32) -> Result<u32, u8> {
    if v == 0 {
        return Result<u32, u8>::Err(1);
    }
    return Result<u32, u8>::Ok(v);
}

@export
pub fn read_or_default(flag: bool, val: u32) -> u32 {
    let opt = if flag {
        Option<u32>::Some(val)
    } else {
        Option<u32>::None
    };
    let r = parse_port(opt.unwrap_or(0));
    return r.ok().unwrap_or(42);
}

@export
pub fn chain_port(a: u32, b: u32) -> Result<u32, u8> {
    let x = parse_port(a) try;
    let opt_b = if b > 0 { Option<u32>::Some(b) } else { Option<u32>::None };
    let y = opt_b.ok_or(2 as u8) try;
    return Result<u32, u8>::Ok(x + y);
}

@export
pub fn must_port(v: u32) -> u32 {
    return parse_port(v).expect("port=0");
}
"""
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "fs_opt.g")
            obj = os.path.join(td, "fs_opt.o")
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

    def test_runtime_panics(self):
        """unwrap/expect/unwrap_err/expect_err gọi panic với đúng thông điệp."""
        self._expect_panic(
            'import "core/option"\n'
            "fn main() -> int { let x = Option<i32>::None; return x.unwrap() as int; }\n",
            "Option::unwrap() trên None",
        )
        self._expect_panic(
            'import "core/option"\n'
            'fn main() -> int { let x = Option<i32>::None; return x.expect("thieu cau hinh") as int; }\n',
            "thieu cau hinh",
        )
        self._expect_panic(
            'import "core/option"\n'
            'fn main() -> int { let r = Result<i32, str>::Err("boom"); return r.unwrap() as int; }\n',
            "Result::unwrap() trên Err",
        )
        self._expect_panic(
            'import "core/option"\n'
            'fn main() -> int { let r = Result<i32, str>::Ok(7); let _ = r.expect_err("phai loi"); return 0; }\n',
            "phai loi",
        )

    def test_negative_errors(self):
        """Kiểm tra bắt lỗi thiếu/sai đối số kiểu, sai payload, vét cạn và toán tử try."""
        # 1. Thiếu đối số kiểu ở đường dẫn
        self._expect_err(
            'import "core/option"\n'
            "fn main() -> int { let x = Option::None; return 0; }\n",
            "enum generic — cần đối số kiểu",
        )
        # 2. Sai số lượng đối số kiểu
        self._expect_err(
            'import "core/option"\n'
            "fn main() -> int { let x = Option<i32, i32>::None; return 0; }\n",
            "cần 1 đối số kiểu",
        )
        # 3. Sai kiểu payload
        self._expect_err(
            'import "core/option"\n'
            'fn main() -> int { let x = Option<i32>::Some("abc"); return 0; }\n',
            "payload 1",
        )
        # 4. Match chưa vét cạn trên Option<i32>
        self._expect_err(
            'import "core/option"\n'
            "fn main() -> int {\n"
            "    let x = Option<i32>::Some(1);\n"
            "    match x { Some(v) => {} }\n"
            "    return 0;\n"
            "}\n",
            "chưa vét cạn",
        )
        # 5. Dùng sai biến thể của enum khác trong match
        self._expect_err(
            'import "core/option"\n'
            "fn main() -> int {\n"
            "    let x = Option<i32>::Some(1);\n"
            "    match x {\n"
            "        Result<i32, str>::Ok(v) => {}\n"
            "        None => {}\n"
            "    }\n"
            "    return 0;\n"
            "}\n",
            "thuộc enum",
        )
        # 6. Dùng 'try' trên Result trong hàm trả về int
        self._expect_err(
            'import "core/option"\n'
            "fn f() -> int {\n"
            "    let r = Result<i32, str>::Ok(1);\n"
            "    let v = r try;\n"
            "    return v as int;\n"
            "}\n",
            "'try' trên Result chỉ dùng được trong hàm TRẢ VỀ Result",
        )
        # 7. Dùng 'try' trên Result có kiểu lỗi khác nhau
        self._expect_err(
            'import "core/option"\n'
            "fn f() -> Result<i32, i32> {\n"
            '    let r = Result<i32, str>::Err("e");\n'
            "    let v = r try;\n"
            "    return Result<i32, i32>::Ok(v);\n"
            "}\n",
            "không khớp kiểu lỗi",
        )
        # 8. Dùng 'try' trên Option trong hàm trả về Result
        self._expect_err(
            'import "core/option"\n'
            "fn f() -> Result<i32, str> {\n"
            "    let o = Option<i32>::Some(1);\n"
            "    let v = o try;\n"
            "    return Result<i32, str>::Ok(v);\n"
            "}\n",
            "'try' trên Option chỉ dùng được trong hàm TRẢ VỀ Option",
        )


if __name__ == "__main__":
    unittest.main()
