#!/usr/bin/env python3
"""
gfmt — Bộ định dạng mã nguồn chuẩn cho ngôn ngữ G.

Dùng chung trực tiếp với Language Server `tools/glsp/` (`textDocument/formatting`)
để bảo đảm kết quả định dạng giữa CLI, CI và VS Code luôn đồng nhất 100%.

CÁCH DÙNG
=========
    python3 tools/gfmt.py file.g                 # in bản đã định dạng ra stdout
    python3 tools/gfmt.py -w file.g src/         # ghi đè tại chỗ (quét đệ quy *.g)
    python3 tools/gfmt.py --check src/           # kiểm tra cho CI (exit 1 nếu chưa chuẩn)
    python3 tools/gfmt.py --diff file.g          # in unified diff
    python3 tools/gfmt.py --stdin < file.g       # đọc từ stdin
"""

import argparse
import difflib
import os
import sys

# Đảm bảo import được `compiler.*` dù chạy từ thư mục nào
_G_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _G_ROOT not in sys.path:
    sys.path.insert(0, _G_ROOT)

from compiler import driver  # noqa: E402
from compiler.lexer import (  # noqa: E402
    KEYWORDS as _LEX_KEYWORDS,
    MULTI_OPS as _MULTI_OPS,
    SINGLE_OPS as _SINGLE_OPS,
    THREE_OPS as _THREE_OPS,
)

_FMT_BINARY_OPS = {
    "=", "==", "!=", "<=", ">=", "&&", "||", "<<", ">>",
    "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<=", ">>=",
    "+", "-", "*", "/", "%", "<", ">", "&", "|", "^", "->", "=>",
}
_FMT_UNARY_PREV_OPS = _FMT_BINARY_OPS | {
    "(", "[", "{", ",", ";", ":", "..", "..=", "!", "~",
}
_FMT_UNARY_PREV_KWS = {
    "return", "let", "mut", "const", "if", "else", "while",
    "for", "in", "match", "as", "try",
}
_FMT_SPACE_BEFORE_PAREN_KWS = {
    "if", "while", "for", "match", "return", "in", "as", "else",
}
_FMT_GENERIC_PREV_KWS = {"fn", "struct", "enum", "trait", "impl", "as"}
_FMT_GENERIC_PREV_OPS = {":", "->", "*", ",", "<"}

_SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv"}


def _tokenize_fmt_line(line: str, block_depth: int):
    """Tách 1 dòng nguồn G thành chuỗi `(kind, text)` bảo toàn nguyên vẹn chuỗi/ký tự/comment.
    Trả về `(tokens, new_block_depth)`."""
    tokens = []
    i = 0
    n = len(line)
    if block_depth > 0:
        start = 0
        while i < n and block_depth > 0:
            if line[i:i + 2] == "/*":
                block_depth += 1
                i += 2
            elif line[i:i + 2] == "*/":
                block_depth -= 1
                i += 2
            else:
                i += 1
        tokens.append(("comment_cont", line[start:i]))

    while i < n:
        ch = line[i]
        if ch in " \t\r":
            i += 1
            continue
        # Line comment
        if ch == "/" and i + 1 < n and line[i + 1] == "/":
            tokens.append(("comment", line[i:].rstrip()))
            break
        # Block comment (hỗ trợ lồng nhau)
        if ch == "/" and i + 1 < n and line[i + 1] == "*":
            start = i
            block_depth = 1
            i += 2
            while i < n and block_depth > 0:
                if line[i:i + 2] == "/*":
                    block_depth += 1
                    i += 2
                elif line[i:i + 2] == "*/":
                    block_depth -= 1
                    i += 2
                else:
                    i += 1
            tokens.append(("comment", line[start:i]))
            continue
        # String literal
        if ch == '"':
            start = i
            i += 1
            while i < n:
                if line[i] == "\\":
                    i += 2
                elif line[i] == '"':
                    i += 1
                    break
                else:
                    i += 1
            tokens.append(("str", line[start:i]))
            continue
        # Char literal
        if ch == "'":
            start = i
            i += 1
            while i < n:
                if line[i] == "\\":
                    i += 2
                elif line[i] == "'":
                    i += 1
                    break
                else:
                    i += 1
            tokens.append(("char", line[start:i]))
            continue
        # Identifier / Keyword
        if ch.isalpha() or ch == "_":
            start = i
            i += 1
            while i < n and (line[i].isalnum() or line[i] == "_"):
                i += 1
            word = line[start:i]
            tokens.append(("kw" if word in _LEX_KEYWORDS else "id", word))
            continue
        # Number literal (hỗ trợ hex/bin/oct/float/exponent)
        if ch.isdigit():
            start = i
            i += 1
            while i < n and (line[i].isalnum() or line[i] == "_"):
                i += 1
            if i < n and line[i] == "." and (i + 1 < n and line[i + 1].isdigit()):
                i += 1
                while i < n and (line[i].isalnum() or line[i] == "_"):
                    i += 1
            if i < n and line[i - 1] in ("e", "E") and line[i] in ("+", "-"):
                i += 1
                while i < n and (line[i].isdigit() or line[i] == "_"):
                    i += 1
            tokens.append(("num", line[start:i]))
            continue
        # Operators (3 -> 2 -> 1 ký tự)
        if i + 3 <= n and line[i:i + 3] in _THREE_OPS:
            tokens.append(("op", line[i:i + 3]))
            i += 3
            continue
        if i + 2 <= n and line[i:i + 2] in _MULTI_OPS:
            tokens.append(("op", line[i:i + 2]))
            i += 2
            continue
        if ch in _SINGLE_OPS:
            tokens.append(("op", ch))
            i += 1
            continue
        # Ký tự lạ (giữ nguyên)
        tokens.append(("raw", ch))
        i += 1

    return tokens, block_depth


