"""JSON-RPC 2.0 framing, chuyển đổi URI/Range và tiện ích phân tích văn bản."""

import dataclasses
import json
import os
import urllib.parse
import urllib.request

from compiler.diag import Diagnostic, FixIt, Label, Span, _file_uri


def uri_to_path(uri: str) -> str:
    """Chuyển `file:///...` URI thành đường dẫn tuyệt đối trên hệ thống tệp."""
    if not uri:
        return ""
    parsed = urllib.parse.urlparse(uri)
    if parsed.scheme != "file":
        return uri
    path = urllib.request.url2pathname(parsed.path)
    if parsed.netloc and parsed.netloc != "localhost":
        path = f"//{parsed.netloc}{path}"
    return os.path.abspath(path)


def path_to_uri(path: str) -> str:
    return _file_uri(path)


def _ranges_overlap(r1: dict, r2: dict) -> bool:
    """Kiểm tra hai LSP Range (0-based) có giao nhau hay chạm nhau không."""
    s1 = (r1["start"]["line"], r1["start"]["character"])
    e1 = (r1["end"]["line"], r1["end"]["character"])
    s2 = (r2["start"]["line"], r2["start"]["character"])
    e2 = (r2["end"]["line"], r2["end"]["character"])
    return not (e1 < s2 or e2 < s1)


def _remap_path(path: str, tmp_ap: str, real_path: str) -> str:
    if path and os.path.abspath(path) == tmp_ap:
        return real_path
    return path


def _remap_span(span: Span, tmp_ap: str, real_path: str) -> Span:
    if span.file and os.path.abspath(span.file) == tmp_ap:
        return Span(real_path, span.line, span.col, span.end_line, span.end_col)
    return span


def _remap_diag(diag: Diagnostic, tmp_ap: str, real_path: str) -> Diagnostic:
    return Diagnostic(
        message=diag.message,
        primary=_remap_span(diag.primary, tmp_ap, real_path),
        phase=diag.phase,
        severity=diag.severity,
        code=diag.code,
        labels=[
            Label(_remap_span(lb.span, tmp_ap, real_path), lb.message, lb.primary)
            for lb in diag.labels
        ],
        notes=list(diag.notes),
        fixes=[
            FixIt(fx.title, _remap_span(fx.span, tmp_ap, real_path), fx.replacement)
            for fx in diag.fixes
        ],
    )


def _is_ident_char(ch: str) -> bool:
    return ch.isalnum() or ch == "_"


def _word_at(text: str, line0: int, char0: int):
    """Trích định danh tại vị trí LSP (0-based).
    Trả về `(word, start_col_1based, end_col_1based, prefix_op)` hoặc `None`."""
    lines = text.splitlines()
    if not (0 <= line0 < len(lines)):
        return None
    line_txt = lines[line0]
    if not line_txt:
        return None
    idx = min(max(char0, 0), len(line_txt) - 1)
    if not _is_ident_char(line_txt[idx]):
        if char0 > 0 and char0 <= len(line_txt) and _is_ident_char(line_txt[char0 - 1]):
            idx = char0 - 1
        else:
            return None
    start = idx
    while start > 0 and _is_ident_char(line_txt[start - 1]):
        start -= 1
    end = idx + 1
    while end < len(line_txt) and _is_ident_char(line_txt[end]):
        end += 1
    word = line_txt[start:end]
    # Kiểm tra toán tử liền trước ('.' hoặc '::') để phân biệt field/method/enum
    prefix_op = ""
    j = start - 1
    while j >= 0 and line_txt[j] in " \t":
        j -= 1
    if j >= 0 and line_txt[j] == ".":
        prefix_op = "."
    elif j >= 1 and line_txt[j - 1:j + 1] == "::":
        prefix_op = "::"
    return word, start + 1, end + 1, prefix_op



def _pos_lt(a: dict, b: dict) -> bool:
    return (a["line"], a["character"]) < (b["line"], b["character"])


def _union_range(r1: dict, r2: dict) -> dict:
    start = r1["start"] if _pos_lt(r1["start"], r2["start"]) else r2["start"]
    end = r2["end"] if _pos_lt(r1["end"], r2["end"]) else r1["end"]
    return {"start": dict(start), "end": dict(end)}


def _line_range(start_line1: int, start_col1: int, end_line1: int, end_col1: int) -> dict:
    sl = max(0, (start_line1 or 1) - 1)
    sc = max(0, (start_col1 or 1) - 1)
    el = max(sl, (end_line1 or start_line1 or 1) - 1)
    ec = max(0, (end_col1 or 1) - 1)
    if el == sl and ec < sc:
        ec = sc
    return {
        "start": {"line": sl, "character": sc},
        "end": {"line": el, "character": ec},
    }


def _extract_receiver_chain(before_dot: str) -> list:
    """Trích chuỗi biểu thức receiver trước dấu `.` thành danh sách segment.
    Ví dụ: `let x = pt` -> `['pt']`; `a.b().c` -> `['a', 'b', 'c']`."""
    s = before_dot.rstrip()
    if not s:
        return []
    segments = []
    i = len(s) - 1
    while i >= 0:
        # Bỏ qua lời gọi hàm `(...)` nếu có ở cuối segment
        if s[i] == ")":
            depth = 1
            i -= 1
            while i >= 0 and depth > 0:
                if s[i] == ")":
                    depth += 1
                elif s[i] == "(":
                    depth -= 1
                i -= 1
            while i >= 0 and s[i] in " \t":
                i -= 1
        end = i + 1
        while i >= 0 and _is_ident_char(s[i]):
            i -= 1
        seg = s[i + 1:end]
        if not seg:
            break
        segments.append(seg)
        while i >= 0 and s[i] in " \t":
            i -= 1
        if i >= 0 and s[i] == "." and not (i > 0 and s[i - 1] == "."):
            i -= 1
            while i >= 0 and s[i] in " \t":
                i -= 1
            continue
        break
    segments.reverse()
    return segments



def read_message(in_stream):
    """Đọc một thông điệp LSP JSON-RPC từ binary stream. Trả None khi EOF."""
    content_length = None
    while True:
        line = in_stream.readline()
        if not line:
            return None
        if line in (b"\r\n", b"\n"):
            break
        try:
            text = line.decode("ascii", errors="replace").strip()
        except Exception:
            continue
        if ":" in text:
            k, v = text.split(":", 1)
            if k.strip().lower() == "content-length":
                try:
                    content_length = int(v.strip())
                except ValueError:
                    return None
    if content_length is None or content_length < 0:
        return None
    body = in_stream.read(content_length)
    if not body or len(body) < content_length:
        return None
    return json.loads(body.decode("utf-8"))


def write_message(out_stream, payload: dict):
    """Ghi một thông điệp LSP JSON-RPC ra binary stream."""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
    out_stream.write(header)
    out_stream.write(body)
    out_stream.flush()
