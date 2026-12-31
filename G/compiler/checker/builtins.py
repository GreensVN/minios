"""Kiểm tra lời gọi hàm, chuỗi định dạng, built-in/intrinsic và static_assert."""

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


class BuiltinsMixin:

    def _require_mutable_receiver(self, recv, sname, mname, node):
        """Đối tượng nhận của một method-tự-sửa phải khả biến. Lần ngược về biến
        gốc; chỉ chặn khi chắc chắn bất biến (biến 'let'). Qua con trỏ -> bỏ qua."""
        e = recv
        while True:
            if isinstance(e, A.Ident):
                info = self.lookup(e.name)
                if info is not None and not info[1]:
                    self.err(
                        f"không thể gọi method '{sname}.{mname}' (sửa đổi đối "
                        f"tượng) trên '{e.name}' bất biến — dùng 'let mut'", node)
                return
            if isinstance(e, A.FieldAccess):
                bt = getattr(e.base, "gtype", None)
                if bt is not None and bt.kind == "ptr":
                    return   # qua con trỏ struct: cho phép
                e = e.base
                continue
            if isinstance(e, A.Index):
                bt = getattr(e.base, "gtype", None)
                if bt is not None and (bt.kind in ("ptr", "str")
                                       or self._is_dyn_array(bt)):
                    return
                e = e.base
                continue
            if isinstance(e, A.Unary) and e.op == "*":
                return   # deref con trỏ: cho phép
            return       # rvalue (struct literal, kết quả hàm...): cho qua

    def _check_enum_ctor(self, e: A.Call, en: str, vname: str) -> T.GType:
        ptypes = self.enum_payloads.get(en, {}).get(vname, [])
        if not ptypes:
            self.err(
                f"biến thể '{en}::{vname}' không có payload — bỏ dấu '()'", e)
            return T.GType("enum", name=en)
        arg_types = [self.infer(a) for a in e.args]
        if len(e.args) != len(ptypes):
            self.err(
                f"biến thể '{en}::{vname}' cần {len(ptypes)} đối số payload "
                f"nhưng nhận {len(e.args)}", e)
            return T.GType("enum", name=en)
        for i, (pt, at) in enumerate(zip(ptypes, arg_types)):
            self.coerce(e.args[i], pt, at)
            if not self.assignable(pt, at):
                self.err(
                    f"payload {i + 1} của '{en}::{vname}' cần "
                    f"'{self.tyname(pt)}' nhưng nhận '{self.tyname(at)}'", e)
        e.is_enum_ctor = True
        e.enum_name = en
        e.variant_name = vname
        return T.GType("enum", name=en)

    def infer_call(self, e: A.Call):
        # ----- khởi tạo biến thể tagged enum dạng trần: Variant(args...) -----
        if (isinstance(e.func, A.Ident)
                and e.func.name in self.enum_of_variant
                and self.lookup(e.func.name) is None
                and e.func.name not in self.funcs):
            en = self.enum_of_variant[e.func.name]
            return self._check_enum_ctor(e, en, e.func.name)
        # ----- method call: recv.method(args) -----
        if isinstance(e.func, A.FieldAccess):
            recv = e.func.base
            mname = e.func.field
            # ----- method TĨNH / khởi tạo biến thể tagged enum: Enum::Variant(args) / Option<i32>::Some(42) -----
            tn = self._resolve_type_path_base(e.func)
            if tn is not None:
                if tn in self.enums and mname in self.enums[tn]:
                    return self._check_enum_ctor(e, tn, mname)
                m = self.methods.get(tn, {}).get(mname)
                if m is None:
                    cands = set(self.methods.get(tn, {}))
                    sug = suggest(mname, cands)
                    msg = f"'{tn}' không có method '{mname}'"
                    if sug:
                        msg += f" — có phải '{sug}'?"
                    self.err(msg, e)
                if not m.is_static:
                    self.err(
                        f"'{tn}.{mname}' là method THỂ HIỆN (có 'self') — gọi trên "
                        f"một giá trị: 'x.{mname}(...)'", e)
                e.is_static_method = True
                e.struct = tn
                e.method = mname
                for i, a in enumerate(e.args):
                    if isinstance(a, A.Lambda) and i < len(m.params):
                        try:
                            self._apply_lambda_hint(a, self.resolve(m.params[i].type))
                        except CheckError:
                            pass
                arg_types = [self.infer(a) for a in e.args]
                if len(e.args) != len(m.params):
                    self.err(
                        f"method tĩnh '{tn}.{mname}' cần {len(m.params)} tham số "
                        f"nhưng nhận {len(e.args)}", e)
                for i, at in enumerate(arg_types):
                    pt = self.resolve(m.params[i].type)
                    self.coerce(e.args[i], pt, at)
                    if not self.assignable(pt, at):
                        self.err(
                            f"tham số {i + 1} của '{tn}.{mname}' cần "
                            f"'{self.tyname(pt)}' nhưng nhận '{self.tyname(at)}'", e)
                return self.resolve(m.ret)
            bt = self.infer(recv)
            # ----- method DỰNG SẴN trên 'str' ('s.len()', 's.upper()'...) -----
            # Cú pháp method cho kiểu nguyên thuỷ (không cần 'import std'): chỉ là
            # đường cú pháp gọi hàm runtime, receiver là tham số đầu.
            if bt.kind == "str" or (bt.kind == "ptr" and bt.elem
                                    and bt.elem.kind == "char"):
                if self.freestanding and mname in _HEAP_STR_METHODS:
                    self.err(
                        f"'str.{mname}()' cấp phát chuỗi mới trên heap nên không "
                        f"dùng được ở chế độ '--freestanding' — các method CHỈ "
                        f"ĐỌC (len, at, eq, contains, starts_with, ends_with, "
                        f"index_of, count, is_empty, to_int, to_float) vẫn dùng "
                        f"được", e)
                    return T.UNKNOWN
                return self._check_str_method(e, recv, mname)
            sname = bt.name if bt.kind in ("struct", "enum") else (
                bt.elem.name if bt.kind == "ptr" and bt.elem and bt.elem.kind in ("struct", "enum") else None)
            if sname and sname in self.methods and mname in self.methods[sname]:
                m = self.methods[sname][mname]
                if m.is_static:
                    self.err(
                        f"'{sname}.{mname}' là method TĨNH (không có 'self') — gọi "
                        f"qua tên kiểu: '{sname}.{mname}(...)'", e)
                e.is_method = True
                e.recv = recv
                e.method = mname
                e.struct = sname
                e.recv_is_ptr = (bt.kind == "ptr")
                m = self.methods[sname][mname]
                mtps = set(getattr(m, "type_params", None) or ())
                for i, a in enumerate(e.args):
                    if isinstance(a, A.Lambda) and (i + 1) < len(m.params):
                        if mtps:
                            self._apply_lambda_syntax_hint(a, m.params[i + 1].type, mtps)
                        else:
                            try:
                                self._apply_lambda_hint(a, self.resolve(m.params[i + 1].type))
                            except CheckError:
                                pass
                arg_types = [self.infer(a) for a in e.args]
                want = max(0, len(m.params) - 1)  # trừ 'self'
                if len(e.args) != want:
                    self.err(
                        f"method '{sname}.{mname}' cần {want} tham số "
                        f"nhưng nhận {len(e.args)}", e)
                if getattr(m, "type_params", None):
                    explicit = getattr(e, "type_args", None)
                    if explicit:
                        targs = [self.resolve(t) for t in explicit]
                    else:
                        bind = {}
                        for p, at in zip(m.params[1:], arg_types):
                            self._unify_tparam(p.type, at, m.type_params, bind)
                        missing = [tp for tp in m.type_params if tp not in bind]
                        if missing:
                            self.err(
                                f"không suy được kiểu cho {', '.join(missing)} của "
                                f"method '{sname}.{mname}' — chỉ định tường minh: "
                                f"'.{mname}<{', '.join(missing)}>(...)'", e)
                            return T.UNKNOWN
                        targs = [bind[tp] for tp in m.type_params]
                    inst_mname = self._instantiate_method(sname, mname, targs, e)
                    if inst_mname is None:
                        return T.UNKNOWN
                    mname = inst_mname
                    e.method = inst_mname
                    m = self.methods[sname][inst_mname]
                # Method GHI vào *self trên một giá trị bất biến ('let') sẽ sửa
                # đối tượng gốc một cách bất ngờ -> cấm (yêu cầu 'let mut' hoặc
                # con trỏ). Qua con trỏ thì luôn cho phép (đã chủ ý mượn để ghi).
                if not e.recv_is_ptr and self.method_mutates_self(sname, mname):
                    self._require_mutable_receiver(recv, sname, mname, e)
                    self._mark_written(recv)
                for i, at in enumerate(arg_types):
                    pt = self.resolve(m.params[i + 1].type)
                    self.coerce(e.args[i], pt, at)
                    if not self.assignable(pt, at):
                        self.err(
                            f"tham số {i + 1} của '{sname}.{mname}' cần "
                            f"'{self.tyname(pt)}' nhưng nhận '{self.tyname(at)}'"
                            + self._deref_hint(e.args[i], pt, at), e)
                return self.resolve(m.ret)
        # ----- builtin -----
        if isinstance(e.func, A.Ident) and e.func.name in BUILTINS:
            if self.freestanding and e.func.name in _HOSTED_ONLY:
                why = _HOSTED_ONLY[e.func.name]
                # Gợi ý phải HỢP với thứ đang thiếu: built-in in ấn thì nhắc
                # MMIO/UART, còn cấp phát thì nhắc allocator — dán chung một
                # câu cho mọi trường hợp chỉ gây nhiễu.
                hint = ("" if "allocator" in why else
                        " — hãy tự viết hàm xuất ra thiết bị "
                        "(vd VGA/UART qua 'outb'/'vol_write')")
                self.err(
                    f"'{e.func.name}' không dùng được ở chế độ "
                    f"'--freestanding' ({why}, mà kernel/firmware không có "
                    f"libc){hint}", e)
                return T.UNKNOWN
            return self.infer_builtin(e)
        # ----- gọi qua một định danh: biến/tham số CHE (shadow) hàm cùng tên -----
        # Một biến cục bộ/tham số/global trùng tên với hàm toàn cục phải được ưu
        # tiên (gọi như con trỏ hàm) — KHÔNG phân giải nhầm về hàm toàn cục. (Trước
        # đây 'name in self.funcs' được kiểm trước, nên 'fn f' toàn cục che mất một
        # tham số tên 'f' — vd 'fold(..., f)' trong std — gây lỗi số tham số sai.)
        if isinstance(e.func, A.Ident):
            nm = e.func.name
            binding = self.lookup(nm)
            if (binding is not None
                    and binding[0].kind not in ("func", "closure", "unknown")
                    and not (binding[0].kind == "struct" and binding[0].name in self.closures)):
                self.err(
                    f"'{nm}' kiểu '{self.tyname(binding[0])}' không phải hàm "
                    f"để gọi", e)
        # ----- hàm thường -----
        # ---- gọi hàm GENERIC: suy đối số kiểu rồi nhân bản ----
        if isinstance(e.func, A.Ident) and e.func.name in self.generic_funcs \
                and self.lookup(e.func.name) is None:
            return self._infer_generic_call(e)

        ft = self.infer(e.func)
        exp_fn = None
        if (isinstance(e.func, A.Ident) and e.func.name in self.funcs
                and self.lookup(e.func.name) is None):
            exp_fn = self.funcs[e.func.name]
        elif ft.kind in ("func", "closure"):
            exp_fn = ft
        elif ft.kind == "struct" and ft.name in self.closures:
            exp_fn = self.closures[ft.name]["sig"]
        if exp_fn is not None:
            for i, a in enumerate(e.args):
                if isinstance(a, A.Lambda) and i < len(exp_fn.params):
                    self._apply_lambda_hint(a, exp_fn.params[i])
        arg_types = [self.infer(a) for a in e.args]
        if (isinstance(e.func, A.Ident) and e.func.name in self.funcs
                and self.lookup(e.func.name) is None):
            fdef = self.funcs[e.func.name]
            if len(e.args) != len(fdef.params):
                self.err(
                    f"hàm '{e.func.name}' cần {len(fdef.params)} tham số "
                    f"nhưng nhận {len(e.args)}", e)
            for i, (at, pt) in enumerate(zip(arg_types, fdef.params)):
                self.coerce(e.args[i], pt, at)
                if not self.assignable(pt, at):
                    self.err(
                        f"tham số {i + 1} của '{e.func.name}' cần "
                        f"'{self.tyname(pt)}' nhưng nhận '{self.tyname(at)}'"
                        + self._deref_hint(e.args[i], pt, at)
                        + self._closure_raw_fn_hint(pt, at), e)
            return fdef.ret
        if ft.kind == "func":
            # Gọi qua một GIÁ TRỊ con trỏ hàm (biến/tham số/trường kiểu fn(...)->R).
            if len(e.args) != len(ft.params):
                self.err(
                    f"con trỏ hàm cần {len(ft.params)} tham số nhưng nhận "
                    f"{len(e.args)}", e)
            for i, (at, pt) in enumerate(zip(arg_types, ft.params)):
                self.coerce(e.args[i], pt, at)
                if not self.assignable(pt, at):
                    self.err(
                        f"tham số {i + 1} (qua con trỏ hàm) cần "
                        f"'{self.tyname(pt)}' nhưng nhận '{self.tyname(at)}'"
                        + self._closure_raw_fn_hint(pt, at), e)
            return ft.ret
        if ft.kind == "closure":
            # Gọi qua giá trị closure fat-pointer Fn(P...) -> R.
            if len(e.args) != len(ft.params):
                self.err(
                    f"closure cần {len(ft.params)} tham số nhưng nhận "
                    f"{len(e.args)}", e)
            for i, (at, pt) in enumerate(zip(arg_types, ft.params)):
                self.coerce(e.args[i], pt, at)
                if not self.assignable(pt, at):
                    self.err(
                        f"tham số {i + 1} (qua closure) cần "
                        f"'{self.tyname(pt)}' nhưng nhận '{self.tyname(at)}'"
                        + self._closure_raw_fn_hint(pt, at), e)
            e.is_closure_call = True
            return ft.ret
        if ft.kind == "struct" and ft.name in self.closures:
            # Gọi trực tiếp một capturing closure cụ thể (zero-overhead direct call).
            cinfo = self.closures[ft.name]
            csig = cinfo["sig"]
            if len(e.args) != len(csig.params):
                self.err(
                    f"closure cần {len(csig.params)} tham số nhưng nhận "
                    f"{len(e.args)}", e)
            for i, (at, pt) in enumerate(zip(arg_types, csig.params)):
                self.coerce(e.args[i], pt, at)
                if not self.assignable(pt, at):
                    self.err(
                        f"tham số {i + 1} của closure cần "
                        f"'{self.tyname(pt)}' nhưng nhận '{self.tyname(at)}'"
                        + self._closure_raw_fn_hint(pt, at), e)
            e.direct_closure_call = (cinfo["fn_name"], ft.name)
            return csig.ret
        return T.UNKNOWN

    def _check_fmt_spec(self, key, at: T.GType, node):
        """Kiểm tra một specifier tường minh có khớp kiểu đối số không.
        '{}'/'{v}' tự suy luận nên luôn hợp lệ; bool dùng '{}' hoặc '{b}'.
        Bỏ phần ':flags' (width/precision) trước khi kiểm tra kiểu — nhưng nếu
        cờ kết thúc bằng một chữ kiểu kiểu-Rust ('{:08x}') thì chữ đó MỚI là kiểu."""
        base, sep, flags = key.partition(":")
        if (sep and base in ("", "v") and flags
                and flags[-1] in _FMT_TYPE_CHARS):
            base = flags[-1]
            flags = flags[:-1]
        # Khoá phải là một specifier đã biết: '{name}' (nội suy biến kiểu Rust)
        # hay '{0}' (chỉ số) KHÔNG được hỗ trợ — trước đây âm thầm in thập phân.
        if base not in _FMT_KEYS:
            hint = ""
            if base.isdigit():
                hint = " — G không hỗ trợ placeholder đánh số; dùng '{}' theo thứ tự"
            elif base.isidentifier():
                hint = (" — G không nội suy tên biến trong chuỗi; viết '{}' và "
                        f"truyền '{base}' làm đối số")
            self.err(f"placeholder '{{{key}}}' không hợp lệ: khoá '{base}' không "
                     f"phải specifier (hợp lệ: {{}}, {{d}}, {{x}}, {{f}}, {{s}}, "
                     f"{{c}}, {{b}}, {{p}}... hoặc '{{:cờ}}'){hint}", node)
        if sep and not _FMT_FLAGS_RE.fullmatch(flags):
            self.err(f"cờ định dạng ':{flags}' trong '{{{key}}}' không hợp lệ "
                     f"(dạng: [<|>|^][+| ][#][0][độ_rộng][.độ_chính_xác][chữ_kiểu], "
                     f"vd '{{:>8}}', '{{:08.3f}}', '{{:#x}}')", node)
        key = base
        if at.kind == "unknown":
            return
        if key in ("", "v"):
            return
        if key == "b":
            is_plain_enum = at.kind == "enum" and at.name not in self.tagged_enums
            if not (at.kind in ("bool", "char") or is_plain_enum or at.is_integer()):
                self.err(
                    f"placeholder '{{b}}' cần bool (in true/false) hoặc số nguyên "
                    f"(in nhị phân) nhưng đối số kiểu '{self.tyname(at)}'", node)
            return
        if key in _INT_SPECS:
            is_plain_enum = at.kind == "enum" and at.name not in self.tagged_enums
            if not (at.is_integer() or is_plain_enum):
                self.err(
                    f"placeholder '{{{key}}}' cần số nguyên nhưng đối số kiểu "
                    f"'{self.tyname(at)}' (dùng '{{}}' để tự suy luận, hoặc "
                    f"'{{f}}' cho số thực)", node)
        elif key in _FLOAT_SPECS:
            if at.kind != "float":
                self.err(
                    f"placeholder '{{{key}}}' cần số thực nhưng đối số kiểu "
                    f"'{self.tyname(at)}' (dùng '{{}}' hoặc '{{d}}' cho số nguyên)",
                    node)
        elif key == "s":
            if not (at.kind == "str" or
                    (at.kind in ("ptr", "null") and at.elem is not None
                     and at.elem.kind == "char")):
                self.err(
                    f"placeholder '{{s}}' cần chuỗi nhưng đối số kiểu "
                    f"'{self.tyname(at)}'", node)
        elif key == "c":
            if not (at.is_integer() or at.kind == "char"):
                self.err(
                    f"placeholder '{{c}}' cần ký tự/số nguyên nhưng đối số kiểu "
                    f"'{self.tyname(at)}'", node)
        elif key == "p":
            if not (at.is_pointerish() or self._is_dyn_array(at)
                    or at.kind == "func"):
                self.err(
                    f"placeholder '{{p}}' (địa chỉ) cần con trỏ/chuỗi nhưng đối số "
                    f"kiểu '{self.tyname(at)}' — dùng '{{x}}' để in số ở dạng hex",
                    node)

    def _type_arg_to_gtype(self, arg):
        """Phân giải đối số-là-kiểu của g_alloc/g_realloc. Chấp nhận tên kiểu trần
        (int, Node...), con trỏ (*T, viết là Unary('*', ...)), giúp cấp phát mảng
        con trỏ: g_alloc(*Node, n). Trả None nếu không nhận ra là kiểu."""
        if isinstance(arg, A.Unary) and arg.op == "*":
            inner = self._type_arg_to_gtype(arg.operand)
            return T.ptr_of(inner) if inner is not None else None
        if isinstance(arg, A.Ident):
            tn = arg.name
            if tn in self.primitives:
                return self.primitives[tn]
            if tn in self.structs:
                return T.GType("struct", name=tn)
            if tn in self.enums:
                return T.GType("enum", name=tn)
        return None

    def _mentions_runtime_value(self, e) -> bool:
        """Biểu thức có tham chiếu tới biến cục bộ/global (không phải const) hoặc
        lời gọi hàm không? — những thứ C không coi là hằng trong _Static_assert."""
        if isinstance(e, A.Ident):
            if e.name in self.const_ints or e.name in self.enum_of_variant:
                return False
            return self.lookup(e.name) is not None
        if isinstance(e, A.Call):
            return True
        if isinstance(e, (A.SizeOf,)):
            return False
        if isinstance(e, A.SizeOfExpr):
            return False            # sizeof(biểu thức) không đánh giá biểu thức
        if isinstance(e, A.Unary):
            return self._mentions_runtime_value(e.operand)
        if isinstance(e, A.Binary):
            return (self._mentions_runtime_value(e.left)
                    or self._mentions_runtime_value(e.right))
        if isinstance(e, A.Ternary):
            return any(self._mentions_runtime_value(x) for x in (e.cond, e.then, e.els))
        if isinstance(e, A.Cast):
            return self._mentions_runtime_value(e.expr)
        return False
    def infer_builtin(self, e: A.Call):
        name = e.func.name
        # ---- allocator (0.20.0) ----
        if name in ("alloc_in", "free_in", "realloc_in") and e.args:
            # Allocator bị SỬA TRẠNG THÁI khi cấp phát (arena tăng offset), nên
            # tính là "đã ghi" — nếu không sẽ cảnh báo nhầm "'mut' thừa".
            self._mark_written(e.args[0])
        if name in ("alloc", "alloc_in"):
            in_form = name == "alloc_in"
            base = 1 if in_form else 0          # vị trí đối số KIỂU
            want = 3 if in_form else 2
            if in_form and e.args:
                at = self.infer(e.args[0])
                if at.kind != "struct" or at.name != "Allocator":
                    if at.kind != "unknown":
                        self.err(f"alloc_in(a, T, n): tham số đầu phải là "
                                 f"'Allocator', nhận '{self.tyname(at)}'", e)
            if len(e.args) != want:
                self.err(f"{name}(...) cần đúng {want} tham số "
                         f"({'allocator, ' if in_form else ''}kiểu, số lượng), "
                         f"nhận {len(e.args)}", e)
                return T.ptr_of(T.VOID)
            elem = self._type_arg_to_gtype(e.args[base])
            if elem is None:
                self.err(f"{name}(...): tham số kiểu phải là tên kiểu "
                         f"(hoặc con trỏ *T)", e)
                elem = T.INT
            nt = self.infer(e.args[base + 1])
            if not nt.is_integer() and nt.kind != "unknown":
                self.err(f"{name}(...): số lượng phải là số nguyên, nhận "
                         f"'{self.tyname(nt)}'", e)
            return T.ptr_of(elem)
        if name in ("free", "free_in"):
            want = 2 if name == "free_in" else 1
            if len(e.args) != want:
                self.err(f"{name}(...) cần đúng {want} tham số", e)
                return T.VOID
            if name == "free_in":
                at = self.infer(e.args[0])
                if at.kind == "struct" and at.name != "Allocator":
                    self.err(f"free_in(a, p): tham số đầu phải là 'Allocator'", e)
            pt = self.infer(e.args[want - 1])
            if not (pt.is_pointerish() or self._is_dyn_array(pt)
                    or pt.kind == "unknown"):
                self.err(f"{name}(...): cần một con trỏ, nhận "
                         f"'{self.tyname(pt)}'", e)
            return T.VOID
        if name in ("realloc", "realloc_in"):
            in_form = name == "realloc_in"
            base = 1 if in_form else 0
            want = 4 if in_form else 3
            if len(e.args) != want:
                self.err(f"{name}(...) cần đúng {want} tham số", e)
                return T.ptr_of(T.VOID)
            pt = self.infer(e.args[base])
            elem = self._type_arg_to_gtype(e.args[base + 1])
            if elem is None:
                self.err(f"{name}(...): tham số kiểu phải là tên kiểu", e)
                return pt
            nt = self.infer(e.args[base + 2])
            if not nt.is_integer() and nt.kind != "unknown":
                self.err(f"{name}(...): số lượng phải là số nguyên", e)
            return T.ptr_of(elem)
        # ---- FFI động ----
        if name == "dl_open":
            if len(e.args) != 1:
                self.err("dl_open(đường_dẫn) cần đúng 1 tham số", e)
            elif self.infer(e.args[0]).kind not in ("str", "unknown"):
                self.err("dl_open(đường_dẫn): tham số phải là chuỗi", e)
            return T.ptr_of(T.U8)
        if name == "dl_sym":
            if len(e.args) != 2:
                self.err("dl_sym(handle, tên) cần đúng 2 tham số", e)
            else:
                ht = self.infer(e.args[0])
                if not (ht.is_pointerish() or ht.kind == "unknown"):
                    self.err("dl_sym(handle, tên): handle phải là con trỏ "
                             "(kết quả của dl_open)", e)
                if self.infer(e.args[1]).kind not in ("str", "unknown"):
                    self.err("dl_sym(handle, tên): tên ký hiệu phải là chuỗi", e)
            return T.ptr_of(T.U8)
        if name == "dl_close":
            if len(e.args) != 1:
                self.err("dl_close(handle) cần đúng 1 tham số", e)
            elif e.args:
                self.infer(e.args[0])
            return T.INT
        if name == "dl_error":
            if e.args:
                self.err("dl_error() không nhận tham số", e)
            return T.STR
        if name == "heap_allocator":
            if e.args:
                self.err("heap_allocator() không nhận tham số", e)
            return T.GType("struct", name="Allocator")
        if name == "arena_allocator":
            if len(e.args) != 1:
                self.err("arena_allocator(buf) cần đúng 1 tham số: một "
                         "'mut slice<u8>' hoặc mảng '[N]u8' khả biến", e)
                return T.GType("struct", name="Allocator")
            bt = self.infer(e.args[0])
            ok = False
            if bt.kind == "slice" and bt.elem is not None \
                    and bt.elem.kind == "int" and bt.elem.bits == 8:
                ok = bt.mutable_slice
                if not ok:
                    self.err("arena_allocator(buf): cần 'mut slice<u8>' (arena "
                             "GHI vào bộ đệm) — khai báo 'let mut'", e)
            elif bt.kind == "array" and bt.elem is not None \
                    and bt.elem.kind == "int" and bt.elem.bits == 8:
                if not self._array_is_mutable(e.args[0]):
                    self.err("arena_allocator(buf): bộ đệm phải khả biến "
                             "('let mut') — arena ghi vào nó", e)
                else:
                    self.coerce(e.args[0], T.slice_of(bt.elem, True), bt)
                ok = True
            elif bt.kind != "unknown":
                self.err(f"arena_allocator(buf): cần bộ đệm byte "
                         f"('mut slice<u8>' hoặc '[N]u8'), nhận "
                         f"'{self.tyname(bt)}'", e)
            return T.GType("struct", name="Allocator")
        if name == "g_alloc":
            # g_alloc(T, n): tham số đầu là KIỂU (tên trần hoặc con trỏ *T).
            if e.args:
                elem = self._type_arg_to_gtype(e.args[0])
                if elem is None:
                    self.err("g_alloc(T, n): tham số đầu phải là tên kiểu "
                             "(hoặc con trỏ *T)", e)
                    elem = T.INT
                if len(e.args) != 2:
                    self.err(f"g_alloc(T, n) cần đúng 2 tham số (kiểu và số lượng), "
                             f"nhận {len(e.args)} — cấp phát một phần tử: "
                             f"g_alloc(T, 1)", e)
                nt = self.infer(e.args[1])
                if not nt.is_integer() and nt.kind != "unknown":
                    self.err(f"g_alloc(T, n): số lượng phải là số nguyên, nhận "
                             f"'{self.tyname(nt)}'", e)
                return T.ptr_of(elem)
            self.err("g_alloc(T, n): cần tên kiểu và số lượng", e)
            return T.ptr_of(T.VOID)
        if name == "g_realloc":
            # g_realloc(p, T, n)
            if len(e.args) != 3:
                self.err(f"g_realloc(p, T, n) cần đúng 3 tham số, nhận {len(e.args)}", e)
            pt = self.infer(e.args[0]) if e.args else T.ptr_of(T.VOID)
            if len(e.args) > 1:
                elem = self._type_arg_to_gtype(e.args[1])
                if elem is None:
                    self.err("g_realloc(p, T, n): tham số thứ hai phải là tên kiểu", e)
                elif pt.kind == "ptr" and pt.elem is not None and pt.elem.kind != "unknown" \
                        and not self.assignable(pt.elem, elem) and not self.assignable(elem, pt.elem):
                    self.err(f"g_realloc: con trỏ kiểu '{self.tyname(pt)}' nhưng kiểu "
                             f"phần tử yêu cầu là '{self.tyname(elem)}'", e)
            if len(e.args) > 2:
                nt = self.infer(e.args[2])
                if not nt.is_integer() and nt.kind != "unknown":
                    self.err(f"g_realloc(p, T, n): số lượng phải là số nguyên, nhận "
                             f"'{self.tyname(nt)}'", e)
            return pt
        if name == "g_free":
            if len(e.args) != 1:
                self.err(f"g_free(p) cần đúng 1 tham số, nhận {len(e.args)}", e)
            for a in e.args:
                at = self.infer(a)
                if self._is_static_array(at):
                    self.err("g_free(p): không thể giải phóng mảng tĩnh (không cấp phát "
                             "bằng g_alloc)", e)
                elif at.kind not in ("ptr", "null", "unknown", "str") and not self._is_dyn_array(at):
                    self.err(f"g_free(p): cần con trỏ, nhận '{self.tyname(at)}'", e)
            return T.VOID
        if name in ("min", "max"):
            if len(e.args) != 2:
                self.err(f"{name}(a, b) cần đúng 2 tham số", e)
            a = self.infer(e.args[0]) if e.args else T.INT
            b = self.infer(e.args[1]) if len(e.args) > 1 else T.INT
            self._require_numeric_args(name, [a, b], e)
            return T.common_numeric(a, b) if a.is_numeric() and b.is_numeric() else a
        if name == "clamp":
            if len(e.args) != 3:
                self.err("clamp(x, lo, hi) cần đúng 3 tham số", e)
            ts = [self.infer(a) for a in e.args]
            self._require_numeric_args(name, ts, e)
            # clamp(x, lo, hi) với lo > hi (hằng): kết quả vô nghĩa.
            if len(ts) == 3:
                lo = self._fold_const_int(e.args[1])
                hi = self._fold_const_int(e.args[2])
                if lo is not None and hi is not None and lo > hi:
                    self.err(f"clamp(x, lo, hi): lo = {lo} lớn hơn hi = {hi} — "
                             f"thứ tự tham số là clamp(x, lo, hi)", e)
            return ts[0] if ts else T.INT
        if name == "abs":
            if len(e.args) != 1:
                self.err("abs(x) cần đúng 1 tham số", e)
            at = self.infer(e.args[0]) if e.args else T.INT
            self._require_numeric_args(name, [at], e)
            if at.kind == "int" and not at.signed:
                self.err(f"abs() trên số KHÔNG DẤU '{self.tyname(at)}' là vô nghĩa "
                         f"(luôn trả chính nó)", e)
            return at
        if name in ("panic", "unreachable", "todo"):
            # panic(msg) bắt buộc 1 chuỗi; unreachable()/todo() nhận 0-1 chuỗi.
            if name == "panic" and len(e.args) != 1:
                self.err("panic(msg) cần đúng 1 tham số là chuỗi thông điệp", e)
            if name != "panic" and len(e.args) > 1:
                self.err(f"{name}([msg]) nhận tối đa 1 tham số", e)
            for a in e.args:
                at = self.infer(a)
                if at.kind not in ("str", "unknown") and not (
                        at.kind == "ptr" and at.elem is not None and at.elem.kind == "char"):
                    self.err(f"{name}: thông điệp phải là chuỗi (str), nhận "
                             f"'{self.tyname(at)}' — dùng format(...) để ghép giá trị", a)
            return T.VOID
        if name == "len":
            if len(e.args) != 1:
                self.err("len(x) cần đúng 1 tham số", e)
            if e.args:
                at = self.infer(e.args[0])
                if self._is_dyn_array(at) or at.kind == "ptr":
                    self.err(
                        "len() không dùng được cho con trỏ/[]T (không lưu độ dài) "
                        "— dùng 'slice<T>' (mang theo độ dài), hoặc theo dõi độ "
                        "dài riêng", e)
                elif at.kind == "slice":
                    return T.USIZE
                elif at.kind not in ("array", "str") and at.kind != "unknown":
                    self.err(
                        f"len() cần mảng tĩnh hoặc chuỗi, nhận '{self.tyname(at)}'", e)
            return T.USIZE
        if name == "typeof":
            # typeof(expr): trả về CHUỖI tên kiểu suy luận (hằng lúc biên dịch).
            if len(e.args) != 1:
                self.err("typeof(x) cần đúng 1 tham số", e)
            if e.args:
                self.infer(e.args[0])
            return T.STR
        if name == "dbg":
            # dbg(x): in '[dbg dòng N] <giá trị>' ra stderr (kiểu Rust) rồi TRẢ LẠI
            # chính x — đặt xen vào biểu thức để soi giá trị mà không đổi luồng:
            # 'let y = dbg(a + b)'. Đánh giá x đúng một lần.
            if len(e.args) != 1:
                self.err("dbg(x) cần đúng 1 tham số", e)
                return T.UNKNOWN
            at = self.infer(e.args[0])
            if at.kind == "void" or self._is_dyn_array(at):
                self.err(
                    f"dbg() chưa in trực tiếp được giá trị kiểu '{self.tyname(at)}' "
                    f"(in từng phần tử, hoặc dùng '&x' để in địa chỉ)", e)
            return at
        if name == "swap":
            # swap(a, b): tráo hai ô nhớ cùng kiểu (đánh giá địa chỉ đúng MỘT lần).
            if len(e.args) != 2:
                self.err("swap(a, b) cần đúng 2 tham số", e)
            ta = self.infer(e.args[0]) if e.args else T.UNKNOWN
            tb = self.infer(e.args[1]) if len(e.args) > 1 else T.UNKNOWN
            for a in e.args:
                self._check_lvalue_mutable(a, e)   # phải là ô nhớ khả biến
            if not (self.assignable(ta, tb) and self.assignable(tb, ta)):
                self.err(
                    f"swap: hai đối số phải cùng kiểu, nhận '{self.tyname(ta)}' và "
                    f"'{self.tyname(tb)}'", e)
            return T.VOID
        if name in ("print", "println", "eprint", "eprintln", "format"):
            arg_ts = [self.infer(a) for a in e.args]
            # 'format' BẮT BUỘC có chuỗi định dạng literal đầu tiên (vì luôn dựng
            # chuỗi kết quả); print thì cho phép in trực tiếp một giá trị.
            if name == "format" and (not e.args
                                     or not isinstance(e.args[0], A.StrLit)):
                self.err("format(\"...\", ...): tham số đầu phải là chuỗi định dạng "
                         "literal", e)
            # print(x) (một giá trị, không chuỗi định dạng) là lối tắt hợp lệ;
            # nhưng print(x, y, ...) KHÔNG có chuỗi định dạng thì mơ hồ — các đối
            # số thừa sẽ bị bỏ âm thầm. Yêu cầu chuỗi định dạng tường minh.
            if (name != "format" and len(e.args) > 1
                    and not isinstance(e.args[0], A.StrLit)):
                self.err(
                    f"{name}(...) với nhiều đối số cần một chuỗi định dạng literal "
                    f"làm tham số đầu (vd '{name}(\"{{}} {{}}\", a, b)') — nếu không, "
                    f"các đối số sau đối số đầu sẽ bị bỏ qua", e)
            value_ts = arg_ts[1:] if (e.args and isinstance(e.args[0], A.StrLit)) else arg_ts
            # struct giờ ĐƯỢC in trực tiếp: codegen tự bung 'Tên { trường: gtrị,
            # ... }'. Chỉ void và mảng-tĩnh-theo-giá-trị là không in được ('{}' với
            # mảng thiếu thông tin độ dài tin cậy; in từng phần tử).
            for at in value_ts:
                # Mảng cỡ TĨNH giờ in được: codegen bung '[v0, v1, ...]' (đệ quy
                # như khi mảng là trường của struct). Chỉ void và mảng ĐỘNG là
                # không in được (mảng động không mang theo độ dài).
                if at.kind == "void" or self._is_dyn_array(at):
                    self.err(
                        f"không thể định dạng trực tiếp giá trị kiểu "
                        f"'{self.tyname(at)}' (dùng từng trường/phần tử)", e)
            if e.args and isinstance(e.args[0], A.StrLit):
                bad = []
                keys = extract_placeholders(e.args[0].value, bad)
                for msg in dict.fromkeys(bad):
                    self.err(f"chuỗi định dạng không hợp lệ: {msg}", e)
                want = len(keys)
                got = len(e.args) - 1
                if want != got:
                    self.err(
                        f"chuỗi định dạng có {want} placeholder nhưng nhận {got} đối số",
                        e)
                # Khớp specifier tường minh với kiểu đối số (bắt UB của printf).
                for key, at in zip(keys, value_ts):
                    self._check_fmt_spec(key, at, e)
            return T.STR if name == "format" else T.VOID
        if name == "assert":
            if not e.args or len(e.args) > 2:
                self.err("assert(cond[, msg]) cần 1 hoặc 2 tham số", e)
            if e.args:
                self._check_cond(e.args[0], "assert")
            if len(e.args) > 1:
                mt = self.infer(e.args[1])
                if mt.kind not in ("str", "unknown"):
                    self.err(f"assert(cond, msg): thông điệp phải là chuỗi, nhận "
                             f"'{self.tyname(mt)}'", e.args[1])
            for a in e.args[2:]:
                self.infer(a)
            return T.VOID
        if name in self._CMP_BUILTINS:
            # So sánh BẰNG/KHÁC/THỨ TỰ generic, hiển thị 'trái'/'phải'. assert_*
            # dừng khi sai; check_* ghi nhận pass/fail rồi tiếp tục (trả bool). Tham
            # số thứ ba tuỳ chọn: assert_* coi là thông điệp, check_* coi là TÊN ca test.
            ordered = name.rsplit("_", 1)[1] in ("lt", "le", "gt", "ge")
            if len(e.args) < 2:
                self.err(f"{name}(trái, phải[, "
                         f"{'tên' if name.startswith('check') else 'msg'}]) cần ít "
                         f"nhất 2 tham số", e)
                return T.BOOL if name.startswith("check") else T.VOID
            ta = self.infer(e.args[0])
            tb = self.infer(e.args[1])
            if len(e.args) > 2:
                self.infer(e.args[2])
            for t in (ta, tb):
                if t.kind == "void" or self._is_static_array(t):
                    self.err(
                        f"{name}: không so sánh/in được giá trị kiểu "
                        f"'{self.tyname(t)}' (mảng tĩnh: so từng phần tử thủ công)", e)
            # So sánh THỨ TỰ chỉ áp cho số/char/enum/chuỗi (không struct — không có
            # thứ tự tự nhiên theo trường). So sánh BẰNG còn cho phép struct cùng loại.
            ok = self._comparable(ta, tb) if ordered else self._eq_comparable(ta, tb)
            if not ok:
                extra = (" — so sánh thứ tự cần số/char/enum/chuỗi"
                         if ordered and (ta.kind == "struct" or tb.kind == "struct")
                         else "")
                self.err(
                    f"{name}: hai vế phải cùng kiểu để so sánh, nhận "
                    f"'{self.tyname(ta)}' và '{self.tyname(tb)}'{extra}", e)
            return T.BOOL if name.startswith("check") else T.VOID
        if name == "test_summary":
            if e.args:
                self.err("test_summary() không nhận tham số", e)
            return T.INT
        # ===== intrinsics phát triển hệ điều hành =====
        # Gác NĂNG LỰC TARGET trước tiên: 'outb' trên aarch64 từng qua checker
        # rồi hạ thành no-op im lặng trong runtime — driver không chạy mà không
        # có một cảnh báo nào. Xem compiler/target.py.
        self._check_target_cap(name, e)
        if name in _OS_NULLARY_VOID:
            if e.args:
                self.err(f"{name}() không nhận tham số", e)
            return T.VOID
        if name == "rdtsc":
            if e.args:
                self.err("rdtsc() không nhận tham số", e)
            return T.U64
        # ----- thanh ghi điều khiển / TLB / MSR (đặc quyền, ring 0) -----
        if name in _OS_CR_READ:
            if e.args:
                self.err(f"{name}() không nhận tham số", e)
            return T.U64
        if name in _OS_CR_WRITE:
            if len(e.args) != 1:
                self.err(f"{name}(giá_trị) cần đúng 1 tham số", e)
            if e.args:
                vt = self.infer(e.args[0])
                if not vt.is_integer() and vt.kind != "unknown":
                    self.err(f"{name}: giá trị phải là số nguyên, nhận "
                             f"'{self.tyname(vt)}'", e)
            return T.VOID
        if name == "invlpg":
            # invlpg(địa_chỉ): vô hiệu một mục TLB cho trang chứa địa chỉ. Nhận
            # con trỏ '*T' hoặc địa chỉ nguyên (usize).
            if len(e.args) != 1:
                self.err("invlpg(địa_chỉ) cần đúng 1 tham số", e)
            if e.args:
                at = self.infer(e.args[0])
                if not (at.kind in ("ptr", "unknown") or at.is_integer()):
                    self.err("invlpg: cần con trỏ hoặc địa chỉ nguyên, nhận "
                             f"'{self.tyname(at)}'", e)
            return T.VOID
        if name == "rdmsr":
            # rdmsr(msr): đọc Model-Specific Register -> u64 (edx:eax).
            if len(e.args) != 1:
                self.err("rdmsr(msr) cần đúng 1 tham số", e)
            if e.args:
                mt = self.infer(e.args[0])
                if not mt.is_integer() and mt.kind != "unknown":
                    self.err(f"rdmsr: số hiệu MSR phải là số nguyên, nhận "
                             f"'{self.tyname(mt)}'", e)
            return T.U64
        if name == "wrmsr":
            # wrmsr(msr, giá_trị): ghi Model-Specific Register (giá trị u64).
            if len(e.args) != 2:
                self.err("wrmsr(msr, giá_trị) cần đúng 2 tham số", e)
            for a in e.args:
                at = self.infer(a)
                if not at.is_integer() and at.kind != "unknown":
                    self.err(f"wrmsr: tham số phải là số nguyên, nhận "
                             f"'{self.tyname(at)}'", e)
            return T.VOID
        if name in ("memcpy", "memmove", "memset", "memcmp"):
            if len(e.args) != 3:
                self.err(f"{name}(dst, {'src' if name != 'memset' else 'byte'}, n) "
                         f"cần đúng 3 tham số", e)
            ts = [self.infer(a) for a in e.args]
            if e.args:
                dt = ts[0]
                if not (self._ptrlike(dt) or dt.kind in ("array", "unknown")):
                    self.err(f"{name}: tham số đầu phải là con trỏ/mảng, nhận "
                             f"'{self.tyname(dt)}'", e)
            return T.INT if name == "memcmp" else (ts[0] if ts else T.ptr_of(T.VOID))
        if name == "vol_read":
            if len(e.args) != 1:
                self.err("vol_read(ptr) cần đúng 1 tham số", e)
                return T.UNKNOWN
            pt = self.infer(e.args[0])
            if pt.kind == "ptr":
                return pt.elem
            if pt.kind == "unknown":
                return T.UNKNOWN
            self.err(f"vol_read cần một con trỏ '*T', nhận '{self.tyname(pt)}'", e)
        if name == "vol_write":
            if len(e.args) != 2:
                self.err("vol_write(ptr, val) cần đúng 2 tham số", e)
                return T.VOID
            pt = self.infer(e.args[0])
            vt = self.infer(e.args[1])
            if pt.kind == "ptr":
                if not self.assignable(pt.elem, vt):
                    self.err(
                        f"vol_write: giá trị kiểu '{self.tyname(vt)}' không gán được "
                        f"cho ô '{self.tyname(pt.elem)}'", e)
            elif pt.kind != "unknown":
                self.err(f"vol_write cần một con trỏ '*T', nhận '{self.tyname(pt)}'", e)
            return T.VOID
        if name in _OS_BIT_TO_INT:
            if len(e.args) != 1:
                self.err(f"{name}(x) cần đúng 1 tham số", e)
            if e.args:
                xt = self.infer(e.args[0])
                if not xt.is_integer() and xt.kind != "unknown":
                    self.err(f"{name}(x) cần số nguyên, nhận '{self.tyname(xt)}'", e)
            return T.INT
        if name in _OS_BIT_SAME:
            nargs = 1 if name == "bswap" else 2
            if len(e.args) != nargs:
                self.err(f"{name}(...) cần đúng {nargs} tham số", e)
            xt = self.infer(e.args[0]) if e.args else T.U64
            for a in e.args[1:]:
                self.infer(a)
            if not xt.is_integer() and xt.kind != "unknown":
                self.err(f"{name}: cần số nguyên, nhận '{self.tyname(xt)}'", e)
            return xt if xt.kind != "unknown" else T.U64
        if name in ("inb", "inw", "inl"):
            if len(e.args) != 1:
                self.err(f"{name}(port) cần đúng 1 tham số", e)
            if e.args:
                self.infer(e.args[0])
            return {"inb": T.U8, "inw": T.U16, "inl": T.U32}[name]
        if name in _OS_PORT_OUT:
            if len(e.args) != 2:
                self.err(f"{name}(port, val) cần đúng 2 tham số", e)
            for a in e.args:
                self.infer(a)
            return T.VOID
        if name == "static_assert":
            e.const_value = self._check_static_assert(e.args, e)
            return T.VOID

        # printf/panic/g_free và khác
        for a in e.args:
            self.infer(a)
        return T.VOID

    def _check_static_assert(self, args, node):
        """Kiểm tra static_assert(điều_kiện[, "thông điệp"]) dùng chung cho cả
        cấp toàn cục (A.StaticAssert) lẫn bên trong thân hàm."""
        if len(args) not in (1, 2) or (
                len(args) == 2 and not isinstance(args[1], A.StrLit)):
            self.err('static_assert(điều_kiện[, "thông điệp"]): cần một điều kiện '
                     "hằng và (tuỳ chọn) một chuỗi literal", node)
            return None
        self.infer(args[0])
        cv = self._fold_const_int(args[0])
        if cv is None and self._mentions_runtime_value(args[0]):
            self.err("static_assert cần một điều kiện HẰNG lúc biên dịch (literal, "
                     "const, sizeof/alignof, biến thể enum và phép toán giữa chúng) "
                     "— biểu thức này tham chiếu biến/lời gọi lúc chạy", node)
        elif cv is not None and cv == 0:
            msg = args[1].value if len(args) == 2 else "điều kiện sai"
            self.err(f"static_assert thất bại lúc biên dịch: {msg}", node)
        return cv
