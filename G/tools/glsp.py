#!/usr/bin/env python3
"""
glsp — Language Server (LSP 3.17) cho ngôn ngữ G.

Chạy qua JSON-RPC 2.0 trên stdio, không phụ thuộc thư viện ngoài (chỉ dùng
Python stdlib + frontend/checker/memcheck của `compiler.driver`).

TÍNH NĂNG HỖ TRỢ
================
- `initialize` / `initialized` / `shutdown` / `exit`
- `textDocument/didOpen`, `didChange` (Full sync), `didSave`, `didClose`
- `textDocument/publishDiagnostics` (đầy đủ mã lỗi E/W, span phụ `relatedInformation`)
- `textDocument/codeAction` (trả về `quickfix` từ `FixIt`, vd đổi tên biến không dùng thành `_x`)
- `textDocument/hover` (hiển thị kiểu `GType` suy luận và chữ ký hàm/struct/enum/field/method)
- `textDocument/definition` (nhảy tới khai báo hàm, struct, field, method, enum, hằng, biến cục bộ, kể cả xuyên file `import`)

CÁCH DÙNG
=========
    python3 tools/glsp.py
    python3 tools/glsp.py --freestanding --target x86_64-elf
"""

import argparse
import dataclasses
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

from compiler import ast_nodes as A  # noqa: E402
from compiler import driver  # noqa: E402
from compiler.diag import Diagnostic, FixIt, Label, Span, _file_uri  # noqa: E402
from compiler.target import get as get_target  # noqa: E402


# ---------- URI & Range helpers ----------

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


def _remap_path(path: str, tmp_ap: str, real_path: str) -> str:
    if path and os.path.abspath(path) == tmp_ap:
        return real_path
    return path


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


def _is_ident_char(ch: str) -> bool:
    return ch.isalnum() or ch == "_"


def _word_at(text: str, line0: int, char0: int):
    """Trích định danh tại vị trí LSP (0-based).
    Trả về `(word, start_col_1based, end_col_1based, prefix_op)` hoặc `None`."""
    lines = text.splitlines()
    if not (0 <= line0 < len(lines)):
        return None
    line_txt = lines[line0]
    if not line_txt:
        return None
    idx = min(max(char0, 0), len(line_txt) - 1)
    if not _is_ident_char(line_txt[idx]):
        if char0 > 0 and char0 <= len(line_txt) and _is_ident_char(line_txt[char0 - 1]):
            idx = char0 - 1
        else:
            return None
    start = idx
    while start > 0 and _is_ident_char(line_txt[start - 1]):
        start -= 1
    end = idx + 1
    while end < len(line_txt) and _is_ident_char(line_txt[end]):
        end += 1
    word = line_txt[start:end]
    # Kiểm tra toán tử liền trước ('.' hoặc '::') để phân biệt field/method/enum
    prefix_op = ""
    j = start - 1
    while j >= 0 and line_txt[j] in " \t":
        j -= 1
    if j >= 0 and line_txt[j] == ".":
        prefix_op = "."
    elif j >= 1 and line_txt[j - 1:j + 1] == "::":
        prefix_op = "::"
    return word, start + 1, end + 1, prefix_op


def _fmt_type_node(t) -> str:
    if t is None:
        return "void"
    res = getattr(t, "resolved", None)
    if res is not None:
        return str(res)
    if getattr(t, "is_fn", False):
        ps = ", ".join(_fmt_type_node(p) for p in (t.fn_params or []))
        rt = _fmt_type_node(t.fn_ret)
        return f"fn({ps}) -> {rt}"
    if getattr(t, "slice_elem", None) is not None:
        pref = "mut " if getattr(t, "slice_mut", False) else ""
        return f"{pref}slice<{_fmt_type_node(t.slice_elem)}>"
    base = getattr(t, "name", "?")
    if getattr(t, "type_args", None):
        base += "<" + ", ".join(_fmt_type_node(a) for a in t.type_args) + ">"
    if getattr(t, "ptr", 0):
        base = ("*" * t.ptr) + base
    return base


def _fmt_fn_sig(fn: A.Function, recv: str = None) -> str:
    prefix = "extern fn" if fn.is_extern else ("comptime fn" if fn.is_comptime else "fn")
    tparams = f"<{', '.join(fn.type_params)}>" if fn.type_params else ""
    params = []
    for p in fn.params:
        mut_s = "mut " if p.mutable else ""
        params.append(f"{mut_s}{p.name}: {_fmt_type_node(p.type)}")
    ret_s = _fmt_type_node(fn.ret)
    name = f"{recv}.{fn.name}" if recv else fn.name
    return f"{prefix} {name}{tparams}({', '.join(params)}) -> {ret_s}"


# ---------- Symbol & Type Index (cho Hover & Go-to-Definition) ----------

