"""G Language - Hạ mã tagged enum, match statement và match expression."""

from .. import ast_nodes as A
from .. import ir as I
from .. import types as T
from .common import IRGenError


class MatchMixin:
    def _emit_tagged_enum_val(self, en: str, vname: str, arg_exprs, node):
        """Khởi tạo giá trị tagged enum: cấp slot, ghi .tag và từng trường .data.<V>._i."""
        ety = T.GType("enum", name=en)
        slot = self.emit_val("alloca", [], ty=T.GType("ptr", elem=ety),
                             node=node, hint="ev")
        tag_ptr = self.emit_val(
            "fieldaddr", [slot, I.Value("const", const="tag", type=T.STR)],
            ty=T.GType("ptr", elem=T.I32), node=node, hint="tg", field="tag")
        self.emit("store", [tag_ptr, I.const_int(self.enums[en][vname], T.I32)],
                  node=node)
        ptypes = self.enum_payloads.get(en, {}).get(vname, [])
        for idx, (aexpr, pty) in enumerate(zip(arg_exprs, ptypes)):
            fp = self.emit_val(
                "fieldaddr",
                [slot, I.Value("const", const=f"data.{vname}._{idx}", type=T.STR)],
                ty=T.GType("ptr", elem=pty), node=node, hint="ep",
                field=f"data.{vname}._{idx}")
            if pty.kind == "array" and isinstance(pty.n, int):
                if isinstance(aexpr, A.ArrayLit):
                    self._store_array_lit(fp, aexpr, pty)
                else:
                    self.emit("memcpy", [fp, self.gen_expr(aexpr)], node=node)
            else:
                self.emit("store", [fp, self.gen_expr(aexpr)], node=node)
        return self.emit_val("load", [slot], ty=ety, node=node, hint="el")

    def _pat_variant_tag(self, p, en: str):
        """Trả về giá trị tag (int) của pattern trên tagged enum, hoặc None."""
        vp = getattr(p, "variant_pat", None)
        if vp is not None:
            return self.enums[vp[0]][vp[1]]
        if isinstance(p, A.Ident) and p.name in self.enums.get(en, {}):
            return self.enums[en][p.name]
        if isinstance(p, A.FieldAccess):
            v = self._enum_variant_name(p)
            if v is not None and v in self.enums.get(en, {}):
                return self.enums[en][v]
        return None

    def _bind_variant_payloads(self, subj_slot, vname: str, vbinds, node):
        """Trích xuất và gán các biến payload của biến thể vname vào scope hiện tại."""
        for idx, (vb_name, _vb_cname, vb_ty) in enumerate(vbinds):
            if vb_name is None:
                continue
            fp = self.emit_val(
                "fieldaddr",
                [subj_slot, I.Value("const", const=f"data.{vname}._{idx}", type=T.STR)],
                ty=T.GType("ptr", elem=vb_ty), node=node, hint="pf",
                field=f"data.{vname}._{idx}")
            if vb_ty.kind == "array" and isinstance(vb_ty.n, int):
                addr = self.emit_val("alloca", [], ty=T.GType("ptr", elem=vb_ty),
                                     node=node, hint="mb", name=vb_name)
                self.emit("memcpy", [addr, fp], node=node)
                self.declare(vb_name, addr, vb_ty)
            else:
                val = self.emit_val("load", [fp], ty=vb_ty, node=node, hint="pv")
                self._bind_match_var(vb_name, val, vb_ty, node)

    def _gen_tagged_match(self, st, subj, sty, is_expr=False, res_slot=None):
        """Sinh IR cho match / match-expression trên tagged enum."""
        subj_slot = self.emit_val("alloca", [], ty=T.GType("ptr", elem=sty),
                                  node=st, hint="ts")
        self.emit("store", [subj_slot, subj], node=st)
        tag_ptr = self.emit_val(
            "fieldaddr", [subj_slot, I.Value("const", const="tag", type=T.STR)],
            ty=T.GType("ptr", elem=T.I32), node=st, hint="tg", field="tag")
        subj_tag = self.emit_val("load", [tag_ptr], ty=T.I32, node=st, hint="tv")
        Lend = self.label("mxend" if is_expr else "mend")
        bindings = getattr(st, "bindings", None) or [None] * len(st.arms)
        used_end = False
        has_catchall = False

        for (pats, guard, body), bname in zip(st.arms, bindings):
            Lnext = self.label("mxnext" if is_expr else "mnext")
            if bname is None and pats is None:
                # Nhánh '_' (có thể có guard)
                if guard is None:
                    self.push_scope()
                    if is_expr:
                        self.emit("store", [res_slot, self.gen_expr(body)], node=st)
                        self.pop_scope()
                        self.term(I.Term("jump", labels=[Lend]))
                        used_end = True
                    else:
                        for s in body:
                            self.gen_stmt(s)
                        for d in reversed(self.pop_scope()):
                            self.gen_stmt(d, in_defer=True)
                        if self.blk is not None and self.blk.term is None:
                            self.term(I.Term("jump", labels=[Lend]))
                            used_end = True
                    has_catchall = True
                    break
                g = self.gen_expr(guard)
                Lhit = self.label("mhit")
                self.term(I.Term("branch", [g], [Lhit, Lnext], line=st.line, col=st.col))
                self.start(self.block(Lhit))
                self.push_scope()
                if is_expr:
                    self.emit("store", [res_slot, self.gen_expr(body)], node=st)
                    self.pop_scope()
                    self.term(I.Term("jump", labels=[Lend]))
                    used_end = True
                else:
                    for s in body:
                        self.gen_stmt(s)
                    for d in reversed(self.pop_scope()):
                        self.gen_stmt(d, in_defer=True)
                    if self.blk is not None and self.blk.term is None:
                        self.term(I.Term("jump", labels=[Lend]))
                        used_end = True
                self.start(self.block(Lnext))
                continue

            if bname is not None:
                self.push_scope()
                self._bind_match_var(bname, subj, sty, st)
                if guard is None:
                    if is_expr:
                        self.emit("store", [res_slot, self.gen_expr(body)], node=st)
                        self.pop_scope()
                        self.term(I.Term("jump", labels=[Lend]))
                        used_end = True
                    else:
                        for s in body:
                            self.gen_stmt(s)
                        for d in reversed(self.pop_scope()):
                            self.gen_stmt(d, in_defer=True)
                        if self.blk is not None and self.blk.term is None:
                            self.term(I.Term("jump", labels=[Lend]))
                            used_end = True
                    has_catchall = True
                    break
                g = self.gen_expr(guard)
                Lhit = self.label("mhit")
                self.term(I.Term("branch", [g], [Lhit, Lnext], line=st.line, col=st.col))
                self.start(self.block(Lhit))
                if is_expr:
                    self.emit("store", [res_slot, self.gen_expr(body)], node=st)
                    self.pop_scope()
                    self.term(I.Term("jump", labels=[Lend]))
                    used_end = True
                else:
                    for s in body:
                        self.gen_stmt(s)
                    for d in reversed(self.pop_scope()):
                        self.gen_stmt(d, in_defer=True)
                    if self.blk is not None and self.blk.term is None:
                        self.term(I.Term("jump", labels=[Lend]))
                        used_end = True
                self.start(self.block(Lnext))
                continue

            # Pattern biến thể (có thể 1 pattern có payload binding, hoặc nhiều pattern nối bằng '|')
            vp0 = getattr(pats[0], "variant_pat", None) if len(pats) == 1 else None
            if vp0 is not None:
                en, vname, vbinds = vp0
                tag_val = self.enums[en][vname]
                cond = self.emit_val("eq", [subj_tag, I.const_int(tag_val, T.I32)],
                                     ty=T.BOOL, node=pats[0], hint="tc")
                Lbind = self.label("mbind")
                self.term(I.Term("branch", [cond], [Lbind, Lnext],
                                 line=st.line, col=st.col))
                self.start(self.block(Lbind))
                self.push_scope()
                self._bind_variant_payloads(subj_slot, vname, vbinds, pats[0])
                if guard is not None:
                    g = self.gen_expr(guard)
                    Lhit = self.label("mhit")
                    self.term(I.Term("branch", [g], [Lhit, Lnext],
                                     line=st.line, col=st.col))
                    self.start(self.block(Lhit))
                if is_expr:
                    self.emit("store", [res_slot, self.gen_expr(body)], node=st)
                    self.pop_scope()
                    self.term(I.Term("jump", labels=[Lend]))
                    used_end = True
                else:
                    for s in body:
                        self.gen_stmt(s)
                    for d in reversed(self.pop_scope()):
                        self.gen_stmt(d, in_defer=True)
                    if self.blk is not None and self.blk.term is None:
                        self.term(I.Term("jump", labels=[Lend]))
                        used_end = True
                self.start(self.block(Lnext))
                continue

            # Pattern đơn vị hoặc tổ hợp '|' không binding biến
            acc = None
            for p in pats:
                tv = self._pat_variant_tag(p, sty.name)
                c = self.emit_val("eq", [subj_tag, I.const_int(tv, T.I32)],
                                  ty=T.BOOL, node=p, hint="tc")
                acc = c if acc is None else self.emit_val(
                    "lor", [acc, c], ty=T.BOOL, node=st, hint="or")
            if guard is not None:
                g = self.gen_expr(guard)
                acc = self.emit_val("land", [acc, g], ty=T.BOOL, node=st, hint="gd")
            Lhit = self.label("mhit")
            self.term(I.Term("branch", [acc], [Lhit, Lnext], line=st.line, col=st.col))
            self.start(self.block(Lhit))
            self.push_scope()
            if is_expr:
                self.emit("store", [res_slot, self.gen_expr(body)], node=st)
                self.pop_scope()
                self.term(I.Term("jump", labels=[Lend]))
                used_end = True
            else:
                for s in body:
                    self.gen_stmt(s)
                for d in reversed(self.pop_scope()):
                    self.gen_stmt(d, in_defer=True)
                if self.blk is not None and self.blk.term is None:
                    self.term(I.Term("jump", labels=[Lend]))
                    used_end = True
            self.start(self.block(Lnext))

        if not has_catchall:
            self.term(I.Term("jump", labels=[Lend]))
            used_end = True
        if used_end:
            self.start(self.block(Lend))
        else:
            self.blk = None
            self._dead = True

    def gen_match(self, st: A.Match):
        """match — 'switch' khi mọi pattern là hằng nguyên, ngược lại chuỗi branch."""
        subj, sty = self._match_subject(st)
        if sty.kind == "enum" and sty.name in self.tagged_enums:
            self._gen_tagged_match(st, subj, sty, is_expr=False)
            return
        Lend = self.label("mend")

        # Binding kiểu Rust ('x =>' / 'x if x > 0 =>'): checker ghi tên C của
        # biến vào st.bindings, song song với arms. Nhánh có binding luôn KHỚP
        # (điều kiện chỉ còn guard) và phải thấy biến đó trong phạm vi.
        bindings = getattr(st, "bindings", None) or [None] * len(st.arms)
        arm_labels, cases, default = [], [], None
        simple = True
        for arm, bname in zip(st.arms, bindings):
            pats = arm[0]
            lbl = self.label("arm")
            arm_labels.append(lbl)
            if bname is not None:
                simple = False
                if arm[1] is None:
                    default = lbl       # binding trần = bắt tất cả
                continue
            if pats is None:
                default = lbl
                continue
            if arm[1] is not None:          # có guard -> không dùng switch được
                simple = False
            for p in pats:
                cv = self._const_pat(p)
                if cv is None:
                    simple = False
                else:
                    cases.append((cv, lbl))

        if simple and cases and sty.kind in ("int", "char", "enum", "bool"):
            labels = [l for _, l in cases]
            labels.append(default or Lend)
            self.term(I.Term("switch", [subj], labels,
                             extra={"cases": [c for c, _ in cases]},
                             line=st.line, col=st.col))
        else:
            # chuỗi so sánh tuần tự
            for i, arm in enumerate(st.arms):
                pats, guard, _ = arm
                bname = bindings[i]
                if bname is None and pats is None:
                    self.term(I.Term("jump", labels=[arm_labels[i]]))
                    break
                Lnext = self.label("mnext")
                if bname is not None:
                    # Biến binding phải có trong phạm vi TRƯỚC khi tính guard.
                    self._bind_match_var(bname, subj, sty, st)
                    if guard is None:
                        self.term(I.Term("jump", labels=[arm_labels[i]]))
                        break
                    acc = self.gen_expr(guard)
                else:
                    acc = None
                    for p in pats:
                        c = self._pat_cond(p, subj, sty)
                        acc = c if acc is None else self.emit_val(
                            "lor", [acc, c], ty=T.BOOL, node=st, hint="or")
                    if guard is not None:
                        g = self.gen_expr(guard)
                        acc = self.emit_val("land", [acc, g], ty=T.BOOL,
                                            node=st, hint="gd") \
                            if acc is not None else g
                self.term(I.Term("branch", [acc], [arm_labels[i], Lnext],
                                 line=st.line, col=st.col))
                self.start(self.block(Lnext))
            else:
                self.term(I.Term("jump", labels=[default or Lend]))
            if default is not None and self.blk.term is None:
                self.term(I.Term("jump", labels=[default]))

        used_end = False
        for i, arm in enumerate(st.arms):
            self.start(self.block(arm_labels[i]))
            self.push_scope()
            for s in arm[2]:
                self.gen_stmt(s)
            for d in reversed(self.pop_scope()):
                self.gen_stmt(d, in_defer=True)
            # Nhánh nào cũng return/break thì KHÔNG nhảy tới Lend — nếu không
            # Lend trở thành block không thể tới (verifier bắt).
            if self.blk is not None and self.blk.term is None:
                self.term(I.Term("jump", labels=[Lend]))
                used_end = True
        # Nhánh mặc định khuyết: switch/branch cuối vẫn trỏ tới Lend.
        if default is None:
            used_end = True
        if used_end:
            self.start(self.block(Lend))
        else:
            # Mọi nhánh đều thoát (return/break) và có nhánh mặc định: KHÔNG tạo
            # block Lend — tạo ra sẽ thành block không thể tới. Mã sau match
            # (nếu có) nằm trong vùng chết.
            self.blk = None
            self._dead = True

    def _type_arg_gtype(self, a):
        """Đối số ở VỊ TRÍ KIỂU của g_alloc/g_realloc -> GType."""
        if isinstance(a, A.Ident):
            if a.name in self.structs:
                return T.GType("struct", name=a.name)
            if a.name in self.enums:
                return T.GType("enum", name=a.name)
            prim = self._resolve_syntax(A.Type(a.name))
            if prim is not None and prim.kind != "unknown":
                return prim
        if isinstance(a, A.Unary) and a.op == "*":
            inner = self._type_arg_gtype(a.operand)
            return T.GType("ptr", elem=inner) if inner is not None else None
        gt = self.gtype(a)
        return gt if gt.kind != "unknown" else None

    def _gen_arith_builtin(self, e, fname, ty):
        """abs/min/max/clamp -> so sánh + select (lệnh IR thật).

        Đối số được VẬT HOÁ vào temp trước: 'min(f(), g())' chỉ được gọi f/g một
        lần, còn macro C của runtime đánh giá lại đối số nhiều lần."""
        vals = [self.gen_expr(a) for a in e.args]
        if fname == "abs" and len(vals) == 1:
            x = vals[0]
            zero = I.const_int(0, ty)
            neg = self.emit_val("neg", [x], ty=ty, node=e, hint="ng")
            c = self.emit_val("lt", [x, zero], ty=T.BOOL, node=e, hint="ac")
            return self.emit_val("select", [c, neg, x], ty=ty, node=e, hint="ab")
        if fname in ("min", "max") and len(vals) == 2:
            a0, a1 = vals
            op = "lt" if fname == "min" else "gt"
            c = self.emit_val(op, [a0, a1], ty=T.BOOL, node=e, hint="mc")
            return self.emit_val("select", [c, a0, a1], ty=ty, node=e, hint="mm")
        if fname == "clamp" and len(vals) == 3:
            x, lo, hi = vals
            c1 = self.emit_val("lt", [x, lo], ty=T.BOOL, node=e, hint="cl")
            t1 = self.emit_val("select", [c1, lo, x], ty=ty, node=e, hint="c1")
            c2 = self.emit_val("gt", [t1, hi], ty=T.BOOL, node=e, hint="ch")
            return self.emit_val("select", [c2, hi, t1], ty=ty, node=e, hint="c2")
        return self.emit_val("intrinsic", vals, ty=ty, node=e, hint="mi",
                             name=fname, argc=len(vals))

    def _bind_match_var(self, bname, subj, sty, node):
        """Đưa biến binding của một nhánh match vào phạm vi (trỏ tới subject)."""
        addr = self.emit_val("alloca", [], ty=T.GType("ptr", elem=sty),
                             node=node, hint="mb", name=bname)
        self.emit("store", [addr, subj], node=node)
        self.declare(bname, addr, sty)

    def _match_subject(self, node):
        """(giá trị, kiểu) của biểu thức được match, TỰ DEREF khi cần.

        'match self' trong 'impl' của enum có subject kiểu '*Enum'; checker đánh
        dấu 'deref_subject'. Bỏ qua dấu đó thì so sánh diễn ra trên ĐỊA CHỈ chứ
        không phải giá trị -> chọn nhầm nhánh (in 'lam' thay vì 'lục')."""
        sty = self.gtype(node.subject)
        v = self.gen_expr(node.subject)
        if getattr(node, "deref_subject", False) or (
                sty.kind == "ptr" and sty.elem is not None
                and sty.elem.kind in ("enum", "int", "char", "bool")):
            inner = sty.elem if sty.elem is not None else T.I32
            v = self.emit_val("load", [v], ty=inner, node=node, hint="ds")
            sty = inner
        return v, sty

    def _const_pat(self, p):
        cv = getattr(p, "const_value", None)
        if cv is not None:
            return cv
        if isinstance(p, A.IntLit):
            try:
                return int(p.value, 0)
            except ValueError:
                return None
        if isinstance(p, A.CharLit):
            return ord(p.value) if len(p.value) == 1 else None
        if isinstance(p, A.BoolLit):
            return int(p.value)
        if isinstance(p, A.Ident) and p.name in self.enum_of_variant:
            return self.enums[self.enum_of_variant[p.name]][p.name]
        if isinstance(p, A.FieldAccess):
            v = self._enum_variant_name(p)
            if v is not None:
                return self.enums[self.enum_of_variant[v]][v]
        return None

    def _enum_variant_name(self, e):
        """Tên biến thể của 'Enum.Variant' (checker ghi tuple (Kiểu, Tên))."""
        ev = getattr(e, "enum_variant", None)
        if isinstance(ev, tuple) and len(ev) == 2:
            ev = ev[1]
        if isinstance(ev, str) and ev in self.enum_of_variant:
            return ev
        if (getattr(e, "is_enum_variant", False)
                and getattr(e, "field", None) in self.enum_of_variant):
            return e.field
        return None

    def _pat_cond(self, p, subj, sty):
        if isinstance(p, A.RangePat):
            lo = self.gen_expr(p.lo)
            hi = self.gen_expr(p.hi)
            c1 = self.emit_val("ge", [subj, lo], ty=T.BOOL, node=p, hint="lo")
            c2 = self.emit_val("le" if p.inclusive else "lt", [subj, hi],
                               ty=T.BOOL, node=p, hint="hi")
            return self.emit_val("land", [c1, c2], ty=T.BOOL, node=p, hint="rg")
        if sty.kind == "str":
            v = self.gen_expr(p)
            return self.emit_val("call", [subj, v], ty=T.BOOL, node=p,
                                 hint="se", callee="g_str_eq")
        return self.emit_val("eq", [subj, self.gen_expr(p)], ty=T.BOOL,
                             node=p, hint="pe")


    def gen_match_expr(self, e, ty):
        res = self.emit_val("alloca", [], ty=T.GType("ptr", elem=ty),
                            node=e, hint="mv")
        subj, sty = self._match_subject(e)
        if sty.kind == "enum" and sty.name in self.tagged_enums:
            self._gen_tagged_match(e, subj, sty, is_expr=True, res_slot=res)
            return self.emit_val("load", [res], ty=ty, node=e, hint="mr")
        Lend = self.label("mxend")
        bindings = getattr(e, "bindings", None) or [None] * len(e.arms)
        for (pats, guard, val), bname in zip(e.arms, bindings):
            if bname is None and pats is None:
                self.emit("store", [res, self.gen_expr(val)], node=e)
                self.term(I.Term("jump", labels=[Lend]))
                break
            Lhit, Lnext = self.label("mxhit"), self.label("mxnext")
            if bname is not None:
                # Binding phải vào phạm vi trước cả guard lẫn giá trị nhánh.
                self.push_scope()
                self._bind_match_var(bname, subj, sty, e)
                if guard is None:
                    self.emit("store", [res, self.gen_expr(val)], node=e)
                    self.pop_scope()
                    self.term(I.Term("jump", labels=[Lend]))
                    break
                acc = self.gen_expr(guard)
                self.term(I.Term("branch", [acc], [Lhit, Lnext]))
                self.start(self.block(Lhit))
                self.emit("store", [res, self.gen_expr(val)], node=e)
                self.pop_scope()
                self.term(I.Term("jump", labels=[Lend]))
                self.start(self.block(Lnext))
                continue
            acc = None
            for p in pats:
                c = self._pat_cond(p, subj, sty)
                acc = c if acc is None else self.emit_val(
                    "lor", [acc, c], ty=T.BOOL, node=e, hint="or")
            if guard is not None:
                g = self.gen_expr(guard)
                acc = self.emit_val("land", [acc, g], ty=T.BOOL, node=e, hint="gd")
            self.term(I.Term("branch", [acc], [Lhit, Lnext]))
            self.start(self.block(Lhit))
            self.emit("store", [res, self.gen_expr(val)], node=e)
            self.term(I.Term("jump", labels=[Lend]))
            self.start(self.block(Lnext))
        self.term(I.Term("jump", labels=[Lend]))
        self.start(self.block(Lend))
        return self.emit_val("load", [res], ty=ty, node=e, hint="mr")
