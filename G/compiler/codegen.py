"""Lớp cầu nối tương thích tối giản sau Giai đoạn C (đường AST->C cũ đã gỡ bỏ).

Chỉ giữ lại ánh xạ tới `fmt_spec.py` trong lúc chờ cập nhật `irgen.py` cục bộ;
có thể xóa hẳn tệp này ngay sau khi áp dụng patch `irgen.py`.
"""

from .fmt_spec import SPEC_MAP, apply_fmt_flags


class Codegen:
    SPEC_MAP = SPEC_MAP
    _apply_fmt_flags = staticmethod(apply_fmt_flags)
