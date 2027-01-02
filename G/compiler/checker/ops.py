"""Kiểm tra toán tử hai ngôi/một ngôi, miền số nguyên, điều kiện và dispatch Eq/Ord."""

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


class OpsMixin:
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
