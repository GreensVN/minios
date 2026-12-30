"""
Giao diện backend của G (Giai đoạn C — toàn bộ backend đọc từ G-IR).

Mọi backend của G đều hiện thực `IRBackend` nhận `ir.Module`:
  * `c` (bí danh `c-ir`) — backend C mặc định đọc từ G-IR (`backend_c_ir.py`).
  * `llvm`               — backend LLVM IR văn bản (`backend_llvm.py`).
  * `ir`                 — xuất G-IR dạng văn bản để soi/kiểm chứng.
"""

from abc import ABC, abstractmethod


class BackendError(Exception):
    pass


class Backend(ABC):
    """Lớp cơ sở chung."""

    name = "?"
    aliases = ()
    #: đuôi file mà backend này xuất ra ('.c', '.ll', '.wat', ...)
    output_ext = ".out"
    #: backend sinh mã nguồn cần biên dịch tiếp bằng cc?
    needs_cc = False

    @abstractmethod
    def emit(self, unit) -> str:
        """Sinh mã đích từ đơn vị biên dịch G-IR."""

    def describe(self) -> str:
        return f"{self.name} (-> {self.output_ext})"


class IRBackend(Backend):
    """Backend nhận G-IR (`ir.Module`)."""
    consumes = "ir"


# ----------------------------------------------------------------------
# registry
# ----------------------------------------------------------------------
_REGISTRY = {}


def register(cls):
    """Đăng ký một lớp backend (và các bí danh nếu có)."""
    _REGISTRY[cls.name] = cls
    for alias in getattr(cls, "aliases", ()):
        _REGISTRY[alias] = cls
    return cls


def get(name):
    if name not in _REGISTRY:
        known = ", ".join(sorted(_REGISTRY)) or "(chưa có)"
        raise BackendError(
            f"backend không tồn tại: '{name}' — có: {known}")
    return _REGISTRY[name]()


def available():
    return sorted(_REGISTRY)


def _load_ir_backends():
    """Nạp các backend đọc-từ-IR (import muộn để tránh vòng phụ thuộc)."""
    from . import backend_c_ir      # noqa: F401  (tự đăng ký 'c' và 'c-ir')
    try:
        from . import backend_llvm   # noqa: F401
    except Exception:
        pass                         # thiếu llvmlite -> chỉ mất backend llvm


@register
class IRTextBackend(IRBackend):
    """Backend 'ir' — xuất G-IR dạng văn bản.

    Không sinh mã chạy được; dùng để soi/kiểm IR và làm backend tham chiếu đầu
    tiên chứng minh giao diện IRBackend hoạt động.
    """
    name = "ir"
    output_ext = ".gir"
    needs_cc = False

    def emit(self, unit) -> str:
        return str(unit)


_load_ir_backends()
