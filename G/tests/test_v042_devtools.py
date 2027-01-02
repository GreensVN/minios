"""Kiểm thử G v0.42.0 Chặng 1: nâng cấp công cụ phát triển (gfmt + glsp).
1. gfmt: định dạng lời gọi generic (.map<int>(...), option_some<int>(5),
   SliceIter<int>::from_slice(...)) và thụt lề chuỗi method nhiều dòng (.filter/.map/.unwrap_or).
2. glsp: LSP 3.17 `textDocument/inlayHint` (gợi ý kiểu suy luận cho let/let mut,
   lọc theo range, bỏ qua biến đã ghi kiểu hoặc `_`).
3. glsp: LSP 3.17 `workspace/symbol` (tìm kiếm ký hiệu đa tệp không phân biệt hoa thường).
"""
import io
import os
import sys
import tempfile
import unittest

G_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if G_DIR not in sys.path:
    sys.path.insert(0, G_DIR)

from compiler import driver  # noqa: E402
from tools import gfmt  # noqa: E402
from tools.glsp import GLSPServer, path_to_uri, read_message, write_message  # noqa: E402


def _run_lsp_session(messages: list) -> list:
    in_buf = io.BytesIO()
    for m in messages:
        write_message(in_buf, m)
    in_buf.seek(0)
    out_buf = io.BytesIO()
    srv = GLSPServer(in_stream=in_buf, out_stream=out_buf)
    srv.serve_forever()
    out_buf.seek(0)
    replies = []
    while True:
        msg = read_message(out_buf)
        if msg is None:
            break
        replies.append(msg)
    return replies


def _by_id(replies: list, req_id: int) -> dict:
    for r in replies:
        if r.get("id") == req_id:
            return r
    raise AssertionError(f"Không tìm thấy phản hồi id={req_id}: {replies}")


class TestV042DevTools(unittest.TestCase):
    def test_gfmt_generic_calls_and_multiline_dot_chain(self):
        self.assertEqual(driver.VERSION, "0.42.0")
        src = (
            'import "core/option"\n\n'
            'fn demo(x: int) -> int {\n'
            'let opt = option_some<int>(x)\n'
            'let v = opt\n'
            '.filter(|n: int| -> bool { return n < 100; })\n'
            '.map<int>(|n: int| -> int { return n * 2; })\n'
            '.unwrap_or(0)\n'
            'return v\n'
            '}\n'
        )
        formatted = gfmt.format_g_source(src)
        self.assertIn("option_some<int>(x)", formatted)
        self.assertIn("        .filter(", formatted)
        self.assertIn("        .map<int>(", formatted)
        self.assertIn("        .unwrap_or(0)", formatted)
        self.assertIn("    return v", formatted)
        self.assertNotIn(".map < int >", formatted)
        # Idempotent
        self.assertEqual(gfmt.format_g_source(formatted), formatted)

    def test_glsp_capabilities_inlay_hint_and_workspace_symbol(self):
        with tempfile.TemporaryDirectory() as td:
            f1 = os.path.join(td, "alpha.g")
            f2 = os.path.join(td, "beta.g")
            uri1 = path_to_uri(f1)
            uri2 = path_to_uri(f2)

            src1 = (
                "struct Vec2 {\n"
                "    x: int,\n"
                "    y: int,\n"
                "}\n\n"
                "fn compute_vec(a: int) -> Vec2 {\n"
                "    let explicit: int = a + 1;\n"
                "    let inferred = a * 2;\n"
                "    let mut flag = inferred > 0;\n"
                "    let _ = flag;\n"
                "    let pt = Vec2 { x: inferred, y: explicit };\n"
                "    return pt;\n"
                "}\n"
            )
            src2 = (
                "const MAX_ITEMS: int = 64;\n"
                "enum Color { Red, Green, Blue }\n"
                "fn helper_calc(v: int) -> int { return v + 1; }\n"
            )

            replies = _run_lsp_session([
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                {"jsonrpc": "2.0", "method": "textDocument/didOpen", "params": {
                    "textDocument": {"uri": uri1, "languageId": "g", "version": 1, "text": src1}
                }},
                {"jsonrpc": "2.0", "method": "textDocument/didOpen", "params": {
                    "textDocument": {"uri": uri2, "languageId": "g", "version": 1, "text": src2}
                }},
                # Full-file inlay hints on alpha.g
                {"jsonrpc": "2.0", "id": 2, "method": "textDocument/inlayHint", "params": {
                    "textDocument": {"uri": uri1},
                    "range": {"start": {"line": 0, "character": 0}, "end": {"line": 20, "character": 0}},
                }},
                # Sub-range inlay hints (only lines 7..8 -> inferred & flag)
                {"jsonrpc": "2.0", "id": 3, "method": "textDocument/inlayHint", "params": {
                    "textDocument": {"uri": uri1},
                    "range": {"start": {"line": 7, "character": 0}, "end": {"line": 8, "character": 40}},
                }},
                # Workspace symbol search across both files
                {"jsonrpc": "2.0", "id": 4, "method": "workspace/symbol", "params": {"query": "vec"}},
                {"jsonrpc": "2.0", "id": 5, "method": "workspace/symbol", "params": {"query": ""}},
                {"jsonrpc": "2.0", "id": 6, "method": "shutdown", "params": None},
                {"jsonrpc": "2.0", "method": "exit", "params": None},
            ])

            # 1. Capabilities
            caps = _by_id(replies, 1)["result"]["capabilities"]
            self.assertTrue(caps.get("inlayHintProvider"))
            self.assertTrue(caps.get("workspaceSymbolProvider"))

            # 2. Full-file inlay hints: inferred (: int), flag (: bool), pt (: Vec2)
            #    NOT explicit (already typed) and NOT _ (wildcard)
            hints = _by_id(replies, 2)["result"]
            by_line = {h["position"]["line"]: h for h in hints}
            self.assertNotIn(6, by_line, "Biến đã ghi kiểu tường minh không nên có inlayHint")
            self.assertNotIn(9, by_line, "Biến '_' không nên có inlayHint")
            self.assertEqual(by_line[7]["label"], ": int")
            self.assertEqual(by_line[7]["position"]["character"], len("    let inferred"))
            self.assertEqual(by_line[8]["label"], ": bool")
            self.assertEqual(by_line[8]["position"]["character"], len("    let mut flag"))
            self.assertEqual(by_line[10]["label"], ": Vec2")
            self.assertEqual(by_line[10]["position"]["character"], len("    let pt"))

            # 3. Range-filtered inlay hints
            sub_hints = _by_id(replies, 3)["result"]
            self.assertEqual(len(sub_hints), 2)
            self.assertEqual([h["label"] for h in sub_hints], [": int", ": bool"])

            # 4. workspace/symbol filtered by 'vec'
            ws_vec = _by_id(replies, 4)["result"]
            names_vec = {s["name"] for s in ws_vec}
            self.assertIn("Vec2", names_vec)
            self.assertIn("compute_vec", names_vec)
            self.assertNotIn("helper_calc", names_vec)

            # 5. workspace/symbol empty query spans both open files
            ws_all = _by_id(replies, 5)["result"]
            names_all = {s["name"] for s in ws_all}
            self.assertTrue({"Vec2", "compute_vec", "MAX_ITEMS", "Color", "helper_calc"}.issubset(names_all))


if __name__ == "__main__":
    unittest.main()
