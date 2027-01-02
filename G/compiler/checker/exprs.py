"""Suy luận kiểu biểu thức lõi (literal, slice, index, field, struct literal, try)."""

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


class ExprsMixin:
    # ---------- suy luận kiểu biểu thức ----------
    def infer(self, e) -> T.GType:
        t = self._infer(e)
        try:
            e.gtype = t
        except Exception:
            pass
        return t


    def _check_array_lit_shape(self, value_node, target: T.GType, ctx_node):
        """Mảng literal KHÔNG được nhiều phần tử hơn cỡ mảng tĩnh đã khai báo.
        C chỉ cảnh báo 'excess elements' rồi cắt bớt âm thầm (mất dữ liệu) — bắt
        sớm thành lỗi G rõ ràng. Ít phần tử hơn vẫn HỢP LỆ (đệm 0, kiểu Go/C).
        Kiểm đệ quy cho mảng nhiều chiều. Chỉ áp khi cả hai bên là mảng/literal."""
        if not isinstance(value_node, A.ArrayLit) or target is None:
            return
        if target.kind != "array" or target.n in (None, "dyn"):
            return
        n = len(value_node.elements)
        if n > target.n:
            self.err(
                f"mảng literal có {n} phần tử nhưng kiểu '{self.tyname(target)}' "
                f"chỉ chứa {target.n} (thừa {n - target.n} phần tử sẽ bị cắt)",
                ctx_node)
        # Đệ quy vào từng phần tử nếu phần tử lại là mảng (nhiều chiều).
        if target.elem is not None and target.elem.kind == "array":
            for el in value_node.elements:
                self._check_array_lit_shape(el, target.elem, ctx_node)


    def _check_defer_escape(self, st):
        """Câu lệnh trong 'defer' KHÔNG được chuyển điều khiển ra ngoài defer
        (return, hoặc break/continue nhắm tới vòng lặp bao ngoài). Những thứ này
        vô nghĩa về ngữ nghĩa VÀ làm trình sinh mã đệ quy vô hạn (xả-defer khi
        return lại kích hoạt xả-defer). break/continue cho một vòng lặp NẰM TRONG
        defer thì hợp lệ."""
        kw = self._defer_escape_kw(st, in_loop=False)
        if kw is not None:
            self.err(
                f"không thể dùng '{kw}' trong 'defer' — câu lệnh defer chỉ chạy khi "
                f"rời phạm vi (thường là dọn dẹp); chuyển điều khiển ('{kw}') ra "
                f"ngoài là không hợp lệ", self._stmt_pos(st.stmt))

    def _defer_escape_kw(self, st, in_loop):
        if isinstance(st, A.Return):
            return "return"
        if isinstance(st, A.Break):
            return None if in_loop else "break"
        if isinstance(st, A.Continue):
            return None if in_loop else "continue"
        if isinstance(st, A.Defer):
            return self._defer_escape_kw(st.stmt, in_loop)
        if isinstance(st, A.Block):
            return self._first_escape(st.body, in_loop)
        if isinstance(st, A.If):
            return (self._first_escape(st.then, in_loop)
                    or self._first_escape(st.els or [], in_loop))
        if isinstance(st, (A.While, A.Loop, A.For, A.ForEach)):
            # vòng lặp bên trong defer: break/continue của NÓ là hợp lệ, nhưng
            # 'return' vẫn thoát khỏi hàm -> vẫn cấm.
            return self._first_escape(getattr(st, "body", []), in_loop=True)
        if isinstance(st, A.Match):
            for _, _, b in st.arms:
                r = self._first_escape(b, in_loop)
                if r:
                    return r
        return None

    def _first_escape(self, body, in_loop):
        for s in body:
            r = self._defer_escape_kw(s, in_loop)
            if r:
                return r
        return None

    def _infer(self, e) -> T.GType:
        if isinstance(e, A.IntLit):
            # Mọi literal phải biểu diễn được trong 64-bit (i64 hoặc u64).
            try:
                v = int(e.value, 0)
            except ValueError:
                v = 0
            if v > (1 << 64) - 1:
                self.err(
                    f"số nguyên {e.value} quá lớn (vượt 64-bit; tối đa u64 = "
                    f"{(1 << 64) - 1})", e)
            # Suy luận BỀ RỘNG theo giá trị (như C/Rust): literal vừa i32 -> int;
            # vượt i32 nhưng vừa i64 -> i64; chỉ vừa u64 -> u64. Nhờ vậy
            # '5000000000' hay '0xFFFFFFFFFF' in/đánh giá đúng 64-bit thay vì bị
            # cắt cụt về i32. (Gán literal lớn vào kiểu nhỏ vẫn bị _check_int_range
            # bắt riêng — đây chỉ là kiểu khi KHÔNG có chú thích.)
            if v <= (1 << 31) - 1:
                return T.INT
            if v <= (1 << 63) - 1:
                return T.I64
            return T.U64
        if isinstance(e, A.FloatLit):
            return T.F64
        if isinstance(e, A.StrLit):
            return T.STR
        if isinstance(e, A.CharLit):
            return T.CHAR
        if isinstance(e, A.BoolLit):
            return T.BOOL
        if isinstance(e, A.NullLit):
            return T.NULL
        if isinstance(e, A.Ident):
            return self.infer_ident(e)
        if isinstance(e, A.Binary):
            return self.infer_binary(e)
        if isinstance(e, A.Unary):
            return self.infer_unary(e)
        if isinstance(e, A.Ternary):
            self._check_cond(e.cond, "?:")
            a = self.infer(e.then)
            b = self.infer(e.els)
            # MẢNG theo giá trị không thể là kết quả của '?:' / 'if' biểu thức: C
            # cho hai nhánh phân rã thành con trỏ, nên 'let b = a' sau đó CHIA SẺ
            # bộ nhớ thay vì sao chép (và với mảng literal thì trỏ vào giá trị tạm
            # đã hết hạn). Cùng lý do với việc cấm hàm trả về mảng theo giá trị.
            if self._is_static_array(a) or self._is_static_array(b):
                self.err(
                    "biểu thức điều kiện không thể cho một MẢNG theo giá trị "
                    f"('{self.tyname(a if self._is_static_array(a) else b)}') — C "
                    "sẽ phân rã thành con trỏ và mất ngữ nghĩa sao chép; hãy khai "
                    "báo mảng rồi gán trong 'if' dạng câu lệnh, hoặc bọc mảng "
                    "trong struct", e)
                return T.UNKNOWN
            if a.is_numeric() and b.is_numeric():
                return T.common_numeric(a, b)
            return a if a.kind != "unknown" else b
        if isinstance(e, A.MatchExpr):
            return self.infer_match_expr(e)
        if isinstance(e, A.Call):
            return self.infer_call(e)
        if isinstance(e, A.Index):
            return self.infer_index(e)
        if isinstance(e, A.TryExpr):
            return self.infer_try(e)
        if isinstance(e, A.Lambda):
            return self.infer_lambda(e)
        if isinstance(e, A.Slice):
            return self.infer_slice(e)
        if isinstance(e, A.FieldAccess):
            return self.infer_field(e)
        if isinstance(e, A.Cast):
            src = self.infer(e.expr)
            rt = self.resolve(e.type)
            # 'as' chỉ ép được sang/từ kiểu VÔ HƯỚNG hoặc CON TRỎ. Ép sang mảng
            # hoặc struct là vô nghĩa và sinh C không hợp lệ ('(int[3])x' / '(P)x').
            # Mảng nguồn được CHO PHÉP (tự phân rã thành con trỏ: 'arr as *int').
            ok_target = ("int", "float", "char", "bool", "ptr", "str", "null",
                         "enum", "func", "unknown")
            if rt.kind not in ok_target:
                self.err(
                    f"không thể ép kiểu ('as') sang '{self.tyname(rt)}' — chỉ ép "
                    f"được sang kiểu vô hướng (số/bool/char), con trỏ, enum hoặc "
                    f"con trỏ hàm", e)
            if (src.kind in ("struct", "void")
                    or (src.kind == "enum" and src.name in self.tagged_enums)):
                self.err(
                    f"không thể ép kiểu ('as') một giá trị kiểu '{self.tyname(src)}'",
                    e)
            if rt.kind == "enum" and rt.name in self.tagged_enums:
                self.err(
                    f"không thể ép kiểu ('as') sang tagged enum '{self.tyname(rt)}'",
                    e)
            # Số thực <-> con trỏ: C không cho phép ('(int*)1.5' là lỗi cú pháp C).
            if (src.kind == "float" and rt.kind in ("ptr", "func", "str")) or \
                    (rt.kind == "float" and src.kind in ("ptr", "func", "str", "null")):
                self.err(
                    f"không thể ép kiểu ('as') giữa số thực '{self.tyname(src if src.kind == 'float' else rt)}' "
                    f"và con trỏ/chuỗi — ép qua số nguyên trước (vd 'p as usize as f64')", e)
            # Số -> bool qua 'as': C cho '(bool)5' = true nhưng ý đồ thường mơ hồ;
            # G yêu cầu viết rõ 'x != 0'.
            if rt.kind == "bool" and src.kind in ("int", "float", "char", "ptr", "str", "func"):
                self.err(
                    f"không thể ép '{self.tyname(src)}' sang 'bool' bằng 'as' — viết rõ "
                    f"'x != 0' (số) hoặc 'p != null' (con trỏ)", e)
            # Chuỗi literal/str -> số nguyên: gần như luôn nhầm với parse_int.
            if src.kind == "str" and rt.kind in ("int", "float", "char"):
                self.err(
                    f"không thể ép chuỗi 'str' sang '{self.tyname(rt)}' bằng 'as' — "
                    f"dùng parse_int/parse_float (std) hoặc 'as usize' nếu muốn địa chỉ", e)
            return rt
        if isinstance(e, A.SizeOf):
            # Fold chiều mảng tượng trưng/biểu thức khi base là KIỂU thật (kể cả
            # kiểu hàm) — để 'sizeof([CAP+1]int)' thành hằng số biên dịch. Còn
            # 'sizeof(biến)' (name là tên biến) thì để codegen tự lo.
            if getattr(e.type, "is_fn", False) or e.type.name in self.type_names:
                self.resolve(e.type)
            return T.USIZE
        if isinstance(e, A.SizeOfExpr):
            self.infer(e.expr)
            return T.USIZE
        if isinstance(e, A.ArrayLit):
            # '[v; N]': nhân bản phần tử thành N bản ngay tại đây, sau đó mọi
            # bước sau (suy kiểu, sinh mã, len()) dùng chung đường mảng literal.
            if getattr(e, "repeat", None) is not None:
                n = self._fold_const_int(e.repeat)
                if n is None:
                    self.err("số phần tử của '[v; N]' phải là HẰNG số nguyên biết "
                             "lúc biên dịch (cỡ mảng tĩnh) — dùng g_alloc cho cỡ "
                             "động", e)
                    n = 1
                elif n <= 0:
                    self.err(f"số phần tử của '[v; N]' phải > 0, nhận {n}", e)
                    n = 1
                elif n > 65536:
                    self.err(f"'[v; {n}]' quá lớn để trải thành mảng tĩnh "
                             f"(tối đa 65536) — dùng g_alloc + vòng lặp", e)
                    n = 1
                e.elements = e.elements * n
                e.repeat = None
            if not e.elements:
                self.err("mảng literal rỗng '[]' không suy luận được kiểu/cỡ — khai "
                         "báo kiểu tường minh và điền phần tử (vd 'let a: [4]int = "
                         "[0, 0, 0, 0]') hoặc dùng g_alloc cho mảng động", e)
                return T.array_of(T.INT, 0)
            elem = self.infer(e.elements[0])
            for i, el in enumerate(e.elements[1:], start=2):
                et = self.infer(el)
                # Mọi phần tử phải CÙNG kiểu (số với số thì được — C thăng cấp;
                # mảng lồng so theo phần tử). '[1, "x"]' từng lọt xuống C.
                if elem.kind == "unknown" or et.kind == "unknown":
                    continue
                if not (self.assignable(elem, et) or self.assignable(et, elem)):
                    self.err(
                        f"mảng literal có phần tử không cùng kiểu: phần tử 1 là "
                        f"'{self.tyname(elem)}' nhưng phần tử {i} là "
                        f"'{self.tyname(et)}'", el)
                # Kiểu chung cho số: 'int' + 'f64' -> mảng f64; 'int' + 'i64' -> i64.
                if elem.is_numeric() and et.is_numeric() and elem.kind != "char" \
                        and et.kind != "char":
                    elem = T.common_numeric(elem, et)
            exp = getattr(e, "expected", None)
            if elem.kind == "null" and exp is not None and exp.kind == "array" \
                    and exp.elem is not None and self._ptrlike(exp.elem):
                elem = exp.elem
            if elem.kind in ("null", "void"):
                self.err(
                    "không suy luận được kiểu phần tử của mảng literal "
                    f"('{self.tyname(elem)}') — khai báo kiểu tường minh, vd "
                    "'let a: [2]*int = [null, null]'", e)
            return T.array_of(elem, len(e.elements))
        if isinstance(e, A.StructLit):
            return self.infer_struct_lit(e)
        return T.UNKNOWN

    def _array_is_mutable(self, e) -> bool:
        """Mảng gốc của biểu thức này có khả biến không? Quyết định slice tạo ra
        là 'mut slice<T>' hay slice chỉ đọc — không thể mượn quyền ghi từ một
        mảng 'let'."""
        node = e
        while True:
            if isinstance(node, A.Ident):
                info = self.lookup(node.name)
                if info is not None:
                    return bool(info[1])
                g = self.globals.get(node.name)
                return bool(g[1]) if g else False
            if isinstance(node, (A.FieldAccess, A.Index)):
                bt = getattr(node.base, "gtype", None)
                if bt is not None and bt.kind == "ptr":
                    return True          # qua con trỏ: luôn ghi được
                node = node.base
                continue
            if isinstance(node, A.Unary) and node.op == "*":
                return True
            return False

    #: Tên trường mà 'try' mong đợi trên một kiểu Result.
    _RESULT_FIELDS = ("ok", "val", "err")

    def infer_try(self, e):
        """'expr try' — lan truyền lỗi/None cho:
        (1) tagged enum Result-like (có biến thể Ok(T) và Err(E));
        (2) tagged enum Option-like (có biến thể Some(T) và None);
        (3) struct Result-like cũ (có các trường ok, val, err)."""
        vt = self.infer(e.expr)
        if vt.kind == "unknown":
            return T.UNKNOWN
        rt = self.cur_ret

        # (1) Tagged enum Result<T, E>
        if vt.kind == "enum" and self._is_enum_result_like(vt.name):
            ok_t = self.enum_payloads[vt.name]["Ok"][0]
            ferr = self.enum_payloads[vt.name]["Err"][0]
            if rt is None or rt.kind != "enum" or not self._is_enum_result_like(rt.name):
                self.err(
                    f"'try' trên Result chỉ dùng được trong hàm TRẢ VỀ Result — "
                    f"hàm '{self.cur_fn}' trả về "
                    f"'{self.tyname(rt) if rt else 'void'}'", e)
                return ok_t
            rerr = self.enum_payloads[rt.name]["Err"][0]
            if not self._same_elem(ferr, rerr):
                self.err(
                    f"'try': kiểu lỗi '{self.tyname(ferr)}' không khớp kiểu lỗi "
                    f"'{self.tyname(rerr)}' của hàm '{self.cur_fn}'", e)
            e.try_kind = "enum_result"
            e.ret_enum = rt.name
            return ok_t

        # (2) Tagged enum Option<T>
        if vt.kind == "enum" and self._is_enum_option_like(vt.name):
            some_t = self.enum_payloads[vt.name]["Some"][0]
            if rt is None or rt.kind != "enum" or not self._is_enum_option_like(rt.name):
                self.err(
                    f"'try' trên Option chỉ dùng được trong hàm TRẢ VỀ Option — "
                    f"hàm '{self.cur_fn}' trả về "
                    f"'{self.tyname(rt) if rt else 'void'}'", e)
                return some_t
            e.try_kind = "enum_option"
            e.ret_enum = rt.name
            return some_t

        # (3) Struct Result cũ (tương thích ngược)
        if vt.kind == "struct" and self._is_result_like(vt.name):
            if rt is None or rt.kind != "struct" or not self._is_result_like(rt.name):
                self.err(
                    f"'try' chỉ dùng được trong hàm TRẢ VỀ Result — hàm "
                    f"'{self.cur_fn}' trả về "
                    f"'{self.tyname(rt) if rt else 'void'}'", e)
                return self.structs[vt.name]["val"]
            ferr = self.structs[vt.name]["err"]
            rerr = self.structs[rt.name]["err"]
            if not self._same_elem(ferr, rerr):
                self.err(
                    f"'try': kiểu lỗi '{self.tyname(ferr)}' không khớp kiểu lỗi "
                    f"'{self.tyname(rerr)}' của hàm '{self.cur_fn}'", e)
            e.try_kind = "struct"
            e.ret_struct = rt.name
            return self.structs[vt.name]["val"]

        self.err(
            f"'try' cần giá trị kiểu Result<T, E>, Option<T> hoặc struct Result "
            f"(có 'ok', 'val', 'err'), nhận '{self.tyname(vt)}'", e)
        return T.UNKNOWN

    def _is_result_like(self, sname) -> bool:
        f = self.structs.get(sname)
        return bool(f) and all(k in f for k in self._RESULT_FIELDS)

    def _is_enum_result_like(self, ename) -> bool:
        if ename not in self.tagged_enums:
            return False
        pl = self.enum_payloads.get(ename, {})
        return len(pl.get("Ok", ())) == 1 and len(pl.get("Err", ())) == 1

    def _is_enum_option_like(self, ename) -> bool:
        if ename not in self.tagged_enums:
            return False
        vs = self.enums.get(ename, {})
        pl = self.enum_payloads.get(ename, {})
        return ("None" in vs and not pl.get("None")
                and len(pl.get("Some", ())) == 1)

    def infer_slice(self, e: A.Slice):
        """'s[lo..hi]' — lát cắt CHUỖI, trả về chuỗi mới (heap, kẹp biên lúc
        chạy). Mảng chưa hỗ trợ: G không có kiểu slice mang theo độ dài."""
        bt = self.infer(e.base)
        for part in (e.lo, e.hi):
            if part is None:
                continue
            pt = self.infer(part)
            if not pt.is_integer() and pt.kind != "unknown":
                self.err(f"cận của lát cắt phải là số nguyên, nhận "
                         f"'{self.tyname(pt)}'", e)
        if bt.kind == "slice":
            # Cắt lát một slice -> slice cùng kiểu phần tử (giữ tính khả biến).
            return bt
        if self._is_static_array(bt):
            # 'a[lo..hi]' trên MẢNG TĨNH -> slice<T>. Đây là cách chính để tạo
            # slice từ mảng khi chỉ cần một phần.
            return T.slice_of(bt.elem, mutable=self._array_is_mutable(e.base))
        if bt.kind == "ptr" and bt.elem and bt.elem.kind not in ("char", "void"):
            # Cắt lát con trỏ thô '*T[lo..hi]' -> mut slice<T> (cần cận trên tường minh).
            if e.hi is None:
                self.err("cắt lát con trỏ '*T[lo..hi]' cần chỉ rõ cận trên 'hi'", e)
                return T.UNKNOWN
            return T.slice_of(bt.elem, mutable=True)
        if bt.kind == "str" or (bt.kind == "ptr" and bt.elem
                                and bt.elem.kind == "char"):
            if self.freestanding:
                self.err("lát cắt chuỗi 's[a..b]' cấp phát chuỗi mới trên heap "
                         "nên không dùng được ở chế độ '--freestanding'", e)
                return T.UNKNOWN
            return T.STR
        self.err(f"không thể cắt lát giá trị kiểu '{self.tyname(bt)}' "
                 f"(chỉ áp dụng cho chuỗi)", e)
        return T.UNKNOWN

    def infer_ident(self, e: A.Ident):
        info = self.lookup(e.name)
        if info is not None:
            e.c_name = info[2]
            return info[0]
        if e.name in self.enum_of_variant:
            en = self.enum_of_variant[e.name]
            ptypes = self.enum_payloads.get(en, {}).get(e.name)
            if ptypes:
                self.err(
                    f"biến thể '{e.name}' của enum '{en}' cần {len(ptypes)} đối số "
                    f"payload: '{e.name}(...)'", e)
                return T.UNKNOWN
            e.is_enum_variant = True
            return T.GType("enum", name=en)
        if e.name in self.funcs:
            fdef = self.func_defs.get(e.name)
            # Hàm extern (libc/asm) giữ NGUYÊN tên C; hàm G thường được làm sạch
            # (tránh trùng từ khoá C như 'switch', 'default'...).
            e.c_name = e.name if (fdef is not None and fdef.is_extern) \
                else self.safe_c_name(e.name)
            return self.funcs[e.name]
        if e.name in BUILTINS:
            return T.UNKNOWN
        if e.name in T.PRIMITIVES or e.name in self.structs or e.name in self.enums:
            return T.UNKNOWN  # tên kiểu dùng làm giá trị (vd trong g_alloc)
        cands = set()
        for s in self.scopes:
            cands |= set(s.keys())
        cands |= set(self.globals) | set(self.funcs)
        cands |= set(self.enum_of_variant) | BUILTINS
        if e.name in getattr(self, "_enclosing_locals", ()):
            self.err(
                f"lambda không hỗ trợ bắt biến cục bộ '{e.name}' — "
                f"lambda trong G là con trỏ hàm fn(...) không cấp phát heap; "
                f"hãy truyền '{e.name}' qua tham số hoặc dùng biến/hằng toàn cục",
                e,
            )
        sug = suggest(e.name, cands)
        msg = f"định danh chưa khai báo: '{e.name}'"
        if sug:
            msg += f" — có phải '{sug}'?"
        self.err(msg, e)



    def infer_index(self, e: A.Index):
        bt = self.infer(e.base)
        it = self.infer(e.index)
        if not it.is_integer() and it.kind != "unknown":
            self.err(f"chỉ số mảng phải là số nguyên, nhận '{self.tyname(it)}'", e)
        if bt.kind == "slice":
            return bt.elem
        if bt.kind in ("array", "ptr"):
            # Chỉ số HẰNG trên mảng TĨNH: bắt vượt biên ngay lúc biên dịch (C chỉ
            # cảnh báo rồi đọc/ghi bộ nhớ lân cận — UB âm thầm).
            if bt.kind == "array" and isinstance(bt.n, int):
                iv = self._fold_const_int(e.index)
                if iv is not None and (iv < 0 or iv >= bt.n):
                    self.err(
                        f"chỉ số {iv} vượt biên mảng '{self.tyname(bt)}' "
                        f"(hợp lệ: 0..{bt.n - 1})", e)
            return bt.elem
        if bt.kind == "str":
            # Chuỗi LITERAL + chỉ số hằng: kiểm biên ngay (kể cả '\0' cuối).
            if isinstance(e.base, A.StrLit):
                iv = self._fold_const_int(e.index)
                n = len(e.base.value.encode("utf-8"))
                if iv is not None and (iv < 0 or iv > n):
                    self.err(f"chỉ số {iv} vượt biên chuỗi literal dài {n} "
                             f"(hợp lệ: 0..{n}, {n} là ký tự kết thúc '\\0')", e)
            return T.CHAR
        if bt.kind == "unknown":
            return T.UNKNOWN
        self.err(f"không thể lập chỉ số trên '{self.tyname(bt)}' "
                 f"(chỉ mảng, con trỏ hoặc chuỗi)", e)

    def _type_name_ident(self, e) -> str | None:
        """'e' là một Ident trỏ tới TÊN KIỂU (struct/enum) không bị biến che? Trả
        tên kiểu, ngược lại None. Dùng cho 'Enum.Variant' và 'Type.static_fn()'."""
        if isinstance(e, A.Ident) and self.lookup(e.name) is None \
                and e.name not in self.funcs:
            if e.name in self.enums or e.name in self.structs:
                return e.name
        return None

    def _resolve_type_path_base(self, e: A.FieldAccess) -> str | None:
        """Phân giải gốc của đường dẫn kiểu: 'Color::Red', 'Option<i32>::Some', 'Pair<i32, str>::new'."""
        bta = getattr(e, "base_type_args", None)
        if bta is not None and isinstance(e.base, A.Ident):
            bn = e.base.name
            if bn in self.generic_enums:
                return self._instantiate_enum(bn, e, bta)
            if bn in self.generic_structs:
                return self._instantiate_struct(bn, e, bta)
            self.err(f"'{bn}' không phải struct/enum generic", e)
            return None
        if (isinstance(e.base, A.Ident) and self.lookup(e.base.name) is None
                and e.base.name not in self.funcs):
            if e.base.name in self.generic_enums:
                tmpl = self.generic_enums[e.base.name]
                self.err(
                    f"'{e.base.name}' là enum generic — cần đối số kiểu, vd "
                    f"'{e.base.name}<{', '.join(tmpl.type_params)}>::{e.field}'", e)
                return None
            if e.base.name in self.generic_structs:
                tmpl = self.generic_structs[e.base.name]
                self.err(
                    f"'{e.base.name}' là struct generic — cần đối số kiểu, vd "
                    f"'{e.base.name}<{', '.join(tmpl.type_params)}>::{e.field}'", e)
                return None
        return self._type_name_ident(e.base)

    def infer_field(self, e: A.FieldAccess):
        # 'Enum.Variant' / 'Option<i32>::None' — truy cập biến thể có tên đầy đủ.
        tn = self._resolve_type_path_base(e)
        # 'a::b' chỉ dành cho đường dẫn KIỂU; trên một giá trị phải dùng '.'.
        if getattr(e, "via_path", False) and tn is None:
            base = e.base.name if isinstance(e.base, A.Ident) else "biểu thức"
            self.err(f"'{base}::{e.field}': '::' chỉ dùng sau tên một KIỂU "
                     f"(struct/enum) — với một giá trị hãy dùng "
                     f"'{base}.{e.field}'", e)
            return T.UNKNOWN
        if tn is not None and tn in self.enums:
            if e.field in self.enums[tn]:
                ptypes = self.enum_payloads.get(tn, {}).get(e.field)
                if ptypes:
                    self.err(
                        f"biến thể '{tn}::{e.field}' cần {len(ptypes)} đối số "
                        f"payload: '{tn}::{e.field}(...)'", e)
                    return T.UNKNOWN
                e.enum_variant = (tn, e.field)
                return T.GType("enum", name=tn)
            if tn in self.methods and e.field in self.methods[tn]:
                return T.UNKNOWN  # method tĩnh dùng như giá trị
            sug = suggest(e.field, set(self.enums[tn]))
            msg = f"enum '{tn}' không có biến thể '{e.field}'"
            if sug:
                msg += f" — có phải '{sug}'?"
            self.err(msg, e)
        if tn is not None and tn in self.structs:
            if tn in self.methods and e.field in self.methods[tn]:
                return T.UNKNOWN
            self.err(f"'{tn}.{e.field}': struct '{tn}' không có method tĩnh "
                     f"'{e.field}' (truy cập trường cần một GIÁ TRỊ struct)", e)
        bt = self.infer(e.base)
        self._check_null_deref(e.base, f".{e.field}")
        sname = None
        if bt.kind == "struct":
            sname = bt.name
        elif bt.kind == "ptr" and bt.elem and bt.elem.kind == "struct":
            sname = bt.elem.name
        # Method trên ENUM: 'c.name' với c: Color (hoặc *Color).
        ename = None
        if bt.kind == "enum":
            ename = bt.name
        elif bt.kind == "ptr" and bt.elem and bt.elem.kind == "enum":
            ename = bt.elem.name
        if ename and ename in self.methods and e.field in self.methods[ename]:
            return T.UNKNOWN
        if sname and sname in self.structs:
            if e.field in self.structs[sname]:
                return self.structs[sname][e.field]
            if sname in self.methods and e.field in self.methods[sname]:
                return T.UNKNOWN  # method dùng như giá trị — để infer_call xử lý
            sug = suggest(e.field, set(self.structs[sname]) |
                          set(self.methods.get(sname, {})))
            msg = f"struct '{sname}' không có trường '{e.field}'"
            if sug:
                msg += f" — có phải '{sug}'?"
            self.err(msg, e)
        # Truy cập trường/method '.x' trên giá trị KHÔNG phải struct (int, mảng,
        # con trỏ tới phi-struct...) là vô nghĩa — C sẽ báo 'request for member in
        # something not a structure'. Bắt sớm thành lỗi G rõ ràng. 'unknown' giữ
        # nguyên để không báo nhầm khi kiểu chưa phân giải được.
        if bt.kind != "unknown":
            self.err(
                f"không thể truy cập trường/method '.{e.field}' trên giá trị kiểu "
                f"'{self.tyname(bt)}' (chỉ struct hoặc con trỏ tới struct mới có "
                f"trường)", e)
        return T.UNKNOWN

    # Method dựng sẵn trên 'str': tên -> (hàm runtime, kiểu tham số phụ, kiểu trả về,
    # có cấp phát heap không). Receiver là tham số đầu tiên của hàm runtime.
    # 'heap=True' -> kết quả là chuỗi MỚI, người dùng phải g_free.
    _STR_METHODS = {
        "len":         ("g_str_len_i",     [],            "usize", False),
        "is_empty":    ("g_str_is_empty",  [],            "bool",  False),
        "eq":          ("g_str_eq",        ["str"],       "bool",  False),
        "contains":    ("g_str_contains",  ["str"],       "bool",  False),
        "starts_with": ("g_str_starts_with", ["str"],     "bool",  False),
        "ends_with":   ("g_str_ends_with", ["str"],       "bool",  False),
        "index_of":    ("g_str_index_i",   ["str"],       "int",   False),
        "count":       ("g_str_count_i",   ["char"],      "int",   False),
        "at":          ("g_str_at",        ["int"],       "char",  False),
        "upper":       ("g_str_upper",     [],            "str",   True),
        "lower":       ("g_str_lower",     [],            "str",   True),
        "trim":        ("g_str_trim",      [],            "str",   True),
        "rev":         ("g_str_rev",       [],            "str",   True),
        "concat":      ("g_str_concat",    ["str"],       "str",   True),
        "repeat":      ("g_str_repeat_i",  ["int"],       "str",   True),
        "sub":         ("g_substr_i",      ["int", "int"], "str",  True),
        "to_int":      ("g_parse_int",     [],            "i64",   False),
        "to_float":    ("g_parse_float",   [],            "f64",   False),
    }

    def _check_str_method(self, e: A.Call, recv, mname: str) -> T.GType:
        """'s.upper()' / 's.contains(x)' — method dựng sẵn trên chuỗi."""
        spec = self._STR_METHODS.get(mname)
        if spec is None:
            sug = suggest(mname, set(self._STR_METHODS))
            msg = f"'str' không có method '{mname}'"
            if sug:
                msg += f" — có phải '{sug}'?"
            self.err(msg + f" (method của str: {', '.join(sorted(self._STR_METHODS))})",
                     e)
            return T.UNKNOWN
        cfn, params, ret, heap = spec
        e.is_str_method = True
        e.str_c_fn = cfn
        e.recv = recv
        arg_types = [self.infer(a) for a in e.args]
        if len(e.args) != len(params):
            self.err(f"'str.{mname}()' cần {len(params)} tham số nhưng nhận "
                     f"{len(e.args)}", e)
        for i, at in enumerate(arg_types[:len(params)]):
            want = self.primitives.get(params[i]) or T.STR
            if not self.assignable(want, at):
                self.err(f"tham số {i + 1} của 'str.{mname}()' cần "
                         f"'{self.tyname(want)}' nhưng nhận '{self.tyname(at)}'", e)
        return self.primitives.get(ret) or T.STR

    def _check_null_deref(self, base, what: str):
        """Giải tham chiếu một con trỏ mà ta CHỨNG MINH được là null: 'null.f',
        hoặc biến bất biến khởi tạo bằng 'null' ('let p: *S = null; p.v'). Đây
        luôn là segfault lúc chạy — bắt tĩnh. Biến 'mut' không xét (có thể đã
        được gán lại); phân tích luồng đầy đủ nằm ngoài phạm vi."""
        if isinstance(base, A.NullLit):
            self.err(f"giải tham chiếu 'null' ('null{what}') — luôn lỗi lúc chạy", base)
            return
        if not isinstance(base, A.Ident):
            return
        if base.name in getattr(self, "_null_consts", ()):
            self.err(
                f"'{base.name}' được khởi tạo bằng 'null' và không thể gán lại "
                f"(khai báo 'let'), nên '{base.name}{what}' luôn là giải tham "
                f"chiếu con trỏ null (segfault). Kiểm tra "
                f"'if {base.name} != null' hoặc dùng 'let mut'", base)

    def _deref_hint(self, arg, want: T.GType, got: T.GType) -> str:
        """Gợi ý '*x' / '&x' khi lệch đúng MỘT tầng con trỏ. Bên trong method,
        'self' là con trỏ (*T) nên truyền nó cho tham số kiểu T cần '*self' —
        lỗi rất hay gặp mà thông điệp trần không nói rõ."""
        name = arg.name if isinstance(arg, A.Ident) else None
        if (got.kind == "ptr" and got.elem is not None
                and self.assignable(want, got.elem)):
            what = f"'*{name}'" if name else "'*(...)'"
            extra = (" ('self' trong method là con trỏ tới đối tượng nhận)"
                     if name == "self" else "")
            return f" — có phải {what}?{extra}"
        if want.kind == "ptr" and want.elem is not None \
                and self.assignable(want.elem, got):
            what = f"'&{name}'" if name else "'&(...)'"
            return f" — có phải {what}?"
        return ""

    def infer_struct_lit(self, e: A.StructLit):
        # 'Pair<int,str>{...}' -> nhân bản khuôn rồi dùng tên đã sinh.
        if e.name in self.generic_structs:
            targs = getattr(e, "type_args", None)
            if not targs:
                tmpl = self.generic_structs[e.name]
                self.err(
                    f"'{e.name}' là struct generic — cần đối số kiểu, vd "
                    f"'{e.name}<{', '.join(tmpl.type_params)}>{{...}}'", e)
                return T.UNKNOWN
            syn = A.Type(e.name, type_args=list(targs),
                         line=e.line, col=e.col)
            inst = self._instantiate_struct(e.name, syn, targs)
            if inst is None:
                return T.UNKNOWN
            e.name = inst
        if e.name not in self.structs:
            sug = suggest(e.name, set(self.structs))
            msg = f"struct chưa định nghĩa: '{e.name}'"
            if sug:
                msg += f" — có phải '{sug}'?"
            self.err(msg, e)
        fields = self.structs[e.name]
        seen = set()
        for fname, val in e.fields:
            vt = self.infer(val)
            if fname in seen:
                self.err(
                    f"trường '{fname}' của struct '{e.name}' được gán nhiều lần "
                    f"trong cùng một literal", e)
            if fname not in fields:
                sug = suggest(fname, set(fields))
                msg = f"struct '{e.name}' không có trường '{fname}'"
                if sug:
                    msg += f" — có phải '{sug}'?"
                self.err(msg, e)
            elif not self.assignable(fields[fname], vt):
                self.err(
                    f"trường '{e.name}.{fname}' kiểu '{self.tyname(fields[fname])}' "
                    f"không nhận giá trị kiểu '{self.tyname(vt)}'", e)
            else:
                self.coerce(val, fields[fname], vt)
            seen.add(fname)
        # Trường THIẾU trong literal bị C zero-init âm thầm — nguồn lỗi kinh điển
        # khi thêm trường mới vào struct: mọi literal cũ vẫn biên dịch và lặng lẽ
        # nhận 0. Yêu cầu liệt kê đủ (như Rust). 'S {}' trên struct RỖNG vẫn hợp lệ.
        if fields:
            missing = [f for f in self.struct_order.get(e.name, list(fields))
                       if f not in seen]
            if missing:
                self.err(
                    f"struct '{e.name}' còn thiếu trường: "
                    f"{', '.join(missing)} — phải khởi tạo đủ mọi trường "
                    f"(C sẽ âm thầm gán 0)", e)
        return T.GType("struct", name=e.name)
