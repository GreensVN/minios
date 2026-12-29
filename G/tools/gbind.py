#!/usr/bin/env python3
"""
gbind — sinh khai báo 'extern fn' của G từ header C.

VÌ SAO LÀ CÔNG CỤ RIÊNG, KHÔNG PHẢI TÍNH NĂNG CỦA COMPILER
==========================================================
Đây chính là ranh giới G-Core / G-Ext: **core không được biết** về hệ sinh thái
nào cả. Nếu nhét bộ sinh binding vào compiler thì mai lại phải nhét Python, rồi
CUDA, rồi JNI... và core phình ra mãi. Ở dạng công cụ ngoài, nó dùng đúng những
gì compiler đã công khai (`extern fn`, `@link`, `@symbol`) và có thể thay bằng
bộ sinh khác cho hệ sinh thái khác mà **không đụng vào compiler**.

CÁCH DÙNG
=========
    python3 tools/gbind.py /usr/include/zlib.h --link z > zlib.g
    python3 tools/gbind.py my.h --prefix my_ --module my

GIỚI HẠN — CỐ Ý
===============
Đây là bộ phân tích C **theo dòng, thực dụng**, không phải trình biên dịch C.
Nó xử lý các khai báo hàm phẳng (dạng phổ biến nhất trong header) và **BỎ QUA
có báo cáo** những gì không chắc: macro, hàm biến-đối-số, con trỏ hàm lồng,
kiểu chưa biết. Sinh ra một binding SAI nguy hiểm hơn nhiều so với bỏ sót một
hàm — nên khi nghi ngờ, nó bỏ qua và ghi lý do vào phần chú thích.
"""

import argparse
import re
import sys

#: Kiểu C -> kiểu G. Chỉ những ánh xạ CHẮC CHẮN; còn lại bỏ qua.
_TYPES = {
    "void": "void",
    "char": "char", "signed char": "i8", "unsigned char": "u8",
    "short": "i16", "short int": "i16", "signed short": "i16", "signed short int": "i16",
    "unsigned short": "u16", "unsigned short int": "u16",
    "int": "int", "signed": "int", "signed int": "int",
    "unsigned": "u32", "unsigned int": "u32",
    "long": "i64", "long int": "i64", "signed long": "i64", "signed long int": "i64",
    "unsigned long": "u64", "unsigned long int": "u64",
    "long long": "i64", "long long int": "i64", "signed long long": "i64", "signed long long int": "i64",
    "unsigned long long": "u64", "unsigned long long int": "u64",
    "float": "f32", "double": "f64",
    "size_t": "usize", "ssize_t": "isize", "ptrdiff_t": "isize",
    "int8_t": "i8", "int16_t": "i16", "int32_t": "i32", "int64_t": "i64",
    "uint8_t": "u8", "uint16_t": "u16", "uint32_t": "u32", "uint64_t": "u64",
    "bool": "bool", "_Bool": "bool",
    "intptr_t": "isize", "uintptr_t": "usize",
}

_SKIP_QUALS = ("const", "volatile", "restrict", "register", "extern",
               "static", "inline", "__restrict", "__restrict__", "struct",
               "enum", "union")

_G_KEYWORDS = {
    "fn", "let", "mut", "const", "if", "else", "while", "for", "in", "loop",
    "break", "continue", "return", "match", "struct", "enum", "trait", "impl",
    "type", "pub", "mod", "use", "import", "extern", "as", "ref", "self",
    "true", "false", "null", "unsafe", "asm", "defer", "comptime",
}


def c_to_g(ctype: str, typedefs=None):
    """Kiểu C -> kiểu G, hoặc None nếu không chắc chắn."""
    t = ctype.strip()
    t = re.sub(r"\b__attribute__\s*\(\([^)]*\)\)", " ", t)
    stars = t.count("*")
    t = t.replace("*", " ")
    words = [w for w in t.split() if w not in _SKIP_QUALS]
    if not words:
        return None
    base = " ".join(words)
    # 'char*' là chuỗi trong G (ánh xạ tự nhiên nhất cho API C).
    if stars == 1 and base in ("char",):
        return "str"
    g = _TYPES.get(base)
    if g is None and typedefs and base in typedefs:
        resolved = typedefs[base]
        if stars:
            return "*" * stars + resolved
        return resolved
    if g is None:
        return None
    if stars:
        if g == "void":
            g = "u8"          # 'void*' -> '*u8' (G không có con trỏ void)
        return "*" * stars + g
    return g


_FN = re.compile(
    r"^[ \t]*(?P<ret>[A-Za-z_][\w \t\*]*?)\s*"
    r"(?P<name>[A-Za-z_]\w*)\s*\((?P<args>[^;{]*)\)\s*;",
    re.M)

