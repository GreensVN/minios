"""G Language - Hạ mã lời gọi hàm, method, intrinsic hệ thống và toán tử gọi."""

from .. import ast_nodes as A
from .. import ir as I
from .. import types as T
from .common import IRGenError


class CallsMixin:
    def gen_call(self, e, want_value=True):
        ty = self.gtype(e)

        # khởi tạo biến thể tagged enum: Shape::Circle(r) / Circle(r)
        if getattr(e, "is_enum_ctor", False):
            return self._emit_tagged_enum_val(e.enum_name, e.variant_name, e.args, e)

        # method của str -> hàm runtime
        if getattr(e, "is_str_method", False):
            args = [self.gen_expr(e.recv)] + [self.gen_expr(a) for a in e.args]
            if e.str_c_fn == "g_str_at":
                # 's.at(i)' PHẢI kiểm biên (panic), không trả '\0' âm thầm.
                return self.emit_val("intrinsic", args, ty=ty, node=e,
                                     hint="sa", name="str_at_checked")
            return self.emit_val("call", args, ty=ty, node=e, hint="sm",
                                 callee=e.str_c_fn)

        # method của struct/enum -> hàm đã mangle, self là con trỏ
        if getattr(e, "is_method", False):
            if getattr(e, "recv_is_ptr", False):
                recv = self.gen_expr(e.recv)
            else:
                recv, _ = self.gen_addr(e.recv)
            args = [recv] + [self.gen_expr(a) for a in e.args]
            return self.emit_val("call", args, ty=ty, node=e, hint="mc",
                                 callee=f"{e.struct}__{e.method}")

        if getattr(e, "is_static_method", False):
            args = [self.gen_expr(a) for a in e.args]
            return self.emit_val("call", args, ty=ty, node=e, hint="sm",
                                 callee=f"{e.struct}__{e.method}")

        fname = e.func.name if isinstance(getattr(e, "func", None), A.Ident) else None

        if fname == "dbg" and e.args:
            # dbg(x): in '[dbg dòng N] <giá trị>' ra stderr rồi TRẢ LẠI x
            # (đánh giá x đúng một lần).
            mark = len(self.blk.instrs) if self.blk is not None else 0
            try:
                arg = e.args[0]
                gt = self.gtype(arg)
                out, fargs = [], []
                self._expand_value(gt, arg, out, fargs, 0)
                line = getattr(e, "line", 0)
                vals = [I.const_str(f"[dbg dòng {line}] " + "".join(out) + "\n")]
                for x in fargs:
                    vals.append(self._fmt_arg_value(x, e))
                self.emit("call", vals, node=e, callee="printf",
                          stream="stderr", is_print=True)
                return self.gen_expr(arg)
            except IRGenError:
                if self.blk is not None:
                    del self.blk.instrs[mark:]
        if fname == "format" and e.args:
            # format(...) -> chuỗi MỚI trên heap. Dùng chính bộ phân giải chuỗi
            # định dạng của print; backend chỉ cần snprintf hai lượt (đo rồi cấp).
            mark = len(self.blk.instrs) if self.blk is not None else 0
            try:
                tpl = e.args[0].value if isinstance(e.args[0], A.StrLit) else "{}"
                va = e.args[1:] if isinstance(e.args[0], A.StrLit) else e.args
                fmt, argexprs = self._resolve_format(tpl, va, False)
                vals = [I.const_str(fmt)]
                for x in argexprs:
                    vals.append(self._fmt_arg_value(x, e))
                return self.emit_val("intrinsic", vals, ty=T.STR, node=e,
                                     hint="fm", name="format")
            except IRGenError:
                if self.blk is not None:
                    del self.blk.instrs[mark:]
        if fname in ("print", "println", "eprint", "eprintln"):
            # Hạ thành printf khi phân tích được chuỗi định dạng; nếu gặp dạng
            # cần hàm hỗ trợ của backend C (căn giữa, '{b}', bung struct...) thì
            # QUAY VỀ intrinsic — IR vẫn hợp lệ, chỉ là backend c-ir chưa sinh
            # mã được cho ca đó. Ném lỗi ở đây sẽ làm hỏng CẢ '--verify-ir'.
            mark = len(self.blk.instrs) if self.blk is not None else 0
            try:
                return self._gen_print(e, fname, ty)
            except IRGenError:
                if self.blk is not None:
                    del self.blk.instrs[mark:]      # bỏ phần đã phát dở
        # 'typeof(x)' là HẰNG CHUỖI (tên kiểu suy luận) — gấp ngay, không đánh
        # giá đối số. 'static_assert' đã được checker kiểm; nó không sinh mã.
        if fname == "typeof":
            gt = self.gtype(e.args[0]) if e.args else T.UNKNOWN
            return I.const_str(str(gt))
        if fname == "static_assert":
            return I.undef(T.VOID)
        if fname == "assert":
            # 'assert(c[, msg])' -> rẽ nhánh + panic. Hạ tường minh để mọi
            # backend có sẵn, và IR nhìn thấy được luồng thoát.
            cond = self.gen_expr(e.args[0])
            msg = (self.gen_expr(e.args[1]) if len(e.args) > 1
                   else I.const_str("assertion failed"))
            Lok, Lbad = self.label("as_ok"), self.label("as_bad")
            self.term(I.Term("branch", [cond], [Lok, Lbad],
                             line=e.line, col=e.col))
            self.start(self.block(Lbad))
            self.emit("panic", [msg], node=e)
            self.term(I.Term("unreach"))
            self.start(self.block(Lok))
            return I.undef(T.VOID)
        if fname in self._CMP_BUILTINS and len(e.args) >= 2:
            return self._gen_cmp_builtin(e, fname, ty)
        if fname == "swap" and len(e.args) == 2:
            # 'swap(a, b)' -> ba lệnh load/store qua địa chỉ.
            aa, ta = self.gen_addr(e.args[0])
            ab, _ = self.gen_addr(e.args[1])
            va = self.emit_val("load", [aa], ty=ta, node=e, hint="sw")
            vb = self.emit_val("load", [ab], ty=ta, node=e, hint="sw")
            self.emit("store", [aa, vb], node=e)
            self.emit("store", [ab, va], node=e)
            return I.undef(T.VOID)
        if fname in self._PRINT_BUILTINS:
            args = []
            for a in e.args:
                try:
                    args.append(self.gen_expr(a))
                except IRGenError:
                    args.append(I.undef(self.gtype(a)))
            return self.emit_val("intrinsic", args, ty=ty, node=e, hint="bi",
                                 name=fname, argc=len(args))

        # ---- built-in số học: hạ thành LỆNH IR THẬT, không phải macro C ----
        # 'abs/min/max/clamp' là macro trong runtime C. Hạ chúng ở đây thành
        # select/cmp nghĩa là MỌI backend (LLVM/WASM) có sẵn, và tối ưu hoá trên
        # IR nhìn thấy được phép toán thay vì một lời gọi mờ đục.
        if fname in ("abs", "min", "max", "clamp") and e.args:
            return self._gen_arith_builtin(e, fname, ty)
        # ---- allocator (0.20.0) ----
        if fname in ("alloc", "alloc_in", "realloc", "realloc_in"):
            in_form = fname.endswith("_in")
            b = 1 if in_form else 0
            is_re = fname.startswith("realloc")
            vals = []
            if in_form:
                vals.append(self.gen_expr(e.args[0]))
            if is_re:
                vals.append(self.gen_expr(e.args[b]))
                b += 1
            elem = self._type_arg_gtype(e.args[b])
            vals.append(self.gen_expr(e.args[b + 1]))
            esz = self._layout_of(elem) if elem is not None else None
            return self.emit_val("intrinsic", vals, ty=ty, node=e, hint="al",
                                 name="realloc" if is_re else "alloc",
                                 with_alloc=in_form, elem_size=esz or 1)
        if fname in ("free", "free_in"):
            in_form = fname == "free_in"
            vals = [self.gen_expr(a) for a in e.args]
            return self.emit_val("intrinsic", vals, ty=T.VOID, node=e,
                                 hint="fr", name="free", with_alloc=in_form)
        if fname in ("dl_open", "dl_sym", "dl_close", "dl_error"):
            # Ánh xạ sang ký hiệu runtime NGAY TRONG IR để mọi backend dùng
            # chung một tên (backend C có hàm inline, LLVM có shim ngoài dòng).
            vals = [self.gen_expr(a) for a in e.args]
            return self.emit_val("intrinsic", vals, ty=ty, node=e, hint="dl",
                                 name=fname)
        if fname == "heap_allocator":
            return self.emit_val("intrinsic", [], ty=ty, node=e, hint="ha",
                                 name="heap_allocator")
        if fname == "arena_allocator":
            return self.emit_val("intrinsic", [self.gen_expr(e.args[0])],
                                 ty=ty, node=e, hint="aa",
                                 name="arena_allocator")
        if fname in ("g_alloc", "g_realloc"):
            # Đối số KIỂU (g_alloc(T, n)) không phải giá trị: mang sang IR dưới
            # dạng cỡ byte đã tính, để backend không phải hiểu cú pháp kiểu của G.
            idx = 0 if fname == "g_alloc" else 1
            vals, elem = [], None
            for i, a in enumerate(e.args):
                if i == idx:
                    elem = self._type_arg_gtype(a)
                    continue
                vals.append(self.gen_expr(a))
            esz = self._layout_of(elem) if elem is not None else None
            if esz is None:
                esz = 1
            return self.emit_val("intrinsic", vals, ty=ty, node=e, hint="al",
                                 name=fname, elem_size=esz,
                                 elem_c=str(elem) if elem is not None else "void")
        if fname == "len" and e.args:
            # 'len' gấp thành HẰNG cho mảng tĩnh / chuỗi literal; chỉ slice mới
            # cần đọc trường '.len' lúc chạy. Trước đây mọi trường hợp đều hạ
            # thành intrinsic 'len' và backend giả định là slice.
            at = self.gtype(e.args[0])
            if at.kind == "array" and isinstance(at.n, int):
                return I.const_int(at.n, T.USIZE)
            if isinstance(e.args[0], A.ArrayLit):
                return I.const_int(len(e.args[0].elements), T.USIZE)
            if at.kind == "str":
                v = self.gen_expr(e.args[0])
                return self.emit_val("call", [v], ty=T.USIZE, node=e,
                                     hint="sl", callee="g_str_len_i")
            v = self.gen_expr(e.args[0])
            return self.emit_val("intrinsic", [v], ty=T.USIZE, node=e,
                                 hint="ln", name="len")
        # Intrinsic HỆ ĐIỀU HÀNH (bit, CPU, cổng I/O, MSR...): hạ thành một
        # intrinsic IR mang theo BỀ RỘNG của đối số, để backend chọn đúng biến
        # thể C ('__builtin_clzll' vs '__builtin_clz'...). Checker đã gác năng
        # lực target trước đó.
        if fname in self._OS_INTRINSICS:
            vals = [self.gen_expr(a) for a in e.args]
            at = self.gtype(e.args[0]) if e.args else T.U64
            return self.emit_val("intrinsic", vals, ty=ty, node=e, hint="os",
                                 name=fname,
                                 bits=(at.bits or 32) if at.kind in
                                 ("int", "char") else 64,
                                 signed=bool(getattr(at, "signed", True)))
        if fname in ("g_free", "memcpy", "memset",
                     "memmove", "memcmp", "vol_read", "vol_write"):
            args = []
            for a in e.args:
                if isinstance(a, A.Ident) and a.name in getattr(self, "_typenames", ()):
                    continue
                try:
                    args.append(self.gen_expr(a))
                except IRGenError:
                    args.append(I.undef(self.gtype(a)))
            return self.emit_val("intrinsic", args, ty=ty, node=e, hint="mi",
                                 name=fname, argc=len(args))

        if fname is not None and fname not in ("",):
            found = self.lookup(fname)
            if found is None:
                args = [self.gen_expr(a) for a in e.args]
                return self.emit_val("call", args, ty=ty, node=e, hint="c",
                                     callee=self._sym_alias.get(fname, fname))

        # gọi trực tiếp capturing closure cụ thể (direct call, zero-overhead)
        dcc = getattr(e, "direct_closure_call", None)
        if dcc is not None:
            cfn, _cenv = dcc
            env_addr, _ = self.gen_addr(e.func)
            void_ptr = T.ptr_of(T.VOID)
            env_void = self.emit_val("bitcast", [env_addr], ty=void_ptr,
                                     node=e, hint="ev", to_c="void*")
            args = [env_void] + [self.gen_expr(a) for a in e.args]
            return self.emit_val("call", args, ty=ty, node=e, hint="cc",
                                 callee=cfn)
        # gọi qua closure fat-pointer Fn(P...) -> R
        if getattr(e, "is_closure_call", False):
            caddr, cty = self.gen_addr(e.func)
            void_ptr = T.ptr_of(T.VOID)
            fn_field_ty = T.GType("func", params=(void_ptr,) + tuple(cty.params), ret=cty.ret)
            f_fn = self.emit_val(
                "fieldaddr", [caddr, I.Value("const", const="__fn", type=T.STR)],
                ty=T.GType("ptr", elem=fn_field_ty), node=e, hint="cfn",
                struct=cty.name, field="__fn")
            fp = self.emit_val("load", [f_fn], ty=fn_field_ty, node=e, hint="fp")
            f_env = self.emit_val(
                "fieldaddr", [caddr, I.Value("const", const="__env", type=T.STR)],
                ty=T.GType("ptr", elem=void_ptr), node=e, hint="cenv",
                struct=cty.name, field="__env")
            ev = self.emit_val("load", [f_env], ty=void_ptr, node=e, hint="ev")
            args = [fp, ev] + [self.gen_expr(a) for a in e.args]
            return self.emit_val("callptr", args, ty=ty, node=e, hint="cp")
        # gọi qua con trỏ hàm
        fp = self.gen_expr(e.func)
        args = [fp] + [self.gen_expr(a) for a in e.args]
        return self.emit_val("callptr", args, ty=ty, node=e, hint="cp")
