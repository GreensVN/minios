"""Mô hình dữ liệu chỉ mục ký hiệu và định dạng kiểu/chữ ký AST."""

from compiler import ast_nodes as A
from compiler.diag import Span

from .protocol import path_to_uri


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
    tparams = f"<{', '.join(fn.type_params)}>" if isinstance(fn.type_params, (list, tuple)) and fn.type_params else ""
    params = []
    for p in fn.params:
        mut_s = "mut " if p.mutable else ""
        params.append(f"{mut_s}{p.name}: {_fmt_type_node(p.type)}")
    ret_s = _fmt_type_node(fn.ret)
    name = f"{recv}.{fn.name}" if recv else fn.name
    return f"{prefix} {name}{tparams}({', '.join(params)}) -> {ret_s}"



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