def _is_generic_open(tokens: list, idx: int) -> bool:
    """Kiểm tra token `<` tại `idx` là mở danh sách generic `<T>` chứ không phải phép so sánh."""
    if idx == 0:
        return False
    prev_k, prev_v = tokens[idx - 1]
    is_impl_kw = (prev_k == "kw" and prev_v == "impl")
    if prev_k != "id" and not is_impl_kw:
        return False
    depth = 1
    found_close = False
    close_j = -1
    for j in range(idx + 1, len(tokens)):
        tk, tv = tokens[j]
        if tk == "op" and tv == "<":
            depth += 1
        elif tk == "op" and tv == ">":
            depth -= 1
            if depth == 0:
                found_close = True
                close_j = j
                break
        elif tk == "op" and tv in (";", "{", "}", "&&", "||", "=", "==", "!=", "<=", ">="):
            return False
    if not found_close:
        return False
    if close_j + 1 < len(tokens):
        nk, nv = tokens[close_j + 1]
        if nk == "op" and nv in ("(", "::"):
            return True
    if is_impl_kw or prev_v == "slice":
        return True
    if idx >= 2:
        pp_k, pp_v = tokens[idx - 2]
        if pp_k == "kw" and pp_v in _FMT_GENERIC_PREV_KWS:
            return True
        if pp_k == "op" and pp_v in _FMT_GENERIC_PREV_OPS:
            return True
    if prev_v[0].isupper():
        return True
    return False


_FMT_ARRAY_TYPE_PREV_OPS = {":", "->", "*", ",", "(", "<", "["}


def _is_array_type_close(tokens: list, close_idx: int) -> bool:
    """Kiểm tra `]` tại `close_idx` là dấu đóng kích thước của kiểu mảng `[N]T` (hoặc `[M][N]T`)."""
    if close_idx <= 0 or tokens[close_idx] != ("op", "]"):
        return False
    if close_idx + 1 >= len(tokens):
        return False
    nk, nv = tokens[close_idx + 1]
    if not (nk == "id" or (nk == "kw" and nv == "fn") or (nk == "op" and nv in ("*", "["))):
        return False

    depth = 1
    open_idx = -1
    for j in range(close_idx - 1, -1, -1):
        tk, tv = tokens[j]
        if tk == "op" and tv == "]":
            depth += 1
        elif tk == "op" and tv == "[":
            depth -= 1
            if depth == 0:
                open_idx = j
                break
        elif depth == 1 and tk == "op" and tv in (",", ";"):
            # Array literal `[a, b]` hoặc `[v; N]`, không phải kiểu mảng `[N]T`
            return False
    if open_idx < 0:
        return False
    if open_idx == 0:
        return True

    pk, pv = tokens[open_idx - 1]
    if pk == "op" and pv == "]":
        return _is_array_type_close(tokens, open_idx - 1)
    if pk == "op" and pv in _FMT_ARRAY_TYPE_PREV_OPS:
        return True
    if pk == "kw" and pv == "as":
        return True
    return False


