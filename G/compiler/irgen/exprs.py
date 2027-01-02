"""G Language - Hạ mã biểu thức và địa chỉ lvalue."""

from .. import ast_nodes as A
from .. import ir as I
from .. import types as T
from .common import IRGenError


class ExprsMixin:
    # ------------------------------------------------------------------
    # địa chỉ (lvalue)
    # ------------------------------------------------------------------
    def gen_addr(self, e):
        """Trả về (Value địa chỉ, GType của ô nhớ)."""
        if isinstance(e, A.Ident):
            # Biến thể enum ('Red') là HẰNG, không phải ô nhớ — phải vật hoá vào
            # ô tạm trước khi lấy địa chỉ. Trước đây nó rơi vào nhánh 'global' và
            # sinh 'Color__is_red(Red)', tức truyền giá trị 0 làm CON TRỎ.
            if (getattr(e, "is_enum_variant", False)
                    or e.name in self.enum_of_variant):
                ty = self.gtype(e)
                addr = self.emit_val("alloca", [], ty=T.GType("ptr", elem=ty),
                                     node=e, hint="ev")
                self.emit("store", [addr, self.gen_expr(e)], node=e)
                return addr, ty
            found = self.lookup(e.name)
            if found is not None:
                return found
            ty = self.gtype(e)
            return I.Value("global", name=e.name,
                           type=T.GType("ptr", elem=ty)), ty
        if isinstance(e, A.FieldAccess):
            if self._enum_variant_name(e) is not None:
                # 'Enum.Variant' là HẰNG, không phải ô nhớ -> vật hoá.
                ty = self.gtype(e)
                addr = self.emit_val("alloca", [], ty=T.GType("ptr", elem=ty),
                                     node=e, hint="ev")
                self.emit("store", [addr, self.gen_expr(e)], node=e)
                return addr, ty
            base_ty = self.gtype(e.base)
            if base_ty.kind == "ptr":
                base = self.gen_expr(e.base)
                sname = base_ty.elem.name if base_ty.elem is not None else ""
            else:
                base, bt = self.gen_addr(e.base)
                sname = bt.name if bt is not None else ""
            fty = self.gtype(e)
            addr = self.emit_val("fieldaddr",
                                 [base, I.Value("const", const=e.field, type=T.STR)],
                                 ty=T.GType("ptr", elem=fty), node=e, hint="fa",
                                 struct=sname, field=e.field)
            return addr, fty
        if isinstance(e, A.Index):
            bt = self.gtype(e.base)
            ety = self.gtype(e)
            if bt.kind == "slice":
                # Chỉ số trên SLICE: lấy GIÁ TRỊ slice (ptr+len) rồi kiểm biên
                # bằng độ dài mang theo. KHÔNG được elemaddr trên ô alloca giữ
                # slice — đó là địa chỉ của handle, không phải của dữ liệu.
                sv = self.gen_expr(e.base)
                idx = self.gen_expr(e.index)
                self.emit("check", [idx, sv], node=e, kind="slice_bounds")
                addr = self.emit_val("elemaddr", [sv, idx],
                                     ty=T.GType("ptr", elem=ety), node=e,
                                     hint="sa", on="slice")
                return addr, ety
            # 'str' cũng là con trỏ (const char*): phải LẤY GIÁ TRỊ rồi index.
            # Trước đây nó rơi vào nhánh gen_addr -> index trên ĐỊA CHỈ của biến
            # giữ chuỗi, đọc ra rác.
            if (bt.kind in ("ptr", "str")
                    or (bt.kind == "array" and bt.n == "dyn")):
                base = self.gen_expr(e.base)
            else:
                base, _ = self.gen_addr(e.base)
            idx = self.gen_expr(e.index)
            if bt.kind == "array" and isinstance(bt.n, int):
                self.emit("check", [idx, I.const_int(bt.n)], node=e, kind="bounds")
            addr = self.emit_val("elemaddr", [base, idx],
                                 ty=T.GType("ptr", elem=ety), node=e, hint="ea")
            return addr, ety
        if isinstance(e, A.Unary) and e.op == "*":
            p = self.gen_expr(e.operand)
            pt = self.gtype(e.operand)
            ety = pt.elem if pt.elem is not None else self.gtype(e)
            return p, ety
        # rvalue: vật hoá vào ô tạm rồi lấy địa chỉ
        ty = self.gtype(e)
        addr = self.emit_val("alloca", [], ty=T.GType("ptr", elem=ty),
                             node=e, hint="tmp")
        self.emit("store", [addr, self.gen_expr(e)], node=e)
        return addr, ty

    def gen_addr_or_value(self, e):
        """Mảng: trả địa chỉ. Con trỏ: trả chính giá trị con trỏ."""
        ty = self.gtype(e)
        if ty.kind == "array" and isinstance(ty.n, int):
            return self.gen_addr(e)
        return self.gen_expr(e), ty

    # ------------------------------------------------------------------
    # biểu thức
    # ------------------------------------------------------------------
    def gen_expr(self, e, want_value=True):
        ts = getattr(e, "to_slice", None)
        if ts is not None:
            # Chuyển ngầm mảng tĩnh -> slice (checker đánh dấu). Hạ tường minh
            # thành 'makeslice' để backend không phải tự suy ra.
            n, mut = ts
            gt = self.gtype(e)
            sty = T.slice_of(gt.elem, mutable=mut)
            try:
                addr, _ = self.gen_addr(e)
            except IRGenError:
                addr = self._gen_expr_inner(e)
            return self.emit_val("intrinsic", [addr, I.const_int(0),
                                               I.const_int(n)],
                                 ty=sty, node=e, hint="sl", name="makeslice")
        cc = getattr(e, "_coerce_to_closure", None)
        if cc is not None:
            clo_ty, fn_name = cc
            if isinstance(e, (A.Ident, A.FieldAccess, A.Index)):
                env_addr, _ = self.gen_addr(e)
            else:
                env_ty = self.gtype(e)
                env_addr = self.emit_val("alloca", [], ty=T.GType("ptr", elem=env_ty),
                                         node=e, hint="evslot")
                self.emit("store", [env_addr, self._gen_expr_inner(e, True)], node=e)
            void_ptr = T.ptr_of(T.VOID)
            env_void = self.emit_val("bitcast", [env_addr], ty=void_ptr,
                                     node=e, hint="ev", to_c="void*")
            return self._pack_closure_fat(clo_ty, fn_name, env_void, e)
        cs = getattr(e, "_coerce_to_closure_static", None)
        if cs is not None:
            clo_ty, adapt_name = cs
            void_ptr = T.ptr_of(T.VOID)
            return self._pack_closure_fat(clo_ty, adapt_name,
                                          I.Value("const", const=None, type=void_ptr), e)
        cd = getattr(e, "_coerce_to_closure_dyn", None)
        if cd is not None:
            clo_ty, adapt_name = cd
            fp_val = self._gen_expr_inner(e, True)
            void_ptr = T.ptr_of(T.VOID)
            env_void = self.emit_val("cast", [fp_val], ty=void_ptr,
                                     node=e, hint="fpv", to_c="void*")
            return self._pack_closure_fat(clo_ty, adapt_name, env_void, e)
        return self._gen_expr_inner(e, want_value)

    def _pack_closure_fat(self, clo_ty: T.GType, fn_name: str, env_void: I.Value, node):
        """Đóng gói 2 từ '{ __fn, __env }' trên stack cho kiểu closure 'Fn(...)'."""
        void_ptr = T.ptr_of(T.VOID)
        fn_field_ty = T.GType("func", params=(void_ptr,) + tuple(clo_ty.params), ret=clo_ty.ret)
        slot = self.emit_val("alloca", [], ty=T.GType("ptr", elem=clo_ty),
                             node=node, hint="clo")
        f_fn = self.emit_val(
            "fieldaddr", [slot, I.Value("const", const="__fn", type=T.STR)],
            ty=T.GType("ptr", elem=fn_field_ty), node=node, hint="cfn",
            struct=clo_ty.name, field="__fn")
        self.emit("store", [f_fn, I.Value("func", name=fn_name, type=fn_field_ty)], node=node)
        f_env = self.emit_val(
            "fieldaddr", [slot, I.Value("const", const="__env", type=T.STR)],
            ty=T.GType("ptr", elem=void_ptr), node=node, hint="cenv",
            struct=clo_ty.name, field="__env")
        self.emit("store", [f_env, env_void], node=node)
        return self.emit_val("load", [slot], ty=clo_ty, node=node, hint="clv")

    def _gen_expr_inner(self, e, want_value=True):
        ty = self.gtype(e)

        if isinstance(e, A.IntLit):
            try:
                return I.const_int(int(e.value, 0), ty)
            except ValueError:
                return I.const_int(0, ty)
        if isinstance(e, A.FloatLit):
            return I.const_float(e.value, ty)
        if isinstance(e, A.BoolLit):
            return I.const_bool(e.value)
        if isinstance(e, A.StrLit):
            return I.const_str(e.value)
        if isinstance(e, A.CharLit):
            return I.Value("const", const=e.value, type=T.CHAR)
        if isinstance(e, A.NullLit):
            return I.const_null(ty)

        if isinstance(e, A.Ident):
            ev = getattr(e, "enum_variant", None)
            if ev is not None:
                en, v = ev
                if en in self.tagged_enums:
                    return self._emit_tagged_enum_val(en, v, [], e)
                return I.Value("const", const=self.enums[en][v],
                               type=T.GType("enum", name=en))
            if getattr(e, "is_enum_variant", False) or e.name in self.enum_of_variant:
                en = self.enum_of_variant.get(e.name)
                if en is not None:
                    if en in self.tagged_enums:
                        return self._emit_tagged_enum_val(en, e.name, [], e)
                    return I.Value("const", const=self.enums[en][e.name],
                                   type=T.GType("enum", name=en))
            found = self.lookup(e.name)
            if found is None:
                if ty.kind == "func" or getattr(e, "is_fn", False):
                    return I.Value("func", name=e.name, type=ty)
                g = I.Value("global", name=e.name, type=T.GType("ptr", elem=ty))
                return self.emit_val("load", [g], ty=ty, node=e, hint="gl")
            addr, vty = found
            if vty.kind == "array":
                return addr            # mảng dùng ở dạng địa chỉ
            return self.emit_val("load", [addr], ty=vty, node=e, hint="ld")

        if isinstance(e, A.Binary):
            return self.gen_binary(e)
        if isinstance(e, A.Unary):
            return self.gen_unary(e)
        if isinstance(e, A.Ternary):
            return self.gen_ternary(e)
        if isinstance(e, A.Cast):
            v = self.gen_expr(e.expr)
            return self.emit_val("cast", [v], ty=ty, node=e, hint="cs",
                                 to=str(ty), frm=str(self.gtype(e.expr)))
        if isinstance(e, A.Index):
            addr, ety = self.gen_addr(e)
            if ety.kind == "array":
                return addr
            return self.emit_val("load", [addr], ty=ety, node=e, hint="ix")
        if isinstance(e, A.FieldAccess):
            ev = getattr(e, "enum_variant", None)
            if ev is not None:
                en, v = ev
                if en in self.tagged_enums:
                    return self._emit_tagged_enum_val(en, v, [], e)
                return I.Value("const", const=self.enums[en][v],
                               type=T.GType("enum", name=en))
            v = self._enum_variant_name(e)
            if v is not None:
                en = self.enum_of_variant[v]
                if en in self.tagged_enums:
                    return self._emit_tagged_enum_val(en, v, [], e)
                return I.Value("const", const=self.enums[en][v],
                               type=T.GType("enum", name=en))
            addr, fty = self.gen_addr(e)
            if fty.kind == "array":
                return addr
            return self.emit_val("load", [addr], ty=fty, node=e, hint="fl")
        if isinstance(e, A.Call) or isinstance(e, A.MethodCall):
            return self.gen_call(e, want_value)
        if isinstance(e, A.StructLit):
            return self.gen_struct_lit(e, ty)
        if isinstance(e, A.ArrayLit):
            addr = self.emit_val("alloca", [], ty=T.GType("ptr", elem=ty),
                                 node=e, hint="al")
            self._store_array_lit(addr, e, ty)
            return addr
        if isinstance(e, A.SizeOf):
            # Gấp thành HẰNG bằng engine bố cục theo target — backend không phải
            # nhờ 'sizeof' của C, và con số giống nhau ở mọi backend.
            # 'sizeof(x)' với x là BIẾN cũng được parser dựng thành A.SizeOf
            # (tên trần không phân biệt được kiểu/biến), nên phải tra biến trước.
            gt = None
            if getattr(e.type, "resolved", None) is None:
                found = self.lookup(getattr(e.type, "name", ""))
                if found is not None:
                    gt = found[1]
            if gt is None:
                gt = self.resolve(e.type)
            n = self._layout_of(gt, align=getattr(e, "align", False))
            if n is not None:
                return I.const_int(n, T.USIZE)
            return self.emit_val("intrinsic", [], ty=T.USIZE, node=e, hint="sz",
                                 name="alignof" if getattr(e, "align", False)
                                 else "sizeof", arg=str(self.resolve(e.type)))
        if isinstance(e, A.SizeOfExpr):
            n = self._layout_of(self.gtype(e.expr))
            if n is not None:
                return I.const_int(n, T.USIZE)
            return self.emit_val("intrinsic", [], ty=T.USIZE, node=e, hint="sz",
                                 name="sizeof", arg=str(self.gtype(e.expr)))
        if isinstance(e, A.Lambda):
            if getattr(e, "is_closure", False):
                env_name = e.closure_env
                slot = self.emit_val("alloca", [], ty=T.GType("ptr", elem=ty),
                                     node=e, hint="env")
                for cname, cgt, cmode in e.captures:
                    found = self.lookup(cname)
                    if found is None:
                        raise IRGenError(f"không tìm thấy biến bị bắt '{cname}' trong irgen")
                    caddr, _ = found
                    fgt = T.ptr_of(cgt) if cmode == "ref" else cgt
                    fa = self.emit_val(
                        "fieldaddr", [slot, I.Value("const", const=cname, type=T.STR)],
                        ty=T.GType("ptr", elem=fgt), node=e, hint="cf",
                        struct=env_name, field=cname)
                    if cmode == "ref":
                        self.emit("store", [fa, caddr], node=e)
                    elif cgt.kind == "array" and isinstance(cgt.n, int):
                        self.emit("memcpy", [fa, caddr], node=e, elem=cgt)
                    else:
                        cv = self.emit_val("load", [caddr], ty=cgt, node=e, hint="cv")
                        self.emit("store", [fa, cv], node=e)
                return self.emit_val("load", [slot], ty=ty, node=e, hint="cl")
            return I.Value("func", name=e.lifted_name, type=ty)
        if isinstance(e, A.TryExpr):
            # 'v try': hỗ trợ tagged enum Result<T, E>, Option<T>, và struct Result cũ.
            tk = getattr(e, "try_kind", "struct")
            if tk in ("enum_result", "enum_option"):
                re_name = getattr(e, "ret_enum", None)
                ok_var = "Ok" if tk == "enum_result" else "Some"
                err_var = "Err" if tk == "enum_result" else "None"
                val = self.gen_expr(e.expr)
                vt = self.gtype(e.expr)
                slot = self.emit_val("alloca", [], ty=T.GType("ptr", elem=vt),
                                     node=e, hint="tr")
                self.emit("store", [slot, val], node=e)
                tagp = self.emit_val(
                    "fieldaddr", [slot, I.Value("const", const="tag", type=T.STR)],
                    ty=T.GType("ptr", elem=T.I32), node=e, hint="tg", field="tag")
                tag = self.emit_val("load", [tagp], ty=T.I32, node=e, hint="tv")
                is_ok = self.emit_val(
                    "eq", [tag, I.const_int(self.enums[vt.name][ok_var], T.I32)],
                    ty=T.BOOL, node=e, hint="to")
                Lok, Lbad = self.label("try_ok"), self.label("try_bad")
                self.term(I.Term("branch", [is_ok], [Lok, Lbad],
                                 line=e.line, col=e.col))
                self.start(self.block(Lbad))
                if re_name is not None:
                    rty = T.GType("enum", name=re_name)
                    rslot = self.emit_val("alloca", [], ty=T.GType("ptr", elem=rty),
                                          node=e, hint="tf")
                    rtagp = self.emit_val(
                        "fieldaddr",
                        [rslot, I.Value("const", const="tag", type=T.STR)],
                        ty=T.GType("ptr", elem=T.I32), node=e, hint="rt", field="tag")
                    self.emit("store", [rtagp, I.const_int(self.enums[re_name][err_var], T.I32)],
                              node=e)
                    if tk == "enum_result":
                        ety = self.enum_payloads[vt.name]["Err"][0]
                        ep = self.emit_val(
                            "fieldaddr",
                            [slot, I.Value("const", const="data.Err._0", type=T.STR)],
                            ty=T.GType("ptr", elem=ety), node=e, hint="te",
                            field="data.Err._0")
                        ev = self.emit_val("load", [ep], ty=ety, node=e, hint="ev")
                        rp = self.emit_val(
                            "fieldaddr",
                            [rslot, I.Value("const", const="data.Err._0", type=T.STR)],
                            ty=T.GType("ptr", elem=ety), node=e, hint="rw",
                            field="data.Err._0")
                        self.emit("store", [rp, ev], node=e)
                    rv = self.emit_val("load", [rslot], ty=rty, node=e, hint="rv")
                    self._flush_defers_upto(0)
                    self.term(I.Term("ret", [rv], line=e.line, col=e.col))
                else:
                    self.term(I.Term("unreach"))
                self.start(self.block(Lok))
                vp = self.emit_val(
                    "fieldaddr",
                    [slot, I.Value("const", const=f"data.{ok_var}._0", type=T.STR)],
                    ty=T.GType("ptr", elem=ty), node=e, hint="tp",
                    field=f"data.{ok_var}._0")
                if ty.kind == "array":
                    return vp
                return self.emit_val("load", [vp], ty=ty, node=e, hint="tl")
            rs = getattr(e, "ret_struct", None)
            val = self.gen_expr(e.expr)
            vt = self.gtype(e.expr)
            slot = self.emit_val("alloca", [], ty=T.GType("ptr", elem=vt),
                                 node=e, hint="tr")
            self.emit("store", [slot, val], node=e)
            okp = self.emit_val("fieldaddr",
                                [slot, I.Value("const", const="ok", type=T.STR)],
                                ty=T.GType("ptr", elem=T.BOOL), node=e,
                                hint="tk", struct=vt.name, field="ok")
            ok = self.emit_val("load", [okp], ty=T.BOOL, node=e, hint="to")
            Lok, Lbad = self.label("try_ok"), self.label("try_bad")
            self.term(I.Term("branch", [ok], [Lok, Lbad],
                             line=e.line, col=e.col))
            self.start(self.block(Lbad))
            if rs is not None:
                rty = T.GType("struct", name=rs)
                rslot = self.emit_val("alloca", [], ty=T.GType("ptr", elem=rty),
                                      node=e, hint="tf")
                # Ô mới cấp KHÔNG được coi là đã zero: backend C dùng compound
                # literal (tự zero) còn 'alloca' của LLVM cho bộ nhớ RÁC. Ghi 0
                # tường minh cho mọi trường không phải 'ok'/'err'.
                for fn_, ft_ in (self._struct_fields(rs) or []):
                    if fn_ in ("ok", "err"):
                        continue
                    zp = self.emit_val(
                        "fieldaddr",
                        [rslot, I.Value("const", const=fn_, type=T.STR)],
                        ty=T.GType("ptr", elem=ft_), node=e, hint="tz",
                        struct=rs, field=fn_)
                    self.emit("store", [zp, I.undef(ft_)], node=e)
                # Kiểu của 'err' phải là kiểu THẬT: dùng T.UNKNOWN thì backend
                # sinh 'int' và sao chép sai kích thước (segfault với 'str').
                ety = self._struct_field_type(vt.name, "err") or T.STR
                ep = self.emit_val(
                    "fieldaddr", [slot, I.Value("const", const="err", type=T.STR)],
                    ty=T.GType("ptr", elem=ety), node=e, hint="te",
                    struct=vt.name, field="err")
                ev = self.emit_val("load", [ep], ty=ety, node=e, hint="tv")
                fp = self.emit_val(
                    "fieldaddr", [rslot, I.Value("const", const="err", type=T.STR)],
                    ty=T.GType("ptr", elem=ety), node=e, hint="tw",
                    struct=rs, field="err")
                self.emit("store", [fp, ev], node=e)
                op = self.emit_val(
                    "fieldaddr", [rslot, I.Value("const", const="ok", type=T.STR)],
                    ty=T.GType("ptr", elem=T.BOOL), node=e, hint="tb",
                    struct=rs, field="ok")
                self.emit("store", [op, I.const_bool(False)], node=e)
                rv = self.emit_val("load", [rslot], ty=rty, node=e, hint="tr")
                self._flush_defers_upto(0)
                self.term(I.Term("ret", [rv], line=e.line, col=e.col))
            else:
                self.term(I.Term("unreach"))
            self.start(self.block(Lok))
            vp = self.emit_val(
                "fieldaddr", [slot, I.Value("const", const="val", type=T.STR)],
                ty=T.GType("ptr", elem=ty), node=e, hint="tp",
                struct=vt.name, field="val")
            return self.emit_val("load", [vp], ty=ty, node=e, hint="tl")
        if isinstance(e, A.Slice):
            if ty.kind == "slice":
                # slice hoá: mang theo (ptr, len) — độ dài không tách rời con trỏ
                bt = self.gtype(e.base)
                base = (self.gen_addr(e.base)[0] if bt.kind == "array"
                        else self.gen_expr(e.base))
                lo = self.gen_expr(e.lo) if e.lo is not None else I.const_int(0)
                hi = (self.gen_expr(e.hi) if e.hi is not None
                      else (I.const_int(bt.n) if bt.kind == "array"
                            and isinstance(bt.n, int)
                            else self.emit_val("intrinsic", [base], ty=T.USIZE,
                                               node=e, hint="sl", name="len")))
                if e.inclusive and e.hi is not None:
                    hi = self.emit_val("add", [hi, I.const_int(1, T.USIZE)],
                                       ty=T.USIZE, node=e, hint="hi")
                return self.emit_val("intrinsic", [base, lo, hi], ty=ty, node=e,
                                     hint="sl", name="makeslice")
            base = self.gen_expr(e.base)
            lo = self.gen_expr(e.lo) if e.lo is not None else I.const_int(0)
            hi = (self.gen_expr(e.hi) if e.hi is not None
                  else self.emit_val("call", [base], ty=T.I64, node=e,
                                     hint="sl", callee="g_str_len_i"))
            if e.inclusive and e.hi is not None:
                # 's[a..=b]' bao gồm cận trên: g_str_slice nhận nửa mở nên +1.
                # Trước đây cờ 'inclusive' được ghi vào extra rồi KHÔNG ai dùng,
                # nên 's[0..=4]' cắt thiếu một ký tự.
                hi = self.emit_val("add", [hi, I.const_int(1, T.I64)],
                                   ty=T.I64, node=e, hint="hi")
            return self.emit_val("call", [base, lo, hi], ty=T.STR, node=e,
                                 hint="sc", callee="g_str_slice")
        if isinstance(e, A.MatchExpr):
            return self.gen_match_expr(e, ty)
        if isinstance(e, A.IfExpr):
            return self.gen_ternary(e)
        raise IRGenError(f"chưa hạ được biểu thức {type(e).__name__}")

    def gen_binary(self, e):
        ty = self.gtype(e)
        op_map = {"+": "add", "-": "sub", "*": "mul", "/": "div", "%": "mod",
                  "&": "and", "|": "or", "^": "xor", "<<": "shl", ">>": "shr",
                  "==": "eq", "!=": "ne", "<": "lt", "<=": "le",
                  ">": "gt", ">=": "ge"}
        if e.op in ("&&", "||"):
            # đoản mạch: cần rẽ nhánh thật
            res = self.emit_val("alloca", [], ty=T.GType("ptr", elem=T.BOOL),
                                node=e, hint="sc")
            lhs = self.gen_expr(e.left)
            self.emit("store", [res, lhs], node=e)
            Lrhs, Lend = self.label("sc_rhs"), self.label("sc_end")
            if e.op == "&&":
                self.term(I.Term("branch", [lhs], [Lrhs, Lend]))
            else:
                self.term(I.Term("branch", [lhs], [Lend, Lrhs]))
            self.start(self.block(Lrhs))
            self.emit("store", [res, self.gen_expr(e.right)], node=e)
            self.term(I.Term("jump", labels=[Lend]))
            self.start(self.block(Lend))
            return self.emit_val("load", [res], ty=T.BOOL, node=e, hint="sv")

        l = self.gen_expr(e.left)
        r = self.gen_expr(e.right)
        lt, rt = self.gtype(e.left), self.gtype(e.right)
        # 'self == Red': checker đánh dấu tự deref (self là con trỏ).
        if getattr(e, "deref_left", False) and lt.elem is not None:
            lt = lt.elem
            l = self.emit_val("load", [l], ty=lt, node=e, hint="dl")
        if getattr(e, "deref_right", False) and rt.elem is not None:
            rt = rt.elem
            r = self.emit_val("load", [r], ty=rt, node=e, hint="dr")
        if getattr(e, "trait_eq", None) is not None:
            ename = e.trait_eq
            lslot = self.emit_val("alloca", [], ty=T.GType("ptr", elem=lt),
                                  node=e, hint="eqs")
            self.emit("store", [lslot, l], node=e)
            same = self.emit_val("call", [lslot, r], ty=T.BOOL, node=e,
                                 hint="teq", callee=f"{ename}__eq")
            if e.op == "!=":
                return self.emit_val("lnot", [same], ty=T.BOOL, node=e, hint="nq")
            return same
        if getattr(e, "trait_ord", None) is not None:
            ename = e.trait_ord
            lslot = self.emit_val("alloca", [], ty=T.GType("ptr", elem=lt),
                                  node=e, hint="ors")
            self.emit("store", [lslot, l], node=e)
            cmpv = self.emit_val("call", [lslot, r], ty=T.INT, node=e,
                                 hint="tcm", callee=f"{ename}__cmp")
            return self.emit_val(op_map[e.op], [cmpv, I.const_int(0, T.INT)],
                                 ty=T.BOOL, node=e, hint="tor")
        if (e.op in ("==", "!=")
                and ((lt.kind == "struct" and rt.kind == "struct")
                     or (lt.kind == "enum" and rt.kind == "enum"
                         and lt.name in self.tagged_enums))):
            # C không so sánh struct / tagged enum bằng '=='; dùng hàm so từng trường.
            same = self.emit_val("call", [l, r], ty=T.BOOL, node=e, hint="sq",
                                 callee=f"_g_eq_{lt.name}")
            if e.op == "!=":
                return self.emit_val("lnot", [same], ty=T.BOOL, node=e, hint="nq")
            return same
        if e.op in ("==", "!=") and lt.kind == "slice" and rt.kind == "slice":
            pa = self.emit_val("intrinsic", [l], ty=T.GType("ptr", elem=lt.elem),
                               node=e, hint="sp", name="slice_ptr")
            pb = self.emit_val("intrinsic", [r], ty=T.GType("ptr", elem=rt.elem),
                               node=e, hint="sp", name="slice_ptr")
            la = self.emit_val("intrinsic", [l], ty=T.USIZE, node=e, hint="sn",
                               name="len")
            lb = self.emit_val("intrinsic", [r], ty=T.USIZE, node=e, hint="sn",
                               name="len")
            c1 = self.emit_val("eq", [pa, pb], ty=T.BOOL, node=e, hint="s1")
            c2 = self.emit_val("eq", [la, lb], ty=T.BOOL, node=e, hint="s2")
            same = self.emit_val("land", [c1, c2], ty=T.BOOL, node=e, hint="sa")
            if e.op == "!=":
                return self.emit_val("lnot", [same], ty=T.BOOL, node=e, hint="nq")
            return same
        if e.op in ("==", "!=") and lt.kind == "str" and rt.kind == "str":
            c = self.emit_val("call", [l, r], ty=T.BOOL, node=e, hint="se",
                              callee="g_str_eq")
            if e.op == "!=":
                return self.emit_val("lnot", [c], ty=T.BOOL, node=e, hint="ne")
            return c
        if e.op in ("/", "%") and lt.is_integer() and rt.is_integer():
            self.emit("check", [r], node=e, kind="divzero")
        return self.emit_val(op_map[e.op], [l, r], ty=ty, node=e, hint="b")

    def gen_unary(self, e):
        ty = self.gtype(e)
        if e.op == "&":
            addr, _ = self.gen_addr(e.operand)
            return addr
        if e.op == "*":
            p = self.gen_expr(e.operand)
            self.emit("check", [p], node=e, kind="null")
            return self.emit_val("load", [p], ty=ty, node=e, hint="dr")
        v = self.gen_expr(e.operand)
        return self.emit_val({"-": "neg", "!": "lnot", "~": "not"}[e.op],
                             [v], ty=ty, node=e, hint="u")

    def gen_ternary(self, e):
        ty = self.gtype(e)
        res = self.emit_val("alloca", [], ty=T.GType("ptr", elem=ty),
                            node=e, hint="tv")
        cond = self.gen_expr(e.cond)
        Lt, Lf, Le = self.label("tt"), self.label("tf"), self.label("tend")
        self.term(I.Term("branch", [cond], [Lt, Lf], line=e.line, col=e.col))
        self.start(self.block(Lt))
        self.emit("store", [res, self.gen_expr(e.then)], node=e)
        self.term(I.Term("jump", labels=[Le]))
        self.start(self.block(Lf))
        self.emit("store", [res, self.gen_expr(e.els)], node=e)
        self.term(I.Term("jump", labels=[Le]))
        self.start(self.block(Le))
        return self.emit_val("load", [res], ty=ty, node=e, hint="tr")


    def gen_struct_lit(self, e, ty):
        addr = self.emit_val("alloca", [], ty=T.GType("ptr", elem=ty),
                             node=e, hint="sl")
        field_map = dict(self.structs.get(ty.name, ()))
        for fname, fval in e.fields:
            fty = field_map.get(fname) or self.gtype(fval)
            slot = self.emit_val("fieldaddr",
                                 [addr, I.Value("const", const=fname, type=T.STR)],
                                 ty=T.GType("ptr", elem=fty), node=e, hint="fa",
                                 struct=ty.name, field=fname)
            if fty.kind == "array":
                if isinstance(fval, A.ArrayLit):
                    self._store_array_lit(slot, fval, fty)
                else:
                    self.emit("memcpy", [slot, self.gen_expr(fval)], node=e)
            else:
                self.emit("store", [slot, self.gen_expr(fval)], node=e)
        return self.emit_val("load", [addr], ty=ty, node=e, hint="sv")
