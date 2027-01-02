"""LSP Server (`GLSPServer`) và điểm vào CLI (`main`) cho ngôn ngữ G."""

import argparse
import os
import sys
import tempfile

from compiler import driver
from compiler.diag import Diagnostic, Span
from compiler.lexer import KEYWORDS as _LEX_KEYWORDS
from compiler.target import get as get_target
from tools.gfmt import format_g_source

from .constants import SEMANTIC_TOKEN_MODIFIERS, SEMANTIC_TOKEN_TYPES
from .index import DocumentIndex
from .protocol import (
    _ranges_overlap,
    _remap_diag,
    read_message,
    uri_to_path,
    write_message,
)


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
        self.cached_index = {}       # uri -> DocumentIndex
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

    def analyze_document(self, uri: str, text: str):
        """Chạy `Checker` + `IRGen` + `memcheck` trên nội dung buffer hiện tại.
        Trả về `(diags: list[Diagnostic], index: DocumentIndex | None)`."""
        real_path = uri_to_path(uri)
        parent_dir = os.path.dirname(real_path) if real_path else ""
        use_dir = parent_dir if (parent_dir and os.path.isdir(parent_dir)
                                 and os.access(parent_dir, os.W_OK)) else None
        tmp_path = None
        diags = []
        index = None
        try:
            fd, tmp_path = tempfile.mkstemp(prefix=".glsp_tmp_", suffix=".g", dir=use_dir)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            tmp_ap = os.path.abspath(tmp_path)

            try:
                from compiler.irgen import IRGen, IRGenError
                from compiler import memcheck

                prog, ck, sources, main_ap, main_src = driver._run_checker(
                    tmp_path, freestanding=self.freestanding, target=self.target
                )
                index = DocumentIndex.build(prog, tmp_ap, real_path)
                try:
                    mod = IRGen(prog, module_name=os.path.basename(real_path or tmp_path),
                                enum_values=ck.enums, target=ck.target).generate()
                except IRGenError as e:
                    raise driver.GError(tmp_path, main_src, 0, 0, str(e), "hạ mã IR")
                memcheck.check_module(mod, ck)
                raw_diags = []
                driver._emit_warnings(
                    ck, sources, tmp_path, main_ap, main_src,
                    no_warnings=self.no_warnings,
                    warnings_as_errors=self.warnings_as_errors,
                    diag_sink=raw_diags,
                )
                diags = [_remap_diag(d, tmp_ap, real_path) for d in raw_diags]
            except driver.GError as e:
                raw = [e.diag] + [x.diag for x in getattr(e, "more", [])]
                diags = [_remap_diag(d, tmp_ap, real_path) for d in raw]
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
        return diags, index

    def publish_for_uri(self, uri: str):
        doc = self.documents.get(uri)
        if doc is None:
            return
        real_path = uri_to_path(uri)
        real_ap = os.path.abspath(real_path) if real_path else ""
        diags, index = self.analyze_document(uri, doc["text"])
        if index is not None:
            self.cached_index[uri] = index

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
                "hoverProvider": True,
                "definitionProvider": True,
                "completionProvider": {
                    "triggerCharacters": [".", ":"],
                },
                "documentSymbolProvider": True,
                "referencesProvider": True,
                "renameProvider": {"prepareProvider": True},
                "signatureHelpProvider": {
                    "triggerCharacters": ["(", ","],
                    "retriggerCharacters": [","],
                },
                "documentFormattingProvider": True,
                "inlayHintProvider": True,
                "workspaceSymbolProvider": True,
                "semanticTokensProvider": {
                    "legend": {
                        "tokenTypes": list(SEMANTIC_TOKEN_TYPES),
                        "tokenModifiers": list(SEMANTIC_TOKEN_MODIFIERS),
                    },
                    "full": True,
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
        self.cached_index.pop(uri, None)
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

    def handle_hover(self, req_id, params):
        td = params.get("textDocument") or {}
        uri = td.get("uri", "")
        pos = params.get("position") or {}
        doc = self.documents.get(uri)
        idx = self.cached_index.get(uri)
        if doc is None or idx is None:
            self.send_response(req_id, None)
            return
        res = idx.resolve_at(doc["text"], pos.get("line", 0), pos.get("character", 0))
        if res is None:
            self.send_response(req_id, None)
            return
        hover_text, _, word_range = res
        self.send_response(req_id, {
            "contents": {
                "kind": "markdown",
                "value": f"```g\n{hover_text}\n```",
            },
            "range": word_range,
        })

    def handle_definition(self, req_id, params):
        td = params.get("textDocument") or {}
        uri = td.get("uri", "")
        pos = params.get("position") or {}
        doc = self.documents.get(uri)
        idx = self.cached_index.get(uri)
        if doc is None or idx is None:
            self.send_response(req_id, None)
            return
        res = idx.resolve_at(doc["text"], pos.get("line", 0), pos.get("character", 0))
        if res is None or res[1] is None:
            self.send_response(req_id, None)
            return
        sym = res[1]
        self.send_response(req_id, sym.to_lsp_location())

    def handle_completion(self, req_id, params):
        td = params.get("textDocument") or {}
        uri = td.get("uri", "")
        pos = params.get("position") or {}
        doc = self.documents.get(uri)
        idx = self.cached_index.get(uri)
        if doc is None or idx is None:
            self.send_response(req_id, {"isIncomplete": False, "items": []})
            return
        items = idx.complete_at(doc["text"], pos.get("line", 0), pos.get("character", 0))
        self.send_response(req_id, {"isIncomplete": False, "items": items})

    def handle_document_symbol(self, req_id, params):
        td = params.get("textDocument") or {}
        uri = td.get("uri", "")
        idx = self.cached_index.get(uri)
        if idx is None:
            self.send_response(req_id, [])
            return
        self.send_response(req_id, idx.doc_symbols)

    def handle_references(self, req_id, params):
        td = params.get("textDocument") or {}
        uri = td.get("uri", "")
        pos = params.get("position") or {}
        ctx = params.get("context") or {}
        include_decl = bool(ctx.get("includeDeclaration", True))
        doc = self.documents.get(uri)
        idx = self.cached_index.get(uri)
        if doc is None or idx is None:
            self.send_response(req_id, [])
            return
        locs = idx.find_references(
            doc["text"],
            pos.get("line", 0),
            pos.get("character", 0),
            include_declaration=include_decl,
            open_docs=self.documents,
        )
        self.send_response(req_id, locs)

    def handle_prepare_rename(self, req_id, params):
        td = params.get("textDocument") or {}
        uri = td.get("uri", "")
        pos = params.get("position") or {}
        doc = self.documents.get(uri)
        idx = self.cached_index.get(uri)
        if doc is None or idx is None:
            self.send_response(req_id, None)
            return
        res = idx.resolve_at(doc["text"], pos.get("line", 0), pos.get("character", 0))
        if res is None or res[1] is None or res[1].name == "self":
            self.send_response(req_id, None)
            return
        _, sym, word_range = res
        self.send_response(req_id, {"range": word_range, "placeholder": sym.name})

    def handle_rename(self, req_id, params):
        td = params.get("textDocument") or {}
        uri = td.get("uri", "")
        pos = params.get("position") or {}
        new_name = (params.get("newName") or "").strip()
        if (not new_name or not new_name.isidentifier()
                or new_name in _LEX_KEYWORDS or new_name == "self"):
            self.send_response(req_id, error={
                "code": -32602,
                "message": f"Tên định danh không hợp lệ cho rename: '{new_name}'",
            })
            return
        doc = self.documents.get(uri)
        idx = self.cached_index.get(uri)
        if doc is None or idx is None:
            self.send_response(req_id, None)
            return
        res = idx.resolve_at(doc["text"], pos.get("line", 0), pos.get("character", 0))
        if res is None or res[1] is None or res[1].name == "self":
            self.send_response(req_id, None)
            return
        locs = idx.find_references(
            doc["text"],
            pos.get("line", 0),
            pos.get("character", 0),
            include_declaration=True,
            open_docs=self.documents,
        )
        if not locs:
            self.send_response(req_id, None)
            return
        changes = {}
        for loc in locs:
            changes.setdefault(loc["uri"], []).append({
                "range": loc["range"],
                "newText": new_name,
            })
        self.send_response(req_id, {"changes": changes})

    def handle_signature_help(self, req_id, params):
        td = params.get("textDocument") or {}
        uri = td.get("uri", "")
        pos = params.get("position") or {}
        doc = self.documents.get(uri)
        idx = self.cached_index.get(uri)
        if doc is None or idx is None:
            self.send_response(req_id, None)
            return
        res = idx.signature_help_at(doc["text"], pos.get("line", 0), pos.get("character", 0))
        self.send_response(req_id, res)

    def handle_formatting(self, req_id, params):
        td = params.get("textDocument") or {}
        uri = td.get("uri", "")
        opts = params.get("options") or {}
        doc = self.documents.get(uri)
        if doc is None:
            self.send_response(req_id, [])
            return
        text = doc["text"]
        tab_size = opts.get("tabSize", 4)
        insert_spaces = bool(opts.get("insertSpaces", True))
        formatted = format_g_source(text, tab_size=tab_size, insert_spaces=insert_spaces)
        if formatted == text:
            self.send_response(req_id, [])
            return
        raw_lines = text.splitlines(keepends=True)
        if not raw_lines:
            end_line, end_char = 0, 0
        elif text.endswith("\n"):
            end_line, end_char = len(raw_lines), 0
        else:
            end_line = len(raw_lines) - 1
            end_char = len(raw_lines[-1].rstrip("\r\n"))
        self.send_response(req_id, [{
            "range": {
                "start": {"line": 0, "character": 0},
                "end": {"line": end_line, "character": end_char},
            },
            "newText": formatted,
        }])

    def handle_semantic_tokens_full(self, req_id, params):
        td = params.get("textDocument") or {}
        uri = td.get("uri", "")
        doc = self.documents.get(uri)
        idx = self.cached_index.get(uri)
        if doc is None or idx is None:
            self.send_response(req_id, {"data": []})
            return
        data = idx.semantic_tokens_full(doc["text"])
        self.send_response(req_id, {"data": data})

    def handle_inlay_hint(self, req_id, params):
        uri = (params.get("textDocument") or {}).get("uri", "")
        doc = self.documents.get(uri)
        idx = self.cached_index.get(uri)
        if not doc or idx is None:
            self.send_response(req_id, [])
            return
        rng = params.get("range")
        self.send_response(req_id, idx.inlay_hints_for_range(doc["text"], rng))

    def handle_workspace_symbol(self, req_id, params):
        from .constants import (
            SYM_CONSTANT, SYM_ENUM, SYM_FUNCTION, SYM_INTERFACE,
            SYM_STRUCT, SYM_VARIABLE,
        )
        kind_map = {
            "function": SYM_FUNCTION,
            "struct": SYM_STRUCT,
            "enum": SYM_ENUM,
            "trait": SYM_INTERFACE,
            "const": SYM_CONSTANT,
            "var": SYM_VARIABLE,
            "type": SYM_STRUCT,
        }
        q = (params.get("query") or "").strip().lower()
        results = []
        seen = set()
        for uri in sorted(self.documents.keys()):
            idx = self.cached_index.get(uri)
            if idx is None:
                continue
            for name, sym in idx.top_defs.items():
                if q and q not in name.lower():
                    continue
                key = (sym.name, sym.kind, sym.file, sym.line, sym.col)
                if key in seen:
                    continue
                seen.add(key)
                item = {
                    "name": sym.name,
                    "kind": kind_map.get(sym.kind, SYM_VARIABLE),
                    "location": sym.to_lsp_location(),
                }
                if sym.owner:
                    item["containerName"] = sym.owner
                results.append(item)
        results.sort(key=lambda r: (r["name"].lower(), r["location"]["uri"], r["location"]["range"]["start"]["line"]))
        self.send_response(req_id, results)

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
        elif method == "textDocument/hover":
            self.handle_hover(req_id, params)
        elif method == "textDocument/definition":
            self.handle_definition(req_id, params)
        elif method == "textDocument/completion":
            self.handle_completion(req_id, params)
        elif method == "textDocument/documentSymbol":
            self.handle_document_symbol(req_id, params)
        elif method == "textDocument/references":
            self.handle_references(req_id, params)
        elif method == "textDocument/prepareRename":
            self.handle_prepare_rename(req_id, params)
        elif method == "textDocument/rename":
            self.handle_rename(req_id, params)
        elif method == "textDocument/signatureHelp":
            self.handle_signature_help(req_id, params)
        elif method == "textDocument/formatting":
            self.handle_formatting(req_id, params)
        elif method == "textDocument/semanticTokens/full":
            self.handle_semantic_tokens_full(req_id, params)
        elif method == "textDocument/inlayHint":
            self.handle_inlay_hint(req_id, params)
        elif method == "workspace/symbol":
            self.handle_workspace_symbol(req_id, params)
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
        description="Language Server (LSP 3.17) cho ngôn ngữ G",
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