def _format_tokens_inline(tokens: list) -> str:
    """Ghép danh sách token của 1 dòng theo chuẩn khoảng trắng của ngôn ngữ G."""
    out = []
    angle_depth = 0
    prev_was_generic_close = False
    in_lambda_params = False
    for idx, (kind, val) in enumerate(tokens):
        if idx == 0:
            out.append(val)
            if kind == "op" and val == "<" and _is_generic_open(tokens, idx):
                angle_depth += 1
            prev_was_generic_close = False
            continue

        prev_k, prev_v = tokens[idx - 1]

        def _is_unary_at(pos: int) -> bool:
            tk, tv = tokens[pos]
            if tk != "op" or tv not in ("-", "!", "~", "*", "&"):
                return False
            if pos == 0:
                return True
            pk, pv = tokens[pos - 1]
            if tv == "*" and pk == "op" and pv == "]" and _is_array_type_close(tokens, pos - 1):
                return True
            if pk == "op" and pv in _FMT_UNARY_PREV_OPS:
                return True
            if pk == "kw" and pv in _FMT_UNARY_PREV_KWS:
                return True
            return False

        is_generic_close = (kind == "op" and val == ">" and angle_depth > 0)
        is_generic_open = (kind == "op" and val == "<" and _is_generic_open(tokens, idx))
        is_lambda_close = (kind == "op" and val == "|" and in_lambda_params)
        is_lambda_open = (
            kind == "op" and val == "|" and not in_lambda_params and (
                idx == 0
                or (prev_k == "op" and prev_v in _FMT_UNARY_PREV_OPS)
                or (prev_k == "kw" and prev_v in _FMT_UNARY_PREV_KWS)
            )
        )

        need_space = True

        if kind == "comment":
            need_space = True
        elif prev_k in ("comment", "comment_cont"):
            need_space = True
        elif (kind == "op" and val in (".", "::", "..", "..=")) or (
            prev_k == "op" and prev_v in (".", "::", "..", "..=")
        ):
            need_space = False
        elif is_generic_open or is_generic_close:
            need_space = False
        elif prev_k == "op" and prev_v == "<" and angle_depth > 0:
            need_space = False
        elif is_lambda_close or (prev_k == "op" and prev_v == "|" and in_lambda_params):
            need_space = False
        elif prev_k == "op" and prev_v in ("@", "(", "["):
            need_space = False
        elif prev_k == "op" and prev_v == "]" and _is_array_type_close(tokens, idx - 1):
            need_space = False
        elif _is_unary_at(idx - 1):
            need_space = False
        elif kind == "op" and val in (")", "]", ",", ";", ":", "?"):
            need_space = False
        elif kind == "op" and val == "(":
            if prev_was_generic_close:
                need_space = False
            elif prev_k == "kw" and prev_v in _FMT_SPACE_BEFORE_PAREN_KWS:
                need_space = True
            elif prev_k == "op" and prev_v in (_FMT_BINARY_OPS | {",", ":", ";", "{"}):
                need_space = True
            else:
                need_space = False
        elif kind == "op" and val == "[":
            if prev_k in ("id", "num", "str", "char") or (prev_k == "op" and prev_v in (")", "]")):
                need_space = False
            else:
                need_space = True
        elif kind == "op" and val == "}":
            need_space = not (prev_k == "op" and prev_v == "{")
        elif kind == "op" and val == "{":
            need_space = not (prev_k == "op" and prev_v in ("(", "[", "{"))

        if need_space:
            out.append(" ")
        out.append(val)

        if is_generic_open:
            angle_depth += 1
        elif is_generic_close:
            angle_depth -= 1
        if is_lambda_open:
            in_lambda_params = True
        elif is_lambda_close:
            in_lambda_params = False
        prev_was_generic_close = is_generic_close

    return "".join(out)


def format_g_source(text: str, tab_size: int = 4, insert_spaces: bool = True) -> str:
    """Định dạng mã nguồn G chuẩn hóa thụt lề, khoảng trắng, bảo toàn comment và bất biến."""
    if not text or not text.strip():
        return ""
    unit = (" " * max(1, int(tab_size))) if insert_spaces else "\t"
    raw_lines = text.splitlines()
    out_lines = []
    indent = 0
    block_depth = 0
    prev_blank = True

    for raw in raw_lines:
        was_in_block = block_depth > 0
        if not raw.strip() and not was_in_block:
            if not prev_blank:
                out_lines.append("")
                prev_blank = True
            continue

        tokens, new_block_depth = _tokenize_fmt_line(raw, block_depth)

        if was_in_block and (len(tokens) == 1 and tokens[0][0] == "comment_cont"):
            out_lines.append(raw.rstrip())
            block_depth = new_block_depth
            prev_blank = False
            continue

        leading_closes = 0
        for tk, tv in tokens:
            if tk == "op" and tv in ("}", ")", "]"):
                leading_closes += 1
            else:
                break

        line_indent = max(0, indent - leading_closes)
        is_dot_cont = bool(tokens) and tokens[0] == ("op", ".")
        emit_indent = line_indent + 1 if is_dot_cont else line_indent
        formatted_body = _format_tokens_inline(tokens)
        out_lines.append((unit * emit_indent) + formatted_body)
        prev_blank = False

        net = 0
        for pos, (tk, tv) in enumerate(tokens):
            if pos < leading_closes:
                continue
            if tk == "op" and tv in ("{", "(", "["):
                net += 1
            elif tk == "op" and tv in ("}", ")", "]"):
                net -= 1
        indent = max(0, line_indent + net)
        block_depth = new_block_depth

    while out_lines and out_lines[-1] == "":
        out_lines.pop()
    if not out_lines:
        return ""
    return "\n".join(out_lines) + "\n"


