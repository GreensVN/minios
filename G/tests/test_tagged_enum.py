"""Kiểm thử toàn diện cho tagged enum có payload và pattern matching (G v0.34.0)."""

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


class TaggedEnumTests(unittest.TestCase):
    def _compile_and_expect_err(self, src: str, expected_substr: str):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "bad.g")
            with open(p, "w", encoding="utf-8") as f:
                f.write(src)
            r = _run(GC + [p, "--check"])
            self.assertNotEqual(r.returncode, 0, f"Kỳ vọng lỗi nhưng pass:\n{src}")
            combined = r.stdout + r.stderr
            self.assertIn(expected_substr, combined,
                          f"Không thấy '{expected_substr}' trong:\n{combined}")

    def test_hosted_verify_ir_and_opt(self):
        """Biên dịch và chạy tagged_enum.g với --verify-ir và --opt-ir -O2."""
        case = os.path.join(G_DIR, "tests", "cases", "tagged_enum.g")
        rv = _run(GC + [case, "--verify-ir"])
        self.assertEqual(rv.returncode, 0, rv.stderr)
        with tempfile.TemporaryDirectory() as td:
            exe = os.path.join(td, "tagged_enum")
            rb = _run(GC + [case, "-o", exe, "--opt-ir", "-O2"])
            self.assertEqual(rb.returncode, 0, rb.stderr)
            rr = _run([exe])
            self.assertEqual(rr.returncode, 0, rr.stderr)

    def test_freestanding_x86_32_none(self):
        """Tagged enum biên dịch sạch sang ELF32/EM_386 ở chế độ --freestanding."""
        code = """
pub enum IrqEvent {
    Idle,
    Key(u8),
    Timer(u32, u32),
    Fault(*u8, i32),
}

static_assert(sizeof(IrqEvent) == 12);

@export
pub fn handle_irq(ev: IrqEvent) -> u32 {
    return match ev {
        Idle => 0,
        Key(sc) => sc as u32,
        Timer(lo, hi) => lo + hi,
        Fault(_, code) => code as u32,
    };
}

@export
pub fn make_timer(a: u32, b: u32) -> IrqEvent {
    return IrqEvent::Timer(a, b);
}
"""
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "irq.g")
            obj = os.path.join(td, "irq.o")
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

    def test_multifile_pub_extern_import_with_g_toml(self):
        """Chia sẻ pub tagged enum qua extern import và build/test bằng g.toml."""
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, "src"))
            with open(os.path.join(td, "g.toml"), "w", encoding="utf-8") as f:
                f.write(
                    '[package]\nname = "evdemo"\n'
                    'sources = ["src/types.g", "src/main.g"]\n'
                )
            with open(os.path.join(td, "src", "types.g"), "w", encoding="utf-8") as f:
                f.write(
                    "pub enum Msg {\n"
                    "    Ping,\n"
                    "    Data(i32, i32),\n"
                    "}\n\n"
                    "pub fn eval_msg(m: Msg) -> i32 {\n"
                    "    return match m {\n"
                    "        Ping => 1,\n"
                    "        Data(a, b) => a * 10 + b,\n"
                    "    };\n"
                    "}\n"
                )
            with open(os.path.join(td, "src", "main.g"), "w", encoding="utf-8") as f:
                f.write(
                    'extern import "types"\n\n'
                    "fn main() -> int {\n"
                    "    let m1 = Msg::Ping;\n"
                    "    let m2 = Msg::Data(4, 2);\n"
                    "    assert_eq(eval_msg(m1), 1);\n"
                    "    assert_eq(eval_msg(m2), 42);\n"
                    "    return 0;\n"
                    "}\n"
                )
            r = _run(GC + ["run", "-C", td])
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_negative_errors(self):
        """Các lỗi ngữ nghĩa và kiểm tra vét cạn của tagged enum phải bị bắt rõ ràng."""
        # 1. Thiếu biến thể (chưa vét cạn)
        self._compile_and_expect_err(
            "enum E { A, B(i32) }\n"
            "fn main() -> int { let x = A; match x { A => {} } return 0; }\n",
            "chưa vét cạn",
        )
        # 2. Sai số lượng đối số payload khi khởi tạo
        self._compile_and_expect_err(
            "enum E { A, B(i32, i32) }\n"
            "fn main() -> int { let x = B(1); return 0; }\n",
            "cần 2 đối số payload",
        )
        # 3. Sai kiểu payload khi khởi tạo
        self._compile_and_expect_err(
            'enum E { A, B(i32) }\n'
            'fn main() -> int { let x = B("hi"); return 0; }\n',
            "payload 1",
        )
        # 4. Dùng biến thể có payload không kèm '(...)'
        self._compile_and_expect_err(
            "enum E { A, B(i32) }\n"
            "fn main() -> int { let x = E::B; return 0; }\n",
            "cần 1 đối số payload",
        )
        # 5. Gọi '()' lên biến thể không có payload
        self._compile_and_expect_err(
            "enum E { A, B(i32) }\n"
            "fn main() -> int { let x = A(1); return 0; }\n",
            "không có payload",
        )
        # 6. Ép kiểu tagged enum sang int
        self._compile_and_expect_err(
            "enum E { A, B(i32) }\n"
            "fn main() -> int { let x = A; let n = x as int; return n; }\n",
            "không thể ép kiểu",
        )
        # 7. Chu trình đệ quy theo giá trị
        self._compile_and_expect_err(
            "enum Expr { Num(i32), Wrap(Expr) }\n"
            "fn main() -> int { return 0; }\n",
            "chứa chính nó theo giá trị",
        )
        # 8. Kết hợp '|' với binding biến
        self._compile_and_expect_err(
            "enum E { A, B(i32) }\n"
            "fn main() -> int { let x = B(1); match x { A | B(v) => {} } return 0; }\n",
            "không thể kết hợp pattern có binding biến",
        )
        # 9. Pattern biến thể có payload viết thiếu '(...)'
        self._compile_and_expect_err(
            "enum E { A, B(i32) }\n"
            "fn main() -> int { let x = B(1); match x { A => {}, B => {} } return 0; }\n",
            "có 1 payload",
        )


if __name__ == "__main__":
    unittest.main()
