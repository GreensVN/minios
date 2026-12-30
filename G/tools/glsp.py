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
- `textDocument/completion` (gợi ý biến, tham số, hàm, struct/enum/const, từ khóa, field/method sau `.` và variant sau `::`)
- `textDocument/documentSymbol` (cây outline phân cấp hàm, struct/field, impl/method, enum/variant, trait, const/global)
- `textDocument/references` (tìm mọi vị trí tham chiếu biến cục bộ, hàm, struct/field, method, enum/variant, kể cả xuyên `import`)
- `textDocument/prepareRename` & `textDocument/rename` (đổi tên ký hiệu an toàn trả về `WorkspaceEdit`, tự kiểm tra định danh & từ khóa)
- `textDocument/signatureHelp` (gợi ý chữ ký & tham số hiện tại khi gõ `(` hoặc `,`, hỗ trợ hàm, method và builtin)
- `textDocument/formatting` (định dạng mã nguồn G chuẩn hóa thụt lề, khoảng trắng toán tử, bảo toàn comment và bất biến)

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
from compiler.lexer import (
    KEYWORDS as _LEX_KEYWORDS,
    MULTI_OPS as _MULTI_OPS,
    SINGLE_OPS as _SINGLE_OPS,
    THREE_OPS as _THREE_OPS,
    LexError,
    Lexer,
)  # noqa: E402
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


# ---------- LSP Kind constants & helpers ----------

# LSP 3.17 CompletionItemKind
COMP_METHOD = 2
COMP_FUNCTION = 3
COMP_FIELD = 5
COMP_VARIABLE = 6
COMP_INTERFACE = 8
COMP_ENUM = 13
COMP_KEYWORD = 14
COMP_ENUM_MEMBER = 20
COMP_CONSTANT = 21
COMP_STRUCT = 22

# LSP 3.17 SymbolKind
SYM_NAMESPACE = 3
SYM_METHOD = 6
SYM_FIELD = 8
SYM_ENUM = 10
SYM_INTERFACE = 11
SYM_FUNCTION = 12
SYM_VARIABLE = 13
SYM_CONSTANT = 14
SYM_ENUM_MEMBER = 22
SYM_STRUCT = 23

_G_KEYWORDS = (
    "fn", "let", "mut", "const", "struct", "enum", "impl", "trait",
    "if", "else", "while", "for", "in", "loop", "match", "return",
    "defer", "import", "extern", "comptime", "true", "false", "null",
    "alloc", "free", "realloc", "sizeof",
)


def _strip_type_name(tstr: str) -> str:
    """Rút gọn tên kiểu cơ sở (bỏ `*`, `mut `, và đối số generic `<...>`)."""
    s = (tstr or "").strip()
    while s.startswith("*"):
        s = s[1:].strip()
    if s.startswith("mut "):
        s = s[4:].strip()
    if "<" in s and not s.startswith("slice<"):
        s = s.split("<", 1)[0].strip()
    return s


def _pos_lt(a: dict, b: dict) -> bool:
    return (a["line"], a["character"]) < (b["line"], b["character"])


def _union_range(r1: dict, r2: dict) -> dict:
    start = r1["start"] if _pos_lt(r1["start"], r2["start"]) else r2["start"]
    end = r2["end"] if _pos_lt(r1["end"], r2["end"]) else r1["end"]
    return {"start": dict(start), "end": dict(end)}


def _line_range(start_line1: int, start_col1: int, end_line1: int, end_col1: int) -> dict:
    sl = max(0, (start_line1 or 1) - 1)
    sc = max(0, (start_col1 or 1) - 1)
    el = max(sl, (end_line1 or start_line1 or 1) - 1)
    ec = max(0, (end_col1 or 1) - 1)
    if el == sl and ec < sc:
        ec = sc
    return {
        "start": {"line": sl, "character": sc},
        "end": {"line": el, "character": ec},
    }


def _extract_receiver_chain(before_dot: str) -> list:
    """Trích chuỗi biểu thức receiver trước dấu `.` thành danh sách segment.
    Ví dụ: `let x = pt` -> `['pt']`; `a.b().c` -> `['a', 'b', 'c']`."""
    s = before_dot.rstrip()
    if not s:
        return []
    segments = []
    i = len(s) - 1
    while i >= 0:
        # Bỏ qua lời gọi hàm `(...)` nếu có ở cuối segment
        if s[i] == ")":
            depth = 1
            i -= 1
            while i >= 0 and depth > 0:
                if s[i] == ")":
                    depth += 1
                elif s[i] == "(":
                    depth -= 1
                i -= 1
            while i >= 0 and s[i] in " \t":
                i -= 1
        end = i + 1
        while i >= 0 and _is_ident_char(s[i]):
            i -= 1
        seg = s[i + 1:end]
        if not seg:
            break
        segments.append(seg)
        while i >= 0 and s[i] in " \t":
            i -= 1
        if i >= 0 and s[i] == "." and not (i > 0 and s[i - 1] == "."):
            i -= 1
            while i >= 0 and s[i] in " \t":
                i -= 1
            continue
        break
    segments.reverse()
    return segments


# ---------- Symbol & Type Index (Hover, Definition, Completion, DocumentSymbol) ----------

class SymbolInfo:
    __slots__ = ("name", "kind", "hover", "file", "line", "col", "end_col", "gtype", "owner")

    def __init__(self, name: str, kind: str, hover: str,
                 file: str, line: int, col: int, end_col: int = 0,
                 gtype: str = "", owner: str = ""):
        self.name = name
        self.kind = kind
        self.hover = hover
        self.file = file
        self.line = line
        self.col = col
        self.end_col = end_col or (col + len(name) if col > 0 else 0)
        self.gtype = gtype
        self.owner = owner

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



class SignatureRecord:
    """Thông tin chữ ký hàm/method phục vụ `textDocument/signatureHelp`."""
    __slots__ = ("label", "params")

    def __init__(self, label: str, params: list):
        self.label = label
        self.params = params


_BUILTIN_SIGS = {
    "print": SignatureRecord("fn print(fmt: str, ...args) -> void", ["fmt: str", "...args"]),
    "println": SignatureRecord("fn println(fmt: str, ...args) -> void", ["fmt: str", "...args"]),
    "alloc": SignatureRecord("fn alloc(size: int) -> *u8", ["size: int"]),
    "realloc": SignatureRecord("fn realloc(ptr: *u8, size: int) -> *u8", ["ptr: *u8", "size: int"]),
    "free": SignatureRecord("fn free(ptr: *u8) -> void", ["ptr: *u8"]),
    "sizeof": SignatureRecord("fn sizeof(T) -> int", ["T"]),
    "alignof": SignatureRecord("fn alignof(T) -> int", ["T"]),
}


