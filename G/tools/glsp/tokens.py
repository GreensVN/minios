"""Mixin cung cấp Semantic Tokens (`textDocument/semanticTokens/full`)."""

import os

from .constants import _PRIMITIVE_TYPES, _SEM_MOD_BIT, _SEM_TYPE_IDX
from .models import _BUILTIN_SIGS


class SemanticTokensMixin:
    """Xử lý tô màu ngữ nghĩa chuẩn LSP 3.17."""

    def semantic_tokens_full(self, text: str) -> list:
        """Tạo mảng delta 5 phần tử chuẩn LSP 3.17 cho `textDocument/semanticTokens/full`."""
        toks = self._tokenize_safe(text)
        if not toks:
            return []

        real_ap = os.path.abspath(self.real_path) if self.real_path else ""

        # Các dòng khai báo enum/struct/method trong tệp hiện tại để gắn `declaration` chính xác
        enum_decl_lines = set()
        struct_decl_lines = set()
        method_decl_lines = set()
        for sym in self.top_defs.values():
            fap = os.path.abspath(sym.file) if sym.file else real_ap
            if fap != real_ap:
                continue
            if sym.kind == "enum":
                enum_decl_lines.add(sym.line)
            elif sym.kind == "struct":
                struct_decl_lines.add(sym.line)
        for msym in self.methods.values():
            fap = os.path.abspath(msym.file) if msym.file else real_ap
            if fap == real_ap:
                method_decl_lines.add((msym.line, msym.name))
        field_decl_lines = set()
        for fsym in self.fields.values():
            fap = os.path.abspath(fsym.file) if fsym.file else real_ap
            if fap == real_ap:
                field_decl_lines.add((fsym.line, fsym.name))

        def _prev_sig(idx: int):
            k = idx - 1
            while k >= 0 and toks[k].kind == "op" and toks[k].value == ";":
                k -= 1
            return toks[k] if k >= 0 else None

        def _next_sig(idx: int):
            k = idx + 1
            while k < len(toks) and toks[k].kind == "op" and toks[k].value == ";":
                k += 1
            return toks[k] if k < len(toks) else None

        def _is_mut_sym(sym) -> bool:
            return bool(sym and sym.hover.startswith(("let mut ", "(param) mut ", "for mut ")))

        def _is_const_sym(sym) -> bool:
            return bool(sym and (sym.kind == "const" or sym.hover.startswith("const ")))

        MOD_DECL = _SEM_MOD_BIT["declaration"]
        MOD_RO = _SEM_MOD_BIT["readonly"]
        MOD_MUT = _SEM_MOD_BIT["mutable"]
        MOD_STD = _SEM_MOD_BIT["defaultLibrary"]

        raw_entries = []
        seen_pos = set()

        for i, tok in enumerate(toks):
            if tok.kind != "id" or not tok.value or "\n" in tok.value:
                continue
            line0 = max(0, tok.line - 1)
            col0 = max(0, tok.col - 1)
            pos_key = (line0, col0)
            if pos_key in seen_pos:
                continue

            prev = _prev_sig(i)
            nxt = _next_sig(i)
            pv = prev.value if prev else ""
            nv = nxt.value if nxt else ""
            scope = self._enclosing_scope(tok.line)

            ttype = None
            mods = 0

            # 1. Thành viên sau `.` (field hoặc method)
            if pv == ".":
                matched_kind = None
                if scope is not None:
                    for fline, fname, owner, _ in scope.field_hits:
                        if fline == tok.line and fname == tok.value:
                            if (owner, fname) in self.methods:
                                matched_kind = "method"
                            elif (owner, fname) in self.fields:
                                matched_kind = "property"
                            break
                if matched_kind is None:
                    matched_kind = "method" if nv == "(" else "property"
                ttype = matched_kind

            # 2. Thành viên sau `::` (enum variant hoặc static method)
            elif pv == "::":
                ttype = "method" if nv == "(" else "enumMember"
                if ttype == "enumMember":
                    mods |= MOD_RO

            # 3. Định danh ngay sau từ khóa khai báo
            elif pv == "fn":
                if (tok.line, tok.value) in method_decl_lines:
                    ttype = "method"
                else:
                    ttype = "function"
                mods |= MOD_DECL
            elif pv == "struct":
                ttype = "struct"
                mods |= MOD_DECL
            elif pv == "enum":
                ttype = "enum"
                mods |= MOD_DECL
            elif pv == "trait":
                ttype = "interface"
                mods |= MOD_DECL
            elif pv == "const":
                ttype = "variable"
                mods |= MOD_DECL | MOD_RO
            elif pv in ("let", "mut", "for"):
                # Phân biệt tham số `mut x: T` ở dòng header hàm với biến `let mut x`
                if scope is not None and tok.line == scope.start_line and (nv == ":" or tok.value == "self"):
                    ttype = "parameter"
                    mods |= MOD_DECL | (MOD_MUT if pv == "mut" else 0)
                else:
                    ttype = "variable"
                    mods |= MOD_DECL
                    loc = self._find_local(scope, tok.value, tok.line) if scope is not None else None
                    if pv == "mut" or _is_mut_sym(loc):
                        mods |= MOD_MUT

            # 4. Kiểu nguyên thủy tích hợp
            elif tok.value in _PRIMITIVE_TYPES:
                ttype = "type"
                mods |= MOD_STD

            # 5. Khai báo tham số hàm ở dòng header (`(a: int, b: int)` hoặc `(self)`)
            elif scope is not None and tok.line == scope.start_line and (
                (pv in ("(", ",") and nv == ":") or tok.value == "self"
            ):
                loc = self._find_local(scope, tok.value, tok.line)
                ttype = "parameter"
                mods |= MOD_DECL | (MOD_MUT if _is_mut_sym(loc) else 0)

            # 6. Khai báo field struct hoặc key trong struct literal (`{ x: ... }`)
            elif pv in ("{", ",") and nv == ":":
                ttype = "property"
                if (tok.line, tok.value) in field_decl_lines or tok.line in struct_decl_lines:
                    mods |= MOD_DECL

            # 7. Khai báo biến thể enum (`enum Color { Red, Green }`)
            elif tok.line in enum_decl_lines and pv in ("{", ","):
                ttype = "enumMember"
                mods |= MOD_DECL | MOD_RO

            # 8. Biến cục bộ / tham số trong scope
            elif scope is not None and self._find_local(scope, tok.value, tok.line) is not None:
                loc = self._find_local(scope, tok.value, tok.line)
                if loc.kind == "param":
                    ttype = "parameter"
                    if _is_mut_sym(loc):
                        mods |= MOD_MUT
                else:
                    ttype = "variable"
                    if _is_mut_sym(loc):
                        mods |= MOD_MUT
                    if _is_const_sym(loc):
                        mods |= MOD_RO

            # 9. Khai báo cấp cao (hàm, struct, enum, trait, const/global)
            elif tok.value in self.top_defs:
                sym = self.top_defs[tok.value]
                if sym.kind == "function":
                    ttype = "function"
                elif sym.kind == "struct":
                    ttype = "struct"
                elif sym.kind == "enum":
                    ttype = "enum"
                elif sym.kind == "trait":
                    ttype = "interface"
                elif sym.kind == "const":
                    ttype = "variable"
                    mods |= MOD_RO
                else:
                    ttype = "variable"
                    if _is_mut_sym(sym):
                        mods |= MOD_MUT

            # 10. Builtin (`println`, `alloc`, `free`, ...)
            elif tok.value in _BUILTIN_SIGS:
                ttype = "function"
                mods |= MOD_STD

            if ttype is not None:
                seen_pos.add(pos_key)
                raw_entries.append((line0, col0, len(tok.value), _SEM_TYPE_IDX[ttype], mods))

        raw_entries.sort(key=lambda e: (e[0], e[1]))
        data = []
        prev_line = 0
        prev_col = 0
        for line0, col0, length, t_idx, mod_bits in raw_entries:
            d_line = line0 - prev_line
            d_col = (col0 - prev_col) if d_line == 0 else col0
            data.extend((d_line, d_col, length, t_idx, mod_bits))
            prev_line = line0
            prev_col = col0
        return data
