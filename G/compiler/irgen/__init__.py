"""
Hạ mã Typed AST → G-IR.

VỊ TRÍ TRONG ĐƯỜNG ỐNG
======================
    parser → AST → checker (chú thích kiểu) → irgen (Ở ĐÂY) → G-IR → backend

Pass này chạy SAU checker, nên mọi biểu thức đã có `e.gtype`. Nó KHÔNG kiểm tra
lỗi người dùng — checker đã làm. Việc của nó là biến cây cú pháp thành CFG
phẳng, và trong quá trình đó biến các ngữ nghĩa vốn "ẩn trong chuỗi C" thành
lệnh IR nhìn thấy được:

  * `defer` → nhân bản lời gọi ở MỌI điểm thoát (return/break/continue/rơi khỏi
    block), theo thứ tự LIFO. Giá trị trả về được chốt vào temp TRƯỚC khi chạy
    defer — đúng ngữ nghĩa Zig/Go, và giờ verifier nhìn thấy được thứ tự đó.
  * `for mut x in arr` → `elemaddr` rồi ghi thẳng qua địa chỉ, thay vì mẹo
    "biến C thực ra là con trỏ".
  * mảng gán bằng `=` → `memcpy` tường minh (C thì âm thầm chia sẻ con trỏ).
  * `match` → `switch` khi mọi pattern là hằng nguyên; ngược lại chuỗi `branch`.

GIỚI HẠN ĐÃ BIẾT (ghi rõ, không giấu)
=====================================
Đây là pass hạ mã của Phase 1: mục tiêu là CHỨNG MINH IR biểu diễn được toàn bộ
ngôn ngữ, chưa phải sinh mã. Những chỗ chưa hạ chi tiết được gói vào lệnh
`intrinsic` mang đủ thông tin để backend sau này bung ra:

  * built-in in ấn/format (`println`, `format`, `dbg`, `assert_*`) → `intrinsic`
    với `extra['name']`; chuỗi định dạng đã được checker kiểm.
  * `asm` → `intrinsic` op='asm' giữ nguyên template/toán hạng.
  * method của `str` → `call` tới hàm runtime tương ứng (`extra['callee']`).

Backend C hiện tại KHÔNG dùng pass này (nó vẫn đi thẳng từ AST). Xem
ARCHITECTURE.md §3 để biết chiến lược chuyển đổi.
"""


from .. import ast_nodes as A
from .. import ir as I
from .. import types as T
from .common import (
    IRGenError,
    _AutoDrop,
    _BinStr,
    _BoolStr,
    _Cast,
    _Center,
    _EnumName,
    _SlicePrint,
    _apply_flags,
    _spec_map,
)
from .calls import CallsMixin
from .decls import DeclsMixin
from .exprs import ExprsMixin
from .fmt import FormatMixin
from .match import MatchMixin
from .stmts import StmtsMixin


class IRGen(
    DeclsMixin,
    StmtsMixin,
    MatchMixin,
    ExprsMixin,
    FormatMixin,
    CallsMixin,
):
    def __init__(self, prog: A.Program, module_name="main", enum_values=None,
                 target=None):
        self.prog = prog
        #: {tên enum: {biến thể: giá trị}} do checker gấp — nguồn chân lý.
        self._enum_values = enum_values or {}
        self._target = target
        self._layout = None
        self._sym_alias = {}       # tên hàm G -> ký hiệu '@symbol("...")'
        self.mod = I.Module(name=module_name)
        self._n = 0
        self.fn = None            # I.Func đang sinh
        self.blk = None           # I.Block đang sinh
        self.scopes = []          # [{tên G: (Value địa chỉ, GType)}]
        self.loops = []           # [(nhãn_continue, nhãn_break, độ_sâu_defer)]
        self.defers = []          # ngăn xếp scope: [[stmt, ...], ...]
        self._dead = False        # đang sinh mã trong vùng không thể tới?
        self.structs = {}         # tên -> [(trường, GType)]
        self.enums = {}           # tên -> {biến thể: giá trị}
        self.enum_payloads = {}   # tên -> {biến thể: [GType, ...]}
        self.tagged_enums = set() # tên các tagged enum có payload
        self.enum_of_variant = {}
        self.drop_types = set()   # tên kiểu cài 'impl Drop for X'
        self._skip_drop_addr = None

    # ------------------------------------------------------------------
    # tiện ích
    # ------------------------------------------------------------------
    def tmp(self, ty, hint="t") -> I.Value:
        self._n += 1
        return I.temp(f"{hint}{self._n}", ty)

    def label(self, hint="L") -> str:
        self._n += 1
        return f"{hint}{self._n}"

    def block(self, label) -> I.Block:
        b = I.Block(label)
        self.fn.blocks.append(b)
        return b

    def start(self, b: I.Block):
        self.blk = b

    def emit(self, op, args=None, ty=None, dst=None, node=None, **extra):
        """Phát một lệnh vào block hiện tại. Trả về dst (nếu có)."""
        if self.blk is None or self.blk.term is not None:
            # Mã nằm sau một điểm thoát (checker đã cảnh báo "không thể tới
            # được"). Mở một block mới đánh dấu 'dead' để IR vẫn đúng cấu trúc;
            # verifier bỏ qua block có tiền tố này.
            dead = I.Block(self.label("dead"))
            self.fn.blocks.append(dead)
            self.blk = dead
        ins = I.Instr(op, dst=dst, args=list(args or []), type=ty,
                      extra=extra,
                      line=getattr(node, "line", 0), col=getattr(node, "col", 0))
        self.blk.instrs.append(ins)
        return dst

    def emit_val(self, op, args=None, ty=None, node=None, hint="t", **extra):
        # Kết quả 'void' KHÔNG được cấp temp — C không cho khai báo biến void.
        if ty is not None and ty.kind == "void":
            self.emit(op, args, ty=None, dst=None, node=node, **extra)
            return I.undef(T.VOID)
        d = self.tmp(ty, hint)
        self.emit(op, args, ty=ty, dst=d, node=node, **extra)
        return d

    def term(self, t: I.Term):
        if self.blk is not None and self.blk.term is None:
            self.blk.term = t

    def gtype(self, e):
        return getattr(e, "gtype", None) or T.UNKNOWN

    def _targets_label(self, lbl) -> bool:
        """Có block nào trong hàm hiện tại nhảy tới nhãn này không? Dùng để
        biết một vòng lặp có 'break' hay là vô hạn."""
        for b in self.fn.blocks:
            if b.term is not None and lbl in b.term.labels:
                return True
        return False

    # ---- scope biến ----
    def push_scope(self):
        self.scopes.append({})
        self.defers.append([])

    def pop_scope(self):
        self.scopes.pop()
        return self.defers.pop()

    def declare(self, name, addr, ty):
        self.scopes[-1][name] = (addr, ty)

    def lookup(self, name):
        for s in reversed(self.scopes):
            if name in s:
                return s[name]
        return None




def generate(prog: A.Program, module_name="main") -> I.Module:
    return IRGen(prog, module_name).generate()
