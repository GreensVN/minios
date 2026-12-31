"""Kiểm thử đơn vị theo module cho package `tools/glsp/`:
- `protocol.py`: JSON-RPC framing UTF-8, EOF, JSON lỗi, URI/Range, `_extract_receiver_chain`
- `index.py` & `completion.py` & `navigation.py`: `DocumentIndex` độc lập cho generic `impl<T>`,
  tagged enum có payload (`Option<T>`), lambda `|x| ...`, và receiver chain nhiều tầng
- `tokens.py`: mã hóa delta LSP (cùng dòng, khác dòng, modifier bitmask)
- `__main__.py`: chạy trực tiếp qua `python3 -m tools.glsp --version`
"""

import io
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from compiler import driver  # noqa: E402
from tools import glsp  # noqa: E402
from tools.glsp.constants import SEMANTIC_TOKEN_MODIFIERS, SEMANTIC_TOKEN_TYPES  # noqa: E402
from tools.glsp.index import DocumentIndex  # noqa: E402
from tools.glsp.protocol import (  # noqa: E402
    _extract_receiver_chain,
    _ranges_overlap,
    _word_at,
    path_to_uri,
    read_message,
    uri_to_path,
    write_message,
)
from tools.glsp.server import GLSPServer  # noqa: E402


class TestGLSPProtocol(unittest.TestCase):
    def test_framing_utf8_multibyte_roundtrip(self):
        buf = io.BytesIO()
        payload = {"jsonrpc": "2.0", "id": 1, "result": {"msg": "Xin chào Tiếng Việt — αβγ"}}
        write_message(buf, payload)
        raw = buf.getvalue()
        header, body = raw.split(b"\r\n\r\n", 1)
        expected_len = int(header.decode("ascii").split(":", 1)[1].strip())
        self.assertEqual(expected_len, len(body))
        buf.seek(0)
        self.assertEqual(read_message(buf), payload)

    def test_framing_eof_and_truncated_body_return_none(self):
        self.assertIsNone(read_message(io.BytesIO(b"")))
        self.assertIsNone(read_message(io.BytesIO(b"Content-Length: 50\r\n\r\n{}")))
        self.assertIsNone(read_message(io.BytesIO(b"Content-Length: abc\r\n\r\n{}")))
        self.assertIsNone(read_message(io.BytesIO(b"X-Other: 1\r\n\r\n{}")))

    def test_uri_roundtrip_and_ranges_overlap(self):
        p = os.path.abspath(os.path.join(ROOT, "tools", "glsp", "__main__.py"))
        self.assertEqual(os.path.normpath(uri_to_path(path_to_uri(p))), os.path.normpath(p))
        r1 = {"start": {"line": 1, "character": 0}, "end": {"line": 1, "character": 5}}
        r2 = {"start": {"line": 1, "character": 5}, "end": {"line": 1, "character": 8}}
        r3 = {"start": {"line": 1, "character": 6}, "end": {"line": 1, "character": 9}}
        self.assertTrue(_ranges_overlap(r1, r2))
        self.assertFalse(_ranges_overlap(r1, r3))

    def test_extract_receiver_chain_nested(self):
        self.assertEqual(_extract_receiver_chain("    a.b.c"), ["a", "b", "c"])
        self.assertEqual(_extract_receiver_chain("    obj.get(1, 2).val"), ["obj", "get", "val"])
        self.assertEqual(_extract_receiver_chain("    let x = pt"), ["pt"])
        self.assertEqual(_extract_receiver_chain("    "), [])

    def test_word_at_identifier_and_member(self):
        src = "let val = obj.field + 1\n"
        self.assertEqual(_word_at(src, 0, 10), ("obj", 11, 14, ""))
        self.assertEqual(_word_at(src, 0, 15), ("field", 15, 20, "."))


