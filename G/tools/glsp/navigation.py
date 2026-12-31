"""Mixin cung cấp Hover/Definition (`resolve_at`) và `find_references`."""

import os

from .protocol import _word_at, path_to_uri


class NavigationMixin:
    """Xử lý tra cứu định nghĩa, hover và tìm tham chiếu (references/rename)."""

    def resolve_at(self, text: str, line0: int, char0: int):
        """Phân giải ký hiệu tại vị trí LSP (0-based).
        Trả về `(hover_text, SymbolInfo | None, word_lsp_range)` hoặc `None`."""
        w = _word_at(text, line0, char0)
        if w is None:
            return None
        word, scol, ecol, prefix_op = w
        line1 = line0 + 1
        word_range = {
            "start": {"line": line0, "character": scol - 1},
            "end": {"line": line0, "character": ecol - 1},
        }
        scope = self._enclosing_scope(line1)

        # 1. Truy cập field hoặc method sau dấu '.'
        if prefix_op == "." and scope is not None:
            for fline, fname, owner, gt_s in scope.field_hits:
                if fline == line1 and fname == word:
                    if (owner, fname) in self.methods:
                        sym = self.methods[(owner, fname)]
                        return sym.hover, sym, word_range
                    if (owner, fname) in self.fields:
                        sym = self.fields[(owner, fname)]
                        return sym.hover, sym, word_range
                    if gt_s:
                        lbl = f"{owner}.{fname}: {gt_s}" if owner else f".{fname}: {gt_s}"
                        return lbl, None, word_range

        # 2. Biến thể enum sau '::'
        if prefix_op == "::":
            for (ename, vname), sym in self.enum_variants.items():
                if vname == word:
                    return sym.hover, sym, word_range

        # 3. Biến cục bộ / tham số trong hàm hiện tại
        if scope is not None:
            loc = self._find_local(scope, word, line1)
            if loc is not None:
                return loc.hover, loc, word_range

        # 4. Khai báo cấp cao (hàm, struct, enum, trait, const/global)
        if word in self.top_defs:
            sym = self.top_defs[word]
            return sym.hover, sym, word_range

        # 5. Biểu thức đã được Checker suy luận kiểu tại đúng dòng
        if scope is not None:
            for eline, ecol_hit, ename, gt_s, _ in scope.expr_hits:
                if eline == line1 and ename == word and gt_s:
                    return f"{word}: {gt_s}", None, word_range

        return None


    def find_references(self, text: str, line0: int, char0: int,
                        include_declaration: bool = True,
                        open_docs: dict = None) -> list:
        """Tìm tất cả vị trí tham chiếu của ký hiệu tại `(line0, char0)`."""
        res = self.resolve_at(text, line0, char0)
        if res is None or res[1] is None:
            return []
        sym = res[1]
        real_ap = os.path.abspath(self.real_path) if self.real_path else ""
        sym_ap = os.path.abspath(sym.file) if sym.file else real_ap
        open_docs = open_docs or {}

        def _read_text(fpath: str) -> str:
            fap = os.path.abspath(fpath) if fpath else ""
            if fap == real_ap:
                return text
            furi = path_to_uri(fpath)
            if furi in open_docs:
                return open_docs[furi]["text"]
            if fpath and os.path.isfile(fpath):
                try:
                    with open(fpath, encoding="utf-8") as f:
                        return f.read()
                except OSError:
                    return ""
            return ""

        def _prev_sig(toks, idx):
            k = idx - 1
            while k >= 0 and toks[k].kind == "op" and toks[k].value == ";":
                k -= 1
            return toks[k] if k >= 0 else None

        def _next_sig(toks, idx):
            k = idx + 1
            while k < len(toks) and toks[k].kind == "op" and toks[k].value == ";":
                k += 1
            return toks[k] if k < len(toks) else None

        def _is_decl_tok(toks, idx, fpath: str) -> bool:
            tok = toks[idx]
            if (os.path.abspath(fpath) if fpath else "") != sym_ap:
                return False
            if tok.line != sym.line:
                return False
            prev = _prev_sig(toks, idx)
            nxt = _next_sig(toks, idx)
            pv = prev.value if prev else ""
            nv = nxt.value if nxt else ""
            if sym.kind in ("function", "method"):
                return pv == "fn"
            if sym.kind in ("struct", "enum", "trait"):
                return pv == sym.kind
            if sym.kind in ("const", "global", "var"):
                return pv in ("const", "let", "mut", "for")
            if sym.kind == "param":
                return (pv in ("(", ",", "mut") and nv == ":") or tok.value == "self"
            if sym.kind == "field":
                return nv == ":"
            if sym.kind == "enum_variant":
                return pv in ("{", ",")
            return False

        locs = []
        seen = set()

        def _add(fpath: str, tok):
            loc = self._tok_loc(fpath, tok)
            key = (loc["uri"], loc["range"]["start"]["line"], loc["range"]["start"]["character"])
            if key not in seen:
                seen.add(key)
                locs.append(loc)

        # 1. Biến cục bộ / tham số (giới hạn trong FunctionScope hiện tại)
        if sym.kind in ("var", "param"):
            scope = self._enclosing_scope(line0 + 1)
            if scope is None:
                scope = self._enclosing_scope(sym.line)
            if scope is None:
                return []
            toks = self._tokenize_safe(text)
            for i, tok in enumerate(toks):
                if tok.kind != "id" or tok.value != sym.name:
                    continue
                if not (scope.start_line <= tok.line <= scope.end_line):
                    continue
                prev = _prev_sig(toks, i)
                nxt = _next_sig(toks, i)
                pv = prev.value if prev else ""
                nv = nxt.value if nxt else ""
                if pv in (".", "::"):
                    continue
                # Bỏ qua nhãn field trong struct literal (`Point { x: ... }`)
                if tok.line > scope.start_line and pv in ("{", ",") and nv == ":":
                    continue
                if not include_declaration and _is_decl_tok(toks, i, self.real_path):
                    continue
                _add(self.real_path, tok)
            return locs

        # 2. Field của struct
        if sym.kind == "field":
            owner = sym.owner
            # Khai báo trong struct
            if include_declaration and sym.file:
                ftoks = self._tokenize_safe(_read_text(sym.file))
                for i, tok in enumerate(ftoks):
                    if tok.kind == "id" and tok.value == sym.name and _is_decl_tok(ftoks, i, sym.file):
                        _add(sym.file, tok)
            # Truy cập `.field` và khởi tạo `Owner { field: ... }` trong tệp hiện tại
            toks = self._tokenize_safe(text)
            dot_lines = set()
            for sc in self.scopes:
                for fline, fname, fowner, _ in sc.field_hits:
                    if fname == sym.name and (not owner or fowner == owner):
                        dot_lines.add(fline)
            for i, tok in enumerate(toks):
                if tok.kind != "id" or tok.value != sym.name:
                    continue
                prev = _prev_sig(toks, i)
                if prev and prev.value == "." and tok.line in dot_lines:
                    _add(self.real_path, tok)
            # Khởi tạo struct literal `Owner { field: ... }`
            if owner:
                i = 0
                n = len(toks)
                while i < n:
                    if toks[i].kind == "id" and toks[i].value == owner:
                        nxt = _next_sig(toks, i)
                        if nxt and nxt.value == "{":
                            # Duyệt các field cấp 1 bên trong `{ ... }`
                            j = i + 1
                            while j < n and toks[j].value != "{":
                                j += 1
                            depth = 0
                            while j < n:
                                if toks[j].value == "{":
                                    depth += 1
                                elif toks[j].value == "}":
                                    depth -= 1
                                    if depth == 0:
                                        break
                                elif depth == 1 and toks[j].kind == "id" and toks[j].value == sym.name:
                                    p = _prev_sig(toks, j)
                                    nx = _next_sig(toks, j)
                                    if p and p.value in ("{", ",") and nx and nx.value == ":":
                                        _add(self.real_path, toks[j])
                                j += 1
                    i += 1
            return locs

        # 3. Method của struct
        if sym.kind == "method":
            owner = sym.owner
            if include_declaration and sym.file:
                ftoks = self._tokenize_safe(_read_text(sym.file))
                for i, tok in enumerate(ftoks):
                    if tok.kind == "id" and tok.value == sym.name and _is_decl_tok(ftoks, i, sym.file):
                        _add(sym.file, tok)
            toks = self._tokenize_safe(text)
            dot_lines = set()
            for sc in self.scopes:
                for fline, fname, fowner, _ in sc.field_hits:
                    if fname == sym.name and (not owner or fowner == owner):
                        dot_lines.add(fline)
            for i, tok in enumerate(toks):
                if tok.kind == "id" and tok.value == sym.name:
                    prev = _prev_sig(toks, i)
                    if prev and prev.value == "." and tok.line in dot_lines:
                        _add(self.real_path, tok)
            return locs

        # 4. Biến thể enum (`Enum::Variant`)
        if sym.kind == "enum_variant":
            owner = sym.owner
            if include_declaration and sym.file:
                ftoks = self._tokenize_safe(_read_text(sym.file))
                for i, tok in enumerate(ftoks):
                    if tok.kind == "id" and tok.value == sym.name and _is_decl_tok(ftoks, i, sym.file):
                        _add(sym.file, tok)
            toks = self._tokenize_safe(text)
            for i, tok in enumerate(toks):
                if tok.kind == "id" and tok.value == sym.name:
                    p1 = _prev_sig(toks, i)
                    if p1 and p1.value == "::":
                        # Tìm định danh ngay trước `::`
                        k = i - 1
                        while k >= 0 and toks[k] is not p1:
                            k -= 1
                        p0 = _prev_sig(toks, k) if k >= 0 else None
                        if not owner or (p0 and p0.value == owner):
                            _add(self.real_path, tok)
            return locs

        # 5. Khai báo cấp cao: function, struct, enum, trait, const, global
        scan_files = [self.real_path]
        if sym.file and sym_ap != real_ap and os.path.isfile(sym.file):
            scan_files.insert(0, sym.file)

        for fpath in scan_files:
            ftext = _read_text(fpath)
            if not ftext:
                continue
            toks = self._tokenize_safe(ftext)
            is_cur = (os.path.abspath(fpath) if fpath else "") == real_ap
            for i, tok in enumerate(toks):
                if tok.kind != "id" or tok.value != sym.name:
                    continue
                prev = _prev_sig(toks, i)
                nxt = _next_sig(toks, i)
                pv = prev.value if prev else ""
                nv = nxt.value if nxt else ""
                if pv in (".", "::"):
                    continue
                if is_cur:
                    sc = self._enclosing_scope(tok.line)
                    if sc is not None:
                        # Bỏ qua nếu bị che khuất bởi biến cục bộ/tham số cùng tên
                        if any(loc.name == sym.name for loc in sc.locals):
                            continue
                        if tok.line > sc.start_line and pv in ("{", ",") and nv == ":":
                            continue
                if not include_declaration and _is_decl_tok(toks, i, fpath):
                    continue
                _add(fpath, tok)
        return locs