_TYPEDEF_ALIAS = re.compile(
    r"\btypedef\s+(?P<orig>(?:(?:const|unsigned|signed|struct|enum)\s+)*"
    r"[A-Za-z_]\w*(?:\s*\*)*)\s+(?P<alias>[A-Za-z_]\w*)\s*;"
)

_STRUCT_DEF = re.compile(
    r"(?:typedef\s+)?struct(?:\s+(?P<tag>[A-Za-z_]\w*))?\s*\{(?P<body>[^}]*)\}\s*(?P<alias>[A-Za-z_]\w*)?\s*;",
    re.S
)

_ENUM_DEF = re.compile(
    r"(?:typedef\s+)?enum(?:\s+(?P<tag>[A-Za-z_]\w*))?\s*\{(?P<body>[^}]*)\}\s*(?P<alias>[A-Za-z_]\w*)?\s*;",
    re.S
)

_FNPTR_PARAM = re.compile(
    r"^(?P<ret>[A-Za-z_][\w \t\*]*?)\(\s*\*\s*(?P<name>[A-Za-z_]\w*)?\s*\)\s*\((?P<pargs>[^)]*)\)$"
)


def _split_top_level_commas(s):
    parts, cur, depth = [], [], 0
    for ch in s:
        if ch == "(":
            depth += 1
            cur.append(ch)
        elif ch == ")":
            depth = max(0, depth - 1)
            cur.append(ch)
        elif ch == "," and depth == 0:
            parts.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    if cur:
        parts.append("".join(cur).strip())
    return parts


def _parse_fnptr_param(raw, idx, typedefs):
    m = _FNPTR_PARAM.match(raw.strip())
    if not m:
        return None
    gret = c_to_g(m.group("ret").strip(), typedefs)
    if gret is None:
        return None
    pargs_raw = m.group("pargs").strip()
    gparams = []
    if pargs_raw and pargs_raw.replace(" ", "") != "void":
        for pa in _split_top_level_commas(pargs_raw):
            if not pa:
                continue
            pm = re.match(r"^(?P<ty>.*?)(?P<nm>[A-Za-z_]\w*)?$", pa)
            ty = (pm.group("ty") or "").strip() if pm else pa
            if not ty:
                ty = pa
            gt = c_to_g(ty, typedefs)
            if gt is None:
                gt = c_to_g(pa, typedefs)
            if gt is None:
                return None
            gparams.append(gt)
    nm = m.group("name") or f"cb{idx}"
    if nm in _G_KEYWORDS:
        nm = f"p_{nm}"
    ret_part = "" if gret == "void" else f" -> {gret}"
    return f"{nm}: fn({', '.join(gparams)}){ret_part}"


def parse_header_full(text):
    """Phân tích header C -> (type_decls, fns, skipped) gồm typedef/struct/enum và fn-pointer."""
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    text = re.sub(r"//[^\n]*", " ", text)
    text = re.sub(r"^\s*#(?:\\\r?\n|[^\n])*", " ", text, flags=re.M)

    typedefs = {}
    type_decls = []

    # 1. Trích xuất enum
    for m in _ENUM_DEF.finditer(text):
        ename = m.group("alias") or m.group("tag")
        if not ename:
            continue
        items = []
        for entry in m.group("body").split(","):
            entry = entry.strip()
            if not entry:
                continue
            items.append(f"    {entry},")
        if items:
            typedefs[ename] = ename
            type_decls.append(f"enum {ename} {{\n" + "\n".join(items) + "\n}")

    # 2. Trích xuất typedef alias đơn giản
    for m in _TYPEDEF_ALIAS.finditer(text):
        orig = m.group("orig").strip()
        alias = m.group("alias").strip()
        g = c_to_g(orig, typedefs)
        if g is not None:
            typedefs[alias] = g

    # 3. Trích xuất struct
    for m in _STRUCT_DEF.finditer(text):
        sname = m.group("alias") or m.group("tag")
        if not sname:
            continue
        fields = []
        ok = True
        for stmt in m.group("body").split(";"):
            stmt = stmt.strip()
            if not stmt:
                continue
            fm = re.match(r"^(?P<ty>.*?)\s+(?P<nm>[A-Za-z_]\w*)(?P<arr>\s*\[\s*\d*\s*\])?$", stmt)
            if not fm:
                ok = False
                break
            fty = fm.group("ty").strip() + ("*" if fm.group("arr") else "")
            fnm = fm.group("nm")
            if fnm in _G_KEYWORDS:
                fnm = f"f_{fnm}"
            gt = c_to_g(fty, typedefs)
            if gt is None:
                ok = False
                break
            fields.append(f"    {fnm}: {gt},")
        if ok and fields:
            typedefs[sname] = sname
            type_decls.append(f"struct {sname} {{\n" + "\n".join(fields) + "\n}")

    # Xoá các khối struct/enum để tránh regex hàm khớp nhầm thân struct
    clean_text = _STRUCT_DEF.sub(" ", text)
    clean_text = _ENUM_DEF.sub(" ", clean_text)

    out, skipped = [], []
    for m in _FN.finditer(clean_text):
        name = m.group("name")
        rett = m.group("ret").strip()
        argt = m.group("args").strip()
        if name in ("if", "for", "while", "switch", "return", "sizeof", "typedef"):
            continue
        if "..." in argt:
            skipped.append((name, "hàm biến-đối-số"))
            continue
        gret = c_to_g(rett, typedefs) if rett else None
        if gret is None:
            skipped.append((name, f"kiểu trả về chưa ánh xạ: '{rett}'"))
            continue
        params, bad = [], None
        if argt and argt.replace(" ", "") not in ("void", ""):
            for i, raw in enumerate(_split_top_level_commas(argt)):
                raw = raw.strip()
                if not raw:
                    continue
                if "(" in raw:
                    fp = _parse_fnptr_param(raw, i, typedefs)
                    if fp is None:
                        bad = f"tham số con trỏ hàm {i + 1} chưa ánh xạ: '{raw}'"
                        break
                    params.append(fp)
                    continue
                pm = re.match(r"^(?P<ty>.*?)(?P<nm>[A-Za-z_]\w*)?"
                              r"(?P<arr>\s*\[\s*\d*\s*\])?$", raw)
                ty = (pm.group("ty") or "").strip() if pm else raw
                nm = (pm.group("nm") or "") if pm else ""
                if pm and pm.group("arr"):
                    ty += "*"
                if not ty:
                    ty, nm = raw, ""
                g = c_to_g(ty, typedefs)
                if g is None:
                    g = c_to_g(raw, typedefs)
                    if g is not None:
                        nm = ""
                if g is None:
                    bad = f"tham số {i + 1} chưa ánh xạ: '{raw}'"
                    break
                if not nm or nm in _SKIP_QUALS or c_to_g(nm, typedefs) is not None:
                    nm = f"a{i}"
                elif nm in _G_KEYWORDS:
                    nm = f"p_{nm}"
                params.append(f"{nm}: {g}")
        if bad:
            skipped.append((name, bad))
            continue
        out.append((name, params, gret))
    return type_decls, out, skipped


