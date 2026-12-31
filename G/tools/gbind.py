#!/usr/bin/env python3
"""
gbind — sinh khai báo 'extern fn' của G từ header C (.h) và mã hợp ngữ NASM (.asm).

VÌ SAO LÀ CÔNG CỤ RIÊNG, KHÔNG PHẢI TÍNH NĂNG CỦA COMPILER
==========================================================
Đây chính là ranh giới G-Core / G-Ext: **core không được biết** về hệ sinh thái
nào cả. Ở dạng công cụ ngoài, `gbind` chỉ sinh mã G dùng các cơ chế công khai
(`extern fn`, `pub extern fn`, `@link`, `@symbol`) nên có thể mở rộng cho C,
NASM hoặc hệ sinh thái khác mà **không đụng vào trình biên dịch**.

CÁCH DÙNG
=========
    python3 tools/gbind.py /usr/include/zlib.h --link z -o zlib.g
    python3 tools/gbind.py my.h --prefix my_ --strip-prefix --pub -o my.g
    python3 tools/gbind.py boot/interrupts.asm --pub --exclude halt -o kernel/asm_bindings.g

CHÚ THÍCH TRONG NASM (.asm)
===========================
Mặc định mọi ký hiệu `global <tên>` (kể cả sinh từ `%macro`) được ánh xạ thành
`extern fn <tên>()` (không tham số, trả về `void`). Có thể chỉ định chữ ký G
hoặc bỏ qua bằng chú thích `; @gbind:` ngay trên dòng `global` hoặc dòng liền trước:
    ; @gbind: fn(ptr: *u8)
    global load_gdt
    global halt            ; @gbind: ignore
"""

import argparse
import os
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
            fm = re.match(r"^(?P<ty>.*?[\s\*])(?P<nm>[A-Za-z_]\w*)(?P<arr>\s*\[\s*\d*\s*\])?$", stmt)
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


# ---------- Bộ phân tích NASM (.asm) ----------

_NASM_MACRO_START = re.compile(
    r"^\s*%macro\s+(?P<name>[A-Za-z_]\w*)\s+(?P<argc>\d+)(?:\s|$)", re.I
)
_NASM_MACRO_END = re.compile(r"^\s*%endmacro\b", re.I)
_NASM_GLOBAL = re.compile(r"^\s*global\s+(?P<syms>.+)$", re.I)
_GBIND_DIRECTIVE = re.compile(r"@gbind\s*:\s*(?P<spec>.+?)\s*$")
_GBIND_FN_SPEC = re.compile(
    r"^fn\s*\((?P<params>[^)]*)\)(?:\s*->\s*(?P<ret>.+))?$"
)


def _parse_gbind_annotation(comment: str):
    """Phân tích `; @gbind: ...`.
    Trả về:
      - `None` nếu không có chú thích `@gbind:`
      - `("ignore", None)` nếu là `@gbind: ignore`
      - `("sig", (params_list, ret_str))` nếu là `@gbind: fn(...) [-> R]`
      - `("error", reason)` nếu cú pháp không hợp lệ.
    """
    m = _GBIND_DIRECTIVE.search(comment)
    if not m:
        return None
    spec = m.group("spec").strip()
    if spec.lower() in ("ignore", "skip"):
        return ("ignore", None)
    fm = _GBIND_FN_SPEC.match(spec)
    if not fm:
        return ("error", f"chú thích @gbind không hợp lệ: '{spec}'")
    raw_params = fm.group("params").strip()
    params = [p.strip() for p in _split_top_level_commas(raw_params) if p.strip()] if raw_params else []
    ret = (fm.group("ret") or "void").strip()
    return ("sig", (params, ret))


def _expand_nasm_macro_globals(macro_body_globals, macro_args):
    """Thay thế `%1`, `%2`, ... trong các dòng `global` của macro NASM."""
    expanded = []
    for pat in macro_body_globals:
        sym = pat
        for idx, val in enumerate(macro_args, 1):
            sym = sym.replace(f"%{idx}", val)
        if "%" not in sym:
            expanded.append(sym)
    return expanded


