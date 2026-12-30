"""Kiểm thử LSP server (`tools/glsp.py`): JSON-RPC framing,
publishDiagnostics, quickfix codeAction, hover (GType), definition (nội tệp &
xuyên tệp import), didChange/didClose và subprocess stdio."""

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

    def test_subprocess_stdio_end_to_end(self):
        glsp_py = os.path.join(ROOT, "tools", "glsp.py")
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
