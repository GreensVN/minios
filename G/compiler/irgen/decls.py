"""G Language - Hạ mã khai báo mức module, struct/enum layout, biến toàn cục và hàm."""

from .. import ast_nodes as A
from .. import ir as I
from .. import types as T
from .common import IRGenError


class DeclsMixin:
    # ------------------------------------------------------------------
    # điểm vào
    # ------------------------------------------------------------------
    def generate(self) -> I.Module:
        # bố cục kiểu trước (backend cần offset; ABI test cần khoá lại)
        for it in self.prog.items:
            if isinstance(it, A.StructDef):
                fields = [(f.name, self.resolve(f.type)) for f in it.fields]
                self.structs[it.name] = fields
                packed = any(getattr(a, "name", "") == "packed"
                             for a in getattr(it, "attrs", []) or [])
                align = 0
                for a in getattr(it, "attrs", []) or []:
                    if getattr(a, "name", "") == "align":
                        av = (getattr(a, "args", None) or [None])[0]
                        if av is not None and hasattr(av, "value"):
                            try:
                                align = int(av.value, 0)
                            except (TypeError, ValueError):
                                align = 0
                self.mod.structs.append(
                    I.StructLayout(it.name, fields, packed=packed, align=align))
            elif isinstance(it, A.EnumDef):
                # Giá trị biến thể do CHECKER gấp (nó xử lý được '-1', '1 << 2',
                # tham chiếu biến thể trước đó...). Tính lại ở đây từng làm mất
                # giá trị âm tường minh: 'Neg = -1' thành 0.
                resolved = getattr(self, "_enum_values", {}).get(it.name)
                vals, nxt = [], 0
                for vname, vexpr in it.variants:
                    if resolved is not None and vname in resolved:
                        nxt = int(resolved[vname])
                    elif vexpr is not None:
                        cv = getattr(vexpr, "const_value", None)
                        if cv is None and isinstance(vexpr, A.IntLit):
                            cv = int(vexpr.value, 0)
                        if cv is not None:
                            nxt = int(cv)
                    vals.append((vname, nxt))
                    if vname not in self.enum_of_variant:
                        self.enum_of_variant[vname] = it.name
                    nxt += 1
                raw_pl = getattr(it, "payloads", None) or {}
                pl_map = {vn: [self.resolve(pt) for pt in pts]
                          for vn, pts in raw_pl.items()}
                self.enums[it.name] = dict(vals)
                if pl_map:
                    self.enum_payloads[it.name] = pl_map
                    self.tagged_enums.add(it.name)
                self.mod.enums.append(I.EnumLayout(it.name, vals, payloads=pl_map))

        self._deferred_globals = []
        # Sắp xếp topo theo phụ thuộc "nhúng THEO GIÁ TRỊ": struct chứa struct
        # khác phải đứng SAU nó. Trường con trỏ không tạo ràng buộc (khai báo
        # tiến là đủ). Làm ở đây — không phải trong backend — để mọi backend
        # nhận danh sách đã đúng thứ tự.
        self.mod.structs = self._topo_sort_structs(self.mod.structs)

        for it in self.prog.items:
            if isinstance(it, A.GlobalVar):
                self.gen_global(it)

        for it in self.prog.items:
            if isinstance(it, A.Function):
                sym = self._attr_str(it, "symbol")
                if sym:
                    self._sym_alias[it.name] = sym
        for it in self.prog.items:
            if isinstance(it, A.Function):
                self.gen_func(it)
            elif isinstance(it, A.Impl):
                if it.trait == "Drop":
                    self.drop_types.add(it.struct)
                for m in it.methods:
                    if getattr(m, "type_params", None):
                        continue
                    self.gen_func(m, recv=it.struct)
        self._emit_global_ctor()
        return self.mod

    def _emit_global_ctor(self):
        """Hàm '_g_init_globals' gán các global có initializer động, theo đúng
        thứ tự khai báo (global sau tham chiếu được global trước)."""
        if not self._deferred_globals:
            return
        f = I.Func("_g_init_globals", [], T.VOID)
        self.mod.funcs.append(f)
        self.fn = f
        self.scopes, self.loops, self.defers = [], [], []
        self._dead = False
        self.start(self.block("entry"))
        self.push_scope()
        for name, ty, value in self._deferred_globals:
            addr = I.Value("global", name=name, type=T.GType("ptr", elem=ty))
            if ty.kind == "array":
                if isinstance(value, A.ArrayLit):
                    self._store_array_lit(addr, value, ty)
                else:
                    self.emit("memcpy", [addr, self.gen_expr(value)], node=value)
            else:
                self.emit("store", [addr, self.gen_expr(value)], node=value)
        self.term(I.Term("ret"))
        self.pop_scope()
        self.fn = None

    def _layout_of(self, gt, align=False):
        """sizeof/alignof của một GType theo target, hoặc None nếu chưa tính được."""
        lay = getattr(self, "_layout", None)
        if lay is None:
            if self._target is None:
                return None
            from .. import layout as _lay
            attrs = {}
            for st in self.mod.structs:
                a = {}
                if st.packed:
                    a["packed"] = True
                if st.align:
                    a["align"] = st.align
                if a:
                    attrs[st.name] = a
            lay = _lay.Layout(self._target,
                              {st.name: list(st.fields) for st in self.mod.structs},
                              attrs,
                              self.enum_payloads)
            self._layout = lay
        try:
            return lay.align_of(gt) if align else lay.size_of(gt)
        except Exception:
            return None

    @staticmethod
    def _topo_sort_structs(structs):
        """Thứ tự định nghĩa hợp lệ cho C. Chu trình (đã bị checker cấm) thì giữ
        nguyên thứ tự khai báo thay vì lặp vô hạn."""
        by_name = {st.name: st for st in structs}

        def deps(st):
            out = []
            for _, fty in st.fields:
                t = fty
                # đi qua mảng để thấy phần tử; con trỏ thì DỪNG (không ràng buộc)
                while t is not None and t.kind == "array":
                    t = t.elem
                if t is not None and t.kind == "struct" and t.name in by_name:
                    out.append(t.name)
            return out

        order, state = [], {}

        def visit(name):
            st = state.get(name)
            if st == 2:
                return
            if st == 1:
                return              # chu trình: checker đã báo lỗi
            state[name] = 1
            for d in deps(by_name[name]):
                visit(d)
            state[name] = 2
            order.append(by_name[name])

        for st in structs:
            visit(st.name)
        return order

    def resolve(self, ty):
        """A.Type → GType. Checker đã phân giải; ở đây dùng lại chú thích nếu có."""
        if ty is None:
            return T.VOID
        if isinstance(ty, T.GType):
            return ty
        r = getattr(ty, "resolved", None)
        if isinstance(r, T.GType):
            return r
        return self._resolve_syntax(ty)

    def _resolve_syntax(self, ty):
        """Dự phòng khi node KHÔNG có chú thích 'resolved' của checker.

        Đường chính là `Checker.resolve` ghi `ty.resolved`; hàm này chỉ chạy cho
        node do irgen tự dựng. Nó CỐ Ý không xử lý kiểu hàm/slice — nếu cần
        những kiểu đó thì phải lấy từ chú thích, không đoán lại."""
        base = getattr(ty, "name", "unknown")
        prim = {
            "void": T.VOID, "bool": T.BOOL, "char": T.CHAR, "str": T.STR,
            "int": T.I32, "i8": T.I8, "i16": T.I16, "i32": T.I32, "i64": T.I64,
            "u8": T.U8, "u16": T.U16, "u32": T.U32, "u64": T.U64,
            "f32": T.F32, "f64": T.F64,
        }
        out = prim.get(base)
        if out is None:
            if base in self.structs:
                out = T.GType("struct", name=base)
            elif base in self.enums:
                out = T.GType("enum", name=base)
            else:
                out = T.UNKNOWN
        if getattr(ty, "slice_elem", None) is not None:
            return T.slice_of(self.resolve(ty.slice_elem),
                              mutable=getattr(ty, "slice_mut", False))
        dims = getattr(ty, "dims", None) or []
        for d in reversed(dims):
            n = d
            if hasattr(d, "value"):
                try:
                    n = int(d.value, 0)
                except (TypeError, ValueError):
                    n = "dyn"
            out = T.GType("array", elem=out, n=n)
        for _ in range(getattr(ty, "ptr", 0) or 0):
            out = T.GType("ptr", elem=out)
        return out

    # ------------------------------------------------------------------
    # global
    # ------------------------------------------------------------------
    def gen_global(self, g: A.GlobalVar):
        ty = self.resolve(g.type) if g.type is not None else \
            (self.gtype(g.value) if g.value is not None else T.I32)
        init = None
        if g.value is not None:
            init = self._const_value(g.value, ty)
            if init is None and not getattr(g, "is_extern", False):
                # Initializer KHÔNG phải hằng biên dịch (tham chiếu global khác,
                # lời gọi hàm, g_alloc): C cấm. Hoãn sang một hàm khởi tạo chạy
                # TRƯỚC main, giữ đúng thứ tự khai báo. Trước đây giá trị bị bỏ
                # im lặng -> global mang 0.
                self._deferred_globals.append((g.name, ty, g.value))
        self.mod.globals.append(I.Global(
            g.name, ty, init=init, is_const=g.is_const,
            is_extern=getattr(g, "is_extern", False),
            is_pub=getattr(g, "is_pub", False), mutable=g.mutable,
            attrs=list(getattr(g, "attrs", []) or [])))

    def _const_value(self, e, ty=None):
        """Giá trị khởi tạo hằng (hoặc None nếu phải tính lúc chạy)."""
        if isinstance(e, A.IntLit):
            try:
                return I.const_int(int(e.value, 0), ty)
            except ValueError:
                return None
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
        if isinstance(e, A.ArrayLit):
            out = []
            for x in e.elements:
                cv = self._const_value(x)
                if cv is None:
                    return None
                out.append(cv)
            return out
        cv = getattr(e, "const_value", None)
        if cv is not None:
            return I.const_int(cv, ty)
        return None

    # ------------------------------------------------------------------
    # hàm
    # ------------------------------------------------------------------
    @staticmethod
    def _attr_str(node, want):
        for a in (getattr(node, "attrs", None) or []):
            if getattr(a, "name", "") != want:
                continue
            av = (getattr(a, "args", None) or [None])[0]
            v = getattr(av, "value", None)
            if isinstance(v, str):
                return v
        return None

    def gen_func(self, fn: A.Function, recv=None):
        # '@symbol("tên_thật")': dùng tên ký hiệu ngay trong IR để MỌI backend
        # phát đúng tên khi khai báo và khi gọi.
        sym = self._attr_str(fn, "symbol")
        if sym:
            self._sym_alias[fn.name] = sym
        name = sym if sym else (f"{recv}__{fn.name}" if recv else fn.name)
        params = []
        # Method TĨNH ('fn of(x, y)' trong impl) KHÔNG có 'self' — chỉ thêm
        # tham số self khi hàm thật sự khai báo nó. Trước đây mọi hàm trong impl
        # đều bị thêm, nên nơi gọi truyền thiếu một đối số.
        has_self = any(p.name == "self" for p in fn.params)
        if recv and has_self:
            elem = (T.GType("enum", name=recv) if recv in self.enums
                    else T.GType("struct", name=recv))
            params.append(I.Param("self", T.GType("ptr", elem=elem)))
        for p in fn.params:
            if p.name == "self" and recv:
                continue
            params.append(I.Param(p.name, self.resolve(p.type),
                                  getattr(p, "mutable", False)))
        f = I.Func(name, params, self.resolve(fn.ret),
                   is_extern=fn.is_extern or fn.body is None,
                   is_pub=getattr(fn, "is_pub", False),
                   attrs=list(getattr(fn, "attrs", []) or []),
                   src_file=getattr(fn, "src_file", None))
        self.mod.funcs.append(f)
        if f.is_extern:
            return

        self.fn, self._n_save = f, self._n
        self.scopes, self.loops, self.defers = [], [], []
        self._dead = False
        self.start(self.block("entry"))
        self.push_scope()

        # tham số → alloca + store (dạng địa chỉ, đồng nhất với biến cục bộ)
        for p in params:
            pty = T.GType("ptr", elem=p.type)
            addr = self.emit_val("alloca", [], ty=pty, hint="p", name=p.name)
            self.emit("store", [addr, I.temp(p.name, p.type)], node=fn)
            self.declare(p.name, addr, p.type)

        for st in (fn.body or []):
            self.gen_stmt(st)

        # Rơi khỏi cuối hàm: chỉ xả defer khi block hiện tại CÒN SỐNG. Nếu thân
        # hàm đã return ở mọi nhánh thì defer đã được xả tại các điểm return đó
        # rồi — xả thêm lần nữa sẽ sinh block chết (verifier bắt được).
        if self.blk is not None and self.blk.term is None:
            self._flush_defers_upto(0)
            if f.ret is not None and f.ret.kind != "void":
                self.term(I.Term("unreach"))
            else:
                self.term(I.Term("ret"))
        self.pop_scope()
        self.fn = None

    # ------------------------------------------------------------------
    # defer
    # ------------------------------------------------------------------
    def _type_needs_drop(self, ty, _seen=None) -> bool:
        """Kiểu `ty` có cần chạy Drop::drop khi rời scope hoặc bị gán đè không?"""
        if ty is None or ty.kind == "unknown":
            return False
        if _seen is None:
            _seen = set()
        if ty.kind in ("struct", "enum"):
            if ty.name in _seen:
                return False
            _seen.add(ty.name)
            if ty.name in self.drop_types:
                return True
            if ty.kind == "struct":
                for _fn, fty in self.structs.get(ty.name, ()):
                    if self._type_needs_drop(fty, _seen):
                        return True
            return False
        if ty.kind == "array" and isinstance(ty.n, int) and ty.elem is not None:
            return self._type_needs_drop(ty.elem, _seen)
        return False

    def _emit_drop(self, addr, ty, node):
        """Phát lời gọi Drop::drop cho `addr` (và đệ quy các trường/phần tử theo thứ tự LIFO)."""
        if ty is None or not self._type_needs_drop(ty):
            return
        if ty.kind in ("struct", "enum") and ty.name in self.drop_types:
            self.emit("call", [addr], ty=None, dst=None, node=node,
                      callee=f"{ty.name}__drop")
        if ty.kind == "struct":
            for fname, fty in reversed(self.structs.get(ty.name, ())):
                if self._type_needs_drop(fty):
                    fa = self.emit_val(
                        "fieldaddr", [addr, I.Value("const", const=fname, type=T.STR)],
                        ty=T.GType("ptr", elem=fty), node=node, hint="df",
                        struct=ty.name, field=fname)
                    self._emit_drop(fa, fty, node)
        elif ty.kind == "array" and isinstance(ty.n, int) and ty.elem is not None:
            if self._type_needs_drop(ty.elem):
                eptr = T.GType("ptr", elem=ty.elem)
                for idx in range(ty.n - 1, -1, -1):
                    ea = self.emit_val(
                        "elemaddr", [addr, I.const_int(idx)],
                        ty=eptr, node=node, hint="de")
                    self._emit_drop(ea, ty.elem, node)

    def _flush_defers_upto(self, depth):
        """Chạy defer từ scope trong cùng ra tới `depth` (không gồm depth-1...).
        LIFO trong từng scope. Dùng khi return (depth=0) / break / continue."""
        for lvl in range(len(self.defers) - 1, depth - 1, -1):
            for st in reversed(self.defers[lvl]):
                self.gen_stmt(st, in_defer=True)
