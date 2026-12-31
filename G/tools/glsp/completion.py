"""Mixin cung cấp Completion và SignatureHelp cho DocumentIndex."""

from compiler.lexer import KEYWORDS as _LEX_KEYWORDS

from .constants import (
    COMP_CONSTANT,
    COMP_ENUM,
    COMP_ENUM_MEMBER,
    COMP_FIELD,
    COMP_FUNCTION,
    COMP_INTERFACE,
    COMP_KEYWORD,
    COMP_METHOD,
    COMP_STRUCT,
    COMP_VARIABLE,
    _G_KEYWORDS,
)
from .models import _BUILTIN_SIGS
from .protocol import _extract_receiver_chain, _is_ident_char


class CompletionMixin:
    """Xử lý `textDocument/completion` và `textDocument/signatureHelp`."""

    def complete_at(self, text: str, line0: int, char0: int) -> list:
        """Tạo danh sách `CompletionItem` tại vị trí LSP (0-based)."""
        lines = text.splitlines()
        if not (0 <= line0 < len(lines)):
            return []
        line_txt = lines[line0]
        col = min(max(char0, 0), len(line_txt))
        before = line_txt[:col]

        # Tách phần tiền tố định danh đang gõ dở
        p_start = col
        while p_start > 0 and _is_ident_char(before[p_start - 1]):
            p_start -= 1
        prefix = before[p_start:col]
        prefix_lo = prefix.lower()

        def _match(name: str) -> bool:
            return not prefix_lo or name.lower().startswith(prefix_lo)

        # Kiểm tra toán tử trước tiền tố (`.` hoặc `::`)
        j = p_start - 1
        while j >= 0 and before[j] in " \t":
            j -= 1

        line1 = line0 + 1
        scope = self._enclosing_scope(line1)
        # Khi người dùng thêm dòng mới ngay trong hàm ở bản chưa parse được,
        # nới lỏng biên tìm scope gần nhất ngay trên dòng con trỏ.
        if scope is None and self.scopes:
            above = [sc for sc in self.scopes if sc.start_line <= line1]
            if above:
                scope = max(above, key=lambda sc: sc.start_line)

        # 1. Hoàn thiện biến thể enum sau `::`
        if j >= 1 and before[j - 1:j + 1] == "::":
            k = j - 2
            while k >= 0 and before[k] in " \t":
                k -= 1
            e_end = k + 1
            while k >= 0 and _is_ident_char(before[k]):
                k -= 1
            ename = before[k + 1:e_end]
            items = []
            for sym in self.enum_map.get(ename, []):
                if _match(sym.name):
                    items.append({
                        "label": sym.name,
                        "kind": COMP_ENUM_MEMBER,
                        "detail": sym.hover,
                        "sortText": f"0_{sym.name}",
                    })
            return items

        # 2. Hoàn thiện field & method sau `.`
        if j >= 0 and before[j] == "." and not (j > 0 and before[j - 1] == "."):
            segments = _extract_receiver_chain(before[:j])
            owner = self._resolve_chain_type(segments, scope, line1)
            items = []
            seen = set()
            if owner:
                for fsym in self.struct_fields.get(owner, []):
                    if fsym.name not in seen and _match(fsym.name):
                        seen.add(fsym.name)
                        items.append({
                            "label": fsym.name,
                            "kind": COMP_FIELD,
                            "detail": fsym.hover,
                            "sortText": f"0_{fsym.name}",
                        })
                for msym in self.struct_methods.get(owner, []):
                    if msym.name not in seen and _match(msym.name):
                        seen.add(msym.name)
                        items.append({
                            "label": msym.name,
                            "kind": COMP_METHOD,
                            "detail": msym.hover,
                            "sortText": f"1_{msym.name}",
                        })
                # Thuộc tính tích hợp của str / slice<T>
                if owner == "str" or owner.startswith("slice<"):
                    for prop, ptype in (("len", "int"), ("ptr", "*u8" if owner == "str" else "ptr")):
                        if prop not in seen and _match(prop):
                            seen.add(prop)
                            items.append({
                                "label": prop,
                                "kind": COMP_FIELD,
                                "detail": f"(field) {owner}.{prop}: {ptype}",
                                "sortText": f"0_{prop}",
                            })
            return items

        # 3. Hoàn thiện định danh chung: biến cục bộ/tham số, khai báo cấp cao, từ khóa
        items = []
        seen = set()

        if scope is not None:
            # Ưu tiên bản khai báo gần nhất nếu trùng tên
            local_map = {}
            for loc in scope.locals:
                if loc.line <= line1 or loc.kind == "param":
                    local_map[loc.name] = loc
            for name, loc in local_map.items():
                if name not in seen and _match(name):
                    seen.add(name)
                    items.append({
                        "label": name,
                        "kind": COMP_VARIABLE,
                        "detail": loc.hover,
                        "sortText": f"0_{name}",
                    })

        kind_map = {
            "function": COMP_FUNCTION,
            "struct": COMP_STRUCT,
            "enum": COMP_ENUM,
            "trait": COMP_INTERFACE,
            "const": COMP_CONSTANT,
            "global": COMP_VARIABLE,
        }
        for name, sym in self.top_defs.items():
            if name not in seen and _match(name):
                seen.add(name)
                items.append({
                    "label": name,
                    "kind": kind_map.get(sym.kind, COMP_VARIABLE),
                    "detail": sym.hover,
                    "sortText": f"1_{name}",
                })

        for kw in _G_KEYWORDS:
            if kw not in seen and _match(kw):
                seen.add(kw)
                items.append({
                    "label": kw,
                    "kind": COMP_KEYWORD,
                    "detail": "keyword",
                    "sortText": f"2_{kw}",
                })

        items.sort(key=lambda it: it["sortText"])
        return items


    def signature_help_at(self, text: str, line0: int, char0: int):
        """Phân tích lời gọi hàm/method bao quanh vị trí LSP (0-based) để trả về `SignatureHelp`."""
        raw_lines = text.splitlines(keepends=True)
        if not raw_lines:
            return None
        if line0 < 0 or line0 >= len(raw_lines):
            # Trường hợp con trỏ ở dòng rỗng ngay sau newline cuối
            if line0 == len(raw_lines) and text.endswith("\n"):
                cursor_off = len(text)
            else:
                return None
        else:
            line_start = sum(len(raw_lines[i]) for i in range(line0))
            line_body = raw_lines[line0].rstrip("\r\n")
            cursor_off = line_start + min(max(char0, 0), len(line_body))

        # Quét tiến từ đầu tệp tới cursor_off, bỏ qua chuỗi/ký tự/comment
        stack = []  # list[[delim, open_off, comma_count]]
        i = 0
        n = cursor_off
        in_str = False
        in_char = False
        in_line_comment = False
        block_depth = 0

        while i < n:
            ch = text[i]
            nxt = text[i + 1] if i + 1 < n else ""
            if in_line_comment:
                if ch == "\n":
                    in_line_comment = False
                i += 1
                continue
            if block_depth > 0:
                if ch == "/" and nxt == "*":
                    block_depth += 1
                    i += 2
                elif ch == "*" and nxt == "/":
                    block_depth -= 1
                    i += 2
                else:
                    i += 1
                continue
            if in_str:
                if ch == "\\":
                    i += 2
                elif ch == '"':
                    in_str = False
                    i += 1
                else:
                    i += 1
                continue
            if in_char:
                if ch == "\\":
                    i += 2
                elif ch == "'":
                    in_char = False
                    i += 1
                else:
                    i += 1
                continue

            if ch == "/" and nxt == "/":
                in_line_comment = True
                i += 2
                continue
            if ch == "/" and nxt == "*":
                block_depth = 1
                i += 2
                continue
            if ch == '"':
                in_str = True
                i += 1
                continue
            if ch == "'":
                in_char = True
                i += 1
                continue

            if ch in ("(", "[", "{"):
                stack.append([ch, i, 0])
            elif ch == ",":
                if stack:
                    stack[-1][2] += 1
            elif ch in (")", "]", "}"):
                want = {")": "(", "]": "[", "}": "{"}[ch]
                for k in range(len(stack) - 1, -1, -1):
                    if stack[k][0] == want:
                        del stack[k:]
                        break
            i += 1

        # Tìm khung `(` gần nhất đang mở
        call_frame = None
        for frame in reversed(stack):
            if frame[0] == "(":
                call_frame = frame
                break
        if call_frame is None:
            return None

        open_off = call_frame[1]
        arg_idx = call_frame[2]

        # Trích tên hàm/method ngay trước `(` (hỗ trợ cả generic `<...>`)
        before = text[:open_off].rstrip()
        if before.endswith(">"):
            depth = 1
            k = len(before) - 2
            while k >= 0 and depth > 0:
                c = before[k]
                if c == ">":
                    depth += 1
                elif c == "<":
                    depth -= 1
                elif c in (";", "{", "}", "\n"):
                    depth = -1
                    break
                k -= 1
            if depth == 0:
                before = before[:k + 1].rstrip()

        end_id = len(before)
        start_id = end_id
        while start_id > 0 and _is_ident_char(before[start_id - 1]):
            start_id -= 1
        callee = before[start_id:end_id]
        if not callee:
            return None
        if callee in _LEX_KEYWORDS and callee not in _BUILTIN_SIGS:
            return None

        # Không bật signatureHelp ở dòng khai báo `fn foo(...)`
        prefix_part = before[:start_id].rstrip()
        if prefix_part:
            pk = len(prefix_part)
            while pk > 0 and _is_ident_char(prefix_part[pk - 1]):
                pk -= 1
            prev_word = prefix_part[pk:]
            if prev_word == "fn":
                return None

        line1 = line0 + 1
        scope = self._enclosing_scope(line1)
        if scope is None and self.scopes:
            above = [sc for sc in self.scopes if sc.start_line <= line1]
            if above:
                scope = max(above, key=lambda sc: sc.start_line)

        sig_rec = None
        if prefix_part.endswith(".") and not prefix_part.endswith(".."):
            # Lời gọi method: `receiver.method(`
            dot_line = prefix_part[:-1].rsplit("\n", 1)[-1]
            segments = _extract_receiver_chain(dot_line)
            owner = self._resolve_chain_type(segments, scope, line1)
            if owner and (owner, callee) in self.method_sigs:
                sig_rec = self.method_sigs[(owner, callee)]
        elif prefix_part.endswith("::"):
            # Lời gọi gắn kiểu: `Type::method(`
            tpart = prefix_part[:-2].rstrip()
            tk = len(tpart)
            while tk > 0 and _is_ident_char(tpart[tk - 1]):
                tk -= 1
            owner = tpart[tk:]
            if owner and (owner, callee) in self.method_sigs:
                sig_rec = self.method_sigs[(owner, callee)]
        else:
            sig_rec = self.fn_sigs.get(callee) or _BUILTIN_SIGS.get(callee)

        if sig_rec is None:
            return None

        active_param = min(arg_idx, len(sig_rec.params) - 1) if sig_rec.params else 0
        return {
            "signatures": [
                {
                    "label": sig_rec.label,
                    "parameters": [{"label": p} for p in sig_rec.params],
                }
            ],
            "activeSignature": 0,
            "activeParameter": active_param,
        }
