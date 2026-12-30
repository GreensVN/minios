"""
Bộ kiểm thử đơn vị cho hệ thống chẩn đoán có cấu trúc (compiler/diag.py)
và cờ CLI `--diag-format=json|lsp`.

Chạy: python3 -m unittest tests/test_diag.py -v
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from compiler.diag import Diagnostic, FixIt, Label, Span, render_text
from compiler.driver import collect_diagnostics


def _run_gc_diag(src: str, fmt: str = "json", extra=()):
    with tempfile.NamedTemporaryFile("w", suffix=".g", delete=False, encoding="utf-8") as f:
        f.write(src)
        path = f.name
    try:
        cmd = [sys.executable, os.path.join(ROOT, "gc"), path,
               "--check", f"--diag-format={fmt}"] + list(extra)
        r = subprocess.run(cmd, capture_output=True, text=True)
        return r.returncode, json.loads(r.stdout)
    finally:
        if os.path.exists(path):
            os.unlink(path)


class TestStructuredDiagnostics(unittest.TestCase):
    def test_span_to_lsp_range(self):
        sp = Span("/tmp/a.g", line=3, col=5, end_line=3, end_col=10)
        self.assertEqual(sp.to_lsp_range(), {
            "start": {"line": 2, "character": 4},
            "end": {"line": 2, "character": 9},
        })
        sp_point = Span("/tmp/a.g", line=1, col=1)
        self.assertEqual(sp_point.to_lsp_range(), {
            "start": {"line": 0, "character": 0},
            "end": {"line": 0, "character": 1},
        })

    def test_render_text_multi_span_and_fixit(self):
        src = "fn main() -> int {\n    let x = 1\n    x = 2\n    return x\n}\n"
        p = "/tmp/demo.g"
        d = Diagnostic(
            message="không thể gán vào biến bất biến 'x'",
            primary=Span(p, 3, 5, 3, 6),
            phase="kiểu/ngữ nghĩa",
            severity="error",
            code="E0303",
            labels=[Label(Span(p, 2, 9, 2, 10), "khai báo bất biến tại đây")],
            notes=["thêm 'mut' khi khai báo biến"],
            fixes=[FixIt("Thêm 'mut'", Span(p, 2, 9, 2, 9), "mut ")],
        )
        txt = render_text(d, {p: (p, src)}, color=False)
        self.assertIn("[E0303] lỗi kiểu/ngữ nghĩa:", txt)
        self.assertIn("khai báo bất biến tại đây", txt)
        self.assertIn("ghi chú: thêm 'mut'", txt)
        self.assertIn("gợi ý sửa: Thêm 'mut'", txt)

    def test_cli_json_clean_program(self):
        rc, data = _run_gc_diag("fn main() -> int { return 0 }\n", "json")
        self.assertEqual(rc, 0)
        self.assertEqual(data["format"], "json")
        self.assertEqual(data["diagnostics"], [])

    def test_cli_json_lexer_and_parser_codes(self):
        rc, data = _run_gc_diag('fn main() -> int { let s = "abc\nreturn 0 }\n', "json")
        self.assertEqual(rc, 1)
        self.assertEqual(data["diagnostics"][0]["code"], "E0001")

        rc2, data2 = _run_gc_diag("fn main() -> int { let = 5 }\n", "json")
        self.assertEqual(rc2, 1)
        self.assertEqual(data2["diagnostics"][0]["code"], "E0101")

    def test_cli_json_semantic_codes(self):
        rc, data = _run_gc_diag("fn main() -> int { return nope }\n", "json")
        self.assertEqual(rc, 1)
        self.assertEqual(data["diagnostics"][0]["code"], "E0302")

        rc2, data2 = _run_gc_diag('fn main() -> int { let x: int = "hi"; return x }\n', "json")
        self.assertEqual(rc2, 1)
        self.assertEqual(data2["diagnostics"][0]["code"], "E0301")

    def test_unused_var_w0101_fixit_and_lsp_code_action(self):
        src = "fn main() -> int {\n    let unused = 10\n    return 0\n}\n"
        rc, data = _run_gc_diag(src, "lsp")
        self.assertEqual(rc, 0)
        self.assertEqual(len(data["diagnostics"]), 1)
        d = data["diagnostics"][0]
        self.assertEqual(d["code"], "W0101")
        self.assertEqual(d["severity"], 2)  # LSP Warning
        self.assertEqual(d["source"], "gc")
        actions = d["data"]["codeActions"]
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["kind"], "quickfix")
        self.assertIn("_unused", actions[0]["title"])

    def test_unused_mut_w0102(self):
        src = "fn main() -> int {\n    let mut a = 5\n    return a\n}\n"
        rc, data = _run_gc_diag(src, "json")
        self.assertEqual(rc, 0)
        codes = [d["code"] for d in data["diagnostics"]]
        self.assertIn("W0102", codes)

    def test_memcheck_uaf_w0201_with_secondary_label_and_lsp_related(self):
        src = """fn main() -> int {
    let p = alloc(int, 4)
    free(p)
    let x = p[0]
    return x
}
"""
        rc, data = _run_gc_diag(src, "lsp")
        self.assertEqual(rc, 0)
        uafs = [d for d in data["diagnostics"] if d["code"] == "W0201"]
        self.assertEqual(len(uafs), 1, data)
        rel = uafs[0].get("relatedInformation", [])
        self.assertEqual(len(rel), 1)
        self.assertIn("đã giải phóng tại đây", rel[0]["message"])
        self.assertEqual(rel[0]["location"]["range"]["start"]["line"], 2)  # 0-based line 3

    def test_memcheck_double_free_w0202_secondary_label(self):
        src = """fn main() -> int {
    let p = alloc(int, 4)
    free(p)
    free(p)
    return 0
}
"""
        rc, data = _run_gc_diag(src, "json")
        self.assertEqual(rc, 0)
        dfs = [d for d in data["diagnostics"] if d["code"] == "W0202"]
        self.assertEqual(len(dfs), 1, data)
        self.assertEqual(len(dfs[0]["labels"]), 1)
        self.assertEqual(dfs[0]["labels"][0]["span"]["line"], 3)

    def test_memcheck_leak_w0203_secondary_label_and_note(self):
        src = """fn main() -> int {
    let p = alloc(int, 4)
    p[0] = 7
    return p[0]
}
"""
        rc, data = _run_gc_diag(src, "json")
        self.assertEqual(rc, 0)
        leaks = [d for d in data["diagnostics"] if d["code"] == "W0203"]
        self.assertEqual(len(leaks), 1, data)
        self.assertTrue(len(leaks[0]["labels"]) >= 1)
        self.assertTrue(any("free(p)" in n for n in leaks[0]["notes"]))


if __name__ == "__main__":
    unittest.main()
