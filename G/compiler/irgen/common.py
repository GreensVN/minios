"""G Language - Thành phần dùng chung cho gói hạ mã AST → G-IR."""

from .. import ast_nodes as A
from .. import ir as I
from .. import types as T


class IRGenError(Exception):
    pass


def _spec_map():
    """Bảng '{key} -> (specifier, kiểu ép)' dùng chung."""
    from ..fmt_spec import SPEC_MAP
    return SPEC_MAP


class _Cast:
    """Đánh dấu: ép đối số sang kiểu C này trước khi truyền cho printf."""
    __slots__ = ("node", "ctype")

    def __init__(self, node, ctype):
        self.node = node
        self.ctype = ctype


def _apply_flags(spec, flags):
    """Áp cờ width/precision/căn lề/dấu vào một printf specifier.

    Dùng lại NGUYÊN VẸN bộ của backend C (Codegen._apply_fmt_flags) — logic này
    đã được 225 ca test phủ; viết lại ở đây chắc chắn sẽ trôi lệch."""
    from ..fmt_spec import apply_fmt_flags
    return apply_fmt_flags(spec, flags)


class _EnumName:
    """Đánh dấu: in TÊN biến thể của giá trị enum này."""
    __slots__ = ("node", "enum")

    def __init__(self, node, enum):
        self.node = node
        self.enum = enum


class _BinStr:
    """Đánh dấu: in giá trị này ở dạng NHỊ PHÂN (g_bin_str)."""
    __slots__ = ("node", "gt", "flags")

    def __init__(self, node, gt, flags):
        self.node = node
        self.gt = gt
        self.flags = flags


class _Center:
    """Đánh dấu: kết xuất rồi CĂN GIỮA trong bề rộng cho trước (g_center)."""
    __slots__ = ("node", "gt", "flags", "kbase")

    def __init__(self, node, gt, flags, kbase):
        self.node = node
        self.gt = gt
        self.flags = flags
        self.kbase = kbase


class _SlicePrint:
    """Đánh dấu: in slice qua hàm in riêng cho kiểu phần tử."""
    __slots__ = ("node", "gt")

    def __init__(self, node, gt):
        self.node = node
        self.gt = gt


class _BoolStr:
    """Đánh dấu: in đối số bool này dưới dạng chuỗi "true"/"false"."""
    __slots__ = ("node",)

    def __init__(self, node):
        self.node = node


class _AutoDrop:
    """Đánh dấu: tự động gọi Drop::drop (và drop các trường) trong ngăn xếp defer LIFO."""
    __slots__ = ("addr", "ty", "node")

    def __init__(self, addr, ty, node):
        self.addr = addr
        self.ty = ty
        self.node = node