class SymbolInfo:
    __slots__ = ("name", "kind", "hover", "file", "line", "col", "end_col")

    def __init__(self, name: str, kind: str, hover: str,
                 file: str, line: int, col: int, end_col: int = 0):
        self.name = name
        self.kind = kind
        self.hover = hover
        self.file = file
        self.line = line
        self.col = col
        self.end_col = end_col or (col + len(name) if col > 0 else 0)

    def to_lsp_location(self) -> dict:
        sp = Span(self.file, self.line, self.col, self.line, self.end_col)
        return {
            "uri": path_to_uri(self.file),
            "range": sp.to_lsp_range(),
        }


class FunctionScope:
    __slots__ = ("name", "file", "start_line", "end_line", "locals", "expr_hits", "field_hits")

    def __init__(self, name: str, file: str, start_line: int, end_line: int):
        self.name = name
        self.file = file
        self.start_line = start_line
        self.end_line = end_line
        self.locals = []      # list[SymbolInfo]
        self.expr_hits = []   # list[(line, col, name, gtype_str, kind)]
        self.field_hits = []  # list[(line, field_name, owner_struct, gtype_str)]


class DocumentIndex:
    """Chỉ mục ký hiệu và kiểu GType thu được từ AST đã qua `Checker`."""

    def __init__(self, real_path: str):
        self.real_path = real_path
        self.top_defs = {}      # name -> SymbolInfo
        self.fields = {}        # (struct_name, field_name) -> SymbolInfo
        self.methods = {}       # (struct_name, method_name) -> SymbolInfo
        self.enum_variants = {} # (enum_name, variant_name) -> SymbolInfo
        self.scopes = []        # list[FunctionScope] cho tệp hiện tại

    @classmethod
    def build(cls, prog: A.Program, tmp_ap: str, real_path: str) -> "DocumentIndex":
        idx = cls(real_path)
        real_ap = os.path.abspath(real_path) if real_path else ""

        def _f(item) -> str:
            return _remap_path(getattr(item, "src_file", "") or real_path, tmp_ap, real_path)

        # 1. Thu thập tất cả khai báo cấp cao (kể cả từ module import)
        for it in prog.items:
            fpath = _f(it)
            if isinstance(it, A.Function):
                idx.top_defs[it.name] = SymbolInfo(
                    it.name, "function", _fmt_fn_sig(it), fpath, it.line, it.col
                )
            elif isinstance(it, A.StructDef):
                f_strs = [f"{f.name}: {_fmt_type_node(f.type)}" for f in it.fields]
                tparams = f"<{', '.join(it.type_params)}>" if it.type_params else ""
                sig = f"struct {it.name}{tparams} {{ {', '.join(f_strs)} }}"
                idx.top_defs[it.name] = SymbolInfo(
                    it.name, "struct", sig, fpath, it.line, it.col
                )
                for f in it.fields:
                    ft = _fmt_type_node(f.type)
                    fline = f.type.line if (f.type and f.type.line) else it.line
                    fcol = f.type.col if (f.type and f.type.col) else it.col
                    idx.fields[(it.name, f.name)] = SymbolInfo(
                        f.name, "field", f"(field) {it.name}.{f.name}: {ft}",
                        fpath, fline, fcol
                    )
            elif isinstance(it, A.EnumDef):
                vs = [v[0] if isinstance(v, tuple) else str(v) for v in it.variants]
                sig = f"enum {it.name} {{ {', '.join(vs)} }}"
                idx.top_defs[it.name] = SymbolInfo(
                    it.name, "enum", sig, fpath, it.line, it.col
                )
                for v in it.variants:
                    vname = v[0] if isinstance(v, tuple) else str(v)
                    idx.enum_variants[(it.name, vname)] = SymbolInfo(
                        vname, "enum_variant", f"{it.name}::{vname}: {it.name}",
                        fpath, it.line, it.col
                    )
            elif isinstance(it, A.TraitDef):
                ms = [m.name for m in it.methods]
                sig = f"trait {it.name} {{ {', '.join(ms)} }}"
                idx.top_defs[it.name] = SymbolInfo(
                    it.name, "trait", sig, fpath, it.line, it.col
                )
            elif isinstance(it, A.GlobalVar):
                gt = (getattr(it, "var_type", None)
                      or (it.type.resolved if it.type and it.type.resolved else None)
                      or getattr(it.value, "gtype", None))
                tstr = str(gt) if gt is not None else _fmt_type_node(it.type)
                kw = "const" if it.is_const else ("let mut" if it.mutable else "let")
                idx.top_defs[it.name] = SymbolInfo(
                    it.name, "const" if it.is_const else "global",
                    f"{kw} {it.name}: {tstr}", fpath, it.line, it.col
                )
            elif isinstance(it, A.Impl):
                for m in it.methods:
                    sig = _fmt_fn_sig(m, recv=it.struct)
                    idx.methods[(it.struct, m.name)] = SymbolInfo(
                        m.name, "method", sig, fpath, m.line, m.col
                    )

        # 2. Lập chỉ mục phạm vi hàm & biến cục bộ + biểu thức cho tệp hiện tại
        def _max_line(node, cur_max: int) -> int:
            ln = getattr(node, "line", 0) or 0
            if ln > cur_max:
                cur_max = ln
            if isinstance(node, list):
                for x in node:
                    cur_max = _max_line(x, cur_max)
            elif isinstance(node, tuple):
                for x in node:
                    cur_max = _max_line(x, cur_max)
            elif dataclasses.is_dataclass(node):
                for f in dataclasses.fields(node):
                    if f.name in ("line", "col", "resolved", "gtype"):
                        continue
                    v = getattr(node, f.name)
                    if isinstance(v, (list, tuple)) or dataclasses.is_dataclass(v):
                        cur_max = _max_line(v, cur_max)
            return cur_max

        def _index_function(fn: A.Function, fpath: str):
            if os.path.abspath(fpath) != real_ap or fn.body is None:
                return
            end_ln = _max_line(fn.body, fn.line) + 1
            scope = FunctionScope(fn.name, fpath, fn.line, end_ln)

            for p in fn.params:
                pt = _fmt_type_node(p.type)
                mut_s = "mut " if p.mutable else ""
                pline = p.type.line if (p.type and p.type.line) else fn.line
                pcol = p.type.col if (p.type and p.type.col) else fn.col
                scope.locals.append(SymbolInfo(
                    p.name, "param", f"(param) {mut_s}{p.name}: {pt}",
                    fpath, pline, pcol
                ))

            def _walk_expr(e):
                if e is None:
                    return
                if isinstance(e, list):
                    for x in e:
                        _walk_expr(x)
                    return
                if isinstance(e, tuple):
                    for x in e:
                        _walk_expr(x)
                    return
                if not dataclasses.is_dataclass(e):
                    return

                gt = getattr(e, "gtype", None)
                gt_s = str(gt) if gt is not None else ""
                cname = type(e).__name__

                if cname == "Var":
                    scope.expr_hits.append((e.line, e.col, e.name, gt_s, "var"))
                elif cname in ("FieldAccess", "Field"):
                    obj = getattr(e, "base", None) or getattr(e, "obj", None) or getattr(e, "target", None)
                    fname = getattr(e, "field", None) or getattr(e, "name", "")
                    obj_gt = getattr(obj, "gtype", None)
                    owner = ""
                    if not owner and obj_gt is not None:
                        cur = obj_gt
                        while getattr(cur, "kind", "") == "ptr" and getattr(cur, "elem", None) is not None:
                            cur = cur.elem
                        owner = getattr(cur, "name", "")
                    scope.field_hits.append((e.line, fname, owner, gt_s))
                elif cname == "StructLit":
                    sname = getattr(e, "name", "")
                    if sname:
                        scope.expr_hits.append((e.line, e.col, sname, gt_s or sname, "struct"))
                elif cname == "MethodCall":
                    obj = getattr(e, "receiver", None) or getattr(e, "obj", None)
                    mname = getattr(e, "method", "")
                    obj_gt = getattr(obj, "gtype", None)
                    owner = getattr(e, "struct", "") or ""
                    if not owner and obj_gt is not None:
                        cur = obj_gt
                        while getattr(cur, "kind", "") == "ptr" and getattr(cur, "elem", None) is not None:
                            cur = cur.elem
                        owner = getattr(cur, "name", "")
                    scope.field_hits.append((e.line, mname, owner, gt_s))

                for f in dataclasses.fields(e):
                    if f.name in ("line", "col", "resolved", "gtype", "type"):
                        continue
                    v = getattr(e, f.name)
                    if isinstance(v, (list, tuple)) or dataclasses.is_dataclass(v):
                        _walk_expr(v)

            def _walk_stmts(stmts):
                if not stmts:
                    return
                for st in stmts:
                    if isinstance(st, A.Let):
                        gt = (getattr(st, "var_type", None)
                              or (st.type.resolved if st.type and st.type.resolved else None)
                              or getattr(st.value, "gtype", None))
                        tstr = str(gt) if gt is not None else _fmt_type_node(st.type)
                        kw = "const" if st.is_const else ("let mut" if st.mutable else "let")
                        scope.locals.append(SymbolInfo(
                            st.name, "var", f"{kw} {st.name}: {tstr}",
                            fpath, st.line, st.col
                        ))
                        _walk_expr(st.value)
                    elif isinstance(st, A.For):
                        scope.locals.append(SymbolInfo(
                            st.var, "var", f"let {st.var}: int",
                            fpath, st.line, st.col
                        ))
                        _walk_expr(st.start)
                        _walk_expr(st.end)
                        _walk_expr(st.step)
                        _walk_stmts(st.body)
                    elif isinstance(st, A.ForEach):
                        et = getattr(st, "elem_type", None)
                        tstr = str(et) if et is not None else "any"
                        kw = "for mut" if st.mutable else "for"
                        scope.locals.append(SymbolInfo(
                            st.var, "var", f"{kw} {st.var}: {tstr}",
                            fpath, st.line, st.col
                        ))
                        _walk_expr(st.iterable)
                        _walk_stmts(st.body)
                    elif isinstance(st, A.If):
                        _walk_expr(st.cond)
                        _walk_stmts(st.then)
                        _walk_stmts(st.els)
                    elif isinstance(st, A.While):
                        _walk_expr(st.cond)
                        _walk_stmts(st.body)
                    elif isinstance(st, A.Loop):
                        _walk_stmts(st.body)
                    elif isinstance(st, A.Block):
                        _walk_stmts(st.body)
                    elif isinstance(st, A.Match):
                        _walk_expr(st.subject)
                        for pats, body in st.arms:
                            _walk_expr(pats)
                            _walk_stmts(body)
                    elif isinstance(st, A.Defer):
                        _walk_stmts([st.stmt])
                    elif isinstance(st, A.Return):
                        _walk_expr(st.value)
                    elif isinstance(st, A.ExprStmt):
                        _walk_expr(st.expr)
                    elif isinstance(st, A.Assign):
                        _walk_expr(st.target)
                        _walk_expr(st.value)

            _walk_stmts(fn.body)
            idx.scopes.append(scope)

        for it in prog.items:
            fpath = _f(it)
            if isinstance(it, A.Function):
                _index_function(it, fpath)
            elif isinstance(it, A.Impl):
                for m in it.methods:
                    _index_function(m, fpath)

        return idx

    def _enclosing_scope(self, line1: int):
        best = None
        for sc in self.scopes:
            if sc.start_line <= line1 <= sc.end_line:
                if best is None or (sc.end_line - sc.start_line) < (best.end_line - best.start_line):
                    best = sc
        return best

    def _find_local(self, scope: FunctionScope, name: str, line1: int):
        cands = [s for s in scope.locals if s.name == name and s.line <= line1]
        if cands:
            return cands[-1]
        # Nếu con trỏ ở đúng dòng khai báo param/var
        for s in scope.locals:
            if s.name == name:
                return s
        return None

    def resolve_at(self, text: str, line0: int, char0: int):
        """Phân giải ký hiệu tại vị trí LSP (0-based).
        Trả về `(hover_text, SymbolInfo | None, word_lsp_range)` hoặc `None`."""
        w = _word_at(text, line0, char0)
        if w is None:
            return None
        word, scol, ecol, prefix_op = w
        line1 = line0 + 1
        word_range = {
            "start": {"line": line0, "character": scol - 1},
            "end": {"line": line0, "character": ecol - 1},
        }
        scope = self._enclosing_scope(line1)

        # 1. Truy cập field hoặc method sau dấu '.'
        if prefix_op == "." and scope is not None:
            for fline, fname, owner, gt_s in scope.field_hits:
                if fline == line1 and fname == word:
                    if (owner, fname) in self.methods:
                        sym = self.methods[(owner, fname)]
                        return sym.hover, sym, word_range
                    if (owner, fname) in self.fields:
                        sym = self.fields[(owner, fname)]
                        return sym.hover, sym, word_range
                    if gt_s:
                        lbl = f"{owner}.{fname}: {gt_s}" if owner else f".{fname}: {gt_s}"
                        return lbl, None, word_range

        # 2. Biến thể enum sau '::'
        if prefix_op == "::":
            for (ename, vname), sym in self.enum_variants.items():
                if vname == word:
                    return sym.hover, sym, word_range

        # 3. Biến cục bộ / tham số trong hàm hiện tại
        if scope is not None:
            loc = self._find_local(scope, word, line1)
            if loc is not None:
                return loc.hover, loc, word_range

        # 4. Khai báo cấp cao (hàm, struct, enum, trait, const/global)
        if word in self.top_defs:
            sym = self.top_defs[word]
            return sym.hover, sym, word_range

        # 5. Biểu thức đã được Checker suy luận kiểu tại đúng dòng
        if scope is not None:
            for eline, ecol_hit, ename, gt_s, _ in scope.expr_hits:
                if eline == line1 and ename == word and gt_s:
                    return f"{word}: {gt_s}", None, word_range

        return None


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


if __name__ == "__main__":
    sys.exit(main())