def parse_header(text):
    """Trả về (danh sách binding, danh sách bị bỏ qua kèm lý do)."""
    _, out, skipped = parse_header_full(text)
    return out, skipped


def main():
    ap = argparse.ArgumentParser(
        description="Sinh khai báo 'extern fn' của G từ header C")
    ap.add_argument("header", help="đường dẫn tới file .h")
    ap.add_argument("--link", help="tên thư viện -> thêm '@link(\"...\")'")
    ap.add_argument("--prefix", default="",
                    help="chỉ lấy hàm có tiền tố này")
    ap.add_argument("--strip-prefix", action="store_true",
                    help="bỏ tiền tố khỏi tên G (dùng '@symbol' giữ tên thật)")
    ap.add_argument("-o", "--output", help="ghi ra file (mặc định: stdout)")
    args = ap.parse_args()

    try:
        with open(args.header, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError as e:
        print(f"gbind: không đọc được '{args.header}': {e}", file=sys.stderr)
        return 1

    type_decls, fns, skipped = parse_header_full(text)
    if args.prefix:
        fns = [f for f in fns if f[0].startswith(args.prefix)]

    lines = [
        f"// Sinh tự động bởi tools/gbind.py từ '{args.header}'",
        "// KIỂM LẠI trước khi dùng: gbind là bộ phân tích thực dụng, không",
        "// phải trình biên dịch C. Chữ ký sai sẽ hỏng ABI lúc chạy.",
        "",
    ]
    if type_decls:
        for td in type_decls:
            lines.append(td)
            lines.append("")
    tag = f'@link("{args.link}") ' if args.link else ""
    for name, params, ret in fns:
        gname = name
        sym = ""
        if args.strip_prefix and args.prefix and name.startswith(args.prefix):
            gname = name[len(args.prefix):] or name
            if gname != name:
                sym = f'@symbol("{name}") '
        r = "" if ret == "void" else f" -> {ret}"
        lines.append(f"{tag}{sym}extern fn {gname}({', '.join(params)}){r}")

    if skipped:
        lines += ["", f"// BỎ QUA {len(skipped)} khai báo (không chắc chắn):"]
        for n, why in skipped[:40]:
            lines.append(f"//   {n}: {why}")
        if len(skipped) > 40:
            lines.append(f"//   ... và {len(skipped) - 40} khai báo nữa")

    text_out = "\n".join(lines) + "\n"
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(text_out)
        print(f"gbind: {len(fns)} hàm -> {args.output} "
              f"({len(skipped)} bỏ qua)", file=sys.stderr)
    else:
        sys.stdout.write(text_out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
