"""Suy luận kiểu biểu thức (literal, binary, unary, slice, index, field, struct literal)."""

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

    # Biên giá trị cho mỗi kiểu nguyên (để bắt literal tràn).
    @staticmethod
    def _int_literal_value(e):
        """Giá trị nguyên của một literal (kể cả '-N' = Unary('-', IntLit)).
        None nếu không phải literal nguyên thuần."""
        neg = False
        if isinstance(e, A.Unary) and e.op == "-":
            neg = True
            e = e.operand
        if isinstance(e, A.IntLit):
            try:
                v = int(e.value, 0)
            except ValueError:
                return None
            return -v if neg else v
        return None

    def _check_int_range(self, value_node, target: T.GType, ctx_node):
        """Kiểm tra literal nguyên có nằm trong biên của kiểu đích không."""
        if target is None or target.kind != "int":
            return
        bounds = self.int_bounds.get(target.name)
        if bounds is None:
            return
        lo, hi = bounds
        v = self._int_literal_value(value_node)
        if v is not None:
            if not (lo <= v <= hi):
                self.err(
                    f"số {v} vượt giới hạn kiểu '{target.name}' "
                    f"(hợp lệ: {lo}..{hi})", ctx_node)
            return
        # Biểu thức HẰNG (vd '100000 * 100000', 'CAP * 4'): gấp rồi kiểm — C sẽ
        # tràn âm thầm trong 'int' 32-bit và cho kết quả sai.
        if isinstance(value_node, (A.Binary, A.Unary)) and not self._mentions_runtime_value(value_node):
            cv = self._fold_const_int(value_node)
            if cv is not None and not (lo <= cv <= hi):
                self.err(
                    f"biểu thức hằng có giá trị {cv} vượt giới hạn kiểu "
                    f"'{target.name}' (hợp lệ: {lo}..{hi}) — dùng kiểu rộng hơn "
                    f"(vd i64) hoặc ép kiểu tường minh", ctx_node)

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

    def _check_int_div_to_float(self, value_node, target: T.GType, ctx_node):
        """Bắt bẫy kinh điển: chia hai số NGUYÊN rồi gán cho kiểu thực — phần lẻ
        bị cắt TRƯỚC khi đổi sang float ('let x: f64 = 7 / 2' -> 3.0, không phải
        3.5). Chỉ xét phép chia ở mức ngoài cùng (rõ ràng là chủ ý sai), không
        truy sâu để tránh báo nhầm chỉ số nguyên trong biểu thức thực."""
        if target is None or target.kind != "float":
            return
        if isinstance(value_node, A.Binary) and value_node.op == "/":
            lt = getattr(value_node.left, "gtype", None)
            rt = getattr(value_node.right, "gtype", None)
            if (lt is not None and rt is not None
                    and lt.is_integer() and rt.is_integer()):
                self.err(
                    "chia hai số NGUYÊN rồi mới đổi sang số thực — phần lẻ bị cắt "
                    "(vd '7 / 2' = 3.0, không phải 3.5). Ép một toán hạng sang thực "
                    "để chia thực: '(a as f64) / b'", ctx_node)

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

    _REL_OPS = {"<", ">", "<=", ">="}

    # Họ builtin so sánh hai giá trị (hiển thị trái/phải khi sai). assert_* dừng
    # chương trình, check_* ghi nhận rồi tiếp tục. eq/ne so BẰNG (gồm struct/chuỗi
    # theo nội dung); lt/le/gt/ge so THỨ TỰ (số/char/enum/chuỗi).
    _CMP_BUILTINS = {
        "assert_eq", "assert_ne", "assert_lt", "assert_le", "assert_gt", "assert_ge",
        "check_eq", "check_ne", "check_lt", "check_le", "check_gt", "check_ge",
    }

    def infer_binary(self, e: A.Binary):
        # Bắt "so sánh dây chuyền" kiểu toán học: 'a < b < c' trong C/G nghĩa là
        # '(a < b) < c' (so sánh một bool với c) — gần như luôn là lỗi. Báo lỗi
        # rõ ràng thay vì để chương trình chạy sai âm thầm.
        if e.op in self._REL_OPS:
            for side in (e.left, e.right):
                if isinstance(side, A.Binary) and side.op in self._REL_OPS:
                    self.err(
                        f"so sánh dây chuyền '{side.op}' ... '{e.op}' không có nghĩa "
                        f"như toán học (kết hợp trái: '(a {side.op} b) {e.op} c' so "
                        f"sánh một bool) — tách bằng '&&': '(a {side.op} b) && "
                        f"(b {e.op} c)'", e)
        lt = self.infer(e.left)
        rt = self.infer(e.right)
        op = e.op
        unk = lt.kind == "unknown" or rt.kind == "unknown"
        if op in ("&&", "||"):
            # Toán hạng của '&&'/'||' phải dùng được như điều kiện. Trước đây
            # nhánh này trả BOOL mà KHÔNG kiểm gì cả, nên 'v() && true' với v()
            # trả void vẫn lọt qua checker rồi vỡ ở tầng dưới.
            for side, node in ((lt, e.left), (rt, e.right)):
                if side.kind == "void":
                    self.err(
                        f"toán hạng của '{op}' không thể là giá trị kiểu 'void' "
                        f"— hàm không trả về giá trị", node)
                elif side.kind == "func":
                    nm = node.name if isinstance(node, A.Ident) else "f"
                    self.err(
                        f"toán hạng của '{op}' là CON TRỎ HÀM (luôn khác null "
                        f"nên luôn đúng) — có phải bạn quên dấu ngoặc: "
                        f"'{nm}()'?", node)
                elif side.kind in ("struct", "array", "slice"):
                    self.err(
                        f"toán hạng của '{op}' không thể là "
                        f"'{self.tyname(side)}' — cần giá trị dùng được làm "
                        f"điều kiện (bool/số/con trỏ)", node)
            return T.BOOL
        if op in ("==", "!=", "<", ">", "<=", ">="):
            eq_op = op in ("==", "!=")
            # 'self' trong 'impl' của enum/struct vô hướng là CON TRỎ. '.field' đã
            # tự deref, nên 'self == Red' cũng phải tự deref cho nhất quán (nếu
            # không thì 'match self' chạy còn '==' lại báo lỗi '*Color' vs 'Color').
            for node, side, other, attr in ((e.left, lt, rt, "deref_left"),
                                            (e.right, rt, lt, "deref_right")):
                # CHỈ áp dụng cho chính 'self' — không nới lỏng so sánh con trỏ
                # nói chung ('p == 5' vẫn phải là lỗi).
                if not (isinstance(node, A.Ident) and node.name == "self"):
                    continue
                if (side.kind == "ptr" and side.elem is not None
                        and side.elem.kind in ("enum", "int", "char", "bool", "float")
                        and other.kind == side.elem.kind
                        and other.name == side.elem.name):
                    setattr(e, attr, True)
                    if attr == "deref_left":
                        lt = side.elem
                    else:
                        rt = side.elem
            ok = self._eq_comparable(lt, rt) if eq_op else self._comparable(lt, rt)
            # So sánh THỨ TỰ hai chuỗi bằng '<'/'>' là so ĐỊA CHỈ trong C — gần như
            # luôn là lỗi. (== / != trên chuỗi thì so nội dung, xem codegen.)
            if (not eq_op and lt.kind == "str" and rt.kind == "str"):
                ok = False
            if not unk and not ok:
                hint = ""
                if "str" in (lt.kind, rt.kind):
                    hint = (" (chuỗi: '==' so nội dung; thứ tự dùng strcmp(a, b) < 0)"
                            if not eq_op else " (chuỗi: dùng streq/strcmp)")
                elif not eq_op and "struct" in (lt.kind, rt.kind):
                    hint = " (struct chỉ so được bằng '=='/'!=' theo trường, hoặc cài 'impl Ord for ...')"
                self.err(
                    f"không thể so sánh '{self.tyname(lt)}' với '{self.tyname(rt)}'"
                    + hint, e)
            elif not unk and ok and lt.kind in ("struct", "enum") and lt.name == rt.name:
                if eq_op and "Eq" in self.trait_impls.get(lt.name, ()):
                    e.trait_eq = lt.name
                elif not eq_op and "Ord" in self.trait_impls.get(lt.name, ()):
                    e.trait_ord = lt.name
            return T.BOOL
        if op in ("<<", ">>", "&", "|", "^"):
            if not unk and not (lt.is_integer() and rt.is_integer()):
                self.err(
                    f"toán tử bit '{op}' cần hai số nguyên, nhận "
                    f"'{self.tyname(lt)}' và '{self.tyname(rt)}'", e)
            # Lượng dịch là HẰNG: bắt các dạng hành vi không xác định của C.
            #  • dịch ÂM: luôn UB.
            #  • dịch >= 64 bit: vượt mọi kiểu nguyên của G (UB kể cả khi đã 64-bit).
            #  • dịch >= bề rộng của một TOÁN HẠNG TRÁI không-hằng (biến kiểu hẹp):
            #    'x: i32 << 40' là UB — không thể nâng bề rộng vì không biết giá trị.
            # Riêng '<<' khi toán hạng trái LÀ hằng (vd '1 << 40') thì an toàn nâng
            # lên 64-bit bên dưới (codegen ép '(int64_t)1 << 40'), nên không báo.
            if op in ("<<", ">>"):
                d = "trái" if op == "<<" else "phải"
                sh = self._fold_const_int(e.right)
                left_const = self._fold_const_int(e.left) is not None
                if sh is not None and sh < 0:
                    self.err(
                        f"dịch {d} một lượng âm ({sh}) là hành vi không xác định", e)
                elif sh is not None and sh >= 64:
                    self.err(
                        f"dịch {d} {sh} bit vượt 64-bit (hành vi không xác định) — "
                        f"lượng dịch hợp lệ là 0..63", e)
                elif (sh is not None and not left_const and lt.kind == "int"
                        and lt.bits and sh >= lt.bits):
                    self.err(
                        f"dịch {d} {sh} bit vượt bề rộng kiểu '{self.tyname(lt)}' "
                        f"({lt.bits} bit) — hành vi không xác định; ép kiểu rộng hơn "
                        f"(vd '(x as i64) {op} {sh}') hoặc giảm lượng dịch", e)
            res = lt if lt.kind == "int" else T.INT
            # Hằng dịch trái cho kết quả vượt 32-bit phải được NÂNG bề rộng để C
            # không tính trong 'int' rồi cắt cụt: '1 << 40' = 0 nếu giữ i32. Suy
            # luận theo GIÁ TRỊ (như literal): vừa i64 -> i64, chỉ vừa u64 -> u64.
            if op == "<<" and res.kind == "int" and res.bits < 64:
                cv = self._fold_const_int(e)
                if cv is not None and not (-(1 << 31) <= cv <= (1 << 31) - 1):
                    res = T.I64 if -(1 << 63) <= cv <= (1 << 63) - 1 else T.U64
            return res
        # Chia/lấy dư cho HẰNG 0 là hành vi không xác định trong C — bắt sớm khi
        # mẫu số gấp được thành 0 lúc biên dịch (literal, tên hằng, biểu thức hằng).
        if op in ("/", "%") and not unk and lt.is_integer() and rt.is_integer():
            if self._fold_const_int(e.right) == 0:
                self.err(
                    f"{'chia' if op == '/' else 'lấy dư'} cho 0 — mẫu số là hằng "
                    f"số 0 (hành vi không xác định)", e)
        # số học con trỏ: CHỈ với con trỏ thật (*T) hoặc []T, KHÔNG với 'str'.
        # 'str' + int sẽ là số học con trỏ vào literal — gần như luôn là lỗi
        # (người dùng tưởng nối chuỗi). Chỉ '+'/'-' mới hợp lệ cho con trỏ.
        l_ptr = lt.kind == "ptr" or self._is_dyn_array(lt)
        r_ptr = rt.kind == "ptr" or self._is_dyn_array(rt)
        if op in ("+", "-"):
            if l_ptr and rt.is_integer():
                return lt
            if r_ptr and lt.is_integer() and op == "+":
                return rt
            if op == "-" and lt.kind == "ptr" and rt.kind == "ptr":
                return T.ISIZE   # hiệu hai con trỏ
        if lt.is_numeric() and rt.is_numeric():
            res = T.common_numeric(lt, rt)
            # char ⊕ char (vd 'z' - 'a') là KHOẢNG CÁCH/số, không phải ký tự —
            # trả 'int' như C thăng cấp (trước đây trả 'char' và in ra ký tự điều
            # khiển \x19). char ⊕ int đã cho int qua common_numeric.
            if lt.kind == "char" and rt.kind == "char":
                res = T.INT
            # Biểu thức HẰNG toàn số nguyên mà giá trị vượt 'int' 32-bit (vd
            # '100000 * 100000', 'CAP * CAP'): nâng lên i64/u64 như với literal
            # lớn — nếu không, C tính trong int và tràn âm thầm (1410065408).
            if (res.kind == "int" and res.bits <= 32 and op in ("+", "-", "*", "/", "%")
                    and lt.name in ("int", "i32", "i64", "u64") and rt.name in ("int", "i32", "i64", "u64")
                    and not self._mentions_runtime_value(e)):
                cv = self._fold_const_int(e)
                if cv is not None and not (-(1 << 31) <= cv <= (1 << 31) - 1):
                    return T.I64 if -(1 << 63) <= cv <= (1 << 63) - 1 else T.U64
            return res
        if unk:
            return lt if lt.kind != "unknown" else rt
        hint = ""
        if "str" in (lt.kind, rt.kind):
            hint = " (G không nối chuỗi bằng '+' — dùng str_concat)"
        self.err(
            f"không thể dùng '{op}' giữa '{self.tyname(lt)}' và '{self.tyname(rt)}'"
            + hint, e)

    def _eq_comparable(self, a: T.GType, b: T.GType) -> bool:
        """Hai giá trị có so sánh BẰNG được không (cho assert_eq/check_eq)? Như
        '_comparable' nhưng cho thêm hai struct CÙNG loại (so theo trường). Mảng
        tĩnh trần KHÔNG hỗ trợ (mất độ dài khi phân rã — so từng phần tử thủ công)."""
        if a.kind == "unknown" or b.kind == "unknown":
            return True
        if a.kind == "struct" and b.kind == "struct":
            return a.name == b.name
        if a.kind == "enum" and b.kind == "enum":
            return a.name == b.name
        return self._comparable(a, b)

    def _comparable(self, a: T.GType, b: T.GType) -> bool:
        if a.is_numeric() and b.is_numeric():
            return True
        # Kiểu cài tường minh 'impl Ord for T' hỗ trợ đầy đủ <, <=, >, >=
        if (a.kind in ("struct", "enum") and b.kind == a.kind
                and a.name == b.name and "Ord" in self.trait_impls.get(a.name, ())):
            return True
        # Tagged enum không cài Ord chỉ hỗ trợ == / != (trong _eq_comparable)
        if ((a.kind == "enum" and a.name in self.tagged_enums)
                or (b.kind == "enum" and b.name in self.tagged_enums)):
            return False
        # Hai enum: CHỈ so sánh được khi cùng một enum (giá trị enum khác loại so
        # với nhau gần như luôn là lỗi logic). Kiểm tra trước nhánh tập rộng bên
        # dưới để không lọt 'EnumA == EnumB'.
        if a.kind == "enum" and b.kind == "enum":
            return a.name == b.name
        # bool CHỈ so với bool ('b == 1' / 'x == true' gần như luôn là lỗi logic;
        # 'let b: bool = 1' cũng đã bị từ chối — nhất quán).
        if a.kind == "bool" or b.kind == "bool":
            return a.kind == "bool" and b.kind == "bool"
        if {a.kind, b.kind} <= {"int", "char", "enum"}:
            return True
        # con trỏ so với con trỏ / null (con trỏ hàm cũng là con trỏ)
        ap = a.kind in ("ptr", "str", "null", "func") or self._is_dyn_array(a)
        bp = b.kind in ("ptr", "str", "null", "func") or self._is_dyn_array(b)
        if ap and bp:
            return True
        return False

    def infer_unary(self, e: A.Unary):
        ot = self.infer(e.operand)
        if e.op == "!":
            if (ot.kind in ("str", "struct", "void") or self._is_static_array(ot)
                    or (ot.kind == "enum" and ot.name in self.tagged_enums)):
                self.err(f"toán tử '!' không áp dụng cho giá trị kiểu "
                         f"'{self.tyname(ot)}'", e)
            return T.BOOL
        if e.op == "&":
            # Lấy địa chỉ = có thể ghi qua con trỏ -> tính là ĐÃ GHI.
            self._mark_written(e.operand)
            # '&' chỉ lấy được địa chỉ của một Ô NHỚ (lvalue). '&(a+b)', '&f()',
            # '&(x as T)'... là rvalue -> C báo "lvalue required" khó hiểu; bắt sớm.
            if not self._is_lvalue(e.operand):
                self.err(
                    "không thể lấy địa chỉ ('&') của giá trị tạm — chỉ lấy được "
                    "địa chỉ của ô nhớ (biến/trường/phần tử/*con_trỏ). Gán vào một "
                    "'let' trước rồi lấy '&' của biến đó", e)
            return T.ptr_of(ot)
        if e.op == "*":
            self._check_null_deref(e.operand, "")
            if ot.kind == "ptr":
                return ot.elem
            if ot.kind == "str":
                return T.CHAR
            if ot.kind == "array":
                return ot.elem
            if ot.kind == "unknown":
                return T.UNKNOWN
            self.err(
                f"không thể giải tham chiếu ('*') giá trị kiểu '{self.tyname(ot)}' "
                f"(chỉ áp dụng cho con trỏ)", e)
        if e.op in ("-", "~") and ot.kind != "unknown" and not ot.is_numeric():
            self.err(f"toán tử '{e.op}' cần một số, nhận '{self.tyname(ot)}'", e)
        if e.op == "~" and ot.kind == "float":
            self.err("toán tử '~' (đảo bit) chỉ áp dụng cho số nguyên, nhận "
                     f"'{self.tyname(ot)}'", e)
        if e.op == "-":
            # Phủ định số KHÔNG DẤU / hẹp: C thăng cấp lên int rồi in theo kiểu
            # cũ ('-a' với a: u8 in ra 4294967291). Kết quả của '-' là kiểu CÓ DẤU
            # ít nhất 32 bit (như C thực sự tính) — 'u64' giữ nguyên (không có
            # kiểu có dấu rộng hơn; người dùng chủ ý làm số học modulo).
            if ot.kind == "char":
                return T.INT
            if ot.kind == "int":
                if ot.bits < 32:
                    return T.INT
                if not ot.signed and ot.bits == 32:
                    return T.I64
            return ot
        if e.op == "~":
            if ot.kind == "char" or (ot.kind == "int" and ot.bits < 32):
                return T.INT
            return ot
        return ot

    @staticmethod
    def _is_lvalue(e) -> bool:
        """Biểu thức có phải ô nhớ lấy địa chỉ được (lvalue) không? Biến/trường/
        phần tử/deref con trỏ là lvalue; lời gọi, toán tử, ép kiểu, literal là rvalue."""
        if isinstance(e, (A.Ident, A.FieldAccess, A.Index)):
            return True
        return isinstance(e, A.Unary) and e.op == "*"

    def _require_numeric_args(self, name, types, node):
        for i, t in enumerate(types, start=1):
            if t.kind != "unknown" and not t.is_numeric():
                self.err(f"{name}(): tham số {i} phải là số, nhận '{self.tyname(t)}'",
                         node)

    def _check_cond(self, cond, where: str) -> T.GType:
        """Điều kiện của if/while/?: phải là bool (hoặc số/con trỏ — kiểu C, so
        với 0/null). Chuỗi, struct, mảng tĩnh, void... không phải điều kiện:
        'if s' với s: str luôn đúng (con trỏ khác null) — gần như luôn là lỗi."""
        ct = self.infer(cond)
        if (ct.kind in ("str", "struct", "void", "func", "slice")
                or self._is_static_array(ct)
                or (ct.kind == "enum" and ct.name in self.tagged_enums)):
            hint = ""
            if ct.kind == "str":
                hint = " — muốn kiểm tra rỗng dùng 'strlen(s) == 0' hoặc so sánh '=='"
            elif ct.kind == "void":
                hint = " — hàm không trả về giá trị"
            elif ct.kind == "func":
                # 'if f' (quên dấu ngoặc) là con trỏ hàm khác null -> LUÔN đúng.
                nm = cond.name if isinstance(cond, A.Ident) else "f"
                hint = (f" — con trỏ hàm luôn khác null nên điều kiện này luôn "
                        f"đúng; có phải bạn quên dấu ngoặc: '{nm}()'?")
            elif ct.kind == "slice":
                hint = " — muốn kiểm tra rỗng dùng 'len(s) == 0'"
            self.err(
                f"điều kiện '{where}' không thể là giá trị kiểu '{self.tyname(ct)}'"
                f"{hint}", cond)
        return ct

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

    # ---------- Lambda (hàm ẩn danh không bắt biến cục bộ) ----------
    @staticmethod
    def _type_mentions_any(ty, names: set) -> bool:
        if ty is None or not isinstance(ty, A.Type):
            return False
        if ty.name in names:
            return True
        if ExprsMixin._type_mentions_any(getattr(ty, "slice_elem", None), names):
            return True
        for p in (getattr(ty, "fn_params", None) or []):
            if ExprsMixin._type_mentions_any(p, names):
                return True
        if ExprsMixin._type_mentions_any(getattr(ty, "fn_ret", None), names):
            return True
        for t in (getattr(ty, "type_args", None) or []):
            if ExprsMixin._type_mentions_any(t, names):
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
