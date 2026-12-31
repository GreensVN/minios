"""Kiểm thử LSP server (`tools/glsp/`): JSON-RPC framing,
publishDiagnostics, quickfix codeAction, hover (GType), definition (nội tệp &
xuyên tệp import), completion (biến/hàm/field/method/enum), documentSymbol,
references/rename, signatureHelp, formatting, didChange/didClose và subprocess stdio."""

import io
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tools import glsp  # noqa: E402


def _encode(msg: dict) -> bytes:
    buf = io.BytesIO()
    glsp.write_message(buf, msg)
    return buf.getvalue()


def _decode_all(raw: bytes) -> list:
    buf = io.BytesIO(raw)
    out = []
    while True:
        msg = glsp.read_message(buf)
        if msg is None:
            break
        out.append(msg)
    return out


class TestGLSP(unittest.TestCase):
    def _run_session(self, messages: list, **server_kwargs):
        in_bytes = b"".join(_encode(m) for m in messages)
        in_stream = io.BytesIO(in_bytes)
        out_stream = io.BytesIO()
        srv = glsp.GLSPServer(in_stream=in_stream, out_stream=out_stream, **server_kwargs)
        rc = srv.serve_forever()
        return rc, _decode_all(out_stream.getvalue())

    def test_initialize_shutdown_exit(self):
        rc, out = self._run_session([
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "method": "initialized", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "shutdown"},
            {"jsonrpc": "2.0", "method": "exit"},
        ])
        self.assertEqual(rc, 0)
        self.assertEqual(len(out), 2)
        init_res = out[0]["result"]
        self.assertEqual(init_res["serverInfo"]["name"], "glsp")
        caps = init_res["capabilities"]
        self.assertEqual(caps["textDocumentSync"]["change"], 1)
        self.assertIn("quickfix", caps["codeActionProvider"]["codeActionKinds"])
        self.assertTrue(caps["hoverProvider"])
        self.assertTrue(caps["definitionProvider"])
        self.assertIn(".", caps["completionProvider"]["triggerCharacters"])
        self.assertIn(":", caps["completionProvider"]["triggerCharacters"])
        self.assertTrue(caps["documentSymbolProvider"])
        self.assertTrue(caps["referencesProvider"])
        self.assertTrue(caps["renameProvider"]["prepareProvider"])
        self.assertIn("(", caps["signatureHelpProvider"]["triggerCharacters"])
        self.assertIn(",", caps["signatureHelpProvider"]["triggerCharacters"])
        self.assertTrue(caps["documentFormattingProvider"])
        self.assertTrue(caps["semanticTokensProvider"]["full"])
        self.assertIn("struct", caps["semanticTokensProvider"]["legend"]["tokenTypes"])
        self.assertIn("mutable", caps["semanticTokensProvider"]["legend"]["tokenModifiers"])
        self.assertIsNone(out[1]["result"])

    def test_exit_without_shutdown_returns_1(self):
        rc, _ = self._run_session([
            {"jsonrpc": "2.0", "method": "exit"},
        ])
        self.assertEqual(rc, 1)

    def test_unknown_method_returns_32601(self):
        rc, out = self._run_session([
            {"jsonrpc": "2.0", "id": 9, "method": "workspace/nonexistent", "params": {}},
            {"jsonrpc": "2.0", "id": 10, "method": "shutdown"},
            {"jsonrpc": "2.0", "method": "exit"},
        ])
        self.assertEqual(rc, 0)
        self.assertEqual(out[0]["id"], 9)
        self.assertEqual(out[0]["error"]["code"], -32601)

    def test_did_open_publish_diagnostics_and_quickfix(self):
        with tempfile.TemporaryDirectory() as td:
            fpath = os.path.join(td, "sample.g")
            uri = glsp.path_to_uri(fpath)
            src = "fn main() -> int {\n    let unused = 10\n    return 0\n}\n"

            rc, out = self._run_session([
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                {
                    "jsonrpc": "2.0",
                    "method": "textDocument/didOpen",
                    "params": {
                        "textDocument": {
                            "uri": uri,
                            "languageId": "g",
                            "version": 1,
                            "text": src,
                        }
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "textDocument/codeAction",
                    "params": {
                        "textDocument": {"uri": uri},
                        "range": {
                            "start": {"line": 1, "character": 4},
                            "end": {"line": 1, "character": 10},
                        },
                        "context": {"diagnostics": []},
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "textDocument/codeAction",
                    "params": {
                        "textDocument": {"uri": uri},
                        "range": {
                            "start": {"line": 2, "character": 4},
                            "end": {"line": 2, "character": 10},
                        },
                        "context": {"diagnostics": []},
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "textDocument/codeAction",
                    "params": {
                        "textDocument": {"uri": uri},
                        "range": {
                            "start": {"line": 1, "character": 4},
                            "end": {"line": 1, "character": 10},
                        },
                        "context": {"diagnostics": [], "only": ["refactor"]},
                    },
                },
                {"jsonrpc": "2.0", "id": 5, "method": "shutdown"},
                {"jsonrpc": "2.0", "method": "exit"},
            ])
            self.assertEqual(rc, 0)

            pub = next(m for m in out if m.get("method") == "textDocument/publishDiagnostics")
            self.assertEqual(pub["params"]["uri"], uri)
            self.assertEqual(pub["params"]["version"], 1)
            diags = pub["params"]["diagnostics"]
            self.assertEqual(len(diags), 1)
            self.assertEqual(diags[0]["code"], "W0101")
            self.assertEqual(diags[0]["severity"], 2)

            ca_res = next(m for m in out if m.get("id") == 2)["result"]
            self.assertEqual(len(ca_res), 1)
            act = ca_res[0]
            self.assertEqual(act["kind"], "quickfix")
            self.assertTrue(act["isPreferred"])
            self.assertIn("_unused", act["title"])
            edits = act["edit"]["changes"][uri]
            self.assertEqual(edits[0]["newText"], "_unused")

            self.assertEqual(next(m for m in out if m.get("id") == 3)["result"], [])
            self.assertEqual(next(m for m in out if m.get("id") == 4)["result"], [])

    def test_did_change_memcheck_related_info_and_did_close(self):
        with tempfile.TemporaryDirectory() as td:
            fpath = os.path.join(td, "mem.g")
            uri = glsp.path_to_uri(fpath)
            uaf_src = (
                "fn main() -> int {\n"
                "    let p = alloc(int, 1)\n"
                "    free(p)\n"
                "    let v = *p\n"
                "    return v\n"
                "}\n"
            )
            clean_src = "fn main() -> int {\n    return 0\n}\n"

            rc, out = self._run_session([
                {"jsonrpc": "2.0", "method": "textDocument/didOpen", "params": {
                    "textDocument": {"uri": uri, "version": 1, "text": uaf_src}
                }},
                {"jsonrpc": "2.0", "method": "textDocument/didChange", "params": {
                    "textDocument": {"uri": uri, "version": 2},
                    "contentChanges": [{"text": clean_src}],
                }},
                {"jsonrpc": "2.0", "method": "textDocument/didChange", "params": {
                    "textDocument": {"uri": uri, "version": 3},
                    "contentChanges": [{"text": "fn main() -> int { return missing }\n"}],
                }},
                {"jsonrpc": "2.0", "method": "textDocument/didClose", "params": {
                    "textDocument": {"uri": uri}
                }},
                {"jsonrpc": "2.0", "id": 1, "method": "shutdown"},
                {"jsonrpc": "2.0", "method": "exit"},
            ])
            self.assertEqual(rc, 0)

            pubs = [m["params"] for m in out if m.get("method") == "textDocument/publishDiagnostics"]
            self.assertEqual(len(pubs), 4)

            d_uaf = pubs[0]["diagnostics"]
            self.assertEqual(len(d_uaf), 1)
            self.assertEqual(d_uaf[0]["code"], "W0201")
            self.assertIn("relatedInformation", d_uaf[0])
            self.assertEqual(d_uaf[0]["relatedInformation"][0]["location"]["uri"], uri)

            self.assertEqual(pubs[1]["diagnostics"], [])
            self.assertEqual(pubs[1]["version"], 2)
            self.assertEqual(pubs[2]["diagnostics"][0]["code"], "E0302")
            self.assertEqual(pubs[2]["diagnostics"][0]["severity"], 1)
            self.assertEqual(pubs[3]["diagnostics"], [])

    def test_hover_and_definition_same_file(self):
        src = (
            "struct Point { x: int, y: int }\n"          # line 0
            "impl Point {\n"                             # line 1
            "    fn sum(self) -> int {\n"                # line 2
            "        return self.x + self.y\n"           # line 3
            "    }\n"                                    # line 4
            "}\n"                                        # line 5
            "enum Color { Red, Green }\n"                # line 6
            "const LIMIT: int = 100\n"                   # line 7
            "fn add(a: int, b: int) -> int {\n"          # line 8
            "    return a + b\n"                         # line 9
            "}\n"                                        # line 10
            "fn main() -> int {\n"                       # line 11
            "    let pt = Point { x: 1, y: 2 }\n"        # line 12
            "    let s = add(pt.x, LIMIT) + pt.sum()\n"  # line 13
            "    let c = Color::Red\n"                   # line 14
            "    if c == Color::Red { return s }\n"      # line 15
            "    return 0\n"                             # line 16
            "}\n"                                        # line 17
        )
        with tempfile.TemporaryDirectory() as td:
            fpath = os.path.join(td, "nav.g")
            uri = glsp.path_to_uri(fpath)

            def _req(rid, method, line, char):
                return {
                    "jsonrpc": "2.0",
                    "id": rid,
                    "method": method,
                    "params": {
                        "textDocument": {"uri": uri},
                        "position": {"line": line, "character": char},
                    },
                }

            rc, out = self._run_session([
                {"jsonrpc": "2.0", "method": "textDocument/didOpen", "params": {
                    "textDocument": {"uri": uri, "version": 1, "text": src}
                }},
                # Hover trên biến cục bộ `pt` (dòng 13, 'pt.x')
                _req(10, "textDocument/hover", 13, 17),
                # Hover trên hàm `add` (dòng 13)
                _req(11, "textDocument/hover", 13, 13),
                # Hover trên field `x` của `pt.x` (dòng 13)
                _req(12, "textDocument/hover", 13, 20),
                # Hover trên method `sum` của `pt.sum()` (dòng 13)
                _req(13, "textDocument/hover", 13, 35),
                # Hover trên hằng `LIMIT` (dòng 13)
                _req(14, "textDocument/hover", 13, 24),
                # Hover trên tham số `a` trong `add` (dòng 9)
                _req(15, "textDocument/hover", 9, 11),
                # Hover trên enum variant `Red` trong `Color::Red` (dòng 14)
                _req(16, "textDocument/hover", 14, 20),
                # Hover trên khoảng trắng -> None
                _req(17, "textDocument/hover", 13, 0),
                # Definition: `pt` -> dòng 12
                _req(20, "textDocument/definition", 13, 17),
                # Definition: `add` -> dòng 8
                _req(21, "textDocument/definition", 13, 13),
                # Definition: `Point` (dòng 12) -> dòng 0
                _req(22, "textDocument/definition", 12, 14),
                # Definition: `pt.sum` -> dòng 2
                _req(23, "textDocument/definition", 13, 35),
                # Definition: `LIMIT` -> dòng 7
                _req(24, "textDocument/definition", 13, 24),
                {"jsonrpc": "2.0", "id": 99, "method": "shutdown"},
                {"jsonrpc": "2.0", "method": "exit"},
            ])
            self.assertEqual(rc, 0)
            by_id = {m["id"]: m["result"] for m in out if "id" in m}

            self.assertIn("let pt: Point", by_id[10]["contents"]["value"])
            self.assertIn("fn add(a: int, b: int) -> int", by_id[11]["contents"]["value"])
            self.assertIn("(field) Point.x: int", by_id[12]["contents"]["value"])
            self.assertIn("Point.sum", by_id[13]["contents"]["value"])
            self.assertIn("const LIMIT: int", by_id[14]["contents"]["value"])
            self.assertIn("(param) a: int", by_id[15]["contents"]["value"])
            self.assertIn("Color::Red: Color", by_id[16]["contents"]["value"])
            self.assertIsNone(by_id[17])

            self.assertEqual(by_id[20]["uri"], uri)
            self.assertEqual(by_id[20]["range"]["start"]["line"], 12)
            self.assertEqual(by_id[21]["range"]["start"]["line"], 8)
            self.assertEqual(by_id[22]["range"]["start"]["line"], 0)
            self.assertEqual(by_id[23]["range"]["start"]["line"], 2)
            self.assertEqual(by_id[24]["range"]["start"]["line"], 7)

    def test_definition_cross_file_import(self):
        with tempfile.TemporaryDirectory() as td:
            helper_path = os.path.join(td, "helper.g")
            main_path = os.path.join(td, "main.g")
            with open(helper_path, "w", encoding="utf-8") as f:
                f.write("fn double_it(n: int) -> int {\n    return n * 2\n}\n")
            main_src = (
                'import "helper"\n'
                "fn main() -> int {\n"
                "    return double_it(21)\n"
                "}\n"
            )
            main_uri = glsp.path_to_uri(main_path)
            helper_uri = glsp.path_to_uri(helper_path)

            rc, out = self._run_session([
                {"jsonrpc": "2.0", "method": "textDocument/didOpen", "params": {
                    "textDocument": {"uri": main_uri, "version": 1, "text": main_src}
                }},
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "textDocument/definition",
                    "params": {
                        "textDocument": {"uri": main_uri},
                        "position": {"line": 2, "character": 14},
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "textDocument/hover",
                    "params": {
                        "textDocument": {"uri": main_uri},
                        "position": {"line": 2, "character": 14},
                    },
                },
                {"jsonrpc": "2.0", "id": 3, "method": "shutdown"},
                {"jsonrpc": "2.0", "method": "exit"},
            ])
            self.assertEqual(rc, 0)
            by_id = {m["id"]: m["result"] for m in out if "id" in m}
            self.assertEqual(by_id[1]["uri"], helper_uri)
            self.assertEqual(by_id[1]["range"]["start"]["line"], 0)
            self.assertIn("fn double_it(n: int) -> int", by_id[2]["contents"]["value"])


    def test_completion_vars_funcs_dot_and_enum(self):
        base_src = (
            "struct Vec2 { x: int, y: int }\n"            # line 0
            "struct Box { origin: Vec2, size: int }\n"    # line 1
            "impl Vec2 {\n"                               # line 2
            "    fn norm(self) -> int {\n"                # line 3
            "        return self.x + self.y\n"            # line 4
            "    }\n"                                     # line 5
            "}\n"                                         # line 6
            "enum Mode { Fast, Safe }\n"                  # line 7
            "const MAX_LEN: int = 64\n"                   # line 8
            "fn make_vec(a: int) -> Vec2 {\n"             # line 9
            "    return Vec2 { x: a, y: a }\n"            # line 10
            "}\n"                                         # line 11
            "fn main() -> int {\n"                        # line 12
            "    let pt = make_vec(3)\n"                  # line 13
            "    let bx = Box { origin: pt, size: 10 }\n" # line 14
            "    let p = alloc(Vec2, 1)\n"                # line 15
            "    defer free(p)\n"                         # line 16
            "    return pt.norm() + bx.size\n"            # line 17
            "}\n"                                         # line 18
        )
        # Bản đang gõ dở (có lỗi cú pháp `pt.`, `bx.origin.`, `p.`, `Mode::`, `ma`)
        # để kiểm tra fallback dùng cached_index khi user đang gõ.
        typing_src = (
            "struct Vec2 { x: int, y: int }\n"            # line 0
            "struct Box { origin: Vec2, size: int }\n"    # line 1
            "impl Vec2 {\n"                               # line 2
            "    fn norm(self) -> int {\n"                # line 3
            "        let t = self.\n"                     # line 4 (col 21 -> sau 'self.')
            "        return self.x + self.y\n"            # line 5
            "    }\n"                                     # line 6
            "}\n"                                         # line 7
            "enum Mode { Fast, Safe }\n"                  # line 8
            "const MAX_LEN: int = 64\n"                   # line 9
            "fn make_vec(a: int) -> Vec2 {\n"             # line 10
            "    return Vec2 { x: a, y: a }\n"            # line 11
            "}\n"                                         # line 12
            "fn main() -> int {\n"                        # line 13
            "    let pt = make_vec(3)\n"                  # line 14
            "    let bx = Box { origin: pt, size: 10 }\n" # line 15
            "    let p = alloc(Vec2, 1)\n"                # line 16
            "    defer free(p)\n"                         # line 17
            "    let a = pt.\n"                           # line 18 (col 15 -> 'pt.')
            "    let b = bx.origin.n\n"                   # line 19 (col 23 -> 'bx.origin.n')
            "    let c = p.\n"                            # line 20 (col 14 -> '*Vec2' auto-deref)
            "    let d = Mode::\n"                        # line 21 (col 18 -> 'Mode::')
            "    let e = ma\n"                            # line 22 (col 14 -> prefix 'ma')
            "    let f = make_vec(1).\n"                  # line 23 (col 24 -> 'make_vec(1).')
            "    return 0\n"                              # line 24
            "}\n"                                         # line 25
        )
        with tempfile.TemporaryDirectory() as td:
            fpath = os.path.join(td, "comp.g")
            uri = glsp.path_to_uri(fpath)

            def _comp(rid, line, char):
                return {
                    "jsonrpc": "2.0",
                    "id": rid,
                    "method": "textDocument/completion",
                    "params": {
                        "textDocument": {"uri": uri},
                        "position": {"line": line, "character": char},
                    },
                }

            rc, out = self._run_session([
                {"jsonrpc": "2.0", "method": "textDocument/didOpen", "params": {
                    "textDocument": {"uri": uri, "version": 1, "text": base_src}
                }},
                {"jsonrpc": "2.0", "method": "textDocument/didChange", "params": {
                    "textDocument": {"uri": uri, "version": 2},
                    "contentChanges": [{"text": typing_src}],
                }},
                _comp(1, 18, 15),  # pt. -> x, y, norm
                _comp(2, 19, 23),  # bx.origin.n -> norm
                _comp(3, 20, 14),  # p. (*Vec2) -> x, y, norm
                _comp(4, 21, 18),  # Mode:: -> Fast, Safe
                _comp(5, 22, 14),  # ma -> make_vec, main, MAX_LEN, match
                _comp(6, 4, 21),   # self. trong impl Vec2 -> x, y, norm
                _comp(7, 23, 24),  # make_vec(1). -> x, y, norm
                {"jsonrpc": "2.0", "id": 99, "method": "shutdown"},
                {"jsonrpc": "2.0", "method": "exit"},
            ])
            self.assertEqual(rc, 0)
            by_id = {m["id"]: m["result"] for m in out if "id" in m}

            def _labels(rid):
                return {it["label"]: it for it in by_id[rid]["items"]}

            m1 = _labels(1)
            self.assertEqual(set(m1.keys()), {"x", "y", "norm"})
            self.assertEqual(m1["x"]["kind"], glsp.COMP_FIELD)
            self.assertEqual(m1["norm"]["kind"], glsp.COMP_METHOD)

            m2 = _labels(2)
            self.assertEqual(set(m2.keys()), {"norm"})

            m3 = _labels(3)
            self.assertEqual(set(m3.keys()), {"x", "y", "norm"})

            m4 = _labels(4)
            self.assertEqual(set(m4.keys()), {"Fast", "Safe"})
            self.assertEqual(m4["Fast"]["kind"], glsp.COMP_ENUM_MEMBER)

            m5 = _labels(5)
            self.assertIn("make_vec", m5)
            self.assertIn("main", m5)
            self.assertIn("MAX_LEN", m5)
            self.assertIn("match", m5)
            self.assertEqual(m5["make_vec"]["kind"], glsp.COMP_FUNCTION)
            self.assertEqual(m5["MAX_LEN"]["kind"], glsp.COMP_CONSTANT)

            m6 = _labels(6)
            self.assertEqual(set(m6.keys()), {"x", "y", "norm"})

            m7 = _labels(7)
            self.assertEqual(set(m7.keys()), {"x", "y", "norm"})

    def test_document_symbol_hierarchy_and_excludes_imports(self):
        with tempfile.TemporaryDirectory() as td:
            helper_path = os.path.join(td, "helper.g")
            main_path = os.path.join(td, "main.g")
            with open(helper_path, "w", encoding="utf-8") as f:
                f.write("fn imported_fn(n: int) -> int {\n    return n + 1\n}\n")
            main_src = (
                'import "helper"\n'
                "const VER: int = 1\n"
                "struct Point { x: int, y: int }\n"
                "impl Point {\n"
                "    fn sum(self) -> int {\n"
                "        return self.x + self.y\n"
                "    }\n"
                "}\n"
                "enum Dir { Up, Down }\n"
                "fn main() -> int {\n"
                "    let p = Point { x: 1, y: 2 }\n"
                "    return imported_fn(p.sum()) + VER\n"
                "}\n"
            )
            main_uri = glsp.path_to_uri(main_path)

            rc, out = self._run_session([
                {"jsonrpc": "2.0", "method": "textDocument/didOpen", "params": {
                    "textDocument": {"uri": main_uri, "version": 1, "text": main_src}
                }},
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "textDocument/documentSymbol",
                    "params": {"textDocument": {"uri": main_uri}},
                },
                {"jsonrpc": "2.0", "id": 2, "method": "shutdown"},
                {"jsonrpc": "2.0", "method": "exit"},
            ])
            self.assertEqual(rc, 0)
            syms = next(m["result"] for m in out if m.get("id") == 1)
            by_name = {s["name"]: s for s in syms}

            # Không được lẫn ký hiệu từ tệp import
            self.assertNotIn("imported_fn", by_name)

            self.assertIn("VER", by_name)
            self.assertEqual(by_name["VER"]["kind"], glsp.SYM_CONSTANT)

            self.assertIn("Point", by_name)
            self.assertEqual(by_name["Point"]["kind"], glsp.SYM_STRUCT)
            self.assertEqual([c["name"] for c in by_name["Point"]["children"]], ["x", "y"])

            self.assertIn("impl Point", by_name)
            self.assertEqual([c["name"] for c in by_name["impl Point"]["children"]], ["sum"])
            self.assertEqual(by_name["impl Point"]["children"][0]["kind"], glsp.SYM_METHOD)

            self.assertIn("Dir", by_name)
            self.assertEqual(by_name["Dir"]["kind"], glsp.SYM_ENUM)
            self.assertEqual([c["name"] for c in by_name["Dir"]["children"]], ["Up", "Down"])

            self.assertIn("main", by_name)
            self.assertEqual(by_name["main"]["kind"], glsp.SYM_FUNCTION)


    def test_references_and_rename_same_file(self):
        src = (
            "struct Point { x: int, y: int }\n"            # line 0
            "impl Point {\n"                               # line 1
            "    fn sum(self) -> int {\n"                  # line 2
            "        return self.x + self.y\n"             # line 3
            "    }\n"                                      # line 4
            "}\n"                                          # line 5
            "enum Color { Red, Green }\n"                  # line 6
            "fn add(a: int, b: int) -> int {\n"            # line 7
            "    return a + b\n"                           # line 8
            "}\n"                                          # line 9
            "fn main() -> int {\n"                         # line 10
            "    let x = 10\n"                             # line 11
            "    let pt = Point { x: x, y: 2 }\n"          # line 12
            "    let s = add(pt.x, x) + pt.sum()\n"        # line 13
            "    let c = Color::Red\n"                     # line 14
            "    if c == Color::Red { return s }\n"        # line 15
            "    return 0\n"                               # line 16
            "}\n"                                          # line 17
        )
        with tempfile.TemporaryDirectory() as td:
            fpath = os.path.join(td, "ref.g")
            uri = glsp.path_to_uri(fpath)

            def _refs(rid, line, char, inc=True):
                return {
                    "jsonrpc": "2.0",
                    "id": rid,
                    "method": "textDocument/references",
                    "params": {
                        "textDocument": {"uri": uri},
                        "position": {"line": line, "character": char},
                        "context": {"includeDeclaration": inc},
                    },
                }

            rc, out = self._run_session([
                {"jsonrpc": "2.0", "method": "textDocument/didOpen", "params": {
                    "textDocument": {"uri": uri, "version": 1, "text": src}
                }},
                # 1. References của biến cục bộ `x` (dòng 11, giá trị `x` ở dòng 12, đối số `x` dòng 13)
                # KHÔNG được dính field `x:` ở struct literal hay `pt.x`!
                _refs(1, 11, 8, True),
                _refs(2, 11, 8, False),
                # 2. References của field `Point.x` (từ `pt.x` dòng 13):
                # khai báo dòng 0, `self.x` dòng 3, struct lit `x:` dòng 12, `pt.x` dòng 13
                _refs(3, 13, 20, True),
                # 3. References của method `Point.sum` (từ `pt.sum` dòng 13): dòng 2 & dòng 13
                _refs(4, 13, 31, True),
                # 4. References của enum variant `Color::Red`: dòng 6, 14, 15
                _refs(5, 14, 20, True),
                # 5. prepareRename trên `add` (dòng 13) và trên khoảng trắng (dòng 13, col 0)
                {
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "textDocument/prepareRename",
                    "params": {
                        "textDocument": {"uri": uri},
                        "position": {"line": 13, "character": 13},
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 7,
                    "method": "textDocument/prepareRename",
                    "params": {
                        "textDocument": {"uri": uri},
                        "position": {"line": 13, "character": 0},
                    },
                },
                # 6. rename biến cục bộ `x` -> `val`
                {
                    "jsonrpc": "2.0",
                    "id": 8,
                    "method": "textDocument/rename",
                    "params": {
                        "textDocument": {"uri": uri},
                        "position": {"line": 11, "character": 8},
                        "newName": "val",
                    },
                },
                # 7. rename sang từ khóa `fn` -> lỗi -32602
                {
                    "jsonrpc": "2.0",
                    "id": 9,
                    "method": "textDocument/rename",
                    "params": {
                        "textDocument": {"uri": uri},
                        "position": {"line": 11, "character": 8},
                        "newName": "fn",
                    },
                },
                {"jsonrpc": "2.0", "id": 99, "method": "shutdown"},
                {"jsonrpc": "2.0", "method": "exit"},
            ])
            self.assertEqual(rc, 0)
            by_id = {m["id"]: m for m in out if "id" in m}

            # Local `x`: 3 vị trí (dòng 11 col 8, dòng 12 col 25, dòng 13 col 23)
            r1 = [(l["range"]["start"]["line"], l["range"]["start"]["character"])
                  for l in by_id[1]["result"]]
            self.assertEqual(r1, [(11, 8), (12, 24), (13, 22)])

            # Không gồm khai báo: chỉ còn dòng 12 & 13
            r2 = [(l["range"]["start"]["line"], l["range"]["start"]["character"])
                  for l in by_id[2]["result"]]
            self.assertEqual(r2, [(12, 24), (13, 22)])

            # Field `Point.x`: dòng 0, 3, 12 (key `x:` ở col 22), 13 (`pt.x` ở col 20)
            r3_lines = sorted(l["range"]["start"]["line"] for l in by_id[3]["result"])
            self.assertEqual(r3_lines, [0, 3, 12, 13])

            # Method `Point.sum`: dòng 2 & 13
            r4_lines = sorted(l["range"]["start"]["line"] for l in by_id[4]["result"])
            self.assertEqual(r4_lines, [2, 13])

            # Enum variant `Color::Red`: dòng 6, 14, 15
            r5_lines = sorted(l["range"]["start"]["line"] for l in by_id[5]["result"])
            self.assertEqual(r5_lines, [6, 14, 15])

            # prepareRename
            self.assertEqual(by_id[6]["result"]["placeholder"], "add")
            self.assertIsNone(by_id[7]["result"])

            # rename `x` -> `val`
            edits = by_id[8]["result"]["changes"][uri]
            self.assertEqual(len(edits), 3)
            self.assertTrue(all(e["newText"] == "val" for e in edits))
            self.assertEqual(
                [(e["range"]["start"]["line"], e["range"]["start"]["character"]) for e in edits],
                [(11, 8), (12, 24), (13, 22)],
            )

            # rename sang từ khóa bị từ chối
            self.assertEqual(by_id[9]["error"]["code"], -32602)

    def test_rename_cross_file_import(self):
        with tempfile.TemporaryDirectory() as td:
            helper_path = os.path.join(td, "helper.g")
            main_path = os.path.join(td, "main.g")
            with open(helper_path, "w", encoding="utf-8") as f:
                f.write("fn double_it(n: int) -> int {\n    return n * 2\n}\n")
            main_src = (
                'import "helper"\n'
                "fn main() -> int {\n"
                "    return double_it(21)\n"
                "}\n"
            )
            main_uri = glsp.path_to_uri(main_path)
            helper_uri = glsp.path_to_uri(helper_path)

            rc, out = self._run_session([
                {"jsonrpc": "2.0", "method": "textDocument/didOpen", "params": {
                    "textDocument": {"uri": main_uri, "version": 1, "text": main_src}
                }},
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "textDocument/rename",
                    "params": {
                        "textDocument": {"uri": main_uri},
                        "position": {"line": 2, "character": 14},
                        "newName": "twice",
                    },
                },
                {"jsonrpc": "2.0", "id": 2, "method": "shutdown"},
                {"jsonrpc": "2.0", "method": "exit"},
            ])
            self.assertEqual(rc, 0)
            changes = next(m["result"]["changes"] for m in out if m.get("id") == 1)
            self.assertIn(helper_uri, changes)
            self.assertIn(main_uri, changes)
            self.assertEqual(changes[helper_uri][0]["newText"], "twice")
            self.assertEqual(changes[helper_uri][0]["range"]["start"], {"line": 0, "character": 3})
            self.assertEqual(changes[main_uri][0]["newText"], "twice")
            self.assertEqual(changes[main_uri][0]["range"]["start"], {"line": 2, "character": 11})

    def test_signature_help_functions_methods_nested_and_mid_typing(self):
        with tempfile.TemporaryDirectory() as td:
            fpath = os.path.join(td, "sig.g")
            uri = glsp.path_to_uri(fpath)
            src = (
                "struct Point { x: int, y: int }\n"
                "impl Point {\n"
                "    fn scale(self, factor: int, bias: int) -> int {\n"
                "        return self.x * factor + bias\n"
                "    }\n"
                "}\n"
                "fn add(a: int, b: int) -> int {\n"
                "    return a + b\n"
                "}\n"
                "fn main() -> int {\n"
                "    let pt = Point { x: 2, y: 3 }\n"
                "    let r1 = add(pt.scale(2, 3), 10)\n"
                "    let r2 = add(Point { x: 1, y: 2 }.x, 5)\n"
                '    println("ok {}", r1 + r2)\n'
                "    return r1 + r2\n"
                "}\n"
            )
            # Bản đang gõ dở (lỗi cú pháp, vẫn phải dùng cached_index)
            src_typing = src.replace("return r1 + r2", "let r3 = add(10, ")

            rc, out = self._run_session([
                {"jsonrpc": "2.0", "method": "textDocument/didOpen", "params": {
                    "textDocument": {"uri": uri, "version": 1, "text": src}
                }},
                # 1. Tham số 0 của `add(...)` ở dòng 11: `    let r1 = add(pt.scale(2, 3), 10)`
                {"jsonrpc": "2.0", "id": 1, "method": "textDocument/signatureHelp", "params": {
                    "textDocument": {"uri": uri},
                    "position": {"line": 11, "character": 17},
                }},
                # 2. Tham số 1 của `pt.scale(2, 3)` (bỏ qua `self`, nên index 1 là `bias: int`)
                {"jsonrpc": "2.0", "id": 2, "method": "textDocument/signatureHelp", "params": {
                    "textDocument": {"uri": uri},
                    "position": {"line": 11, "character": 29},
                }},
                # 3. Tham số 1 của `add(...)` sau lời gọi lồng `pt.scale(2, 3), `
                {"jsonrpc": "2.0", "id": 3, "method": "textDocument/signatureHelp", "params": {
                    "textDocument": {"uri": uri},
                    "position": {"line": 11, "character": 33},
                }},
                # 4. Dấu phẩy trong struct literal `Point { x: 1, y: 2 }` không làm lệch arg của `add`
                {"jsonrpc": "2.0", "id": 4, "method": "textDocument/signatureHelp", "params": {
                    "textDocument": {"uri": uri},
                    "position": {"line": 12, "character": 41},
                }},
                # 5. Builtin `println("ok {}", r1 + r2)` ở tham số 1
                {"jsonrpc": "2.0", "id": 5, "method": "textDocument/signatureHelp", "params": {
                    "textDocument": {"uri": uri},
                    "position": {"line": 13, "character": 22},
                }},
                # 6. Khai báo hàm `fn add(a: int, b: int)` -> không bật signatureHelp
                {"jsonrpc": "2.0", "id": 6, "method": "textDocument/signatureHelp", "params": {
                    "textDocument": {"uri": uri},
                    "position": {"line": 6, "character": 8},
                }},
                # 7. Đang gõ dở `let r3 = add(10, ` sau didChange
                {"jsonrpc": "2.0", "method": "textDocument/didChange", "params": {
                    "textDocument": {"uri": uri, "version": 2},
                    "contentChanges": [{"text": src_typing}],
                }},
                {"jsonrpc": "2.0", "id": 7, "method": "textDocument/signatureHelp", "params": {
                    "textDocument": {"uri": uri},
                    "position": {"line": 14, "character": 21},
                }},
                {"jsonrpc": "2.0", "id": 99, "method": "shutdown"},
                {"jsonrpc": "2.0", "method": "exit"},
            ])
            self.assertEqual(rc, 0)
            by_id = {m["id"]: m["result"] for m in out if "id" in m}

            # 1. add arg 0
            self.assertEqual(by_id[1]["activeParameter"], 0)
            self.assertIn("fn add(a: int, b: int) -> int", by_id[1]["signatures"][0]["label"])
            self.assertEqual(
                [p["label"] for p in by_id[1]["signatures"][0]["parameters"]],
                ["a: int", "b: int"],
            )
            # 2. Point.scale arg 1 (`bias: int`, không tính `self`)
            self.assertEqual(by_id[2]["activeParameter"], 1)
            self.assertIn("Point.scale", by_id[2]["signatures"][0]["label"])
            self.assertEqual(
                [p["label"] for p in by_id[2]["signatures"][0]["parameters"]],
                ["factor: int", "bias: int"],
            )
            # 3. outer add arg 1
            self.assertEqual(by_id[3]["activeParameter"], 1)
            self.assertIn("fn add(", by_id[3]["signatures"][0]["label"])
            # 4. struct literal comma ignored -> add arg 1
            self.assertEqual(by_id[4]["activeParameter"], 1)
            self.assertIn("fn add(", by_id[4]["signatures"][0]["label"])
            # 5. builtin println arg 1
            self.assertEqual(by_id[5]["activeParameter"], 1)
            self.assertIn("fn println(", by_id[5]["signatures"][0]["label"])
            # 6. declaration -> None
            self.assertIsNone(by_id[6])
            # 7. mid-typing -> cached_index vẫn trả add arg 1
            self.assertEqual(by_id[7]["activeParameter"], 1)
            self.assertIn("fn add(", by_id[7]["signatures"][0]["label"])

    def test_document_formatting(self):
        with tempfile.TemporaryDirectory() as td:
            fpath = os.path.join(td, "fmt.g")
            uri = glsp.path_to_uri(fpath)
            messy = (
                "\n\n"
                "struct   Point{x:int,y:int}\n"
                "\n\n\n"
                "fn  sum(p:*Point,  s:slice<u8>)->int{\n"
                "let a=-p.x+1  // giu   nguyen  comment\n"
                "if(a>0){\n"
                "return   a+p.y\n"
                "}else{\n"
                "return 0\n"
                "}\n"
                "}\n"
            )
            expected_4 = (
                "struct Point { x: int, y: int }\n"
                "\n"
                "fn sum(p: *Point, s: slice<u8>) -> int {\n"
                "    let a = -p.x + 1 // giu   nguyen  comment\n"
                "    if (a > 0) {\n"
                "        return a + p.y\n"
                "    } else {\n"
                "        return 0\n"
                "    }\n"
                "}\n"
            )
            rc, out = self._run_session([
                {"jsonrpc": "2.0", "method": "textDocument/didOpen", "params": {
                    "textDocument": {"uri": uri, "version": 1, "text": messy}
                }},
                {"jsonrpc": "2.0", "id": 1, "method": "textDocument/formatting", "params": {
                    "textDocument": {"uri": uri},
                    "options": {"tabSize": 4, "insertSpaces": True},
                }},
                {"jsonrpc": "2.0", "id": 2, "method": "textDocument/formatting", "params": {
                    "textDocument": {"uri": uri},
                    "options": {"tabSize": 2, "insertSpaces": False},
                }},
                {"jsonrpc": "2.0", "method": "textDocument/didChange", "params": {
                    "textDocument": {"uri": uri, "version": 2},
                    "contentChanges": [{"text": expected_4}],
                }},
                {"jsonrpc": "2.0", "id": 3, "method": "textDocument/formatting", "params": {
                    "textDocument": {"uri": uri},
                    "options": {"tabSize": 4, "insertSpaces": True},
                }},
                {"jsonrpc": "2.0", "id": 99, "method": "shutdown"},
                {"jsonrpc": "2.0", "method": "exit"},
            ])
            self.assertEqual(rc, 0)
            by_id = {m["id"]: m["result"] for m in out if "id" in m}

            # 1. Định dạng 4 spaces
            self.assertEqual(len(by_id[1]), 1)
            self.assertEqual(by_id[1][0]["newText"], expected_4)
            # 2. Định dạng bằng tab (`insertSpaces: False`)
            self.assertEqual(len(by_id[2]), 1)
            self.assertIn("\n\tlet a = -p.x + 1", by_id[2][0]["newText"])
            self.assertIn("\n\t\treturn a + p.y", by_id[2][0]["newText"])
            # 3. Đã chuẩn -> trả [] (idempotent)
            self.assertEqual(by_id[3], [])

    def test_semantic_tokens_full(self):
        with tempfile.TemporaryDirectory() as td:
            fpath = os.path.join(td, "sem.g")
            uri = glsp.path_to_uri(fpath)
            src = (
                "struct Point { x: int, y: int }\n"            # line 0
                "impl Point {\n"                               # line 1
                "    fn scale(self, factor: int) -> int {\n"   # line 2
                "        return self.x * factor\n"             # line 3
                "    }\n"                                      # line 4
                "}\n"                                          # line 5
                "enum Color { Red, Green }\n"                  # line 6
                "const LIMIT: int = 10\n"                      # line 7
                "fn main() -> int {\n"                         # line 8
                "    let mut acc = LIMIT\n"                    # line 9
                "    let pt = Point { x: 2, y: 3 }\n"          # line 10
                "    let c = Color::Red\n"                     # line 11
                "    if c == Color::Red {\n"                   # line 12
                "        acc = acc + pt.scale(pt.x)\n"         # line 13
                "    }\n"                                      # line 14
                '    println("v={}", acc)\n'                   # line 15
                "    return acc\n"                             # line 16
                "}\n"                                          # line 17
            )
            rc, out = self._run_session([
                {"jsonrpc": "2.0", "method": "textDocument/didOpen", "params": {
                    "textDocument": {"uri": uri, "version": 1, "text": src}
                }},
                {"jsonrpc": "2.0", "id": 1, "method": "textDocument/semanticTokens/full", "params": {
                    "textDocument": {"uri": uri},
                }},
                {"jsonrpc": "2.0", "id": 99, "method": "shutdown"},
                {"jsonrpc": "2.0", "method": "exit"},
            ])
            self.assertEqual(rc, 0)
            data = next(m["result"]["data"] for m in out if m.get("id") == 1)
            self.assertGreater(len(data), 0)
            self.assertEqual(len(data) % 5, 0)

            # Giải mã mảng delta 5 phần tử về (line, text) -> (tokenType, set(modifiers))
            lines = src.splitlines()
            decoded = {}
            cur_line, cur_col = 0, 0
            for k in range(0, len(data), 5):
                dl, dc, length, tidx, mbits = data[k:k + 5]
                cur_line += dl
                cur_col = (cur_col + dc) if dl == 0 else dc
                tok_txt = lines[cur_line][cur_col:cur_col + length]
                ttype = glsp.SEMANTIC_TOKEN_TYPES[tidx]
                mods = {
                    m for i_m, m in enumerate(glsp.SEMANTIC_TOKEN_MODIFIERS)
                    if mbits & (1 << i_m)
                }
                decoded[(cur_line, tok_txt)] = (ttype, mods)

            # Kiểm tra phân loại chính xác từng nhóm ngữ nghĩa
            self.assertEqual(decoded[(0, "Point")], ("struct", {"declaration"}))
            self.assertEqual(decoded[(0, "x")], ("property", {"declaration"}))
            self.assertEqual(decoded[(0, "int")], ("type", {"defaultLibrary"}))
            self.assertEqual(decoded[(2, "scale")], ("method", {"declaration"}))
            self.assertEqual(decoded[(2, "factor")], ("parameter", {"declaration"}))
            self.assertEqual(decoded[(3, "factor")], ("parameter", set()))
            self.assertEqual(decoded[(6, "Color")], ("enum", {"declaration"}))
            self.assertEqual(decoded[(6, "Red")], ("enumMember", {"declaration", "readonly"}))
            self.assertEqual(decoded[(7, "LIMIT")], ("variable", {"declaration", "readonly"}))
            self.assertEqual(decoded[(8, "main")], ("function", {"declaration"}))
            self.assertEqual(decoded[(9, "acc")], ("variable", {"declaration", "mutable"}))
            self.assertEqual(decoded[(9, "LIMIT")], ("variable", {"readonly"}))
            self.assertEqual(decoded[(10, "pt")], ("variable", {"declaration"}))
            self.assertEqual(decoded[(10, "Point")], ("struct", set()))
            self.assertEqual(decoded[(11, "Red")], ("enumMember", {"readonly"}))
            self.assertEqual(decoded[(13, "acc")], ("variable", {"mutable"}))
            self.assertEqual(decoded[(13, "scale")], ("method", set()))
            self.assertEqual(decoded[(13, "x")], ("property", set()))
            self.assertEqual(decoded[(15, "println")], ("function", {"defaultLibrary"}))

    def test_subprocess_stdio_end_to_end(self):
        glsp_py = os.path.join(ROOT, "tools", "glsp", "__main__.py")
        with tempfile.TemporaryDirectory() as td:
            uri = glsp.path_to_uri(os.path.join(td, "e2e.g"))
            payload = b"".join(_encode(m) for m in [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                {"jsonrpc": "2.0", "method": "textDocument/didOpen", "params": {
                    "textDocument": {
                        "uri": uri,
                        "version": 1,
                        "text": "fn main() -> int {\n    let x = 1\n    return 0\n}\n",
                    }
                }},
                {"jsonrpc": "2.0", "id": 2, "method": "shutdown"},
                {"jsonrpc": "2.0", "method": "exit"},
            ])
            proc = subprocess.run(
                [sys.executable, glsp_py],
                input=payload,
                capture_output=True,
                timeout=15,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", errors="replace"))
            msgs = _decode_all(proc.stdout)
            pub = next(m for m in msgs if m.get("method") == "textDocument/publishDiagnostics")
            self.assertEqual(pub["params"]["diagnostics"][0]["code"], "W0101")


if __name__ == "__main__":
    unittest.main()
