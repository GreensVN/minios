"""G Language - Hạ mã print/println/format, assert_*/check_* và mở rộng định dạng."""

from .. import ast_nodes as A
from .. import ir as I
from .. import types as T
from .common import (
    IRGenError,
    _BinStr,
    _BoolStr,
    _Cast,
    _Center,
    _EnumName,
    _SlicePrint,
    _apply_flags,
    _spec_map,
)


class FormatMixin:
    # ---- lời gọi ----
    # Built-in in ấn/kiểm thử: giữ ở dạng intrinsic (backend tự bung).
    _PRINT_BUILTINS = {
        "print", "println", "eprint", "eprintln", "printf", "format", "dbg",
        "assert", "assert_eq", "assert_ne", "check_eq", "check_ne",
        "assert_lt", "assert_le", "assert_gt", "assert_ge",
        "check_lt", "check_le", "check_gt", "check_ge", "test_summary",
        "panic", "unreachable", "todo", "typeof", "swap", "static_assert",
    }

    def _gen_print(self, e, fname, ty):
        """Hạ print/println/eprint/eprintln thành lời gọi 'printf' TƯỜNG MINH.

        Chuỗi định dạng của G ('{}', '{:>8}', ...) được giải quyết thành chuỗi
        printf của C NGAY TẠI ĐÂY, kèm danh sách đối số đã ép kiểu. Nhờ vậy
        backend chỉ việc phát 'fprintf(stream, fmt, ...)' — không backend nào
        phải cài lại bộ định dạng của G.

        Việc dựng chuỗi định dạng dùng lại chính bộ của backend C (build_format)
        để hai đường KHÔNG trôi lệch — đó là logic đã được 225 ca test phủ."""
        stream = "stderr" if fname.startswith("e") else "stdout"
        newline = fname.endswith("ln")
        if not e.args:
            fmt = "\n" if newline else ""
            return self.emit_val("call", [I.const_str(fmt)], ty=T.VOID, node=e,
                                 hint="pr", callee="g_print_raw", stream=stream)
        first = e.args[0]
        if isinstance(first, A.StrLit):
            template, value_args = first.value, e.args[1:]
        else:
            template, value_args = "{}", e.args
        fmt, argexprs = self._resolve_format(template, value_args, newline)
        vals = [I.const_str(fmt)]
        for a in argexprs:
            vals.append(self._fmt_arg_value(a, e))
        return self.emit_val("call", vals, ty=T.VOID, node=e, hint="pr",
                             callee="printf", stream=stream, is_print=True)

    #: Số phần tử tối đa in ra cho mảng (khớp Codegen._PRINT_ARRAY_MAX).
    _PRINT_ARRAY_MAX = 8

    #: Intrinsic hệ điều hành hạ thẳng sang hàm/macro của runtime C.
    _OS_INTRINSICS = {
        "popcount", "clz", "ctz", "bswap", "rotl", "rotr",
        "halt", "cli", "sti", "pause", "breakpoint", "io_wait", "rdtsc",
        "inb", "outb", "inw", "outw", "inl", "outl",
        "read_cr0", "read_cr2", "read_cr3", "read_cr4",
        "write_cr0", "write_cr3", "write_cr4",
        "invlpg", "wbinvd", "rdmsr", "wrmsr",
    }

    _CMP_BUILTINS = {
        "assert_eq", "assert_ne", "assert_lt", "assert_le", "assert_gt",
        "assert_ge", "check_eq", "check_ne", "check_lt", "check_le",
        "check_gt", "check_ge",
    }
    _CMP_OPS = {"eq": "eq", "ne": "ne", "lt": "lt", "le": "le",
                "gt": "gt", "ge": "ge"}

    def _gen_cmp_builtin(self, e, fname, ty):
        """assert_*/check_* -> so sánh + rẽ nhánh + báo lỗi qua hàm runtime.

        Phần ĐỊNH DẠNG giá trị hai vế dùng chính bộ bung của print (đệ quy cho
        struct/enum/mảng), nên không cần hàm hỗ trợ riêng nào cho từng kiểu."""
        suffix = fname.rsplit("_", 1)[1]
        is_check = fname.startswith("check")
        a, b = e.args[0], e.args[1]
        gt = self.gtype(a)
        if gt.kind == "slice":
            raise IRGenError("so sánh slice trong assert_* chưa hạ được")
        va = self.gen_expr(a)
        vb = self.gen_expr(b)
        # điều kiện ĐẠT
        if gt.kind == "str" and suffix in ("eq", "ne"):
            same = self.emit_val("call", [va, vb], ty=T.BOOL, node=e,
                                 hint="se", callee="g_str_eq")
            ok = (same if suffix == "eq"
                  else self.emit_val("lnot", [same], ty=T.BOOL, node=e, hint="nn"))
        elif gt.kind == "struct" or (gt.kind == "enum" and gt.name in self.tagged_enums):
            same = self.emit_val("call", [va, vb], ty=T.BOOL, node=e,
                                 hint="se", callee=f"_g_eq_{gt.name}")
            ok = (same if suffix == "eq"
                  else self.emit_val("lnot", [same], ty=T.BOOL, node=e, hint="nn"))
        else:
            ok = self.emit_val(self._CMP_OPS[suffix], [va, vb], ty=T.BOOL,
                               node=e, hint="ac")
        # Lưu va/vb vào biến tạm nội bộ để _expand_value KHÔNG đánh giá lại a/b lần 2
        # (tránh gọi hàm có tác dụng phụ như iterator.next() hai lần trong assert_eq/check_eq).
        def _bind_once(expr, val, tag):
            if isinstance(expr, (A.IntLit, A.FloatLit, A.StrLit, A.CharLit, A.BoolLit, A.NullLit)):
                return expr
            t_gt = self.gtype(expr)
            slot = self.emit_val("alloca", [], ty=T.GType("ptr", elem=t_gt),
                                 node=e, hint=tag)
            if t_gt.kind == "array":
                self.emit("memcpy", [slot, val], node=e)
            else:
                self.emit("store", [slot, val], node=e)
            tmp_name = f"__g_{tag}_{slot.name}"
            self.scopes[-1][tmp_name] = (slot, t_gt)
            ref = A.Ident(tmp_name, e.line, e.col)
            ref.gtype = t_gt
            return ref

        a_ref = _bind_once(a, va, "cmpl")
        b_ref = _bind_once(b, vb, "cmpr")
        # chuỗi mô tả hai vế (dựng bằng chính bộ bung của print)
        lout, largs = [], []
        rout, rargs = [], []
        self._expand_value(gt, a_ref, lout, largs, 0)
        self._expand_value(gt, b_ref, rout, rargs, 0)
        name = (self.gen_expr(e.args[2]) if len(e.args) > 2
                else I.const_str(fname))
        fmt = ("".join(lout), "".join(rout))
        vals = [ok, name, I.const_str(fmt[0]), I.const_str(fmt[1])]
        vals += [self._fmt_arg_value(x, e) for x in largs]
        vals += [self._fmt_arg_value(x, e) for x in rargs]
        return self.emit_val(
            "intrinsic", vals, ty=T.BOOL if is_check else T.VOID, node=e,
            hint="cb", name=fname, is_check=is_check, line=e.line,
            nleft=len(largs), nright=len(rargs))

    def _fmt_arg_value(self, x, e):
        """Vật hoá một đối số của chuỗi định dạng (kể cả _BoolStr/_EnumName)."""
        if isinstance(x, _SlicePrint):
            v = self.gen_expr(x.node)
            return self.emit_val("intrinsic", [v], ty=T.STR, node=e,
                                 hint="sp", name="print_slice")
        if isinstance(x, _BinStr):
            v = self.gen_expr(x.node)
            # bits <= 0 = "bề rộng tối thiểu, bỏ số 0 dẫn đầu" ('{:b}');
            # '{:0Nb}' cố định N bit. SỐ ÂM in bù hai theo ĐÚNG bề rộng kiểu —
            # nếu không '-1 as i8' sẽ ra 64 bit thay vì 8.
            import re as _re
            m = _re.match(r"^[<>^]?0(\d+)$", x.flags or "")
            if m:
                bits = I.const_int(int(m.group(1)), T.I32)
            else:
                gt = x.gt
                signed = gt.signed if gt.kind == "int" else True
                if signed and gt.kind in ("int", "char", "enum"):
                    w = gt.bits if gt.kind == "int" else (
                        8 if gt.kind == "char" else 32)
                    neg = self.emit_val("lt", [v, I.const_int(0, gt)],
                                        ty=T.BOOL, node=e, hint="bg")
                    bits = self.emit_val(
                        "select", [neg, I.const_int(w, T.I32),
                                   I.const_int(0, T.I32)],
                        ty=T.I32, node=e, hint="bw")
                else:
                    bits = I.const_int(0, T.I32)
            return self.emit_val("call", [v, bits], ty=T.STR, node=e,
                                 hint="bn", callee="g_bin_str")
        if isinstance(x, _Center):
            import re as _re
            v = self.gen_expr(x.node)
            mw = _re.match(r"^[+ ]?#?0?(\d+)(\.\d+)?$", x.flags or "")
            width = int(mw.group(1)) if mw else 0
            spec, is_bool = T.printf_spec(x.gt)
            if is_bool:
                v = self.emit_val("select",
                                  [v, I.const_str("true"), I.const_str("false")],
                                  ty=T.STR, node=e, hint="bs")
                spec = "%s"
            inner = _apply_flags(spec, x.flags.replace(str(width), "", 1)) \
                if mw else spec
            one = self.emit_val("call", [I.const_str(inner), v], ty=T.STR,
                                node=e, hint="f1", callee="g_fmt1", variadic=True)
            return self.emit_val("call", [one, I.const_int(width, T.I32)],
                                 ty=T.STR, node=e, hint="ct", callee="g_center")
        if isinstance(x, _EnumName):
            return self.emit_val("call", [self.gen_expr(x.node)], ty=T.STR,
                                 node=e, hint="en",
                                 callee=f"_g_enum_{x.enum}_name")
        if isinstance(x, _BoolStr):
            c = self.gen_expr(x.node)
            return self.emit_val("select",
                                 [c, I.const_str("true"), I.const_str("false")],
                                 ty=T.STR, node=e, hint="bs")
        if isinstance(x, _Cast):
            v = self.gen_expr(x.node)
            return self.emit_val("cast", [v], ty=self.gtype(x.node), node=e,
                                 hint="fc", to_c=x.ctype)
        return self.gen_expr(x)

    def _expand_struct(self, gt, arg, out, args, depth=0):
        """Bung 'Tên { f: v, ... }' vào chuỗi định dạng (đệ quy)."""
        if depth > 4:
            raise IRGenError("struct lồng quá sâu để in")
        fields = self._struct_fields(gt.name)
        if fields is None:
            raise IRGenError(f"struct chưa biết: '{gt.name}'")
        if not fields:
            out.append(f"{gt.name} {{}}")
            return
        out.append(gt.name + " { ")
        for i, (fname, fty) in enumerate(fields):
            if i:
                out.append(", ")
            out.append(f"{fname}: ")
            fld = A.FieldAccess(arg, fname, getattr(arg, "line", 0),
                                getattr(arg, "col", 0))
            fld.gtype = fty
            self._expand_value(fty, fld, out, args, depth + 1)
        out.append(" }")

    def _expand_array(self, gt, arg, out, args, depth=0):
        """Bung '[v0, v1, ...]' (cắt bớt sau _PRINT_ARRAY_MAX phần tử)."""
        if depth > 4:
            raise IRGenError("mảng lồng quá sâu để in")
        n = gt.n
        shown = min(n, self._PRINT_ARRAY_MAX)
        out.append("[")
        for i in range(shown):
            if i:
                out.append(", ")
            idx = A.IntLit(str(i), getattr(arg, "line", 0),
                           getattr(arg, "col", 0))
            idx.gtype = T.I32
            el = A.Index(arg, idx, getattr(arg, "line", 0),
                         getattr(arg, "col", 0))
            el.gtype = gt.elem
            self._expand_value(gt.elem, el, out, args, depth + 1)
        if shown < n:
            out.append(f", ... ({n} phần tử)")
        out.append("]")

    def _expand_value(self, ty, node, out, args, depth):
        """Một giá trị bên trong struct/mảng đang được bung."""
        if ty.kind == "struct":
            self._expand_struct(ty, node, out, args, depth)
            return
        if ty.kind == "array" and isinstance(ty.n, int):
            self._expand_array(ty, node, out, args, depth)
            return
        if ty.kind == "enum":
            out.append("%s")
            args.append(_EnumName(node, ty.name))
            return
        if ty.kind == "slice":
            raise IRGenError("in slice lồng trong struct chưa hạ được")
        spec, is_bool = T.printf_spec(ty)
        if is_bool:
            out.append("%s")
            args.append(_BoolStr(node))
            return
        out.append(spec)
        args.append(node)

    def _struct_field_type(self, sname, fname):
        for st in self.mod.structs:
            if st.name == sname:
                for fn, ft in st.fields:
                    if fn == fname:
                        return ft
        return None

    def _struct_fields(self, name):
        for st in self.mod.structs:
            if st.name == name:
                return st.fields
        return None

    @staticmethod
    def _spec_for(key, gt, default):
        """Specifier printf cho placeholder có chữ kiểu, tôn trọng BỀ RỘNG thật
        của đối số (in i64 bằng '%d' sẽ đọc sai trên nhiều ABI)."""
        if key in ("d", "u", "x", "X", "o") and gt.kind in ("int", "char"):
            if gt.bits >= 64:
                return {"d": "%lld", "u": "%llu", "x": "%llx",
                        "X": "%llX", "o": "%llo"}[key]
            if key == "d" and not gt.signed:
                return "%u"
        return default

    def _resolve_format(self, template, value_args, newline):
        """(chuỗi_printf, [node_đối_số]) — phân tích placeholder của G.

        Chỉ xử lý tập placeholder mà IR biểu diễn được trực tiếp. Những dạng cần
        hàm hỗ trợ của backend C (căn giữa '^', '{b}' nhị phân, bung struct/mảng/
        slice) chưa hạ được ở đây -> báo IRGenError để backend c-ir nói RÕ là
        chưa hỗ trợ, thay vì sinh mã sai."""
        out = []
        args = []
        i = 0
        ai = 0
        n = len(template)
        while i < n:
            ch = template[i]
            if ch == "{" and i + 1 < n and template[i + 1] == "{":
                out.append("{"); i += 2; continue
            if ch == "}" and i + 1 < n and template[i + 1] == "}":
                out.append("}"); i += 2; continue
            if ch == "%":
                out.append("%%"); i += 1; continue
            if ch != "{":
                out.append(ch); i += 1; continue
            j = template.find("}", i)
            if j == -1:
                out.append("{"); i += 1; continue
            key = template[i + 1:j]
            if ai >= len(value_args):
                raise IRGenError("thiếu đối số cho placeholder")
            arg = value_args[ai]
            ai += 1
            i = j + 1
            gt = self.gtype(arg)
            # Placeholder có CHỮ KIỂU tường minh ('{d}', '{s}', '{f}', '{x}'...)
            # ánh xạ thẳng sang specifier printf. Chỉ nhận các dạng KHÔNG cần
            # hàm hỗ trợ của backend C.
            # Bảng specifier LẤY TỪ backend C (nguồn chân lý duy nhất) — nó đã
            # xử lý đúng các biến thể 'll' cho 64-bit và kiểu ép kèm theo.
            simple = _spec_map()
            # '{key:flags}' — tách cờ, rồi áp vào specifier bằng CHÍNH bộ của
            # backend C (_apply_fmt_flags) để hai đường không trôi lệch.
            kbase, sep, flags = key.partition(":")
            if sep and kbase in ("", "v") and flags and flags[-1] in simple:
                kbase, flags = flags[-1], flags[:-1]
            # '{b}' phụ thuộc KIỂU: bool -> "true"/"false"; số nguyên -> nhị
            # phân (giống backend C). '{:08b}' luôn là nhị phân.
            if kbase == "b" and gt.kind == "bool":
                out.append(_apply_flags("%s", flags) if flags else "%s")
                args.append(_BoolStr(arg))
                continue
            # '{b}' / '{:08b}' — chuỗi NHỊ PHÂN qua hàm runtime g_bin_str.
            if kbase == "b" or (flags and flags.endswith("b")):
                bflags = flags[:-1] if flags.endswith("b") else flags
                out.append(_apply_flags("%s", bflags) if bflags else "%s")
                args.append(_BinStr(arg, gt, bflags))
                continue
            if flags and flags[0] == "^":
                # CĂN GIỮA: printf không có — kết xuất giá trị ra chuỗi rồi đệm
                # hai bên bằng g_center (giống backend C).
                out.append("%s")
                args.append(_Center(arg, gt, flags[1:], kbase))
                continue
            if kbase in simple:
                spec, cast = simple[kbase]
                if cast:
                    arg = _Cast(arg, cast)
            elif kbase in ("", "v"):
                if gt.kind == "enum":
                    # In TÊN biến thể ('Red'), không phải số. Hạ thành lời gọi
                    # hàm tra tên do backend phát cho mỗi enum.
                    out.append(_apply_flags("%s", flags) if flags else "%s")
                    args.append(_EnumName(arg, gt.name))
                    continue
                if gt.kind == "struct" and not flags:
                    # Bung struct thành 'Tên { f: v, ... }' NGAY TRONG chuỗi
                    # định dạng: mỗi trường thành một placeholder riêng. Nhờ vậy
                    # backend không cần biết gì về struct.
                    self._expand_struct(gt, arg, out, args)
                    continue
                if gt.kind == "array" and isinstance(gt.n, int) and not flags:
                    self._expand_array(gt, arg, out, args)
                    continue
                if gt.kind == "slice" and not flags:
                    # Độ dài chỉ biết LÚC CHẠY nên không bung thành chuỗi định
                    # dạng tĩnh được: gọi hàm in do backend phát cho mỗi kiểu
                    # phần tử (giống backend C).
                    out.append("%s")
                    args.append(_SlicePrint(arg, gt))
                    continue
                if gt.kind in ("struct", "array", "slice"):
                    raise IRGenError(
                        f"in giá trị kiểu '{gt}' chưa hạ được sang IR")
                spec, is_bool = T.printf_spec(gt)
                if is_bool:
                    out.append(_apply_flags("%s", flags) if flags else "%s")
                    args.append(_BoolStr(arg))
                    continue
            else:
                raise IRGenError(
                    f"placeholder '{{{key}}}' chưa hạ được sang IR")
            if flags:
                spec = _apply_flags(spec, flags)
            out.append(spec)
            args.append(arg)
            continue
            if key not in ("", "v"):
                raise IRGenError(
                    f"placeholder '{{{key}}}' chưa hạ được sang IR")
            if gt.kind in ("struct", "array", "slice", "enum"):
                raise IRGenError(
                    f"in giá trị kiểu '{gt}' chưa hạ được sang IR")
            spec, is_bool = T.printf_spec(gt)
            if is_bool:
                # bool -> in "true"/"false" bằng một biểu thức chọn, giống
                # backend C. Không cần hàm hỗ trợ nào.
                out.append("%s")
                args.append(_BoolStr(arg))
                continue
            out.append(spec)
            args.append(arg)
        if ai < len(value_args):
            raise IRGenError("thừa đối số so với placeholder")
        if newline:
            out.append("\n")
        return "".join(out), args
