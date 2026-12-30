#!/usr/bin/env python3
"""
glsp — Language Server (LSP 3.17) tối giản cho ngôn ngữ G.

Chạy qua JSON-RPC 2.0 trên stdio, không phụ thuộc thư viện ngoài (chỉ dùng
Python stdlib + `compiler.driver.collect_diagnostics()`).

TÍNH NĂNG HỖ TRỢ
================
- `initialize` / `initialized` / `shutdown` / `exit`
- `textDocument/didOpen`, `didChange` (Full sync), `didSave`, `didClose`
- `textDocument/publishDiagnostics` (đầy đủ mã lỗi E/W, span phụ `relatedInformation`)
- `textDocument/codeAction` (trả về `quickfix` từ `FixIt`, vd đổi tên biến không dùng thành `_x`)

CÁCH DÙNG
=========
    python3 tools/glsp.py
    python3 tools/glsp.py --freestanding --target x86_64-elf
"""

import argparse
import json
import os
import sys
import tempfile
import urllib.parse
import urllib.request

# Đảm bảo import được `compiler.*` dù chạy từ thư mục nào
_G_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _G_ROOT not in sys.path:
    sys.path.insert(0, _G_ROOT)

from compiler import driver  # noqa: E402
from compiler.diag import Diagnostic, FixIt, Label, Span, _file_uri  # noqa: E402
from compiler.target import get as get_target  # noqa: E402


# ---------- URI helpers ----------

def uri_to_path(uri: str) -> str:
    """Chuyển `file:///...` URI thành đường dẫn tuyệt đối trên hệ thống tệp."""
    if not uri:
        return ""
    parsed = urllib.parse.urlparse(uri)
    if parsed.scheme != "file":
        return uri
    path = urllib.request.url2pathname(parsed.path)
    if parsed.netloc and parsed.netloc != "localhost":
        path = f"//{parsed.netloc}{path}"
    return os.path.abspath(path)


def path_to_uri(path: str) -> str:
    return _file_uri(path)


def _ranges_overlap(r1: dict, r2: dict) -> bool:
    """Kiểm tra hai LSP Range (0-based) có giao nhau hay chạm nhau không."""
    s1 = (r1["start"]["line"], r1["start"]["character"])
    e1 = (r1["end"]["line"], r1["end"]["character"])
    s2 = (r2["start"]["line"], r2["start"]["character"])
    e2 = (r2["end"]["line"], r2["end"]["character"])
    return not (e1 < s2 or e2 < s1)


def _remap_span(span: Span, tmp_ap: str, real_path: str) -> Span:
    if span.file and os.path.abspath(span.file) == tmp_ap:
        return Span(real_path, span.line, span.col, span.end_line, span.end_col)
    return span


def _remap_diag(diag: Diagnostic, tmp_ap: str, real_path: str) -> Diagnostic:
    return Diagnostic(
        message=diag.message,
        primary=_remap_span(diag.primary, tmp_ap, real_path),
        phase=diag.phase,
        severity=diag.severity,
        code=diag.code,
        labels=[
            Label(_remap_span(lb.span, tmp_ap, real_path), lb.message, lb.primary)
            for lb in diag.labels
        ],
        notes=list(diag.notes),
        fixes=[
            FixIt(fx.title, _remap_span(fx.span, tmp_ap, real_path), fx.replacement)
            for fx in diag.fixes
        ],
    )


# ---------- JSON-RPC 2.0 framing ----------

def read_message(in_stream):
    """Đọc một thông điệp LSP JSON-RPC từ binary stream. Trả None khi EOF."""
    content_length = None
    while True:
        line = in_stream.readline()
        if not line:
            return None
        if line in (b"\r\n", b"\n"):
            break
        try:
            text = line.decode("ascii", errors="replace").strip()
        except Exception:
            continue
        if ":" in text:
            k, v = text.split(":", 1)
            if k.strip().lower() == "content-length":
                try:
                    content_length = int(v.strip())
                except ValueError:
                    return None
    if content_length is None or content_length < 0:
        return None
    body = in_stream.read(content_length)
    if not body or len(body) < content_length:
        return None
    return json.loads(body.decode("utf-8"))