def parse_nasm(text: str):
    """Phân tích tệp NASM (.asm) -> `(fns, skipped)`.

    Hỗ trợ:
    - Khai báo `global foo`, `global a, b`, `global foo:function`
    - Macro `%macro NAME N ... global isr%1 ... %endmacro` và lời gọi macro ở cấp ngoài
    - Chú thích chữ ký `; @gbind: fn(ptr: *u8) -> u32` hoặc `; @gbind: ignore`
      đặt cùng dòng với `global` hoặc trên dòng chú thích liền trước.
    """
    macros = {}  # name -> (argc, list[global_sym_pattern])
    in_macro = None
    macro_globals = []
    top_lines = []

    for raw_line in text.splitlines():
        code, sep, comment = raw_line.partition(";")
        if in_macro is not None:
            if _NASM_MACRO_END.match(code):
                mname, margc = in_macro
                macros[mname] = (margc, macro_globals)
                in_macro = None
                macro_globals = []
                continue
            gm = _NASM_GLOBAL.match(code)
            if gm:
                for item in gm.group("syms").split(","):
                    sym = item.strip().split(":", 1)[0].strip()
                    if sym:
                        macro_globals.append(sym)
            continue

        ms = _NASM_MACRO_START.match(code)
        if ms:
            in_macro = (ms.group("name"), int(ms.group("argc")))
            macro_globals = []
            continue

        top_lines.append((code, comment if sep else ""))

    out, skipped = [], []
    seen = set()
    pending_ann = None

    def _emit_symbol(sym_name: str, ann):
        if sym_name in seen:
            return
        seen.add(sym_name)
        if not re.match(r"^[A-Za-z_]\w*$", sym_name):
            skipped.append((sym_name, "tên ký hiệu không hợp lệ trong G"))
            return
        if sym_name in _G_KEYWORDS:
            skipped.append((sym_name, "trùng từ khóa của G"))
            return
        if ann is not None:
            kind, val = ann
            if kind == "ignore":
                skipped.append((sym_name, "bỏ qua theo @gbind: ignore"))
                return
            if kind == "error":
                skipped.append((sym_name, val))
                return
            params, ret = val
            out.append((sym_name, params, ret))
            return
        out.append((sym_name, [], "void"))

    for code, comment in top_lines:
        stripped = code.strip()
        inline_ann = _parse_gbind_annotation(comment) if comment else None

        if not stripped:
            if inline_ann is not None:
                pending_ann = inline_ann
            elif not comment.strip():
                pending_ann = None
            continue

        ann = inline_ann if inline_ann is not None else pending_ann
        pending_ann = None

        gm = _NASM_GLOBAL.match(stripped)
        if gm:
            for item in gm.group("syms").split(","):
                sym = item.strip().split(":", 1)[0].strip()
                if sym:
                    _emit_symbol(sym, ann)
            continue

        # Kiểm tra lời gọi macro NASM: `MACRO_NAME arg1, arg2`
        parts = stripped.split(None, 1)
        mname = parts[0]
        if mname in macros:
            margc, mglobals = macros[mname]
            if mglobals:
                raw_args = parts[1] if len(parts) > 1 else ""
                margs = [a.strip() for a in raw_args.split(",") if a.strip()] if raw_args else []
                if len(margs) >= margc:
                    for sym in _expand_nasm_macro_globals(mglobals, margs):
                        _emit_symbol(sym, ann)

    return out, skipped