def _collect_g_files(paths: list) -> list:
    """Thu thập danh sách tệp `.g` từ các đường dẫn tệp hoặc thư mục (đệ quy, đã sắp xếp)."""
    result = []
    seen = set()
    for p in paths:
        if os.path.isdir(p):
            for root, dirs, files in os.walk(p):
                dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not d.startswith("."))
                for fn in sorted(files):
                    if fn.endswith(".g"):
                        full = os.path.join(root, fn)
                        ap = os.path.abspath(full)
                        if ap not in seen:
                            seen.add(ap)
                            result.append(full)
        else:
            ap = os.path.abspath(p)
            if ap not in seen:
                seen.add(ap)
                result.append(p)
    return result


def main(argv=None, stdin=None, stdout=None, stderr=None) -> int:
    in_s = stdin if stdin is not None else sys.stdin
    out_s = stdout if stdout is not None else sys.stdout
    err_s = stderr if stderr is not None else sys.stderr

    ap = argparse.ArgumentParser(
        prog="gfmt",
        description="Bộ định dạng mã nguồn chuẩn cho ngôn ngữ G",
    )
    ap.add_argument("paths", nargs="*", help="Tệp .g hoặc thư mục cần định dạng (hoặc '-' cho stdin)")
    ap.add_argument("-w", "--write", action="store_true",
                    help="Ghi đè kết quả đã định dạng trực tiếp vào tệp")
    ap.add_argument("--check", action="store_true",
                    help="Chỉ kiểm tra (không ghi tệp), trả mã thoát 1 nếu có tệp chưa chuẩn")
    ap.add_argument("--diff", action="store_true",
                    help="In unified diff cho các tệp cần chỉnh sửa")
    ap.add_argument("--stdin", action="store_true",
                    help="Đọc mã nguồn từ stdin")
    ap.add_argument("--tab-size", type=int, default=4,
                    help="Số khoảng trắng mỗi mức thụt lề (mặc định: 4)")
    ap.add_argument("--tabs", action="store_true",
                    help="Dùng ký tự tab (\\t) thay vì khoảng trắng")
    ap.add_argument("--version", action="version", version=f"gfmt {driver.VERSION}")
    args = ap.parse_args(argv)

    use_stdin = args.stdin or (len(args.paths) == 1 and args.paths[0] == "-")
    insert_spaces = not args.tabs

    if use_stdin:
        src = in_s.read()
        formatted = format_g_source(src, tab_size=args.tab_size, insert_spaces=insert_spaces)
        changed = (formatted != src)
        if args.diff and changed:
            diff_lines = difflib.unified_diff(
                src.splitlines(keepends=True),
                formatted.splitlines(keepends=True),
                fromfile="<stdin> (before)",
                tofile="<stdin> (after)",
            )
            out_s.writelines(diff_lines)
        elif not args.check:
            out_s.write(formatted)
        if args.check:
            return 1 if changed else 0
        return 0

    if not args.paths:
        err_s.write("gfmt: cần truyền đường dẫn tệp/thư mục hoặc --stdin\n")
        return 2

    files = _collect_g_files(args.paths)
    if not files:
        return 0

    unformatted = []
    for fpath in files:
        if not os.path.isfile(fpath):
            err_s.write(f"gfmt: không tìm thấy tệp '{fpath}'\n")
            return 2
        with open(fpath, "r", encoding="utf-8") as f:
            src = f.read()
        formatted = format_g_source(src, tab_size=args.tab_size, insert_spaces=insert_spaces)
        changed = (formatted != src)
        if changed:
            unformatted.append(fpath)
        if args.diff and changed:
            diff_lines = difflib.unified_diff(
                src.splitlines(keepends=True),
                formatted.splitlines(keepends=True),
                fromfile=f"{fpath} (before)",
                tofile=f"{fpath} (after)",
            )
            out_s.writelines(diff_lines)
        elif args.write:
            if changed:
                with open(fpath, "w", encoding="utf-8") as f:
                    f.write(formatted)
        elif args.check:
            if changed:
                out_s.write(f"{fpath}\n")
        else:
            out_s.write(formatted)

    if args.check and unformatted:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