def write_message(out_stream, payload: dict):
    """Ghi một thông điệp LSP JSON-RPC ra binary stream."""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
    out_stream.write(header)
    out_stream.write(body)
    out_stream.flush()


# ---------- LSP Server ----------

class GLSPServer:
    def __init__(self, in_stream=None, out_stream=None,
                 freestanding=False, target=None,
                 no_warnings=False, warnings_as_errors=False):
        self.in_stream = in_stream or sys.stdin.buffer
        self.out_stream = out_stream or sys.stdout.buffer
        self.freestanding = freestanding
        self.target = target
        self.no_warnings = no_warnings
        self.warnings_as_errors = warnings_as_errors

        self.documents = {}          # uri -> {"text": str, "version": int | None}
        self.cached_diags = {}       # uri -> list[Diagnostic]
        self.shutdown_requested = False
        self.running = True
        self.exit_code = 0

    def send(self, payload: dict):
        write_message(self.out_stream, payload)

    def send_response(self, req_id, result=None, error=None):
        msg = {"jsonrpc": "2.0", "id": req_id}
        if error is not None:
            msg["error"] = error
        else:
            msg["result"] = result
        self.send(msg)

    def send_notification(self, method: str, params: dict):
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    # --- Analysis ---

    def analyze_document(self, uri: str, text: str) -> list:
        """Chạy `driver.collect_diagnostics` trên nội dung buffer hiện tại (kể cả chưa lưu)."""
        real_path = uri_to_path(uri)
        parent_dir = os.path.dirname(real_path) if real_path else ""
        use_dir = parent_dir if (parent_dir and os.path.isdir(parent_dir)
                                 and os.access(parent_dir, os.W_OK)) else None
        tmp_path = None
        try:
            fd, tmp_path = tempfile.mkstemp(prefix=".glsp_tmp_", suffix=".g", dir=use_dir)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            tmp_ap = os.path.abspath(tmp_path)
            raw_diags, _ = driver.collect_diagnostics(
                tmp_path,
                freestanding=self.freestanding,
                target=self.target,
                no_warnings=self.no_warnings,
                warnings_as_errors=self.warnings_as_errors,
            )
            diags = [_remap_diag(d, tmp_ap, real_path) for d in raw_diags]
        except Exception as exc:
            diags = [
                Diagnostic(
                    message=f"lỗi nội bộ glsp: {exc}",
                    primary=Span(real_path, 1, 1),
                    phase="glsp",
                    severity="error",
                    code="E0500",
                )
            ]
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
        return diags

    def publish_for_uri(self, uri: str):
        doc = self.documents.get(uri)
        if doc is None:
            return
        real_path = uri_to_path(uri)
        real_ap = os.path.abspath(real_path) if real_path else ""
        diags = self.analyze_document(uri, doc["text"])

        # Giữ lại chẩn đoán thuộc chính tệp đang mở (hoặc không có đường dẫn cụ thể)
        doc_diags = [
            d for d in diags
            if not d.primary.file or os.path.abspath(d.primary.file) == real_ap
        ]
        self.cached_diags[uri] = doc_diags

        params = {
            "uri": uri,
            "diagnostics": [d.to_lsp() for d in doc_diags],
        }
        if doc.get("version") is not None:
            params["version"] = doc["version"]
        self.send_notification("textDocument/publishDiagnostics", params)

    # --- Handlers ---

    def handle_initialize(self, req_id, params):
        self.send_response(req_id, {
            "capabilities": {
                "textDocumentSync": {
                    "openClose": True,
                    "change": 1,  # Full
                    "save": {"includeText": True},
                },
                "codeActionProvider": {
                    "codeActionKinds": ["quickfix"],
                },
            },
            "serverInfo": {
                "name": "glsp",
                "version": driver.VERSION,
            },
        })

    def handle_shutdown(self, req_id):
        self.shutdown_requested = True
        self.send_response(req_id, None)

    def handle_exit(self):
        self.exit_code = 0 if self.shutdown_requested else 1
        self.running = False

    def handle_did_open(self, params):
        td = params.get("textDocument") or {}
        uri = td.get("uri")
        if not uri:
            return
        self.documents[uri] = {
            "text": td.get("text", ""),
            "version": td.get("version"),
        }
        self.publish_for_uri(uri)

    def handle_did_change(self, params):
        td = params.get("textDocument") or {}
        uri = td.get("uri")
        changes = params.get("contentChanges") or []
        if not uri or not changes:
            return
        # Full sync: lấy phần tử cuối chứa toàn bộ nội dung mới
        new_text = changes[-1].get("text")
        if new_text is None:
            return
        self.documents[uri] = {
            "text": new_text,
            "version": td.get("version"),
        }
        self.publish_for_uri(uri)

    def handle_did_save(self, params):
        td = params.get("textDocument") or {}
        uri = td.get("uri")
        if not uri:
            return
        if "text" in params and params["text"] is not None:
            entry = self.documents.setdefault(uri, {"text": "", "version": None})
            entry["text"] = params["text"]
        elif uri not in self.documents:
            path = uri_to_path(uri)
            if os.path.isfile(path):
                with open(path, encoding="utf-8") as f:
                    self.documents[uri] = {"text": f.read(), "version": None}
        self.publish_for_uri(uri)

    def handle_did_close(self, params):
        td = params.get("textDocument") or {}
        uri = td.get("uri")
        if not uri:
            return
        self.documents.pop(uri, None)
        self.cached_diags.pop(uri, None)
        self.send_notification("textDocument/publishDiagnostics", {
            "uri": uri,
            "diagnostics": [],
        })

    def handle_code_action(self, req_id, params):
        td = params.get("textDocument") or {}
        uri = td.get("uri", "")
        req_range = params.get("range")
        ctx = params.get("context") or {}
        only = ctx.get("only")

        if only and not any(k == "quickfix" or k.startswith("quickfix.") for k in only):
            self.send_response(req_id, [])
            return

        diags = self.cached_diags.get(uri, [])
        actions = []
        for d in diags:
            if not d.fixes:
                continue
            d_lsp = d.to_lsp()
            if req_range and not _ranges_overlap(d_lsp["range"], req_range):
                continue
            for fx in d.fixes:
                act = fx.to_lsp_action()
                act["diagnostics"] = [d_lsp]
                act["isPreferred"] = True
                actions.append(act)

        self.send_response(req_id, actions)

    def handle_message(self, msg: dict):
        method = msg.get("method")
        req_id = msg.get("id")
        params = msg.get("params") or {}

        if method == "initialize":
            self.handle_initialize(req_id, params)
        elif method == "initialized":
            return
        elif method == "shutdown":
            self.handle_shutdown(req_id)
        elif method == "exit":
            self.handle_exit()
        elif method == "textDocument/didOpen":
            self.handle_did_open(params)
        elif method == "textDocument/didChange":
            self.handle_did_change(params)
        elif method == "textDocument/didSave":
            self.handle_did_save(params)
        elif method == "textDocument/didClose":
            self.handle_did_close(params)
        elif method == "textDocument/codeAction":
            self.handle_code_action(req_id, params)
        elif req_id is not None:
            self.send_response(req_id, error={
                "code": -32601,
                "message": f"Method not found: {method}",
            })

    def serve_forever(self) -> int:
        while self.running:
            msg = read_message(self.in_stream)
            if msg is None:
                break
            self.handle_message(msg)
        return self.exit_code


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="glsp",
        description="Language Server (LSP 3.17) tối giản cho ngôn ngữ G",
    )
    ap.add_argument("--freestanding", action="store_true",
                    help="Kiểm tra ở chế độ freestanding (kernel/OS)")
    ap.add_argument("--target", metavar="TRIPLE", default=None,
                    help="Target triple (vd: x86_64-linux, i686-elf, wasm32)")
    ap.add_argument("--no-warnings", action="store_true",
                    help="Tắt toàn bộ cảnh báo")
    ap.add_argument("-W", "--warnings-as-errors", action="store_true",
                    help="Coi mọi cảnh báo là lỗi")
    ap.add_argument("--version", action="version", version=f"glsp {driver.VERSION}")
    args = ap.parse_args(argv)

    target = get_target(args.target) if args.target else None
    server = GLSPServer(
        freestanding=args.freestanding,
        target=target,
        no_warnings=args.no_warnings,
        warnings_as_errors=args.warnings_as_errors,
    )
    return server.serve_forever()


if __name__ == "__main__":
    sys.exit(main())
