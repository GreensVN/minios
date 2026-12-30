"""
Hệ thống chẩn đoán có cấu trúc (Structured Diagnostics) cho ngôn ngữ G (v0.30.0).

Thiết kế làm nền trực tiếp cho LSP 3.17 và các công cụ IDE:
  - `Span`: vị trí nguồn 1-based (tệp, dòng, cột, dòng kết thúc, cột kết thúc)
    kèm chuyển đổi sang LSP `Range` 0-based.
  - `Label`: nhãn chính (`^~~~`) hoặc nhãn phụ (`----`) trỏ tới vị trí liên quan
    (vd nơi khai báo biến gốc, nơi gọi `free()` trước đó, nhánh `return` rò rỉ).
  - `FixIt`: đề xuất vá văn bản tự động (Quick Fix / Code Action trong LSP).
  - `Diagnostic`: đối tượng chẩn đoán thống nhất hỗ trợ:
      * hiển thị terminal có màu (`render_text`),
      * xuất JSON có cấu trúc (`--diag-format=json`, `to_json`),
      * xuất đúng chuẩn LSP 3.17 (`to_lsp`).

Quy ước dải mã lỗi / cảnh báo:
  E0001-E0099 : Từ vựng (lexer)
  E0100-E0199 : Cú pháp (parser)
  E0200-E0299 : Module / import (driver)
  E0300-E0499 : Kiểu & ngữ nghĩa (checker)
  E0500-E0599 : Hạ mã G-IR, verifier, backend
  W0100-W0199 : Cảnh báo ngữ nghĩa (biến không dùng, mut thừa, mã chết)
  W0200-W0299 : Cảnh báo an toàn bộ nhớ G-IR CFG (UAF, double-free, leak)
"""

from dataclasses import dataclass, field
import os


def _file_uri(path: str) -> str:
    if not path:
        return ""
    ap = os.path.abspath(path).replace("\\", "/")
    if not ap.startswith("/"):
        ap = "/" + ap
    return f"file://{ap}"


@dataclass(frozen=True)
class Span:
    file: str
    line: int = 0
    col: int = 0
    end_line: int = 0
    end_col: int = 0

    def norm_end(self):
        el = self.end_line if self.end_line >= self.line and self.end_line > 0 else self.line
        if el == self.line:
            ec = self.end_col if self.end_col > self.col else (self.col + 1 if self.col > 0 else 0)
        else:
            ec = self.end_col if self.end_col > 0 else 1
        return el, ec

    def to_dict(self) -> dict:
        el, ec = self.norm_end()
        return {
            "file": self.file,
            "line": self.line,
            "col": self.col,
            "end_line": el,
            "end_col": ec,
        }

    def to_lsp_range(self) -> dict:
        """LSP 3.17 Range (0-based line & character)."""
        el, ec = self.norm_end()
        sl = max(0, self.line - 1)
        sc = max(0, self.col - 1)
        el0 = max(0, el - 1)
        ec0 = max(0, ec - 1)
        return {
            "start": {"line": sl, "character": sc},
            "end": {"line": el0, "character": ec0},
        }


@dataclass(frozen=True)
class Label:
    span: Span
    message: str = ""
    primary: bool = False

    def to_dict(self) -> dict:
        return {
            "span": self.span.to_dict(),
            "message": self.message,
            "primary": self.primary,
        }


@dataclass(frozen=True)
class FixIt:
    title: str
    span: Span
    replacement: str

    def to_dict(self) -> dict:
        return {
            "title": self.title,
            "span": self.span.to_dict(),
            "replacement": self.replacement,
        }

    def to_lsp_action(self) -> dict:
        uri = _file_uri(self.span.file)
        return {
            "title": self.title,
            "kind": "quickfix",
            "edit": {
                "changes": {
                    uri: [
                        {
                            "range": self.span.to_lsp_range(),
                            "newText": self.replacement,
                        }
                    ]
                }
            },
        }


def infer_code(phase: str, severity: str, msg: str) -> str:
    """Suy ra mã chẩn đoán chuẩn hóa khi điểm phát lỗi chưa truyền `code` tường minh."""
    m = (msg or "").lower()
    if severity == "warning":
        if "có thể use-after-free" in m or "có thể double-free" in m:
            return "W0204"
        if "use-after-free" in m:
            return "W0201"
        if "double-free" in m:
            return "W0202"
        if "rò rỉ bộ nhớ" in m:
            return "W0203"
        if "khai báo 'mut' nhưng không bao giờ được gán" in m:
            return "W0102"
        if "được khai báo nhưng không dùng" in m:
            return "W0101"
        return "W0100"

    if phase == "từ vựng":
        if "chuỗi" in m:
            return "E0001"
        if "ký tự" in m:
            return "E0002"
        return "E0003"
    if phase == "cú pháp":
        if "for" in m:
            return "E0102"
        return "E0101"
    if phase == "module":
        return "E0201"
    if phase in ("hạ mã IR", "IR"):
        return "E0501"
    if phase == "backend":
        return "E0502"

    # Kiểu / ngữ nghĩa (E0300-E0499)
    if "bất biến" in m or "không có 'mut'" in m or "không phải biến 'mut'" in m or ("không thể gán" in m and "kiểu" not in m):
        return "E0303"
    if "chưa khai báo" in m or "không tìm thấy" in m or "không tồn tại" in m:
        return "E0302"
    if "freestanding" in m or "target" in m or "năng lực" in m or "kiến trúc" in m:
        return "E0320"
    if "trait" in m or "impl" in m or "result" in m or "generic" in m or "toán tử '?'" in m:
        return "E0330"
    if "struct" in m or "trường" in m or "method" in m or "enum" in m:
        return "E0310"
    if "đối số" in m or "tham số" in m:
        return "E0304"
    if "kiểu" in m or "trả về" in m or "ép" in m:
        return "E0301"
    return "E0300"


