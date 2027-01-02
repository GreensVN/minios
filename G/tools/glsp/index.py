"""Bộ lập chỉ mục AST & phạm vi (`DocumentIndex`) cho ngôn ngữ G."""

import dataclasses
import os

from compiler import ast_nodes as A
from compiler.lexer import LexError, Lexer

from .completion import CompletionMixin
from .constants import (
    SYM_CONSTANT,
    SYM_ENUM,
    SYM_ENUM_MEMBER,
    SYM_FIELD,
    SYM_FUNCTION,
    SYM_INTERFACE,
    SYM_METHOD,
    SYM_NAMESPACE,
    SYM_STRUCT,
    SYM_VARIABLE,
)
from .models import (
    FunctionScope,
    SignatureRecord,
    SymbolInfo,
    _fmt_fn_sig,
    _fmt_type_node,
    _strip_type_name,
)
from .navigation import NavigationMixin
from .protocol import _line_range, _remap_path, _union_range, path_to_uri
from .tokens import SemanticTokensMixin


class DocumentIndexBase:
    """Lưu trữ bảng ký hiệu, phạm vi hàm, kiểu suy luận và cây outline từ AST."""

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
        self.inlay_hints = []    # list[(line1, var_name, type_str)] cho let suy luận kiểu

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
                if it.name.startswith(('__lambda_', '__closure_fn_', '__closure_adapt_')):
                    continue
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
                if it.name.startswith(('__closure_env_', '__g_closure_')):
                    continue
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
                        if (st.type is None and st.name and st.name != "_"
                                and tstr and tstr not in ("void", "?", "unknown", "<unknown>")
                                and not tstr.startswith("__")):
                            idx.inlay_hints.append((st.line, st.name, tstr))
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
                        for arm in st.arms:
                            if len(arm) == 3:
                                pats, guard, body = arm
                                _walk_expr(pats)
                                _walk_expr(guard)
                                _walk_stmts(body)
                            else:
                                pats, body = arm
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



    def inlay_hints_for_range(self, text: str, rng: dict = None) -> list:
        """Trả về danh sách LSP 3.17 InlayHint (kiểu suy luận cho biến `let`) trong vùng `rng`."""
        lines = (text or "").splitlines()
        start_l = 0
        end_l = len(lines)
        if isinstance(rng, dict):
            st = rng.get("start") or {}
            en = rng.get("end") or {}
            start_l = int(st.get("line", 0))
            end_l = int(en.get("line", len(lines)))
        hints = []
        seen = set()
        for line1, vname, tstr in self.inlay_hints:
            if not line1 or line1 < 1 or line1 > len(lines):
                continue
            line0 = line1 - 1
            if line0 < start_l or line0 > end_l:
                continue
            src_line = lines[line0]
            # Tìm vị trí kết thúc tên biến sau từ khóa let / let mut / const
            import re as _re
            m = _re.search(rf"\b(?:let\s+(?:mut\s+)?|const\s+)({_re.escape(vname)})\b", src_line)
            if not m:
                continue
            end_col0 = m.end(1)
            key = (line0, end_col0)
            if key in seen:
                continue
            seen.add(key)
            hints.append({
                "position": {"line": line0, "character": end_col0},
                "label": f": {tstr}",
                "kind": 1,  # InlayHintKind.Type
                "paddingLeft": False,
                "paddingRight": False,
            })
        return hints


class DocumentIndex(
    CompletionMixin,
    NavigationMixin,
    SemanticTokensMixin,
    DocumentIndexBase,
):
    """Chỉ mục tài liệu đầy đủ phục vụ toàn bộ tính năng truy vấn của `glsp`."""
