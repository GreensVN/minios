"""
G Language - Semantic Analyzer / Type Checker.
- Phân giải kiểu cho mọi biểu thức (gắn node.gtype).
- Kiểm tra: biến/định danh chưa khai báo, gán vào biến bất biến, sai số/kiểu tham số,
  kiểu lạ, sai kiểu trả về, break/continue ngoài vòng lặp, lệch placeholder...
- Phân giải lời gọi method (recv.method(...)).
- Chẩn đoán thông minh: gợi ý "có phải ... ?" (khoảng cách sửa Levenshtein).
"""

import re
from .. import ast_nodes as A
from .. import types as T
from .. import target as _tgt


def _copy_targs(ts):
    import copy as _c
    return None if ts is None else [_c.deepcopy(x) for x in ts]
from ..target import INTRINSIC_CAPS as TARGET_CAPS, CAP_HINTS as TARGET_HINTS


class _CTReturn(Exception):
    """Tín hiệu 'return' trong bộ thông dịch comptime (mang theo giá trị nguyên)."""
    def __init__(self, value):
        self.value = value


class _CTAbort(Exception):
    """Bộ thông dịch comptime gặp cấu trúc không gấp được -> coi như không-hằng."""


class CheckError(Exception):
    def __init__(self, msg, line=0, col=0, file=None, code=None,
                 end_col=0, labels=(), notes=(), fixes=()):
        super().__init__(msg)
        self.msg = msg
        self.line = line
        self.col = col
        self.file = file
        self.code = code
        self.end_col = end_col
        self.labels = list(labels)
        self.notes = list(notes)
        self.fixes = list(fixes)


class CheckErrors(Exception):
    """Gói NHIỀU lỗi kiểm tra (checker phục hồi theo từng câu lệnh/hàm rồi báo
    hết một lượt, như gcc/rustc — không bắt người dùng sửa-chạy-lại từng lỗi)."""
    MAX = 20

    def __init__(self, errors):
        super().__init__(errors[0].msg if errors else "")
        self.errors = errors


BUILTINS = {"print", "println", "eprint", "eprintln", "printf", "format",
            "len", "assert", "panic", "min", "max", "abs", "clamp",
            "g_alloc", "g_free", "g_realloc", "unreachable", "todo",
            # cấp phát qua ALLOCATOR (0.20.0). 'g_alloc' là bí danh cũ của 'alloc'.
            "alloc", "free", "realloc",
            # FFI ĐỘNG: nạp thư viện lúc chạy (xem docs/FFI.md).
            "dl_open", "dl_sym", "dl_close", "dl_error",
            "alloc_in", "free_in", "realloc_in",
            "heap_allocator", "arena_allocator",
            "typeof", "swap", "dbg",
            "assert_eq", "assert_ne", "check_eq", "check_ne", "test_summary",
            # so sánh THỨ TỰ (số/char/enum/chuỗi): dừng (assert_*) / ghi nhận (check_*)
            "assert_lt", "assert_le", "assert_gt", "assert_ge",
            "check_lt", "check_le", "check_gt", "check_ge",
            # ----- intrinsics phát triển hệ điều hành -----
            # bộ nhớ thô (libc hosted / runtime freestanding tự cài):
            "memcpy", "memset", "memmove", "memcmp",
            # MMIO (đọc/ghi qua 'volatile'):
            "vol_read", "vol_write",
            # thao tác bit (theo bề rộng kiểu):
            "popcount", "clz", "ctz", "bswap", "rotl", "rotr",
            # điều khiển CPU & thời gian (x86; lệnh đặc quyền chạy ở ring 0):
            "halt", "cli", "sti", "pause", "breakpoint", "io_wait", "rdtsc",
            # cổng I/O x86 (đặc quyền):
            "inb", "outb", "inw", "outw", "inl", "outl",
            # điều khiển bộ nhớ ảo / thanh ghi điều khiển / MSR (đặc quyền, ring 0):
            "read_cr0", "read_cr2", "read_cr3", "read_cr4",
            "write_cr0", "write_cr3", "write_cr4",
            "invlpg", "wbinvd", "rdmsr", "wrmsr",
            # khẳng định lúc biên dịch:
            "static_assert"}