@dataclass
class Diagnostic:
    message: str
    primary: Span
    phase: str = "kiểu/ngữ nghĩa"
    severity: str = "error"     # "error" | "warning" | "note"
    code: str = ""
    labels: list = field(default_factory=list)   # list[Label] (nhãn phụ)
    notes: list = field(default_factory=list)    # list[str]
    fixes: list = field(default_factory=list)    # list[FixIt]

    def __post_init__(self):
        if not self.code:
            self.code = infer_code(self.phase, self.severity, self.message)

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "severity": self.severity,
            "phase": self.phase,
            "message": self.message,
            "span": self.primary.to_dict(),
            "labels": [lb.to_dict() for lb in self.labels],
            "notes": list(self.notes),
            "fixes": [fx.to_dict() for fx in self.fixes],
        }

    def to_lsp(self) -> dict:
        sev_map = {"error": 1, "warning": 2, "note": 3}
        rel = []
        for lb in self.labels:
            rel.append({
                "location": {
                    "uri": _file_uri(lb.span.file),
                    "range": lb.span.to_lsp_range(),
                },
                "message": lb.message,
            })
        out = {
            "range": self.primary.to_lsp_range(),
            "severity": sev_map.get(self.severity, 1),
            "code": self.code,
            "source": "gc",
            "message": self.message,
        }
        if rel:
            out["relatedInformation"] = rel
        if self.fixes:
            out["data"] = {
                "codeActions": [fx.to_lsp_action() for fx in self.fixes]
            }
        return out


def _lookup_source(sources: dict, path: str) -> str:
    if not sources or not path:
        return ""
    ap = os.path.abspath(path)
    entry = sources.get(ap) or sources.get(path)
    if entry is None:
        return ""
    return entry[1] if isinstance(entry, tuple) else entry


def _render_snippet(span: Span, src: str, marker_char: str, label_msg: str,
                    color_code: str, cyan: str, rst: str) -> str:
    lines = (src or "").splitlines()
    if not (1 <= span.line <= len(lines)):
        return ""
    line_txt = lines[span.line - 1].replace("\t", " ")
    gutter = f"{span.line:>5}"
    _, ec = span.norm_end()
    width = max(1, (ec - span.col) if (span.end_line in (0, span.line) and ec > span.col) else 1)
    caret = marker_char if width == 1 else (marker_char + "~" * (width - 1))
    pad = " " * max(0, span.col - 1)
    tail = f" {label_msg}" if label_msg else ""
    return (
        f"\n {cyan}{gutter} |{rst} {line_txt}"
        f"\n {cyan}      |{rst} {pad}{color_code}{caret}{tail}{rst}"
    )


def render_text(diag: Diagnostic, sources: dict = None, color: bool = True) -> str:
    """Hiển thị một `Diagnostic` ra văn bản terminal (hỗ trợ mã lỗi, span phụ, note, fix-it)."""
    if color:
        RED = "\033[1;31m"
        YEL = "\033[1;33m"
        BOLD = "\033[1m"
        CYAN = "\033[36m"
        GRN = "\033[32m"
        RST = "\033[0m"
    else:
        RED = YEL = BOLD = CYAN = GRN = RST = ""

    is_err = diag.severity == "error"
    col_sev = RED if is_err else YEL
    kind_vn = "lỗi" if is_err else ("cảnh báo" if diag.severity == "warning" else "ghi chú")
    code_tag = f"[{diag.code}] " if diag.code else ""
    head = (
        f"{BOLD}{diag.primary.file}:{diag.primary.line}:{diag.primary.col}:{RST} "
        f"{col_sev}{code_tag}{kind_vn} {diag.phase}:{RST} {diag.message}"
    )

    parts = [head]
    p_src = _lookup_source(sources, diag.primary.file)
    snip = _render_snippet(diag.primary, p_src, "^", "", col_sev, CYAN, RST)
    if snip:
        parts.append(snip)

    for lb in diag.labels:
        l_src = _lookup_source(sources, lb.span.file)
        if lb.span.file and lb.span.file != diag.primary.file:
            parts.append(f"\n {CYAN}  -->{RST} {lb.span.file}:{lb.span.line}:{lb.span.col}")
        lsnip = _render_snippet(lb.span, l_src, "-", lb.message, CYAN, CYAN, RST)
        if lsnip:
            parts.append(lsnip)
        elif lb.message:
            parts.append(f"\n {CYAN}      ={RST} {lb.message} ({lb.span.file}:{lb.span.line}:{lb.span.col})")

    for note in diag.notes:
        parts.append(f"\n {CYAN}      ={RST} ghi chú: {note}")

    for fx in diag.fixes:
        parts.append(f"\n {GRN}      ={RST} gợi ý sửa: {fx.title}")

    return "".join(parts)
