"""Kiểm thử CLI & thư viện định dạng mã nguồn G (`tools/gfmt.py`)."""

import io
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tools import gfmt  # noqa: E402


class TestGFmt(unittest.TestCase):
    def test_format_source_rules_and_idempotency(self):
        messy = (
            "\n\n"
            "struct   Vec2{x:int,y:int}\n"
            "\n\n\n"
            "fn  calc(v:*Vec2,buf:slice<u8>)->int{\n"
            "let a=-v.x+1  // giu   nguyen  comment\n"
            "let b=buf[0]  /* block   comment */\n"
            "if(a>0&&b!=0){\n"
            "return   a+v.y\n"
            "}else{\n"
            "return 0\n"
            "}\n"
            "}\n"
        )
        expected = (
            "struct Vec2 { x: int, y: int }\n"
            "\n"
            "fn calc(v: *Vec2, buf: slice<u8>) -> int {\n"
            "    let a = -v.x + 1 // giu   nguyen  comment\n"
            "    let b = buf[0] /* block   comment */\n"
            "    if (a > 0 && b != 0) {\n"
            "        return a + v.y\n"
            "    } else {\n"
            "        return 0\n"
            "    }\n"
            "}\n"
        )
        out1 = gfmt.format_g_source(messy)
        self.assertEqual(out1, expected)
        self.assertEqual(gfmt.format_g_source(out1), expected)

        # Kiểm tra tab-size=2 và tabs
        out2 = gfmt.format_g_source(messy, tab_size=2, insert_spaces=True)
        self.assertIn("\n  let a = -v.x + 1", out2)
        self.assertIn("\n    return a + v.y", out2)

        out_tabs = gfmt.format_g_source(messy, insert_spaces=False)
        self.assertIn("\n\tlet a = -v.x + 1", out_tabs)
        self.assertIn("\n\t\treturn a + v.y", out_tabs)

    def test_cli_stdin_check_and_diff(self):
        messy = "fn main()->int{\nreturn 0\n}\n"
        clean = "fn main() -> int {\n    return 0\n}\n"

        # --stdin stdout
        out = io.StringIO()
        rc = gfmt.main(["--stdin"], stdin=io.StringIO(messy), stdout=out, stderr=io.StringIO())
        self.assertEqual(rc, 0)
        self.assertEqual(out.getvalue(), clean)

        # --stdin --check (chưa chuẩn -> exit 1)
        rc = gfmt.main(["--stdin", "--check"], stdin=io.StringIO(messy), stdout=io.StringIO(), stderr=io.StringIO())
        self.assertEqual(rc, 1)

        # --stdin --check (đã chuẩn -> exit 0)
        rc = gfmt.main(["--stdin", "--check"], stdin=io.StringIO(clean), stdout=io.StringIO(), stderr=io.StringIO())
        self.assertEqual(rc, 0)

        # --stdin --diff
        diff_out = io.StringIO()
        rc = gfmt.main(["--stdin", "--diff"], stdin=io.StringIO(messy), stdout=diff_out, stderr=io.StringIO())
        self.assertEqual(rc, 0)
        self.assertIn("-fn main()->int{", diff_out.getvalue())
        self.assertIn("+fn main() -> int {", diff_out.getvalue())

    def test_cli_directory_check_write_and_missing_file(self):
        with tempfile.TemporaryDirectory() as td:
            sub = os.path.join(td, "sub")
            os.makedirs(sub)
            f1 = os.path.join(td, "a.g")
            f2 = os.path.join(sub, "b.g")
            ignored = os.path.join(td, "notes.txt")
            with open(f1, "w", encoding="utf-8") as f:
                f.write("fn a()->int{\nreturn 1\n}\n")
            with open(f2, "w", encoding="utf-8") as f:
                f.write("fn b() -> int {\n    return 2\n}\n")
            with open(ignored, "w", encoding="utf-8") as f:
                f.write("not g code\n")

            # --check trên thư mục -> chỉ báo f1 và trả 1
            chk_out = io.StringIO()
            rc = gfmt.main(["--check", td], stdout=chk_out, stderr=io.StringIO())
            self.assertEqual(rc, 1)
            self.assertIn("a.g", chk_out.getvalue())
            self.assertNotIn("b.g", chk_out.getvalue())

            # -w ghi đè tại chỗ
            rc = gfmt.main(["-w", td], stdout=io.StringIO(), stderr=io.StringIO())
            self.assertEqual(rc, 0)
            with open(f1, encoding="utf-8") as f:
                self.assertEqual(f.read(), "fn a() -> int {\n    return 1\n}\n")

            # --check lại -> exit 0
            rc = gfmt.main(["--check", td], stdout=io.StringIO(), stderr=io.StringIO())
            self.assertEqual(rc, 0)

            # Tệp không tồn tại -> exit 2
            err = io.StringIO()
            rc = gfmt.main([os.path.join(td, "nope.g")], stdout=io.StringIO(), stderr=err)
            self.assertEqual(rc, 2)
            self.assertIn("không tìm thấy", err.getvalue())

    def test_array_types_and_generic_signatures_spacing(self):
        messy = (
            "impl < T, E > Result<T, E> {\n"
            "fn unwrap_or(self, fallback: T) -> T { return fallback }\n"
            "}\n"
            "fn id<T> (v: T) -> T { return v }\n"
            "fn ca_hai<T: Show + Area> (v: T) -> int { return v.area() }\n"
            "fn demo(p: *[3] int, xs: [2][3] f64) -> [4] *u8 {\n"
            "let mut buf: [1024] u8 = [0; 1024]\n"
            "let ptrs: [3] * int = [null, null, null]\n"
            "let fns: [2] fn(int) -> int = [inc, sqr]\n"
            "let sz = sizeof([3][4] int)\n"
            "let prod = xs[0][1] * 2.0\n"
            "let cast_v = buf[0] as int\n"
            "if prod > (cast_v as f64) {\n"
            "println(\"{}\", id<str> (\"ok\"))\n"
            "}\n"
            "return ptrs as [4] * u8\n"
            "}\n"
        )
        expected = (
            "impl<T, E> Result<T, E> {\n"
            "    fn unwrap_or(self, fallback: T) -> T { return fallback }\n"
            "}\n"
            "fn id<T>(v: T) -> T { return v }\n"
            "fn ca_hai<T: Show + Area>(v: T) -> int { return v.area() }\n"
            "fn demo(p: *[3]int, xs: [2][3]f64) -> [4]*u8 {\n"
            "    let mut buf: [1024]u8 = [0; 1024]\n"
            "    let ptrs: [3]*int = [null, null, null]\n"
            "    let fns: [2]fn(int) -> int = [inc, sqr]\n"
            "    let sz = sizeof([3][4]int)\n"
            "    let prod = xs[0][1] * 2.0\n"
            "    let cast_v = buf[0] as int\n"
            "    if prod > (cast_v as f64) {\n"
            "        println(\"{}\", id<str>(\"ok\"))\n"
            "    }\n"
            "    return ptrs as [4]*u8\n"
            "}\n"
        )
        out = gfmt.format_g_source(messy)
        self.assertEqual(out, expected)
        self.assertEqual(gfmt.format_g_source(out), expected)

    def test_subprocess_cli_end_to_end(self):
        gfmt_py = os.path.join(ROOT, "tools", "gfmt.py")
        proc = subprocess.run(
            [sys.executable, gfmt_py, "--stdin"],
            input="fn main()->int{\nreturn 0\n}\n",
            text=True,
            capture_output=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "fn main() -> int {\n    return 0\n}\n")


if __name__ == "__main__":
    unittest.main()
