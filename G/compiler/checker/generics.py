"""Trait, ràng buộc kiểu (bounds) và nhân bản generic (monomorphization)."""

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


class GenericsMixin:
    # ================= STRUCT GENERIC =================
    def _instantiate_struct(self, name, ty, targs_syn):
        """Nhân bản 'struct P<A,B>' với bộ kiểu cụ thể; trả về TÊN struct sinh ra."""
        import copy as _copy
        tmpl = self.generic_structs[name]
        if not targs_syn:
            self.err(f"'{name}' là struct generic — cần đối số kiểu, vd "
                     f"'{name}<{', '.join(tmpl.type_params)}>'", ty)
            return None
        if len(targs_syn) != len(tmpl.type_params):
            self.err(f"'{name}' cần {len(tmpl.type_params)} đối số kiểu nhưng "
                     f"nhận {len(targs_syn)}", ty)
            return None
        targs = [self.resolve(t) for t in targs_syn]
        key = (name, tuple(self.tyname(t) for t in targs))
        hit = self.struct_insts.get(key)
        if hit is not None:
            return hit
        if len(self.struct_insts) >= self._MAX_INSTANCES:
            self.err(f"quá nhiều bản nhân struct generic "
                     f"(>{self._MAX_INSTANCES})", ty)
            return None

        new_name = self._mangle_generic(name, targs)
        self.struct_insts[key] = new_name
        self._inst_type_args[new_name] = (name, tuple(targs))          # ghi TRƯỚC: cho phép đệ quy
        mapping = {tp: self._gtype_to_syntax(t)
                   for tp, t in zip(tmpl.type_params, targs)}
        inst = _copy.deepcopy(tmpl)
        inst.name = new_name
        inst.type_params = []
        inst.src_file = getattr(tmpl, "src_file", None)
        for f in inst.fields:
            self._subst_type_inplace(f.type, mapping)

        # Đăng ký như một struct THƯỜNG.
        self.structs.setdefault(new_name, {})
        self.struct_order.setdefault(new_name, [])
        for f in inst.fields:
            self.structs[new_name][f.name] = self.resolve(f.type)
            self.struct_order[new_name].append(f.name)
        self.type_names.add(new_name)
        self.prog.items.append(inst)
        self._layout_cache = None                  # bố cục có struct mới

        # 'impl' của khuôn cũng phải được nhân bản cho bản này.
        for im in self.generic_impls.get(name, ()):
            i2 = _copy.deepcopy(im)
            i2.struct = new_name
            i2.src_file = getattr(im, "src_file", None)
            # Ánh xạ cho impl: tham số kiểu của CHÍNH impl ('impl<T,E>') theo
            # thứ tự khai báo, CỘNG tên khuôn -> tên bản nhân (để 'self: *Result'
            # và mọi 'Result<T,E>' trong thân trỏ đúng struct cụ thể).
            imap = dict(mapping)
            for tp, t in zip(getattr(im, "type_params", []) or [], targs):
                imap[tp] = self._gtype_to_syntax(t)
            imap[name] = A.Type(new_name)
            for m in i2.methods:
                m.recv = new_name
                mtps = set(getattr(m, "type_params", None) or ())
                mmap = ({k: v for k, v in imap.items() if k not in mtps}
                        if mtps else imap)
                self._subst_type_inplace(m.ret, mmap)
                for p in m.params:
                    self._subst_type_inplace(p.type, mmap)
                self._subst_body(m.body, mmap)
            self.prog.items.append(i2)
            # Đăng ký method NGAY (bản nhân sinh ra LƯỜI, sau khi collect_funcs
            # đã chạy). Dùng dict nên gán lại cùng tên là vô hại — nhưng phải
            # tránh để collect_funcs chạy lại trên cùng node và báo "trùng".
            i2._registered = True
            self.methods.setdefault(new_name, {})
            for m in i2.methods:
                m.is_static = not (m.params and m.params[0].name == "self")
                self.methods[new_name][m.name] = m
            if im.trait is not None:
                self.trait_impls.setdefault(new_name, set()).add(im.trait)
            self._pending_struct_impls.append(i2)
        return new_name

    # ================= ENUM GENERIC =================
    def _instantiate_enum(self, name, ty, targs_syn):
        """Nhân bản 'enum Option<T>' / 'enum Result<T, E>' với bộ kiểu cụ thể."""
        import copy as _copy
        tmpl = self.generic_enums[name]
        if not targs_syn:
            self.err(f"'{name}' là enum generic — cần đối số kiểu, vd "
                     f"'{name}<{', '.join(tmpl.type_params)}>'", ty)
            return None
        if len(targs_syn) != len(tmpl.type_params):
            self.err(f"'{name}' cần {len(tmpl.type_params)} đối số kiểu nhưng "
                     f"nhận {len(targs_syn)}", ty)
            return None
        targs = [self.resolve(t) for t in targs_syn]
        key = (name, tuple(self.tyname(t) for t in targs))
        hit = self.enum_insts.get(key)
        if hit is not None:
            return hit
        if len(self.enum_insts) >= self._MAX_INSTANCES:
            self.err(f"quá nhiều bản nhân enum generic "
                     f"(>{self._MAX_INSTANCES})", ty)
            return None

        new_name = self._mangle_generic(name, targs)
        self.enum_insts[key] = new_name
        self._inst_type_args[new_name] = (name, tuple(targs))          # ghi TRƯỚC: cho phép đệ quy con trỏ
        mapping = {tp: self._gtype_to_syntax(t)
                   for tp, t in zip(tmpl.type_params, targs)}
        inst = _copy.deepcopy(tmpl)
        inst.name = new_name
        inst.type_params = []
        inst.src_file = getattr(tmpl, "src_file", None)
        for vname, ptypes in (inst.payloads or {}).items():
            for pt in ptypes:
                self._subst_type_inplace(pt, mapping)

        # Đăng ký như một tagged enum cụ thể (KHÔNG ghi đè enum_of_variant toàn cục
        # để Option__i32::Some và Option__f64::Some không xung đột tên biến thể).
        table = self.enums.setdefault(new_name, {})
        nxt = 0
        for vname, vval in inst.variants:
            if vval is not None:
                folded = self._fold_const_int(vval)
                if folded is not None:
                    nxt = folded
            table[vname] = nxt
            nxt += 1
        pl_map = {}
        for vname, ptypes in (inst.payloads or {}).items():
            pl_map[vname] = [self.resolve(pt) for pt in ptypes]
        if pl_map:
            self.enum_payloads[new_name] = pl_map
            self.tagged_enums.add(new_name)
        self.type_names.add(new_name)
        self.prog.items.append(inst)
        self._layout_cache = None

        # Nhân bản mọi 'impl<T> Enum<T>' gắn với khuôn này.
        for im in self.generic_impls.get(name, ()):
            i2 = _copy.deepcopy(im)
            i2.struct = new_name
            i2.src_file = getattr(im, "src_file", None)
            imap = dict(mapping)
            for tp, t in zip(getattr(im, "type_params", []) or [], targs):
                imap[tp] = self._gtype_to_syntax(t)
            imap[name] = A.Type(new_name)
            for m in i2.methods:
                m.recv = new_name
                mtps = set(getattr(m, "type_params", None) or ())
                mmap = ({k: v for k, v in imap.items() if k not in mtps}
                        if mtps else imap)
                self._subst_type_inplace(m.ret, mmap)
                for p in m.params:
                    self._subst_type_inplace(p.type, mmap)
                self._subst_body(m.body, mmap)
            self.prog.items.append(i2)
            i2._registered = True
            self.methods.setdefault(new_name, {})
            for m in i2.methods:
                m.is_static = not (m.params and m.params[0].name == "self")
                self.methods[new_name][m.name] = m
            if im.trait is not None:
                self.trait_impls.setdefault(new_name, set()).add(im.trait)
            self._pending_struct_impls.append(i2)
        return new_name

    # ================= TRAIT =================
    def _register_builtin_traits(self):
        """Đăng ký sẵn bộ 4 static trait chuẩn (Eq, Ord, Copy, Drop) không cần import."""
        def _mk(name, methods, marker=False):
            tr = A.TraitDef(name, methods, line=0, col=0)
            tr._builtin = True
            tr._marker = marker
            return tr

        def _sig(name, params, ret_name):
            return A.Function(
                name, params, A.Type(ret_name, line=0, col=0), None,
                line=0, col=0)

        self_p = lambda: A.Param("self", A.Type("Self", ptr=1, line=0, col=0))
        other_p = lambda: A.Param("other", A.Type("Self", line=0, col=0))

        builtins = {
            "Eq": _mk("Eq", [_sig("eq", [self_p(), other_p()], "bool")]),
            "Ord": _mk("Ord", [_sig("cmp", [self_p(), other_p()], "int")]),
            "Copy": _mk("Copy", [], marker=True),
            "Drop": _mk("Drop", [_sig("drop", [self_p()], "void")]),
        }
        for name, tr in builtins.items():
            if name not in self.traits:
                self.traits[name] = tr

    def _type_has_drop(self, gt, _seen=None) -> bool:
        """Kiểu `gt` có tự cài `Drop` hoặc chứa trường/phần tử cần `Drop` không?"""
        if gt is None or gt.kind == "unknown":
            return False
        if _seen is None:
            _seen = set()
        if gt.kind in ("struct", "enum"):
            if gt.name in _seen:
                return False
            _seen.add(gt.name)
            if "Drop" in self.trait_impls.get(gt.name, ()):
                return True
            if gt.kind == "struct":
                for _fn, fty in self.structs.get(gt.name, {}).items():
                    if self._type_has_drop(fty, _seen):
                        return True
            elif gt.kind == "enum" and gt.name in self.tagged_enums:
                for ptys in self.enum_payloads.get(gt.name, {}).values():
                    for pty in ptys:
                        if self._type_has_drop(pty, _seen):
                            return True
            return False
        if gt.kind == "array" and gt.elem is not None:
            return self._type_has_drop(gt.elem, _seen)
        return False

    def check_trait_impls(self):
        """'impl Trait for X' phải cài ĐỦ method của trait, đúng chữ ký."""
        for it in self.prog.items:
            if not isinstance(it, A.Impl) or it.trait is None:
                continue
            self._check_single_trait_impl(it)

    def _check_single_trait_impl(self, it: A.Impl):
        tr = self.traits.get(it.trait)
        if tr is None:
            return
        self.cur_file = getattr(it, "src_file", None)
        # Kiểm xung đột Copy vs Drop (loại trừ lẫn nhau ở mức biên dịch)
        impls = self.trait_impls.get(it.struct, set())
        if it.trait == "Copy" and "Drop" in impls:
            self.err(
                f"kiểu '{it.struct}' không thể vừa cài 'Copy' vừa cài 'Drop' — "
                f"kiểu sở hữu tài nguyên (Drop) không được sao chép ngầm",
                it)
        if getattr(tr, "_marker", False):
            if it.methods:
                self.err(
                    f"marker trait '{tr.name}' không có method — hãy viết "
                    f"'impl {tr.name} for {it.struct} {{}}'",
                    it.methods[0])
            if it.trait == "Copy":
                if it.struct in self.structs:
                    for fname, fty in self.structs[it.struct].items():
                        if self._type_has_drop(fty) or not self._type_impls_trait(fty, "Copy"):
                            self.err(
                                f"'impl Copy for {it.struct}' không hợp lệ: trường "
                                f"'{fname}' có kiểu '{self.tyname(fty)}' không thoả 'Copy'",
                                it)
                elif it.struct in self.tagged_enums:
                    for vname, ptys in self.enum_payloads.get(it.struct, {}).items():
                        for pty in ptys:
                            if self._type_has_drop(pty) or not self._type_impls_trait(pty, "Copy"):
                                self.err(
                                    f"'impl Copy for {it.struct}' không hợp lệ: biến thể "
                                    f"'{vname}' có payload kiểu '{self.tyname(pty)}' không thoả 'Copy'",
                                    it)
            return
        have = {m.name: m for m in it.methods}
        for want in tr.methods:
            got = have.get(want.name)
            if got is None:
                self.err(
                    f"'impl {it.trait} for {it.struct}' thiếu method "
                    f"'{want.name}' — trait yêu cầu "
                    f"'fn {want.name}{self._trait_sig(want, it.struct)}'",
                    it)
                continue
            self._check_trait_sig(it, tr, want, got)

    def _trait_sig(self, m: A.Function, self_ty: str) -> str:
        """Chữ ký method trait dưới dạng văn bản, đã thay 'Self' -> kiểu cụ thể."""
        def tn(t):
            n = getattr(t, "name", "?")
            if n in ("Self",):
                n = self_ty
            return ("*" * getattr(t, "ptr", 0)) + n
        ps = ", ".join("self" if p.name == "self" else f"{p.name}: {tn(p.type)}"
                       for p in m.params)
        r = tn(m.ret) if m.ret is not None else "void"
        return f"({ps})" + ("" if r == "void" else f" -> {r}")

    def _check_trait_sig(self, impl, tr, want, got):
        """Chữ ký method cài đặt phải KHỚP trait (số tham số + kiểu)."""
        if len(want.params) != len(got.params):
            self.err(
                f"'{impl.struct}.{got.name}' có {len(got.params)} tham số "
                f"nhưng trait '{tr.name}' yêu cầu {len(want.params)}: "
                f"'fn {want.name}{self._trait_sig(want, impl.struct)}'", got)
            return
        for i, (wp, gp) in enumerate(zip(want.params, got.params)):
            if wp.name == "self" or gp.name == "self":
                continue
            wt = self._resolve_self(wp.type, impl.struct)
            gt = self.resolve(gp.type)
            if wt is None or gt is None:
                continue
            if not self._same_elem(wt, gt):
                self.err(
                    f"tham số {i + 1} của '{impl.struct}.{got.name}' là "
                    f"'{self.tyname(gt)}' nhưng trait '{tr.name}' yêu cầu "
                    f"'{self.tyname(wt)}'", gp.type or got)
        wr = self._resolve_self(want.ret, impl.struct)
        gr = self.resolve(got.ret)
        if wr is not None and gr is not None and not self._same_elem(wr, gr):
            self.err(
                f"'{impl.struct}.{got.name}' trả về '{self.tyname(gr)}' nhưng "
                f"trait '{tr.name}' yêu cầu '{self.tyname(wr)}'", got)

    def _resolve_self(self, ty, self_ty):
        """Phân giải kiểu trong chữ ký trait, thay 'Self' bằng kiểu cài đặt."""
        if ty is None:
            return None
        if getattr(ty, "name", None) == "Self":
            import copy as _c
            t2 = _c.deepcopy(ty)
            t2.name = self_ty
            t2.resolved = None
            try:
                return self.resolve(t2)
            except CheckError:
                return None
        try:
            return self.resolve(ty)
        except CheckError:
            return None

    def _type_impls_trait(self, gt, trait) -> bool:
        """Kiểu 'gt' có thoả trait không?

        Hai đường: (1) có 'impl Trait for X' tường minh; (2) trait DỰNG SẴN
        thoả mãn bởi kiểu nguyên thuỷ (vd 'Ord' cho số/chuỗi) — nhờ vậy
        'max2<T: Ord>(3, 7)' dùng được ngay mà không cần impl cho int."""
        if gt is None or gt.kind == "unknown":
            return True
        name = gt.name or gt.kind
        if trait in self.trait_impls.get(name, ()):  # noqa: SIM118
            return True
        return self._builtin_satisfies(gt, trait)

    #: Trait dựng sẵn -> vị từ trên GType. Chúng mô tả năng lực mà NGÔN NGỮ
    #: đã cung cấp cho kiểu nguyên thuỷ, nên không cần 'impl' tay.
    _BUILTIN_TRAITS = {
        "Ord": lambda t: t.kind in ("int", "float", "char", "enum", "bool"),
        "Eq": lambda t: t.kind in ("int", "float", "char", "enum", "bool",
                                   "str", "struct"),
        "Copy": lambda t: t.kind in ("int", "float", "char", "bool",
                                     "ptr", "func", "str", "slice"),
        "Drop": lambda t: False,
        "Show": lambda t: t.kind in ("int", "float", "char", "bool", "str",
                                     "enum", "struct", "array", "slice"),
        "Num": lambda t: t.kind in ("int", "float"),
    }

    def _builtin_satisfies(self, gt, trait) -> bool:
        if trait == "Ord":
            if gt.kind == "enum" and gt.name in self.tagged_enums:
                return False
            return gt.kind in ("int", "float", "char", "enum", "bool")
        if trait == "Copy":
            if self._type_has_drop(gt):
                return False
            if gt.kind in ("int", "float", "char", "bool", "ptr", "func", "str", "slice"):
                return True
            if gt.kind == "enum":
                return gt.name not in self.tagged_enums
            if gt.kind == "array" and gt.elem is not None:
                return self._type_impls_trait(gt.elem, "Copy")
            return False
        if trait == "Drop":
            return False
        pred = self._BUILTIN_TRAITS.get(trait)
        return bool(pred and pred(gt))

    def _check_bounds(self, tmpl, targs, node):
        """Kiểm ràng buộc trait khi NHÂN BẢN generic. Đây là nơi trait có giá
        trị: lỗi báo tại chỗ GỌI với thông điệp nói rõ thiếu gì."""
        bounds = getattr(tmpl, "type_bounds", None) or {}
        ok = True
        for tp, gt in zip(tmpl.type_params, targs):
            for tr in bounds.get(tp, ()):
                if tr not in self.traits and tr not in self._BUILTIN_TRAITS:
                    self.err(f"ràng buộc '{tp}: {tr}' của '{tmpl.name}' tham "
                             f"chiếu trait không tồn tại: '{tr}'", node)
                    ok = False
                elif not self._type_impls_trait(gt, tr):
                    hint = ""
                    if tr in self.traits:
                        hint = (f" — thêm 'impl {tr} for {self.tyname(gt)} "
                                f"{{ ... }}'")
                    self.err(
                        f"'{self.tyname(gt)}' không thoả ràng buộc '{tp}: {tr}' "
                        f"của '{tmpl.name}'{hint}", node)
                    ok = False
        return ok

    # ================= GENERIC (monomorphization) =================
    #: Số bản nhân tối đa cho MỘT khuôn — chặn đệ quy generic vô hạn
    #: ('fn f<T>() { f<*T>() }' sinh kiểu mới mãi mãi).
    _MAX_INSTANCES = 64

    def _mangle_generic(self, name, targs) -> str:
        """Tên hàm sau khi nhân bản: 'max2' + <int> -> 'max2__int'."""
        def part(t):
            return (self.tyname(t).replace("*", "p").replace("[", "a")
                    .replace("]", "_").replace(" ", "").replace("<", "_")
                    .replace(">", "").replace(",", "_").replace("-", "n"))
        return name + "__" + "_".join(part(t) for t in targs)

    def _subst_type(self, ty, mapping):
        """Bản SAO của node kiểu với tham số kiểu đã thay bằng kiểu cụ thể."""
        import copy as _copy
        if ty is None:
            return None
        out = _copy.deepcopy(ty)
        self._subst_type_inplace(out, mapping)
        return out

    def _subst_type_inplace(self, ty, mapping):
        if ty is None or not isinstance(ty, A.Type):
            return
        rep = mapping.get(ty.name)
        if rep is not None and not getattr(ty, "type_args", None):
            # 'T' -> kiểu cụ thể: giữ lại con trỏ/mảng ĐANG BỌC ngoài 'T'
            # ('*T' với T=int phải thành '*int', không phải 'int').
            ty.name = rep.name
            ty.type_args = _copy_targs(rep.type_args)
            ty.ptr += rep.ptr
            ty.elem_ptr += getattr(rep, "elem_ptr", 0)
            if getattr(rep, "dims", None):
                ty.dims = list(rep.dims) + list(ty.dims or [])
                ty.array = ty.dims[0]
            if getattr(rep, "slice_elem", None) is not None:
                ty.slice_elem = rep.slice_elem
                ty.slice_mut = rep.slice_mut
            if getattr(rep, "is_fn", False):
                ty.is_fn = True
                ty.is_closure = getattr(rep, "is_closure", False)
                ty.fn_params = rep.fn_params
                ty.fn_ret = rep.fn_ret
            ty.resolved = None
            return
        ty.resolved = None
        self._subst_type_inplace(getattr(ty, "slice_elem", None), mapping)
        for p in (getattr(ty, "fn_params", None) or []):
            self._subst_type_inplace(p, mapping)
        self._subst_type_inplace(getattr(ty, "fn_ret", None), mapping)
        for t in (getattr(ty, "type_args", None) or []):
            self._subst_type_inplace(t, mapping)

    def _subst_body(self, node, mapping):
        """Thay tham số kiểu trong MỌI node kiểu của một thân hàm đã sao chép."""
        if isinstance(node, A.Type):
            self._subst_type_inplace(node, mapping)
            return
        if isinstance(node, (list, tuple)):
            for x in node:
                self._subst_body(x, mapping)
            return
        if not hasattr(node, "__dataclass_fields__"):
            return
        # Xoá chú thích của lượt kiểm trước (bản sao phải được suy luận lại).
        for a in ("gtype", "resolved_type", "c_name", "to_slice", "trait_eq", "trait_ord",
                  "enum_variant", "is_enum_ctor", "enum_name", "variant_name",
                  "variant_pat", "deref_subject"):
            if hasattr(node, a):
                try:
                    setattr(node, a, None if a != "c_name" else "")
                except Exception:
                    pass
        bta = getattr(node, "base_type_args", None)
        if bta:
            for t in bta:
                self._subst_type_inplace(t, mapping)
        elif (isinstance(node, A.FieldAccess) and getattr(node, "via_path", False)
              and isinstance(node.base, A.Ident) and node.base.name in mapping):
            rep = mapping[node.base.name]
            if isinstance(rep, A.Type):
                node.base.name = rep.name
        for f in node.__dataclass_fields__:
            self._subst_body(getattr(node, f, None), mapping)

    def _instantiate_generic(self, name, targs, node):
        """Nhân bản khuôn generic với bộ kiểu cụ thể; trả về TÊN hàm đã sinh.

        Bản nhân được KIỂM TRA như một hàm thường, nên mọi lỗi bên trong thân
        generic vẫn được bắt — chỉ là bắt tại kiểu cụ thể, giống C++/Rust."""
        import copy as _copy
        key = (name, tuple(self.tyname(t) for t in targs))
        hit = self.generic_insts.get(key)
        if hit is not None:
            return hit
        tmpl = self.generic_funcs[name]
        if len(targs) != len(tmpl.type_params):
            self.err(f"'{name}' cần {len(tmpl.type_params)} đối số kiểu nhưng "
                     f"nhận {len(targs)}", node)
            return None
        if len(self.generic_insts) >= self._MAX_INSTANCES:
            self.err(f"quá nhiều bản nhân generic (>{self._MAX_INSTANCES}) — "
                     f"có thể generic đang đệ quy vô hạn trên kiểu", node)
            return None
        if self._mono_depth > 16:
            self.err("generic lồng quá sâu (có thể đệ quy vô hạn trên kiểu)",
                     node)
            return None

        if not self._check_bounds(tmpl, targs, node):
            return None
        new_name = self._mangle_generic(name, targs)
        self.generic_insts[key] = new_name        # ghi TRƯỚC: cho phép đệ quy
        mapping = {tp: self._gtype_to_syntax(t)
                   for tp, t in zip(tmpl.type_params, targs)}
        inst = _copy.deepcopy(tmpl)
        inst.name = new_name
        inst.type_params = []
        inst.src_file = getattr(tmpl, "src_file", None)
        for p in inst.params:
            self._subst_type_inplace(p.type, mapping)
        self._subst_type_inplace(inst.ret, mapping)
        self._subst_body(inst.body, mapping)

        self.prog.items.append(inst)
        self._all_funcs[new_name] = inst
        self._mono_depth += 1
        try:
            self.register_func(inst)
            saved = (self.cur_fn, getattr(self, "_cur_params", ()),
                     list(self.scopes), self.cur_ret)
            self.check_function(inst)
            (self.cur_fn, self._cur_params, self.scopes, self.cur_ret) = saved
        finally:
            self._mono_depth -= 1
        return new_name

    def _instantiate_method(self, sname, mname, targs, node):
        """Nhân bản method generic (vd 'fn ok_or<E>(self, err: E)') trên 'sname'."""
        import copy as _copy
        key = (f"{sname}.{mname}", tuple(self.tyname(t) for t in targs))
        hit = self.generic_insts.get(key)
        if hit is not None:
            return hit
        tmpl = self.methods[sname][mname]
        if len(targs) != len(tmpl.type_params):
            self.err(f"method '{sname}.{mname}' cần {len(tmpl.type_params)} đối số "
                     f"kiểu nhưng nhận {len(targs)}", node)
            return None
        if len(self.generic_insts) >= self._MAX_INSTANCES:
            self.err(f"quá nhiều bản nhân generic (>{self._MAX_INSTANCES}) — "
                     f"có thể generic đang đệ quy vô hạn trên kiểu", node)
            return None
        if self._mono_depth > 16:
            self.err("generic lồng quá sâu (có thể đệ quy vô hạn trên kiểu)", node)
            return None
        if not self._check_bounds(tmpl, targs, node):
            return None

        new_mname = self._mangle_generic(mname, targs)
        self.generic_insts[key] = new_mname
        mapping = {tp: self._gtype_to_syntax(t)
                   for tp, t in zip(tmpl.type_params, targs)}
        inst = _copy.deepcopy(tmpl)
        inst.name = new_mname
        inst.recv = sname
        inst.type_params = []
        inst.src_file = getattr(tmpl, "src_file", None)
        for p in inst.params:
            self._subst_type_inplace(p.type, mapping)
        self._subst_type_inplace(inst.ret, mapping)
        self._subst_body(inst.body, mapping)

        self.methods.setdefault(sname, {})[new_mname] = inst
        impl_wrap = A.Impl(struct=sname, methods=[inst],
                           line=inst.line, col=inst.col)
        impl_wrap.src_file = inst.src_file
        impl_wrap._registered = True
        self.prog.items.append(impl_wrap)

        self._mono_depth += 1
        try:
            saved = (self.cur_fn, getattr(self, "_cur_params", ()),
                     list(self.scopes), self.cur_ret,
                     getattr(self, "fn_cnames", set()), self.cur_src_file)
            self.check_function(inst)
            (self.cur_fn, self._cur_params, self.scopes, self.cur_ret,
             self.fn_cnames, self.cur_src_file) = saved
        finally:
            self._mono_depth -= 1
        return new_mname

    @staticmethod
    def _gtype_to_syntax(gt):
        """GType -> A.Type đầy đủ (hỗ trợ ptr, slice, array, fn/closure, named)
        để _subst_type_inplace hoạt động chính xác ngay cả khi xoá t.resolved."""
        if gt is None:
            return A.Type("void")
        if gt.kind == "ptr" and gt.elem is not None:
            t = GenericsMixin._gtype_to_syntax(gt.elem)
            t.ptr += 1
            t.resolved = gt
            return t
        if gt.kind == "slice" and gt.elem is not None:
            se = GenericsMixin._gtype_to_syntax(gt.elem)
            t = A.Type("slice", slice_elem=se, slice_mut=bool(gt.mutable))
            t.resolved = gt
            return t
        if gt.kind == "array" and gt.elem is not None:
            t = GenericsMixin._gtype_to_syntax(gt.elem)
            n = gt.n if isinstance(gt.n, int) else 0
            dims = [n] + list(t.dims or [])
            t.dims = dims
            t.array = dims[0]
            t.resolved = gt
            return t
        if gt.kind in ("fn", "closure"):
            ps = [GenericsMixin._gtype_to_syntax(p) for p in (gt.params or ())]
            rt = GenericsMixin._gtype_to_syntax(gt.ret)
            t = A.Type("fn", is_fn=True, is_closure=(gt.kind == "closure"),
                       fn_params=ps, fn_ret=rt)
            t.resolved = gt
            return t
        t = A.Type(gt.name or gt.kind)
        t.resolved = gt
        return t

    def _infer_generic_call(self, e):
        """'max2(1, 2)' / 'max2<int>(1, 2)' -> nhân bản rồi kiểm như hàm thường."""
        name = e.func.name
        tmpl = self.generic_funcs[name]
        explicit = getattr(e, "type_args", None)
        pre_bind = {}
        if explicit:
            explicit_targs = [self.resolve(t) for t in explicit]
            for tp, gt in zip(tmpl.type_params, explicit_targs):
                pre_bind[tp] = gt

        # Lượt 1: suy các đối số KHÔNG phải lambda trước để ràng buộc T/A...
        arg_types = [None] * len(e.args)
        for i, a in enumerate(e.args):
            if not isinstance(a, A.Lambda):
                arg_types[i] = self.infer(a)
                if not explicit and i < len(tmpl.params):
                    self._unify_tparam(tmpl.params[i].type, arg_types[i],
                                       tmpl.type_params, pre_bind)

        # Lượt 2: truyền gợi ý kiểu (đã thay thế các tham số đã biết) vào lambda
        skip_tp = set(tmpl.type_params) - set(pre_bind.keys())
        for i, a in enumerate(e.args):
            if isinstance(a, A.Lambda):
                if i < len(tmpl.params):
                    ft = tmpl.params[i].type
                    if pre_bind:
                        syn_map = {tp: self._gtype_to_syntax(gt)
                                   for tp, gt in pre_bind.items()}
                        ft = self._subst_type(ft, syn_map)
                    self._apply_lambda_syntax_hint(a, ft, skip_tp)
                arg_types[i] = self.infer(a)

        if explicit:
            targs = explicit_targs
        else:
            # SUY từ đối số: khớp từng tham số hình thức với kiểu thực tế.
            bind = dict(pre_bind)
            for p, at in zip(tmpl.params, arg_types):
                self._unify_tparam(p.type, at, tmpl.type_params, bind)
            missing = [tp for tp in tmpl.type_params if tp not in bind]
            if missing:
                self.err(
                    f"không suy được kiểu cho {', '.join(missing)} của "
                    f"'{name}' — chỉ định tường minh: "
                    f"'{name}<{', '.join(missing)}>(...)'", e)
                return T.UNKNOWN
            targs = [bind[tp] for tp in tmpl.type_params]

        if len(e.args) != len(tmpl.params):
            self.err(f"hàm '{name}' cần {len(tmpl.params)} tham số nhưng nhận "
                     f"{len(e.args)}", e)
            return T.UNKNOWN

        inst_name = self._instantiate_generic(name, targs, e)
        if inst_name is None:
            return T.UNKNOWN
        # Từ đây coi như một lời gọi hàm THƯỜNG tới bản đã nhân.
        e.func.name = inst_name
        e.func.c_name = inst_name
        fdef = self.funcs.get(inst_name)
        if fdef is None:
            return T.UNKNOWN
        for i, (at, pt) in enumerate(zip(arg_types, fdef.params)):
            self.coerce(e.args[i], pt, at)
            if not self.assignable(pt, at):
                self.err(
                    f"tham số {i + 1} của '{name}' cần '{self.tyname(pt)}' "
                    f"nhưng nhận '{self.tyname(at)}'", e)
        return fdef.ret

    def _unify_tparam(self, formal, actual, tparams, bind):
        """Khớp kiểu hình thức (có thể chứa 'T') với kiểu THỰC TẾ để suy 'T'.

        Chỉ suy các dạng đơn giản mà G thực sự dùng: 'T', '*T', '[N]T',
        'slice<T>'. Dạng phức tạp hơn thì người dùng chỉ định tường minh."""
        if formal is None or actual is None:
            return
        nm = formal.name
        # '*T' / '[N]T': bóc lớp bọc ở CẢ hai bên rồi khớp phần lõi.
        depth_ptr = formal.ptr
        dims = list(getattr(formal, "dims", None) or [])
        core = actual
        for _ in range(depth_ptr):
            if core.kind != "ptr" or core.elem is None:
                return
            core = core.elem
        for _ in dims:
            if core.kind not in ("array", "slice") or core.elem is None:
                return
            core = core.elem
        se = getattr(formal, "slice_elem", None)
        if se is not None:
            if core.kind not in ("slice", "array") or core.elem is None:
                return
            self._unify_tparam(se, core.elem, tparams, bind)
            return
        if getattr(formal, "is_fn", False):
            if core.kind in ("func", "closure"):
                c_params, c_ret = core.params, core.ret
            elif core.kind == "struct" and core.name in self.closures:
                csig = self.closures[core.name]["sig"]
                c_params, c_ret = csig.params, csig.ret
            else:
                return
            for fp, ap in zip(getattr(formal, "fn_params", None) or [], c_params):
                self._unify_tparam(fp, ap, tparams, bind)
            if getattr(formal, "fn_ret", None) is not None and c_ret is not None:
                self._unify_tparam(formal.fn_ret, c_ret, tparams, bind)
            return
        if getattr(formal, "type_args", None) and core.kind in ("struct", "enum"):
            origin = self._inst_type_args.get(core.name)
            if origin is not None and origin[0] == formal.name:
                for ft, at in zip(formal.type_args, origin[1]):
                    self._unify_tparam(ft, at, tparams, bind)
                return
        if nm in tparams:
            bind.setdefault(nm, core)

    def _sig_text(self, fn: A.Function) -> str:
        params = ", ".join(self.tyname(self.resolve(p.type)) for p in fn.params)
        ret = self.resolve(fn.ret)
        return f"({params})" + ("" if ret.kind == "void" else f" -> {self.tyname(ret)}")

    def register_func(self, fn: A.Function):
        params = tuple(self.resolve(p.type) for p in fn.params)
        ret = self.resolve(fn.ret)
        self.funcs[fn.name] = T.GType("func", params=params, ret=ret)
        self.func_defs[fn.name] = fn