class DocumentIndex:
    """Chỉ mục ký hiệu và kiểu GType thu được từ AST đã qua `Checker`."""

    def __init__(self, real_path: str):
        self.real_path = real_path
        self.top_defs = {}       # name -> SymbolInfo
        self.fields = {}         # (struct_name, field_name) -> SymbolInfo
        self.methods = {}        # (struct_name, method_name) -> SymbolInfo
        self.enum_variants = {}  # (enum_name, variant_name) -> SymbolInfo
        self.struct_fields = {}  # struct_name -> list[SymbolInfo]
        self.struct_methods = {} # struct_name -> list[SymbolInfo]
        self.enum_map = {}       # enum_name -> list[SymbolInfo]
        self.scopes = []         # list[FunctionScope] cho tệp hiện tại
        self.doc_symbols = []    # list[dict] LSP DocumentSymbol cho tệp hiện tại
        self.fn_sigs = {}        # name -> SignatureRecord
        self.method_sigs = {}    # (struct_name, method_name) -> SignatureRecord

    @classmethod
    def build(cls, prog: A.Program, tmp_ap: str, real_path: str) -> "DocumentIndex":
        idx = cls(real_path)
        real_ap = os.path.abspath(real_path) if real_path else ""

        def _f(item) -> str:
            return _remap_path(getattr(item, "src_file", "") or real_path, tmp_ap, real_path)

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

        def _sel_range(line1: int, col1: int, name: str) -> dict:
            c1 = col1 or 1
            return _line_range(line1 or 1, c1, line1 or 1, c1 + max(len(name), 1))

        # 1. Thu thập tất cả khai báo cấp cao (kể cả từ module import) & dựng DocumentSymbol
        for it in prog.items:
            fpath = _f(it)
            in_cur = bool(real_ap and os.path.abspath(fpath) == real_ap)

            if isinstance(it, A.Function):
                sig = _fmt_fn_sig(it)
                ret_t = _fmt_type_node(it.ret)
                idx.top_defs[it.name] = SymbolInfo(
                    it.name, "function", sig, fpath, it.line, it.col, gtype=ret_t
                )
                fn_params = [
                    f"{'mut ' if p.mutable else ''}{p.name}: {_fmt_type_node(p.type)}"
                    for p in it.params
                ]
                idx.fn_sigs[it.name] = SignatureRecord(sig, fn_params)
                if in_cur:
                    end_ln = _max_line(it.body, it.line) + 1 if it.body is not None else it.line
                    sel = _sel_range(it.line, it.col, it.name)
                    rng = _union_range(sel, _line_range(it.line, it.col, end_ln, 1))
                    idx.doc_symbols.append({
                        "name": it.name,
                        "detail": sig,
                        "kind": SYM_FUNCTION,
                        "range": rng,
                        "selectionRange": sel,
                    })
            elif isinstance(it, A.StructDef):
                f_strs = [f"{f.name}: {_fmt_type_node(f.type)}" for f in it.fields]
                tparams = f"<{', '.join(it.type_params)}>" if it.type_params else ""
                sig = f"struct {it.name}{tparams} {{ {', '.join(f_strs)} }}"
                idx.top_defs[it.name] = SymbolInfo(
                    it.name, "struct", sig, fpath, it.line, it.col, gtype=it.name
                )
                f_list = idx.struct_fields.setdefault(it.name, [])
                child_syms = []
                for f in it.fields:
                    ft = _fmt_type_node(f.type)
                    fline = f.type.line if (f.type and f.type.line) else it.line
                    fcol = f.type.col if (f.type and f.type.col) else it.col
                    fsym = SymbolInfo(
                        f.name, "field", f"(field) {it.name}.{f.name}: {ft}",
                        fpath, fline, fcol, gtype=ft, owner=it.name
                    )
                    idx.fields[(it.name, f.name)] = fsym
                    f_list.append(fsym)
                    if in_cur:
                        fsel = _sel_range(fline, fcol, f.name)
                        child_syms.append({
                            "name": f.name,
                            "detail": ft,
                            "kind": SYM_FIELD,
                            "range": fsel,
                            "selectionRange": fsel,
                        })
                if in_cur:
                    sel = _sel_range(it.line, it.col, it.name)
                    rng = sel
                    for ch in child_syms:
                        rng = _union_range(rng, ch["range"])
                    ds = {
                        "name": it.name,
                        "detail": sig,
                        "kind": SYM_STRUCT,
                        "range": rng,
                        "selectionRange": sel,
                    }
                    if child_syms:
                        ds["children"] = child_syms
                    idx.doc_symbols.append(ds)
            elif isinstance(it, A.EnumDef):
                vs = [v[0] if isinstance(v, tuple) else str(v) for v in it.variants]
                sig = f"enum {it.name} {{ {', '.join(vs)} }}"
                idx.top_defs[it.name] = SymbolInfo(
                    it.name, "enum", sig, fpath, it.line, it.col, gtype=it.name
                )
                v_list = idx.enum_map.setdefault(it.name, [])
                child_syms = []
                for v in it.variants:
                    vname = v[0] if isinstance(v, tuple) else str(v)
                    vsym = SymbolInfo(
                        vname, "enum_variant", f"{it.name}::{vname}: {it.name}",
                        fpath, it.line, it.col, gtype=it.name, owner=it.name
                    )
                    idx.enum_variants[(it.name, vname)] = vsym
                    v_list.append(vsym)
                    if in_cur:
                        vsel = _sel_range(it.line, it.col, vname)
                        child_syms.append({
                            "name": vname,
                            "detail": it.name,
                            "kind": SYM_ENUM_MEMBER,
                            "range": vsel,
                            "selectionRange": vsel,
                        })
                if in_cur:
                    sel = _sel_range(it.line, it.col, it.name)
                    rng = sel
                    for ch in child_syms:
                        rng = _union_range(rng, ch["range"])
                    ds = {
                        "name": it.name,
                        "detail": sig,
                        "kind": SYM_ENUM,
                        "range": rng,
                        "selectionRange": sel,
                    }
                    if child_syms:
                        ds["children"] = child_syms
                    idx.doc_symbols.append(ds)
            elif isinstance(it, A.TraitDef):
                ms = [m.name for m in it.methods]
                sig = f"trait {it.name} {{ {', '.join(ms)} }}"
                idx.top_defs[it.name] = SymbolInfo(
                    it.name, "trait", sig, fpath, it.line, it.col, gtype=it.name
                )
                if in_cur:
                    sel = _sel_range(it.line, it.col, it.name)
                    child_syms = []
                    for m in it.methods:
                        msel = _sel_range(m.line or it.line, m.col or it.col, m.name)
                        child_syms.append({
                            "name": m.name,
                            "detail": _fmt_fn_sig(m),
                            "kind": SYM_METHOD,
                            "range": msel,
                            "selectionRange": msel,
                        })
                    rng = sel
                    for ch in child_syms:
                        rng = _union_range(rng, ch["range"])
                    ds = {
                        "name": it.name,
                        "detail": sig,
                        "kind": SYM_INTERFACE,
                        "range": rng,
                        "selectionRange": sel,
                    }
                    if child_syms:
                        ds["children"] = child_syms
                    idx.doc_symbols.append(ds)
            elif isinstance(it, A.GlobalVar):
                gt = (getattr(it, "var_type", None)
                      or (it.type.resolved if it.type and it.type.resolved else None)
                      or getattr(it.value, "gtype", None))
                tstr = str(gt) if gt is not None else _fmt_type_node(it.type)
                kw = "const" if it.is_const else ("let mut" if it.mutable else "let")
                idx.top_defs[it.name] = SymbolInfo(
                    it.name, "const" if it.is_const else "global",
                    f"{kw} {it.name}: {tstr}", fpath, it.line, it.col, gtype=tstr
                )
                if in_cur:
                    sel = _sel_range(it.line, it.col, it.name)
                    idx.doc_symbols.append({
                        "name": it.name,
                        "detail": tstr,
                        "kind": SYM_CONSTANT if it.is_const else SYM_VARIABLE,
                        "range": sel,
                        "selectionRange": sel,
                    })
            elif isinstance(it, A.Impl):
                m_list = idx.struct_methods.setdefault(it.struct, [])
                child_syms = []
                for m in it.methods:
                    sig = _fmt_fn_sig(m, recv=it.struct)
                    ret_t = _fmt_type_node(m.ret)
                    msym = SymbolInfo(
                        m.name, "method", sig, fpath, m.line, m.col, gtype=ret_t, owner=it.struct
                    )
                    idx.methods[(it.struct, m.name)] = msym
                    m_list.append(msym)
                    call_params = [
                        f"{'mut ' if p.mutable else ''}{p.name}: {_fmt_type_node(p.type)}"
                        for p in m.params if p.name != "self"
                    ]
                    idx.method_sigs[(it.struct, m.name)] = SignatureRecord(sig, call_params)
                    if in_cur:
                        mend_ln = _max_line(m.body, m.line) + 1 if m.body is not None else m.line
                        msel = _sel_range(m.line, m.col, m.name)
                        mrng = _union_range(msel, _line_range(m.line, m.col, mend_ln, 1))
                        child_syms.append({
                            "name": m.name,
                            "detail": sig,
                            "kind": SYM_METHOD,
                            "range": mrng,
                            "selectionRange": msel,
                        })
                if in_cur:
                    trait_name = getattr(it, "trait", None)
                    impl_label = f"impl {trait_name} for {it.struct}" if trait_name else f"impl {it.struct}"
                    sel = _sel_range(it.line, it.col, it.struct)
                    rng = sel
                    for ch in child_syms:
                        rng = _union_range(rng, ch["range"])
                    ds = {
                        "name": impl_label,
                        "kind": SYM_NAMESPACE,
                        "range": rng,
                        "selectionRange": sel,
                    }
                    if child_syms:
                        ds["children"] = child_syms
                    idx.doc_symbols.append(ds)

        # 2. Lập chỉ mục phạm vi hàm & biến cục bộ + biểu thức cho tệp hiện tại
        def _index_function(fn: A.Function, fpath: str, recv_struct: str = None):
            if os.path.abspath(fpath) != real_ap or fn.body is None:
                return
            end_ln = _max_line(fn.body, fn.line) + 1
            scope = FunctionScope(fn.name, fpath, fn.line, end_ln)

            for p in fn.params:
                pt = _fmt_type_node(p.type)
                if p.name == "self" and recv_struct and pt in ("void", "?", ""):
                    pt = recv_struct
                mut_s = "mut " if p.mutable else ""
                pline = p.type.line if (p.type and p.type.line) else fn.line
                pcol = p.type.col if (p.type and p.type.col) else fn.col
                scope.locals.append(SymbolInfo(
                    p.name, "param", f"(param) {mut_s}{p.name}: {pt}",
                    fpath, pline, pcol, gtype=pt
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
                            fpath, st.line, st.col, gtype=tstr
                        ))
                        _walk_expr(st.value)
                    elif isinstance(st, A.For):
                        scope.locals.append(SymbolInfo(
                            st.var, "var", f"let {st.var}: int",
                            fpath, st.line, st.col, gtype="int"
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
                            fpath, st.line, st.col, gtype=tstr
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
                    _index_function(m, fpath, recv_struct=it.struct)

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

    def _resolve_chain_type(self, segments: list, scope, line1: int) -> str:
        """Suy luận tên kiểu cơ sở của chuỗi receiver (vd `['pt']`, `['box', 'origin']`)."""
        if not segments:
            return ""
        head = segments[0]
        cur_type = ""
        if scope is not None:
            loc = self._find_local(scope, head, line1)
            if loc is not None and loc.gtype:
                cur_type = loc.gtype
        if not cur_type and head in self.top_defs:
            cur_type = self.top_defs[head].gtype
        if not cur_type and scope is not None:
            for _, _, ename, gt_s, _ in scope.expr_hits:
                if ename == head and gt_s:
                    cur_type = gt_s
                    break
        cur_type = _strip_type_name(cur_type)
        for seg in segments[1:]:
            if not cur_type:
                return ""
            if (cur_type, seg) in self.fields:
                cur_type = _strip_type_name(self.fields[(cur_type, seg)].gtype)
            elif (cur_type, seg) in self.methods:
                cur_type = _strip_type_name(self.methods[(cur_type, seg)].gtype)
            else:
                return ""
        return cur_type

    def complete_at(self, text: str, line0: int, char0: int) -> list:
        """Tạo danh sách `CompletionItem` tại vị trí LSP (0-based)."""
        lines = text.splitlines()
        if not (0 <= line0 < len(lines)):
            return []
        line_txt = lines[line0]
        col = min(max(char0, 0), len(line_txt))
        before = line_txt[:col]

        # Tách phần tiền tố định danh đang gõ dở
        p_start = col
        while p_start > 0 and _is_ident_char(before[p_start - 1]):
            p_start -= 1
        prefix = before[p_start:col]
        prefix_lo = prefix.lower()

        def _match(name: str) -> bool:
            return not prefix_lo or name.lower().startswith(prefix_lo)

        # Kiểm tra toán tử trước tiền tố (`.` hoặc `::`)
        j = p_start - 1
        while j >= 0 and before[j] in " \t":
            j -= 1

        line1 = line0 + 1
        scope = self._enclosing_scope(line1)
        # Khi người dùng thêm dòng mới ngay trong hàm ở bản chưa parse được,
        # nới lỏng biên tìm scope gần nhất ngay trên dòng con trỏ.
        if scope is None and self.scopes:
            above = [sc for sc in self.scopes if sc.start_line <= line1]
            if above:
                scope = max(above, key=lambda sc: sc.start_line)

        # 1. Hoàn thiện biến thể enum sau `::`
        if j >= 1 and before[j - 1:j + 1] == "::":
            k = j - 2
            while k >= 0 and before[k] in " \t":
                k -= 1
            e_end = k + 1
            while k >= 0 and _is_ident_char(before[k]):
                k -= 1
            ename = before[k + 1:e_end]
            items = []
            for sym in self.enum_map.get(ename, []):
                if _match(sym.name):
                    items.append({
                        "label": sym.name,
                        "kind": COMP_ENUM_MEMBER,
                        "detail": sym.hover,
                        "sortText": f"0_{sym.name}",
                    })
            return items

        # 2. Hoàn thiện field & method sau `.`
        if j >= 0 and before[j] == "." and not (j > 0 and before[j - 1] == "."):
            segments = _extract_receiver_chain(before[:j])
            owner = self._resolve_chain_type(segments, scope, line1)
            items = []
            seen = set()
            if owner:
                for fsym in self.struct_fields.get(owner, []):
                    if fsym.name not in seen and _match(fsym.name):
                        seen.add(fsym.name)
                        items.append({
                            "label": fsym.name,
                            "kind": COMP_FIELD,
                            "detail": fsym.hover,
                            "sortText": f"0_{fsym.name}",
                        })
                for msym in self.struct_methods.get(owner, []):
                    if msym.name not in seen and _match(msym.name):
                        seen.add(msym.name)
                        items.append({
                            "label": msym.name,
                            "kind": COMP_METHOD,
                            "detail": msym.hover,
                            "sortText": f"1_{msym.name}",
                        })
                # Thuộc tính tích hợp của str / slice<T>
                if owner == "str" or owner.startswith("slice<"):
                    for prop, ptype in (("len", "int"), ("ptr", "*u8" if owner == "str" else "ptr")):
                        if prop not in seen and _match(prop):
                            seen.add(prop)
                            items.append({
                                "label": prop,
                                "kind": COMP_FIELD,
                                "detail": f"(field) {owner}.{prop}: {ptype}",
                                "sortText": f"0_{prop}",
                            })
            return items

        # 3. Hoàn thiện định danh chung: biến cục bộ/tham số, khai báo cấp cao, từ khóa
        items = []
        seen = set()

        if scope is not None:
            # Ưu tiên bản khai báo gần nhất nếu trùng tên
            local_map = {}
            for loc in scope.locals:
                if loc.line <= line1 or loc.kind == "param":
                    local_map[loc.name] = loc
            for name, loc in local_map.items():
                if name not in seen and _match(name):
                    seen.add(name)
                    items.append({
                        "label": name,
                        "kind": COMP_VARIABLE,
                        "detail": loc.hover,
                        "sortText": f"0_{name}",
                    })

        kind_map = {
            "function": COMP_FUNCTION,
            "struct": COMP_STRUCT,
            "enum": COMP_ENUM,
            "trait": COMP_INTERFACE,
            "const": COMP_CONSTANT,
            "global": COMP_VARIABLE,
        }
        for name, sym in self.top_defs.items():
            if name not in seen and _match(name):
                seen.add(name)
                items.append({
                    "label": name,
                    "kind": kind_map.get(sym.kind, COMP_VARIABLE),
                    "detail": sym.hover,
                    "sortText": f"1_{name}",
                })

        for kw in _G_KEYWORDS:
            if kw not in seen and _match(kw):
                seen.add(kw)
                items.append({
                    "label": kw,
                    "kind": COMP_KEYWORD,
                    "detail": "keyword",
                    "sortText": f"2_{kw}",
                })

        items.sort(key=lambda it: it["sortText"])
        return items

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


    @staticmethod
    def _tokenize_safe(src_text: str) -> list:
        try:
            return [t for t in Lexer(src_text).tokenize() if t.kind != "eof"]
        except LexError:
            return []

    @staticmethod
    def _tok_loc(fpath: str, tok) -> dict:
        line0 = max(0, tok.line - 1)
        col0 = max(0, tok.col - 1)
        return {
            "uri": path_to_uri(fpath),
            "range": {
                "start": {"line": line0, "character": col0},
                "end": {"line": line0, "character": col0 + len(tok.value)},
            },
        }

    def find_references(self, text: str, line0: int, char0: int,
                        include_declaration: bool = True,
                        open_docs: dict = None) -> list:
        """Tìm tất cả vị trí tham chiếu của ký hiệu tại `(line0, char0)`."""
        res = self.resolve_at(text, line0, char0)
        if res is None or res[1] is None:
            return []
        sym = res[1]
        real_ap = os.path.abspath(self.real_path) if self.real_path else ""
        sym_ap = os.path.abspath(sym.file) if sym.file else real_ap
        open_docs = open_docs or {}

        def _read_text(fpath: str) -> str:
            fap = os.path.abspath(fpath) if fpath else ""
            if fap == real_ap:
                return text
            furi = path_to_uri(fpath)
            if furi in open_docs:
                return open_docs[furi]["text"]
            if fpath and os.path.isfile(fpath):
                try:
                    with open(fpath, encoding="utf-8") as f:
                        return f.read()
                except OSError:
                    return ""
            return ""

        def _prev_sig(toks, idx):
            k = idx - 1
            while k >= 0 and toks[k].kind == "op" and toks[k].value == ";":
                k -= 1
            return toks[k] if k >= 0 else None

        def _next_sig(toks, idx):
            k = idx + 1
            while k < len(toks) and toks[k].kind == "op" and toks[k].value == ";":
                k += 1
            return toks[k] if k < len(toks) else None

        def _is_decl_tok(toks, idx, fpath: str) -> bool:
            tok = toks[idx]
            if (os.path.abspath(fpath) if fpath else "") != sym_ap:
                return False
            if tok.line != sym.line:
                return False
            prev = _prev_sig(toks, idx)
            nxt = _next_sig(toks, idx)
            pv = prev.value if prev else ""
            nv = nxt.value if nxt else ""
            if sym.kind in ("function", "method"):
                return pv == "fn"
            if sym.kind in ("struct", "enum", "trait"):
                return pv == sym.kind
            if sym.kind in ("const", "global", "var"):
                return pv in ("const", "let", "mut", "for")
            if sym.kind == "param":
                return (pv in ("(", ",", "mut") and nv == ":") or tok.value == "self"
            if sym.kind == "field":
                return nv == ":"
            if sym.kind == "enum_variant":
                return pv in ("{", ",")
            return False

        locs = []
        seen = set()

        def _add(fpath: str, tok):
            loc = self._tok_loc(fpath, tok)
            key = (loc["uri"], loc["range"]["start"]["line"], loc["range"]["start"]["character"])
            if key not in seen:
                seen.add(key)
                locs.append(loc)

        # 1. Biến cục bộ / tham số (giới hạn trong FunctionScope hiện tại)
        if sym.kind in ("var", "param"):
            scope = self._enclosing_scope(line0 + 1)
            if scope is None:
                scope = self._enclosing_scope(sym.line)
            if scope is None:
                return []
            toks = self._tokenize_safe(text)
            for i, tok in enumerate(toks):
                if tok.kind != "id" or tok.value != sym.name:
                    continue
                if not (scope.start_line <= tok.line <= scope.end_line):
                    continue
                prev = _prev_sig(toks, i)
                nxt = _next_sig(toks, i)
                pv = prev.value if prev else ""
                nv = nxt.value if nxt else ""
                if pv in (".", "::"):
                    continue
                # Bỏ qua nhãn field trong struct literal (`Point { x: ... }`)
                if tok.line > scope.start_line and pv in ("{", ",") and nv == ":":
                    continue
                if not include_declaration and _is_decl_tok(toks, i, self.real_path):
                    continue
                _add(self.real_path, tok)
            return locs

        # 2. Field của struct
        if sym.kind == "field":
            owner = sym.owner
            # Khai báo trong struct
            if include_declaration and sym.file:
                ftoks = self._tokenize_safe(_read_text(sym.file))
                for i, tok in enumerate(ftoks):
                    if tok.kind == "id" and tok.value == sym.name and _is_decl_tok(ftoks, i, sym.file):
                        _add(sym.file, tok)
            # Truy cập `.field` và khởi tạo `Owner { field: ... }` trong tệp hiện tại
            toks = self._tokenize_safe(text)
            dot_lines = set()
            for sc in self.scopes:
                for fline, fname, fowner, _ in sc.field_hits:
                    if fname == sym.name and (not owner or fowner == owner):
                        dot_lines.add(fline)
            for i, tok in enumerate(toks):
                if tok.kind != "id" or tok.value != sym.name:
                    continue
                prev = _prev_sig(toks, i)
                if prev and prev.value == "." and tok.line in dot_lines:
                    _add(self.real_path, tok)
            # Khởi tạo struct literal `Owner { field: ... }`
            if owner:
                i = 0
                n = len(toks)
                while i < n:
                    if toks[i].kind == "id" and toks[i].value == owner:
                        nxt = _next_sig(toks, i)
                        if nxt and nxt.value == "{":
                            # Duyệt các field cấp 1 bên trong `{ ... }`
                            j = i + 1
                            while j < n and toks[j].value != "{":
                                j += 1
                            depth = 0
                            while j < n:
                                if toks[j].value == "{":
                                    depth += 1
                                elif toks[j].value == "}":
                                    depth -= 1
                                    if depth == 0:
                                        break
                                elif depth == 1 and toks[j].kind == "id" and toks[j].value == sym.name:
                                    p = _prev_sig(toks, j)
                                    nx = _next_sig(toks, j)
                                    if p and p.value in ("{", ",") and nx and nx.value == ":":
                                        _add(self.real_path, toks[j])
                                j += 1
                    i += 1
            return locs

        # 3. Method của struct
        if sym.kind == "method":
            owner = sym.owner
            if include_declaration and sym.file:
                ftoks = self._tokenize_safe(_read_text(sym.file))
                for i, tok in enumerate(ftoks):
                    if tok.kind == "id" and tok.value == sym.name and _is_decl_tok(ftoks, i, sym.file):
                        _add(sym.file, tok)
            toks = self._tokenize_safe(text)
            dot_lines = set()
            for sc in self.scopes:
                for fline, fname, fowner, _ in sc.field_hits:
                    if fname == sym.name and (not owner or fowner == owner):
                        dot_lines.add(fline)
            for i, tok in enumerate(toks):
                if tok.kind == "id" and tok.value == sym.name:
                    prev = _prev_sig(toks, i)
                    if prev and prev.value == "." and tok.line in dot_lines:
                        _add(self.real_path, tok)
            return locs

        # 4. Biến thể enum (`Enum::Variant`)
        if sym.kind == "enum_variant":
            owner = sym.owner
            if include_declaration and sym.file:
                ftoks = self._tokenize_safe(_read_text(sym.file))
                for i, tok in enumerate(ftoks):
                    if tok.kind == "id" and tok.value == sym.name and _is_decl_tok(ftoks, i, sym.file):
                        _add(sym.file, tok)
            toks = self._tokenize_safe(text)
            for i, tok in enumerate(toks):
                if tok.kind == "id" and tok.value == sym.name:
                    p1 = _prev_sig(toks, i)
                    if p1 and p1.value == "::":
                        # Tìm định danh ngay trước `::`
                        k = i - 1
                        while k >= 0 and toks[k] is not p1:
                            k -= 1
                        p0 = _prev_sig(toks, k) if k >= 0 else None
                        if not owner or (p0 and p0.value == owner):
                            _add(self.real_path, tok)
            return locs

        # 5. Khai báo cấp cao: function, struct, enum, trait, const, global
        scan_files = [self.real_path]
        if sym.file and sym_ap != real_ap and os.path.isfile(sym.file):
            scan_files.insert(0, sym.file)

        for fpath in scan_files:
            ftext = _read_text(fpath)
            if not ftext:
                continue
            toks = self._tokenize_safe(ftext)
            is_cur = (os.path.abspath(fpath) if fpath else "") == real_ap
            for i, tok in enumerate(toks):
                if tok.kind != "id" or tok.value != sym.name:
                    continue
                prev = _prev_sig(toks, i)
                nxt = _next_sig(toks, i)
                pv = prev.value if prev else ""
                nv = nxt.value if nxt else ""
                if pv in (".", "::"):
                    continue
                if is_cur:
                    sc = self._enclosing_scope(tok.line)
                    if sc is not None:
                        # Bỏ qua nếu bị che khuất bởi biến cục bộ/tham số cùng tên
                        if any(loc.name == sym.name for loc in sc.locals):
                            continue
                        if tok.line > sc.start_line and pv in ("{", ",") and nv == ":":
                            continue
                if not include_declaration and _is_decl_tok(toks, i, fpath):
                    continue
                _add(fpath, tok)
        return locs


    def signature_help_at(self, text: str, line0: int, char0: int):
        """Phân tích lời gọi hàm/method bao quanh vị trí LSP (0-based) để trả về `SignatureHelp`."""
        raw_lines = text.splitlines(keepends=True)
        if not raw_lines:
            return None
        if line0 < 0 or line0 >= len(raw_lines):
            # Trường hợp con trỏ ở dòng rỗng ngay sau newline cuối
            if line0 == len(raw_lines) and text.endswith("\n"):
                cursor_off = len(text)
            else:
                return None
        else:
            line_start = sum(len(raw_lines[i]) for i in range(line0))
            line_body = raw_lines[line0].rstrip("\r\n")
            cursor_off = line_start + min(max(char0, 0), len(line_body))

        # Quét tiến từ đầu tệp tới cursor_off, bỏ qua chuỗi/ký tự/comment
        stack = []  # list[[delim, open_off, comma_count]]
        i = 0
        n = cursor_off
        in_str = False
        in_char = False
        in_line_comment = False
        block_depth = 0

        while i < n:
            ch = text[i]
            nxt = text[i + 1] if i + 1 < n else ""
            if in_line_comment:
                if ch == "\n":
                    in_line_comment = False
                i += 1
                continue
            if block_depth > 0:
                if ch == "/" and nxt == "*":
                    block_depth += 1
                    i += 2
                elif ch == "*" and nxt == "/":
                    block_depth -= 1
                    i += 2
                else:
                    i += 1
                continue
            if in_str:
                if ch == "\\":
                    i += 2
                elif ch == '"':
                    in_str = False
                    i += 1
                else:
                    i += 1
                continue
            if in_char:
                if ch == "\\":
                    i += 2
                elif ch == "'":
                    in_char = False
                    i += 1
                else:
                    i += 1
                continue

            if ch == "/" and nxt == "/":
                in_line_comment = True
                i += 2
                continue
            if ch == "/" and nxt == "*":
                block_depth = 1
                i += 2
                continue
            if ch == '"':
                in_str = True
                i += 1
                continue
            if ch == "'":
                in_char = True
                i += 1
                continue

            if ch in ("(", "[", "{"):
                stack.append([ch, i, 0])
            elif ch == ",":
                if stack:
                    stack[-1][2] += 1
            elif ch in (")", "]", "}"):
                want = {")": "(", "]": "[", "}": "{"}[ch]
                for k in range(len(stack) - 1, -1, -1):
                    if stack[k][0] == want:
                        del stack[k:]
                        break
            i += 1

        # Tìm khung `(` gần nhất đang mở
        call_frame = None
        for frame in reversed(stack):
            if frame[0] == "(":
                call_frame = frame
                break
        if call_frame is None:
            return None

        open_off = call_frame[1]
        arg_idx = call_frame[2]

        # Trích tên hàm/method ngay trước `(` (hỗ trợ cả generic `<...>`)
        before = text[:open_off].rstrip()
        if before.endswith(">"):
            depth = 1
            k = len(before) - 2
            while k >= 0 and depth > 0:
                c = before[k]
                if c == ">":
                    depth += 1
                elif c == "<":
                    depth -= 1
                elif c in (";", "{", "}", "\n"):
                    depth = -1
                    break
                k -= 1
            if depth == 0:
                before = before[:k + 1].rstrip()

        end_id = len(before)
        start_id = end_id
        while start_id > 0 and _is_ident_char(before[start_id - 1]):
            start_id -= 1
        callee = before[start_id:end_id]
        if not callee:
            return None
        if callee in _LEX_KEYWORDS and callee not in _BUILTIN_SIGS:
            return None

        # Không bật signatureHelp ở dòng khai báo `fn foo(...)`
        prefix_part = before[:start_id].rstrip()
        if prefix_part:
            pk = len(prefix_part)
            while pk > 0 and _is_ident_char(prefix_part[pk - 1]):
                pk -= 1
            prev_word = prefix_part[pk:]
            if prev_word == "fn":
                return None

        line1 = line0 + 1
        scope = self._enclosing_scope(line1)
        if scope is None and self.scopes:
            above = [sc for sc in self.scopes if sc.start_line <= line1]
            if above:
                scope = max(above, key=lambda sc: sc.start_line)

        sig_rec = None
        if prefix_part.endswith(".") and not prefix_part.endswith(".."):
            # Lời gọi method: `receiver.method(`
            dot_line = prefix_part[:-1].rsplit("\n", 1)[-1]
            segments = _extract_receiver_chain(dot_line)
            owner = self._resolve_chain_type(segments, scope, line1)
            if owner and (owner, callee) in self.method_sigs:
                sig_rec = self.method_sigs[(owner, callee)]
        elif prefix_part.endswith("::"):
            # Lời gọi gắn kiểu: `Type::method(`
            tpart = prefix_part[:-2].rstrip()
            tk = len(tpart)
            while tk > 0 and _is_ident_char(tpart[tk - 1]):
                tk -= 1
            owner = tpart[tk:]
            if owner and (owner, callee) in self.method_sigs:
                sig_rec = self.method_sigs[(owner, callee)]
        else:
            sig_rec = self.fn_sigs.get(callee) or _BUILTIN_SIGS.get(callee)

        if sig_rec is None:
            return None

        active_param = min(arg_idx, len(sig_rec.params) - 1) if sig_rec.params else 0
        return {
            "signatures": [
                {
                    "label": sig_rec.label,
                    "parameters": [{"label": p} for p in sig_rec.params],
                }
            ],
            "activeSignature": 0,
            "activeParameter": active_param,
        }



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



# ---------- G Source Formatter (`textDocument/formatting`) ----------

_FMT_BINARY_OPS = {
    "=", "==", "!=", "<=", ">=", "&&", "||", "<<", ">>",
    "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<=", ">>=",
    "+", "-", "*", "/", "%", "<", ">", "&", "|", "^", "->", "=>",
}
_FMT_UNARY_PREV_OPS = _FMT_BINARY_OPS | {
    "(", "[", "{", ",", ";", ":", "..", "..=", "!", "~",
}
_FMT_UNARY_PREV_KWS = {
    "return", "let", "mut", "const", "if", "else", "while",
    "for", "in", "match", "as", "try",
}
_FMT_SPACE_BEFORE_PAREN_KWS = {
    "if", "while", "for", "match", "return", "in", "as", "else",
}
_FMT_GENERIC_PREV_KWS = {"fn", "struct", "enum", "trait", "impl", "as"}
_FMT_GENERIC_PREV_OPS = {":", "->", "*", ",", "<"}


def _tokenize_fmt_line(line: str, block_depth: int):
    """Tách 1 dòng nguồn G thành chuỗi `(kind, text)` bảo toàn nguyên vẹn chuỗi/ký tự/comment.
    Trả về `(tokens, new_block_depth)`."""
    tokens = []
    i = 0
    n = len(line)
    if block_depth > 0:
        # Đang nằm trong block comment đa dòng
        start = 0
        while i < n and block_depth > 0:
            if line[i:i + 2] == "/*":
                block_depth += 1
                i += 2
            elif line[i:i + 2] == "*/":
                block_depth -= 1
                i += 2
            else:
                i += 1
        tokens.append(("comment_cont", line[start:i]))

    while i < n:
        ch = line[i]
        if ch in " \t\r":
            i += 1
            continue
        # Line comment
        if ch == "/" and i + 1 < n and line[i + 1] == "/":
            tokens.append(("comment", line[i:].rstrip()))
            break
        # Block comment (hỗ trợ lồng nhau)
        if ch == "/" and i + 1 < n and line[i + 1] == "*":
            start = i
            block_depth = 1
            i += 2
            while i < n and block_depth > 0:
                if line[i:i + 2] == "/*":
                    block_depth += 1
                    i += 2
                elif line[i:i + 2] == "*/":
                    block_depth -= 1
                    i += 2
                else:
                    i += 1
            tokens.append(("comment", line[start:i]))
            continue
        # String literal
        if ch == '"':
            start = i
            i += 1
            while i < n:
                if line[i] == "\\":
                    i += 2
                elif line[i] == '"':
                    i += 1
                    break
                else:
                    i += 1
            tokens.append(("str", line[start:i]))
            continue
        # Char literal
        if ch == "'":
            start = i
            i += 1
            while i < n:
                if line[i] == "\\":
                    i += 2
                elif line[i] == "'":
                    i += 1
                    break
                else:
                    i += 1
            tokens.append(("char", line[start:i]))
            continue
        # Identifier / Keyword
        if ch.isalpha() or ch == "_":
            start = i
            i += 1
            while i < n and (line[i].isalnum() or line[i] == "_"):
                i += 1
            word = line[start:i]
            tokens.append(("kw" if word in _LEX_KEYWORDS else "id", word))
            continue
        # Number literal (hỗ trợ hex/bin/oct/float/exponent)
        if ch.isdigit():
            start = i
            i += 1
            while i < n and (line[i].isalnum() or line[i] == "_"):
                i += 1
            if i < n and line[i] == "." and (i + 1 < n and line[i + 1].isdigit()):
                i += 1
                while i < n and (line[i].isalnum() or line[i] == "_"):
                    i += 1
            if i < n and line[i - 1] in ("e", "E") and line[i] in ("+", "-"):
                i += 1
                while i < n and (line[i].isdigit() or line[i] == "_"):
                    i += 1
            tokens.append(("num", line[start:i]))
            continue
        # Operators (3 -> 2 -> 1 ký tự)
        if i + 3 <= n and line[i:i + 3] in _THREE_OPS:
            tokens.append(("op", line[i:i + 3]))
            i += 3
            continue
        if i + 2 <= n and line[i:i + 2] in _MULTI_OPS:
            tokens.append(("op", line[i:i + 2]))
            i += 2
            continue
        if ch in _SINGLE_OPS:
            tokens.append(("op", ch))
            i += 1
            continue
        # Ký tự lạ (giữ nguyên)
        tokens.append(("raw", ch))
        i += 1

    return tokens, block_depth


def _is_generic_open(tokens: list, idx: int) -> bool:
    """Kiểm tra token `<` tại `idx` là mở danh sách generic `<T>` chứ không phải phép so sánh."""
    if idx == 0:
        return False
    prev_k, prev_v = tokens[idx - 1]
    if prev_k != "id":
        return False
    # Kiểm tra phía sau trên cùng dòng có `>` cân bằng trước toán tử so sánh/ngắt câu không
    depth = 1
    found_close = False
    for j in range(idx + 1, len(tokens)):
        tk, tv = tokens[j]
        if tk == "op" and tv == "<":
            depth += 1
        elif tk == "op" and tv == ">":
            depth -= 1
            if depth == 0:
                found_close = True
                break
        elif tk == "op" and tv in (";", "{", "}", "&&", "||", "=", "==", "!=", "<=", ">="):
            return False
    if not found_close:
        return False
    if prev_v == "slice":
        return True
    if idx >= 2:
        pp_k, pp_v = tokens[idx - 2]
        if pp_k == "kw" and pp_v in _FMT_GENERIC_PREV_KWS:
            return True
        if pp_k == "op" and pp_v in _FMT_GENERIC_PREV_OPS:
            return True
    if prev_v[0].isupper():
        return True
    return False


def _format_tokens_inline(tokens: list) -> str:
    """Ghép danh sách token của 1 dòng theo chuẩn khoảng trắng của ngôn ngữ G."""
    out = []
    angle_depth = 0
    for idx, (kind, val) in enumerate(tokens):
        if idx == 0:
            out.append(val)
            if kind == "op" and val == "<" and _is_generic_open(tokens, idx):
                angle_depth += 1
            continue

        prev_k, prev_v = tokens[idx - 1]
        prev2 = tokens[idx - 2] if idx >= 2 else (None, None)

        # Kiểm tra unary cho prev và cur
        def _is_unary_at(pos: int) -> bool:
            tk, tv = tokens[pos]
            if tk != "op" or tv not in ("-", "!", "~", "*", "&"):
                return False
            if pos == 0:
                return True
            pk, pv = tokens[pos - 1]
            if pk == "op" and pv in _FMT_UNARY_PREV_OPS:
                return True
            if pk == "kw" and pv in _FMT_UNARY_PREV_KWS:
                return True
            return False

        # Đóng generic `>`?
        is_generic_close = (kind == "op" and val == ">" and angle_depth > 0)
        is_generic_open = (kind == "op" and val == "<" and _is_generic_open(tokens, idx))

        need_space = True

        # Comment nối tiếp
        if kind == "comment":
            need_space = True
        elif prev_k in ("comment", "comment_cont"):
            need_space = True
        # Toán tử dính liền 2 phía: `.`, `::`, `..`, `..=`
        elif (kind == "op" and val in (".", "::", "..", "..=")) or (
            prev_k == "op" and prev_v in (".", "::", "..", "..=")
        ):
            need_space = False
        # Generic `<` / `>`
        elif is_generic_open or is_generic_close:
            need_space = False
        elif prev_k == "op" and prev_v == "<" and angle_depth > 0:
            need_space = False
        # Dấu tiền tố dính liền phía sau: `@`, `(`, `[`
        elif prev_k == "op" and prev_v in ("@", "(", "["):
            need_space = False
        # Toán tử 1 ngôi ở prev: `-x`, `!a`, `*u8`, `&x`, `~m`
        elif _is_unary_at(idx - 1):
            need_space = False
        # Dấu hậu tố dính liền phía trước: `)`, `]`, `,`, `;`, `:`, `?`
        elif kind == "op" and val in (")", "]", ",", ";", ":", "?"):
            need_space = False
        # `(`: chỉ có dấu cách trước sau từ khóa điều khiển / toán tử nhị phân
        elif kind == "op" and val == "(":
            if prev_k == "kw" and prev_v in _FMT_SPACE_BEFORE_PAREN_KWS:
                need_space = True
            elif prev_k == "op" and prev_v in (_FMT_BINARY_OPS | {",", ":", ";", "{"}):
                need_space = True
            else:
                need_space = False
        # `[`: không có dấu cách sau định danh / `]` / `)` (truy cập chỉ số)
        elif kind == "op" and val == "[":
            if prev_k in ("id", "num", "str", "char") or (prev_k == "op" and prev_v in (")", "]")):
                need_space = False
            else:
                need_space = True
        # `{` / `}` nội dòng
        elif kind == "op" and val == "}":
            need_space = not (prev_k == "op" and prev_v == "{")
        elif kind == "op" and val == "{":
            need_space = not (prev_k == "op" and prev_v in ("(", "[", "{"))
        # Trường hợp `prev` là `>` đóng generic ngay trước `(` hoặc `{` hoặc `,` đã xử lý ở trên;
        # còn trước `id` (vd `slice<u8> x`) thì vẫn cần dấu cách (mặc định True).

        if need_space:
            out.append(" ")
        out.append(val)

        if is_generic_open:
            angle_depth += 1
        elif is_generic_close:
            angle_depth -= 1

    return "".join(out)


def format_g_source(text: str, tab_size: int = 4, insert_spaces: bool = True) -> str:
    """Định dạng mã nguồn G chuẩn hóa thụt lề, khoảng trắng, bảo toàn comment và bất biến."""
    if not text or not text.strip():
        return ""
    unit = (" " * max(1, int(tab_size))) if insert_spaces else "\t"
    raw_lines = text.splitlines()
    out_lines = []
    indent = 0
    block_depth = 0
    prev_blank = True  # bỏ các dòng trắng ở đầu tệp

    for raw in raw_lines:
        was_in_block = block_depth > 0
        if not raw.strip() and not was_in_block:
            if not prev_blank:
                out_lines.append("")
                prev_blank = True
            continue

        tokens, new_block_depth = _tokenize_fmt_line(raw, block_depth)

        # Dòng thuần phần tiếp theo của block comment đa dòng: giữ nguyên cấu trúc căn lề
        if was_in_block and (len(tokens) == 1 and tokens[0][0] == "comment_cont"):
            out_lines.append(raw.rstrip())
            block_depth = new_block_depth
            prev_blank = False
            continue

        # Đếm dấu đóng ở đầu dòng (`}`, `)`, `]`) để giảm thụt lề TRƯỚC khi xuất dòng
        leading_closes = 0
        for tk, tv in tokens:
            if tk == "op" and tv in ("}", ")", "]"):
                leading_closes += 1
            else:
                break

        line_indent = max(0, indent - leading_closes)
        formatted_body = _format_tokens_inline(tokens)
        out_lines.append((unit * line_indent) + formatted_body)
        prev_blank = False

        # Cập nhật mức thụt lề cho dòng kế tiếp từ các dấu mở/đóng còn lại
        net = 0
        for pos, (tk, tv) in enumerate(tokens):
            if pos < leading_closes:
                continue
            if tk == "op" and tv in ("{", "(", "["):
                net += 1
            elif tk == "op" and tv in ("}", ")", "]"):
                net -= 1
        indent = max(0, line_indent + net)
        block_depth = new_block_depth

    while out_lines and out_lines[-1] == "":
        out_lines.pop()
    if not out_lines:
        return ""
    return "\n".join(out_lines) + "\n"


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