def _detect_mode(path: str, mode: str) -> str:
    if mode != "auto":
        return mode
    ext = os.path.splitext(path)[1].lower()
    if ext in (".asm", ".s", ".inc", ".nasm"):
        return "nasm"
    return "c"


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Sinh khai báo 'extern fn' của G từ header C (.h) hoặc NASM (.asm)")
    ap.add_argument("inputs", nargs="+", help="đường dẫn tới file .h hoặc .asm")
    ap.add_argument("--mode", choices=("auto", "c", "nasm"), default="auto",
                    help="chế độ phân tích: auto (theo đuôi file), c hoặc nasm")
    ap.add_argument("--link", help="tên thư viện -> thêm '@link(\"...\")'")
    ap.add_argument("--prefix", default="",
                    help="chỉ lấy hàm có tiền tố này")
    ap.add_argument("--strip-prefix", action="store_true",
                    help="bỏ tiền tố khỏi tên G (dùng '@symbol' giữ tên thật)")
    ap.add_argument("--pub", action="store_true",
                    help="thêm 'pub' trước khai báo struct/enum sinh ra")
    ap.add_argument("--exclude", action="append", default=[],
                    help="bỏ qua ký hiệu (lặp lại hoặc phân tách bằng dấu phẩy)")
    ap.add_argument("-o", "--output", help="ghi ra file (mặc định: stdout)")
    args = ap.parse_args(argv)

    excludes = set()
    for item in args.exclude:
        for name in item.split(","):
            n = name.strip()
            if n:
                excludes.add(n)

    all_type_decls = []
    all_fns = []
    all_skipped = []
    seen_fns = set()

    for inp in args.inputs:
        try:
            with open(inp, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError as e:
            print(f"gbind: không đọc được '{inp}': {e}", file=sys.stderr)
            return 1

        mode = _detect_mode(inp, args.mode)
        if mode == "nasm":
            fns, skipped = parse_nasm(text)
            type_decls = []
        else:
            type_decls, fns, skipped = parse_header_full(text)

        all_type_decls.extend(type_decls)
        for fn in fns:
            if fn[0] in excludes:
                all_skipped.append((fn[0], "bỏ qua theo --exclude"))
                continue
            if fn[0] in seen_fns:
                continue
            seen_fns.add(fn[0])
            all_fns.append(fn)
        all_skipped.extend(skipped)

    if args.prefix:
        all_fns = [f for f in all_fns if f[0].startswith(args.prefix)]

    src_list = ", ".join(args.inputs)
    pub_kw = "pub " if args.pub else ""
    lines = [
        f"// Sinh tự động bởi tools/gbind.py từ '{src_list}'",
        "// KIỂM LẠI trước khi dùng: gbind là bộ phân tích thực dụng.",
        "// Chữ ký sai sẽ hỏng ABI lúc chạy.",
        "",
    ]
    if all_type_decls:
        for td in all_type_decls:
            lines.append(f"{pub_kw}{td}" if pub_kw else td)
            lines.append("")
    tag = f'@link("{args.link}") ' if args.link else ""
    for name, params, ret in all_fns:
        gname = name
        sym = ""
        if args.strip_prefix and args.prefix and name.startswith(args.prefix):
            gname = name[len(args.prefix):] or name
            if gname != name:
                sym = f'@symbol("{name}") '
        r = "" if ret == "void" else f" -> {ret}"
        lines.append(f"{tag}{sym}extern fn {gname}({', '.join(params)}){r}")

    if all_skipped:
        lines += ["", f"// BỎ QUA {len(all_skipped)} khai báo (không chắc chắn hoặc bị lọc):"]
        for n, why in all_skipped[:40]:
            lines.append(f"//   {n}: {why}")
        if len(all_skipped) > 40:
            lines.append(f"//   ... và {len(all_skipped) - 40} khai báo nữa")

    text_out = "\n".join(lines) + "\n"
    if args.output:
        out_dir = os.path.dirname(os.path.abspath(args.output))
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(text_out)
        print(f"gbind: {len(all_fns)} hàm -> {args.output} "
              f"({len(all_skipped)} bỏ qua)", file=sys.stderr)
    else:
        sys.stdout.write(text_out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