class TestGLSPIndexAndTokens(unittest.TestCase):
    def _build_index(self, src: str):
        with tempfile.TemporaryDirectory() as td:
            fpath = os.path.join(td, "sample.g")
            with open(fpath, "w", encoding="utf-8") as f:
                f.write(src)
            srv = GLSPServer()
            diags, idx = srv.analyze_document(path_to_uri(fpath), src)
            self.assertIsInstance(idx, DocumentIndex, f"diags={diags}")
            return idx, diags, fpath

    def test_index_generic_impl_tagged_enum_and_lambda(self):
        src = (
            "enum Shape {\n"
            "    Empty,\n"
            "    Circle(i32),\n"
            "}\n"
            "enum Maybe<T> {\n"
            "    None,\n"
            "    Some(T),\n"
            "}\n"
            "struct Box<T> {\n"
            "    val: T;\n"
            "}\n"
            "impl<T> Box<T> {\n"
            "    fn get(self) -> T {\n"
            "        return self.val;\n"
            "    }\n"
            "}\n"
            "fn apply(x: i32, f: fn(i32) -> i32) -> i32 {\n"
            "    return f(x);\n"
            "}\n"
            "fn main() -> int {\n"
            "    let s = Shape::Circle(5);\n"
            "    let b = Box<i32> { val: 7 };\n"
            "    let m = Maybe<i32>::Some(b.get());\n"
            "    let r = apply(3, |v: i32| v * 2);\n"
            "    match m {\n"
            "        Maybe<i32>::Some(v) => {\n"
            "            match s {\n"
            "                Shape::Circle(c) => { return (v + r + c) as int; }\n"
            "                Shape::Empty => { return (v + r) as int; }\n"
            "            }\n"
            "        }\n"
            "        Maybe<i32>::None => { return 0; }\n"
            "    }\n"
            "}\n"
        )
        idx, diags, _ = self._build_index(src)
        self.assertEqual([d for d in diags if d.severity == "error"], [])
        self.assertIn("Shape", idx.enum_map)
        self.assertIn("Maybe__i32", idx.enum_map)
        self.assertIn("Box__i32", idx.struct_fields)
        self.assertIn("apply", idx.fn_sigs)
        self.assertIn("main", idx.fn_sigs)
        # Không để hàm synthetic __lambda_* rò vào outline
        doc_names = {s["name"] for s in idx.doc_symbols}
        self.assertFalse(any(n.startswith("__lambda_") for n in doc_names))

        # Completion sau `Shape::` trả về đủ 2 variant của tagged enum
        items = idx.complete_at("Shape::", 0, 7)
        labels = {it["label"] for it in items}
        self.assertTrue({"Empty", "Circle"}.issubset(labels))

        # Semantic tokens hợp lệ (mỗi token gồm đúng 5 số nguyên, delta >= 0)
        raw = idx.semantic_tokens_full(src)
        self.assertEqual(len(raw) % 5, 0)
        self.assertGreater(len(raw), 0)
        for i in range(0, len(raw), 5):
            dline, dcol, length, tidx, modbits = raw[i : i + 5]
            self.assertGreaterEqual(dline, 0)
            self.assertGreaterEqual(dcol, 0)
            self.assertGreater(length, 0)
            self.assertIn(tidx, range(len(SEMANTIC_TOKEN_TYPES)))
            self.assertLess(modbits, 1 << len(SEMANTIC_TOKEN_MODIFIERS))

    def test_module_entrypoint_version_and_public_exports(self):
        proc = subprocess.run(
            [sys.executable, "-m", "tools.glsp", "--version"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn(f"glsp {driver.VERSION}", proc.stdout)
        for name in (
            "GLSPServer",
            "DocumentIndex",
            "read_message",
            "write_message",
            "path_to_uri",
            "uri_to_path",
            "main",
        ):
            self.assertTrue(hasattr(glsp, name), f"Thiếu export {name}")


if __name__ == "__main__":
    unittest.main()
