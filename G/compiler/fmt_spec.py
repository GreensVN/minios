"""Bảng quy đổi format specifier và cờ định dạng printf dùng chung cho G-IR."""

# Ánh xạ khóa định dạng '{key}' -> (printf specifier, kiểu C cần ép | None).
# Dùng biến thể 'll' cho hex/oct để không cắt cụt giá trị 64-bit trên mọi nền tảng.
SPEC_MAP = {
    "d":  ("%d",   "int"),
    "ld": ("%lld", "long long"),
    "u":  ("%u",   "unsigned"),
    "lu": ("%llu", "unsigned long long"),
    "f":  ("%g",   "double"),
    "lf": ("%f",   "double"),
    "g":  ("%g",   "double"),
    "e":  ("%e",   "double"),
    "s":  ("%s",   None),
    "c":  ("%c",   "int"),
    "x":  ("%llx", "unsigned long long"),
    "X":  ("%llX", "unsigned long long"),
    "o":  ("%llo", "unsigned long long"),
    "lx": ("%llx", "unsigned long long"),
    "lX": ("%llX", "unsigned long long"),
    "lo": ("%llo", "unsigned long long"),
    "lg": ("%g",   "double"),
    "le": ("%e",   "double"),
    "p":  ("%p",   "void*"),
}


def apply_fmt_flags(spec, flags):
    """Chèn width/precision/căn lề/dấu (kiểu Zig/Rust) vào một printf specifier.
    flags: [<|>|^][+| ]?[#]?[0]?[width]?(.prec)?  ví dụ '5', '<8', '08', '.2',
    '8.3', '+', '+08', '#x', '+.2'.
      '<' = căn trái (-), '>'/'^' = mặc định;
      '+' = luôn in dấu, ' ' = chèn khoảng trắng cho số dương;
      '#' = dạng thay thế (tiền tố 0x/0o cho hex/oct);
      '0' = đệm số 0.
    Float có precision: %g -> %f (precision = số chữ số sau dấu phẩy)."""
    align = ""
    i = 0
    if i < len(flags) and flags[i] in "<>^":
        align = "-" if flags[i] == "<" else ""
        i += 1
    sign = ""           # '+' luôn in dấu; ' ' chèn khoảng trắng cho số dương
    if i < len(flags) and flags[i] in "+ ":
        sign = flags[i]; i += 1
    alt = ""            # '#' -> dạng thay thế (0x/0o)
    if i < len(flags) and flags[i] == "#":
        alt = "#"; i += 1
    zero = ""
    if i < len(flags) and flags[i] == "0":
        zero = "0"
        i += 1
    width = ""
    while i < len(flags) and flags[i].isdigit():
        width += flags[i]; i += 1
    prec = ""
    if i < len(flags) and flags[i] == ".":
        prec = "."
        i += 1
        while i < len(flags) and flags[i].isdigit():
            prec += flags[i]; i += 1
    rest = spec[1:]   # length-modifier + conversion (vd 'lld', 'g', 's')
    if prec and rest and rest[-1] == "g":
        rest = rest[:-1] + "f"
    if rest and rest[-1] == "s":
        zero = ""
    return "%" + align + sign + alt + zero + width + prec + rest