# Nhóm intrinsics đơn giản dùng chung khi suy luận kiểu.
_OS_NULLARY_VOID = {"halt", "cli", "sti", "pause", "breakpoint", "io_wait",
                    "wbinvd"}
_OS_PORT_OUT = {"outb", "outw", "outl"}
_OS_BIT_TO_INT = {"popcount", "clz", "ctz"}    # trả về int
_OS_BIT_SAME = {"bswap", "rotl", "rotr"}       # trả về kiểu của đối số đầu
# Thanh ghi điều khiển (control register) — đọc trả u64, ghi nhận 1 giá trị.
_OS_CR_READ = {"read_cr0", "read_cr2", "read_cr3", "read_cr4"}   # () -> u64
_OS_CR_WRITE = {"write_cr0", "write_cr3", "write_cr4"}           # (v) -> void

# Hàm thư viện C bị kéo vào bởi runtime (stdio/stdlib/string/math/time...). Một
# hàm G *không* 'extern' trùng tên một trong số này sẽ gây lỗi C khó hiểu
# (conflicting types / redefinition). Bắt sớm để báo lỗi G rõ ràng.
LIBC_NAMES = {
    "malloc", "calloc", "realloc", "free", "abort", "exit", "atexit", "system",
    "getenv", "qsort", "bsearch", "atoi", "atol", "atof", "strtol", "strtod",
    "rand", "srand", "random", "srandom",
    "printf", "fprintf", "sprintf", "snprintf", "scanf", "sscanf", "puts",
    "putchar", "getchar", "fopen", "fclose", "fread", "fwrite", "fgets",
    "fputs", "perror", "remove", "rename", "fflush",
    "strlen", "strcmp", "strncmp", "strcpy", "strncpy", "strcat", "strncat",
    "strchr", "strrchr", "strstr", "strtok", "strdup", "strerror",
    "memcpy", "memmove", "memset", "memcmp",
    "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "sqrt", "cbrt",
    "pow", "exp", "log", "log2", "log10", "floor", "ceil", "round", "trunc",
    "fabs", "fmod", "hypot", "sinh", "cosh", "tanh",
    "time", "clock", "difftime", "mktime", "gmtime", "localtime",
}


def extract_placeholders(fmt: str, bad=None):
    """Trả về danh sách key của các placeholder {...} (bỏ qua {{ và }}).
    '{}' -> '' (tự suy luận); '{d}' -> 'd'; v.v.
    'bad' (list tuỳ chọn): nhận về các lỗi cú pháp của chuỗi định dạng — '{'
    không có '}' đóng, hoặc '}' đơn lẻ (gần như luôn là gõ thiếu, và trước đây
    bị in ra như ký tự thường một cách âm thầm)."""
    keys = []
    i = 0
    L = len(fmt)
    while i < L:
        c = fmt[i]
        if c == "{" and i + 1 < L and fmt[i + 1] == "{":
            i += 2; continue
        if c == "}" and i + 1 < L and fmt[i + 1] == "}":
            i += 2; continue
        if c == "{":
            j = fmt.find("}", i)
            if j != -1:
                keys.append(fmt[i + 1:j])
                i = j + 1
                continue
            if bad is not None:
                bad.append("'{' không có '}' đóng — viết '{{' nếu muốn in dấu "
                           "'{' theo nghĩa đen")
        elif c == "}" and bad is not None:
            bad.append("'}' đơn lẻ không khớp với '{' nào — viết '}}' nếu muốn "
                       "in dấu '}' theo nghĩa đen")
        i += 1
    return keys


def count_placeholders(fmt: str) -> int:
    """Đếm số placeholder {...} trong chuỗi định dạng (bỏ qua {{ và }})."""
    return len(extract_placeholders(fmt))


# Nhóm specifier tường minh -> tên kiểu mong đợi (để chẩn đoán). Dùng cho kiểm
# tra khớp giữa placeholder và kiểu đối số trong print/println.
_INT_SPECS = {"d", "ld", "u", "lu", "x", "X", "o", "lx", "lX", "lo"}
_FLOAT_SPECS = {"f", "lf", "g", "e", "lg", "le"}
# Chữ kiểu đơn được phép đặt SAU dấu ':' (kiểu Rust: '{:x}', '{:08x}', '{:.2f}').
_FMT_TYPE_CHARS = set("duxXofgescb")
# Mọi khoá placeholder hợp lệ ('' và 'v' = tự suy luận).
_FMT_KEYS = {"", "v", "b", "p"} | _INT_SPECS | _FLOAT_SPECS | {"s", "c"}
_FMT_FLAGS_RE = re.compile(r"[<>^]?[+ ]?#?0?\d*(\.\d*)?")


