"""Suy luận kiểu Lambda và Capturing Closures (stack environment struct, Fn vs fn)."""

import copy
import re
from .. import ast_nodes as A
from .. import types as T
from .. import target as _tgt
from .. import target as TG
from .. import diag as D
from .common import (
    BUILTINS,
    LIBC_NAMES,
    CheckError,
    CheckErrors,
    _CTAbort,
    _CTReturn,
    _FLOAT_SPECS,
    _FMT_FLAGS_RE,
    _FMT_KEYS,
    _FMT_TYPE_CHARS,
    _HEAP_STR_METHODS,
    _HOSTED_ONLY,
    _INT_SPECS,
    _OS_BIT_SAME,
    _OS_BIT_TO_INT,
    _OS_CR_READ,
    _OS_CR_WRITE,
    _OS_NULLARY_VOID,
    _OS_PORT_OUT,
    _copy_targs,
    count_placeholders,
    edit_distance,
    extract_placeholders,
    suggest,
)


class ClosuresMixin:
    # ---------- Lambda (hàm ẩn danh không bắt biến cục bộ) ----------
    @staticmethod
    def _type_mentions_any(ty, names: set) -> bool:
        if ty is None or not isinstance(ty, A.Type):
            return False
        if ty.name in names:
            return True
        if ClosuresMixin._type_mentions_any(getattr(ty, "slice_elem", None), names):
            return True
        for p in (getattr(ty, "fn_params", None) or []):
            if ClosuresMixin._type_mentions_any(p, names):
                return True
        if ClosuresMixin._type_mentions_any(getattr(ty, "fn_ret", None), names):
            return True
        for t in (getattr(ty, "type_args", None) or []):
            if ClosuresMixin._type_mentions_any(t, names):
                return True
        return False

    def _apply_lambda_hint(self, expr, expected_gt):
        if not isinstance(expr, A.Lambda) or expected_gt is None:
            return
        if expected_gt.kind in ("func", "closure"):
            expr._hint_params = list(expected_gt.params)
            expr._hint_ret = expected_gt.ret

    def _apply_lambda_syntax_hint(self, expr, formal_syn, skip_tparams: set):
        if not isinstance(expr, A.Lambda) or formal_syn is None:
            return
        if not getattr(formal_syn, "is_fn", False):
            return
        hint_params = []
        for fp in (getattr(formal_syn, "fn_params", None) or []):
            if self._type_mentions_any(fp, skip_tparams):
                hint_params.append(None)
            else:
                try:
                    hint_params.append(self.resolve(fp))
                except CheckError:
                    hint_params.append(None)
        expr._hint_params = hint_params
        fret = getattr(formal_syn, "fn_ret", None)
        if fret is not None and not self._type_mentions_any(fret, skip_tparams):
            try:
                expr._hint_ret = self.resolve(fret)
            except CheckError:
                expr._hint_ret = None

    @staticmethod
    def _root_ident_of_lvalue(node):
        cur = node
        while True:
            if isinstance(cur, A.FieldAccess):
                cur = cur.base
            elif isinstance(cur, A.Index):
                cur = cur.base
            else:
                break
        return cur if isinstance(cur, A.Ident) else None

    def _scan_lambda_captures(self, e: A.Lambda, outer_vars: dict) -> list:
        """Tìm các biến cục bộ ngoài bị bắt bởi lambda: [(name, 'val'|'ref')]."""
        if not outer_vars:
            return []
        order = []
        modes = {}   # name -> 'val' | 'ref'
        bound = [{p.name for p in e.params}]

        def is_bound(nm: str) -> bool:
            return any(nm in sc for sc in bound)

        def note(nm: str, mode: str):
            if is_bound(nm) or nm not in outer_vars:
                return
            if nm not in modes:
                order.append(nm)
                modes[nm] = mode
            elif mode == "ref":
                modes[nm] = "ref"

        def walk_expr(n):
            if n is None:
                return
            if isinstance(n, A.Ident):
                note(n.name, "val")
                return
            if isinstance(n, A.Binary):
                walk_expr(n.left)
                walk_expr(n.right)
                return
            if isinstance(n, A.Unary):
                if n.op in ("++", "--", "post++", "post--", "&", "&mut"):
                    root = self._root_ident_of_lvalue(n.operand)
                    if root is not None:
                        note(root.name, "ref")
                walk_expr(n.operand)
                return
            if isinstance(n, A.Ternary):
                walk_expr(n.cond)
                walk_expr(n.then)
                walk_expr(n.els)
                return
            if isinstance(n, A.Call):
                walk_expr(n.func)
                for a in n.args:
                    walk_expr(a)
                return
            if isinstance(n, A.FieldAccess):
                walk_expr(n.base)
                return
            if isinstance(n, A.Index):
                walk_expr(n.base)
                walk_expr(n.index)
                return
            if isinstance(n, A.Cast):
                walk_expr(n.expr)
                return
            if isinstance(n, A.SizeOfExpr):
                walk_expr(n.expr)
                return
            if isinstance(n, A.ArrayLit):
                for el in n.elems:
                    walk_expr(el)
                return
            if isinstance(n, A.StructLit):
                for _fn, fv in n.fields:
                    walk_expr(fv)
                return
            if isinstance(n, A.Slice):
                walk_expr(n.base)
                walk_expr(n.lo)
                walk_expr(n.hi)
                return
            if isinstance(n, A.TryExpr):
                walk_expr(n.expr)
                return
            if isinstance(n, A.IfExpr):
                walk_expr(n.cond)
                walk_expr(n.then)
                walk_expr(n.els)
                return
            if isinstance(n, A.MatchExpr):
                walk_expr(n.subject)
                for pats, guard, val in n.arms:
                    pb = _pat_binds(pats)
                    bound.append(pb)
                    walk_expr(guard)
                    walk_expr(val)
                    bound.pop()
                return
            if isinstance(n, A.Lambda):
                bound.append({p.name for p in n.params})
                if n.is_expr_body:
                    walk_expr(n.expr_body)
                else:
                    walk_stmts(n.body)
                bound.pop()
                return

        def _pat_binds(pats) -> set:
            out = set()
            if not pats:
                return out
            for p in pats:
                if isinstance(p, A.Call):
                    for a in p.args:
                        if isinstance(a, A.Ident) and a.name != "_":
                            out.add(a.name)
                elif isinstance(p, A.Ident) and p.name != "_":
                    if (p.name not in self.enum_of_variant
                            and p.name not in outer_vars
                            and p.name not in self.globals):
                        out.add(p.name)
            return out

        def walk_stmts(stmts):
            for st in stmts:
                if isinstance(st, A.Let):
                    walk_expr(st.value)
                    bound[-1].add(st.name)
                elif isinstance(st, A.Assign):
                    root = self._root_ident_of_lvalue(st.target)
                    if root is not None:
                        note(root.name, "ref")
                    walk_expr(st.target)
                    walk_expr(st.value)
                elif isinstance(st, A.Return):
                    walk_expr(st.value)
                elif isinstance(st, A.ExprStmt):
                    walk_expr(st.expr)
                elif isinstance(st, A.Block):
                    bound.append(set())
                    walk_stmts(st.body)
                    bound.pop()
                elif isinstance(st, A.If):
                    walk_expr(st.cond)
                    bound.append(set())
                    walk_stmts(st.then)
                    bound.pop()
                    if st.els:
                        bound.append(set())
                        walk_stmts(st.els)
                        bound.pop()
                elif isinstance(st, A.While):
                    walk_expr(st.cond)
                    bound.append(set())
                    walk_stmts(st.body)
                    bound.pop()
                elif isinstance(st, A.Loop):
                    bound.append(set())
                    walk_stmts(st.body)
                    bound.pop()
                elif isinstance(st, A.For):
                    walk_expr(st.lo)
                    walk_expr(st.hi)
                    walk_expr(st.step)
                    bound.append({st.var})
                    walk_stmts(st.body)
                    bound.pop()
                elif isinstance(st, A.ForEach):
                    walk_expr(st.iterable)
                    bound.append({st.var})
                    walk_stmts(st.body)
                    bound.pop()
                elif isinstance(st, A.Match):
                    walk_expr(st.subject)
                    for pats, guard, body in st.arms:
                        bound.append(_pat_binds(pats))
                        walk_expr(guard)
                        walk_stmts(body)
                        bound.pop()
                elif isinstance(st, A.Defer):
                    walk_stmts([st.stmt])
                elif isinstance(st, A.Multi):
                    walk_stmts(st.stmts)

        if e.is_expr_body:
            walk_expr(e.expr_body)
        else:
            walk_stmts(e.body)
        return [(nm, modes[nm]) for nm in order]

    def _rewrite_lambda_captures(self, node, cap_map: dict, env_var: str, param_names: set):
        """Viết lại định danh bị bắt trong bản sao AST thân lambda thành '__ce.x' hoặc '*(__ce.x)'."""
        bound = [set(param_names)]

        def is_bound(nm: str) -> bool:
            return any(nm in sc for sc in bound)

        def rw_expr(n):
            if n is None:
                return None
            if isinstance(n, A.Ident):
                if not is_bound(n.name) and n.name in cap_map:
                    fld = A.FieldAccess(A.Ident(env_var, line=n.line, col=n.col),
                                        n.name, line=n.line, col=n.col)
                    if cap_map[n.name] == "ref":
                        return A.Unary("*", fld, line=n.line, col=n.col)
                    return fld
                return n
            if isinstance(n, A.Binary):
                n.left = rw_expr(n.left)
                n.right = rw_expr(n.right)
            elif isinstance(n, A.Unary):
                n.operand = rw_expr(n.operand)
            elif isinstance(n, A.Ternary):
                n.cond = rw_expr(n.cond)
                n.then = rw_expr(n.then)
                n.els = rw_expr(n.els)
            elif isinstance(n, A.Call):
                n.func = rw_expr(n.func)
                n.args = [rw_expr(a) for a in n.args]
            elif isinstance(n, A.FieldAccess):
                n.base = rw_expr(n.base)
            elif isinstance(n, A.Index):
                n.base = rw_expr(n.base)
                n.index = rw_expr(n.index)
            elif isinstance(n, A.Cast):
                n.expr = rw_expr(n.expr)
            elif isinstance(n, A.SizeOfExpr):
                n.expr = rw_expr(n.expr)
            elif isinstance(n, A.ArrayLit):
                n.elems = [rw_expr(el) for el in n.elems]
            elif isinstance(n, A.StructLit):
                n.fields = [(fn, rw_expr(fv)) for fn, fv in n.fields]
            elif isinstance(n, A.Slice):
                n.base = rw_expr(n.base)
                n.lo = rw_expr(n.lo)
                n.hi = rw_expr(n.hi)
            elif isinstance(n, A.TryExpr):
                n.expr = rw_expr(n.expr)
            elif isinstance(n, A.IfExpr):
                n.cond = rw_expr(n.cond)
                n.then = rw_expr(n.then)
                n.els = rw_expr(n.els)
            elif isinstance(n, A.MatchExpr):
                n.subject = rw_expr(n.subject)
                new_arms = []
                for pats, guard, val in n.arms:
                    pb = set()
                    if pats:
                        for p in pats:
                            if isinstance(p, A.Call):
                                for a in p.args:
                                    if isinstance(a, A.Ident) and a.name != "_":
                                        pb.add(a.name)
                    bound.append(pb)
                    new_arms.append((pats, rw_expr(guard), rw_expr(val)))
                    bound.pop()
                n.arms = new_arms
            elif isinstance(n, A.Lambda):
                bound.append({p.name for p in n.params})
                if n.is_expr_body:
                    n.expr_body = rw_expr(n.expr_body)
                else:
                    rw_stmts(n.body)
                bound.pop()
            return n

        def rw_stmts(stmts):
            for st in stmts:
                if isinstance(st, A.Let):
                    st.value = rw_expr(st.value)
                    bound[-1].add(st.name)
                elif isinstance(st, A.Assign):
                    st.target = rw_expr(st.target)
                    st.value = rw_expr(st.value)
                elif isinstance(st, A.Return):
                    st.value = rw_expr(st.value)
                elif isinstance(st, A.ExprStmt):
                    st.expr = rw_expr(st.expr)
                elif isinstance(st, A.Block):
                    bound.append(set())
                    rw_stmts(st.body)
                    bound.pop()
                elif isinstance(st, A.If):
                    st.cond = rw_expr(st.cond)
                    bound.append(set())
                    rw_stmts(st.then)
                    bound.pop()
                    if st.els:
                        bound.append(set())
                        rw_stmts(st.els)
                        bound.pop()
                elif isinstance(st, A.While):
                    st.cond = rw_expr(st.cond)
                    bound.append(set())
                    rw_stmts(st.body)
                    bound.pop()
                elif isinstance(st, A.Loop):
                    bound.append(set())
                    rw_stmts(st.body)
                    bound.pop()
                elif isinstance(st, A.For):
                    st.lo = rw_expr(st.lo)
                    st.hi = rw_expr(st.hi)
                    st.step = rw_expr(st.step)
                    bound.append({st.var})
                    rw_stmts(st.body)
                    bound.pop()
                elif isinstance(st, A.ForEach):
                    st.iterable = rw_expr(st.iterable)
                    bound.append({st.var})
                    rw_stmts(st.body)
                    bound.pop()
                elif isinstance(st, A.Match):
                    st.subject = rw_expr(st.subject)
                    new_arms = []
                    for pats, guard, body in st.arms:
                        pb = set()
                        if pats:
                            for p in pats:
                                if isinstance(p, A.Call):
                                    for a in p.args:
                                        if isinstance(a, A.Ident) and a.name != "_":
                                            pb.add(a.name)
                        bound.append(pb)
                        ng = rw_expr(guard)
                        rw_stmts(body)
                        bound.pop()
                        new_arms.append((pats, ng, body))
                    st.arms = new_arms
                elif isinstance(st, A.Defer):
                    rw_stmts([st.stmt])
                elif isinstance(st, A.Multi):
                    rw_stmts(st.stmts)

        if isinstance(node, list):
            rw_stmts(node)
            return node
        return rw_expr(node)

    def infer_lambda(self, e: A.Lambda) -> T.GType:
        hint_params = getattr(e, "_hint_params", None) or []
        hint_ret = getattr(e, "_hint_ret", None)
        param_types = []
        fn_params = []
        for i, p in enumerate(e.params):
            if p.type is not None:
                pt = self.resolve(p.type)
                pt_syn = p.type
            elif i < len(hint_params) and hint_params[i] is not None:
                pt = hint_params[i]
                pt_syn = self._gtype_to_syntax(pt)
            else:
                self.err(
                    f"lambda: không suy được kiểu cho tham số '{p.name}' — "
                    f"hãy ghi rõ kiểu '|{p.name}: Kiểu| ...'", e)
                pt = T.UNKNOWN
                pt_syn = A.Type("int")
            param_types.append(pt)
            fn_params.append(A.Param(p.name, pt_syn, mutable=p.mutable))

        # Thu thập biến cục bộ bao ngoài hiện có (từ scopes[1:] trở vào)
        outer_vars = dict(self._enclosing_vars)
        for sc in self.scopes:
            for vn, vinfo in sc.items():
                outer_vars[vn] = vinfo
        outer_locals = set(self._enclosing_locals) | set(outer_vars.keys())
        raw_caps = self._scan_lambda_captures(e, outer_vars)

        lid = self._lambda_counter
        self._lambda_counter += 1

        # ---------- Nhánh 1: Lambda KHÔNG bắt biến cục bộ (1-word fn ptr, zero-overhead) ----------
        if not raw_caps:
            lname = f"__lambda_{lid}"
            saved = (
                self.cur_fn,
                getattr(self, "_cur_params", ()),
                self.scopes,
                self.cur_ret,
                getattr(self, "fn_cnames", set()),
                self.loop_depth,
                self._enclosing_locals,
                self._enclosing_vars,
                self._local_stack_closures,
            )
            self._enclosing_locals = outer_locals
            self._enclosing_vars = outer_vars
            self.scopes = []
            self.loop_depth = 0
            self._local_stack_closures = set()
            try:
                if e.is_expr_body:
                    self.cur_fn = lname
                    self._cur_params = fn_params
                    self.fn_cnames = set()
                    self.push()
                    seen = set()
                    for p, pt in zip(fn_params, param_types):
                        if p.name in seen:
                            self.err(f"tham số trùng tên '{p.name}' trong lambda", e)
                        seen.add(p.name)
                        p.c_name = self.declare(p.name, pt, p.mutable)
                    ret_gt = self.resolve(e.ret) if e.ret is not None else hint_ret
                    if ret_gt is not None:
                        self._apply_lambda_hint(e.expr_body, ret_gt)
                    body_ty = self.infer(e.expr_body)
                    if e.ret is not None:
                        self.coerce(e.expr_body, ret_gt, body_ty)
                        if not self.assignable(ret_gt, body_ty):
                            self.err(
                                f"lambda khai báo trả về '{self.tyname(ret_gt)}' "
                                f"nhưng thân trả '{self.tyname(body_ty)}'", e)
                    else:
                        if hint_ret is not None and self.assignable(hint_ret, body_ty):
                            self.coerce(e.expr_body, hint_ret, body_ty)
                            ret_gt = hint_ret
                        else:
                            ret_gt = body_ty
                    self.pop()
                    ret_syn = e.ret if e.ret is not None else self._gtype_to_syntax(ret_gt)
                    if ret_gt.kind == "void":
                        fn_body = [A.ExprStmt(e.expr_body, e.line, e.col)]
                    else:
                        fn_body = [A.Return(e.expr_body, e.line, e.col)]
                    fn = A.Function(lname, fn_params, ret_syn, fn_body, line=e.line, col=e.col)
                    fn.src_file = self.cur_src_file
                else:
                    if e.ret is not None:
                        ret_gt = self.resolve(e.ret)
                        ret_syn = e.ret
                    elif hint_ret is not None:
                        ret_gt = hint_ret
                        ret_syn = self._gtype_to_syntax(hint_ret)
                    else:
                        ret_gt = T.VOID
                        ret_syn = A.Type("void")
                    fn = A.Function(lname, fn_params, ret_syn, e.body, line=e.line, col=e.col)
                    fn.src_file = self.cur_src_file
                    self.check_function(fn)
                    ret_gt = self.resolve(fn.ret)
            finally:
                (
                    self.cur_fn,
                    self._cur_params,
                    self.scopes,
                    self.cur_ret,
                    self.fn_cnames,
                    self.loop_depth,
                    self._enclosing_locals,
                    self._enclosing_vars,
                    self._local_stack_closures,
                ) = saved

            fn._already_checked = True
            self.prog.items.append(fn)
            self._all_funcs[lname] = fn
            fn_gt = T.GType("func", params=tuple(param_types), ret=ret_gt)
            self.funcs[lname] = fn_gt
            self.func_defs[lname] = fn
            e.lifted_name = lname
            return fn_gt

        # ---------- Nhánh 2: Capturing Closure (stack environment struct, zero-heap) ----------
        env_name = f"__closure_env_{lid}"
        fn_name = f"__closure_fn_{lid}"
        cap_entries = []    # [(name, gt, mode, c_name)]
        cap_map = {}
        env_fields_ast = []
        env_fields_map = {}
        env_order = []
        for cname, mode in raw_caps:
            cgt, cmut, ccname = outer_vars[cname]
            self._used_names.add(cname)
            if mode == "ref":
                if not cmut:
                    self.err(
                        f"không thể sửa biến bất biến '{cname}' trong closure — "
                        f"hãy khai báo 'let mut {cname}'", e)
                self._assigned_cnames.add(ccname)
                fgt = T.ptr_of(cgt)
            else:
                fgt = cgt
            cap_entries.append((cname, cgt, mode, ccname))
            cap_map[cname] = mode
            env_fields_ast.append(A.Param(cname, self._gtype_to_syntax(fgt)))
            env_fields_map[cname] = fgt
            env_order.append(cname)

        sdef = A.StructDef(env_name, env_fields_ast, line=e.line, col=e.col)
        sdef.src_file = self.cur_src_file
        self.structs[env_name] = env_fields_map
        self.struct_order[env_name] = env_order
        self.type_names.add(env_name)
        self.prog.items.append(sdef)
        self._layout_cache = None

        void_ptr = T.ptr_of(T.VOID)
        env_ptr_gt = T.ptr_of(T.GType("struct", name=env_name))
        env_param = A.Param("__env", self._gtype_to_syntax(void_ptr))
        lifted_params = [env_param] + fn_params
        lifted_param_types = [void_ptr] + list(param_types)
        ce_let = A.Let(
            "__ce",
            self._gtype_to_syntax(env_ptr_gt),
            A.Cast(A.Ident("__env", line=e.line, col=e.col),
                   self._gtype_to_syntax(env_ptr_gt), line=e.line, col=e.col),
            False,
            line=e.line, col=e.col,
        )

        param_names = {p.name for p in fn_params}
        saved = (
            self.cur_fn,
            getattr(self, "_cur_params", ()),
            self.scopes,
            self.cur_ret,
            getattr(self, "fn_cnames", set()),
            self.loop_depth,
            self._enclosing_locals,
            self._enclosing_vars,
            self._local_stack_closures,
        )
        self._enclosing_locals = set()
        self._enclosing_vars = {}
        self.scopes = []
        self.loop_depth = 0
        self._local_stack_closures = set()
        try:
            if e.is_expr_body:
                rw_eb = self._rewrite_lambda_captures(
                    copy.deepcopy(e.expr_body), cap_map, "__ce", param_names)
                self.cur_fn = fn_name
                self._cur_params = lifted_params
                self.fn_cnames = set()
                self.push()
                env_param.c_name = self.declare("__env", void_ptr, False)
                seen = set()
                for p, pt in zip(fn_params, param_types):
                    if p.name in seen:
                        self.err(f"tham số trùng tên '{p.name}' trong lambda", e)
                    seen.add(p.name)
                    p.c_name = self.declare(p.name, pt, p.mutable)
                self.check_stmt(ce_let)
                ret_gt = self.resolve(e.ret) if e.ret is not None else hint_ret
                if ret_gt is not None:
                    self._apply_lambda_hint(rw_eb, ret_gt)
                body_ty = self.infer(rw_eb)
                if e.ret is not None:
                    self.coerce(rw_eb, ret_gt, body_ty)
                    if not self.assignable(ret_gt, body_ty):
                        self.err(
                            f"lambda khai báo trả về '{self.tyname(ret_gt)}' "
                            f"nhưng thân trả '{self.tyname(body_ty)}'", e)
                else:
                    if hint_ret is not None and self.assignable(hint_ret, body_ty):
                        self.coerce(rw_eb, hint_ret, body_ty)
                        ret_gt = hint_ret
                    else:
                        ret_gt = body_ty
                self.pop()
                ret_syn = e.ret if e.ret is not None else self._gtype_to_syntax(ret_gt)
                tail = (A.ExprStmt(rw_eb, e.line, e.col) if ret_gt.kind == "void"
                        else A.Return(rw_eb, e.line, e.col))
                fn = A.Function(fn_name, lifted_params, ret_syn, [ce_let, tail],
                                line=e.line, col=e.col)
                fn.src_file = self.cur_src_file
            else:
                rw_body = self._rewrite_lambda_captures(
                    copy.deepcopy(e.body), cap_map, "__ce", param_names)
                if e.ret is not None:
                    ret_gt = self.resolve(e.ret)
                    ret_syn = e.ret
                elif hint_ret is not None:
                    ret_gt = hint_ret
                    ret_syn = self._gtype_to_syntax(hint_ret)
                else:
                    ret_gt = T.VOID
                    ret_syn = A.Type("void")
                fn = A.Function(fn_name, lifted_params, ret_syn, [ce_let] + rw_body,
                                line=e.line, col=e.col)
                fn.src_file = self.cur_src_file
                self.check_function(fn)
                ret_gt = self.resolve(fn.ret)
        finally:
            (
                self.cur_fn,
                self._cur_params,
                self.scopes,
                self.cur_ret,
                self.fn_cnames,
                self.loop_depth,
                self._enclosing_locals,
                self._enclosing_vars,
                self._local_stack_closures,
            ) = saved

        fn._already_checked = True
        self.prog.items.append(fn)
        self._all_funcs[fn_name] = fn
        self.funcs[fn_name] = T.GType("func", params=tuple(lifted_param_types), ret=ret_gt)
        self.func_defs[fn_name] = fn
        sig_gt = T.GType("func", params=tuple(param_types), ret=ret_gt)
        self.closures[env_name] = {
            "fn_name": fn_name,
            "sig": sig_gt,
            "captures": [(cn, cgt, cm) for cn, cgt, cm, _ in cap_entries],
            "has_ref_capture": any(cm == "ref" for _, _, cm, _ in cap_entries),
        }
        e.is_closure = True
        e.closure_env = env_name
        e.closure_fn = fn_name
        e.captures = [(cn, cgt, cm) for cn, cgt, cm, _ in cap_entries]
        return T.GType("struct", name=env_name)