def edit_distance(a: str, b: str) -> int:
    """Khoảng cách Levenshtein (cho gợi ý 'có phải ... ?')."""
    if a == b:
        return 0
    m, n = len(a), len(b)
    if m == 0:
        return n
    if n == 0:
        return m
    prev = list(range(n + 1))
    for i in range(1, m + 1):
        cur = [i] + [0] * n
        for j in range(1, n + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
        prev = cur
    return prev[n]


def suggest(name: str, candidates) -> str:
    """Tìm ứng viên gần nhất với 'name' (None nếu quá xa)."""
    best, best_d = None, 1 << 30
    # Duyệt theo thứ tự SẮP XẾP để gợi ý ổn định giữa các lần chạy (candidates
    # thường là set -> thứ tự băm ngẫu nhiên; hoà điểm sẽ chọn tên nhỏ hơn).
    for c in sorted(c for c in candidates if isinstance(c, str)):
        if c == name:
            continue
        d = edit_distance(name, c)
        if d < best_d:
            best, best_d = c, d
    limit = max(2, len(name) // 2)
    return best if best is not None and best_d <= limit else None


# Built-in cần libc (stdio/stdlib/heap) — KHÔNG dùng được ở '--freestanding'.
# Trước đây gọi 'println' trong chế độ này lọt qua checker rồi vỡ ở backend C
# với thông báo "'stdout' undeclared", tức lỗi C thô lộ ra người dùng G.
_HOSTED_ONLY = {
    "print": "in ấn cần stdio", "println": "in ấn cần stdio",
    "eprint": "in ấn cần stdio", "eprintln": "in ấn cần stdio",
    "printf": "in ấn cần stdio", "format": "cấp phát chuỗi cần heap",
    "g_alloc": "cấp phát động cần heap", "g_free": "cấp phát động cần heap",
    "g_realloc": "cấp phát động cần heap",
    # 'alloc/free/realloc' KHÔNG có allocator tường minh -> dùng heap mặc định.
    # Bản '_in' nhận allocator nên dùng được ở freestanding (vd arena).
    "alloc": "cấp phát mặc định dùng heap — dùng 'alloc_in(a, T, n)' với một "
             "allocator tự cấp (vd arena_allocator)",
    "free": "cấp phát mặc định dùng heap — dùng 'free_in(a, p)'",
    "realloc": "cấp phát mặc định dùng heap — dùng 'realloc_in(a, p, T, n)'",
    "heap_allocator": "allocator heap cần libc — dùng arena_allocator(buf)",
    "dl_open": "FFI động cần bộ nạp thư viện của HĐH",
    "dl_sym": "FFI động cần bộ nạp thư viện của HĐH",
    "dl_close": "FFI động cần bộ nạp thư viện của HĐH",
    "dl_error": "FFI động cần bộ nạp thư viện của HĐH",
    "dbg": "in ấn cần stdio",
    "assert_eq": "báo lỗi cần stdio", "assert_ne": "báo lỗi cần stdio",
    "check_eq": "báo lỗi cần stdio", "check_ne": "báo lỗi cần stdio",
    "test_summary": "báo lỗi cần stdio",
    "assert_lt": "báo lỗi cần stdio", "assert_le": "báo lỗi cần stdio",
    "assert_gt": "báo lỗi cần stdio", "assert_ge": "báo lỗi cần stdio",
    "check_lt": "báo lỗi cần stdio", "check_le": "báo lỗi cần stdio",
    "check_gt": "báo lỗi cần stdio", "check_ge": "báo lỗi cần stdio",
}

# Method của 'str' cấp phát chuỗi mới trên heap -> không dùng được freestanding.
_HEAP_STR_METHODS = {"concat", "sub", "upper", "lower", "trim", "rev", "repeat"}

