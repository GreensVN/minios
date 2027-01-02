"""Thu thập khai báo cấp cao (struct, enum, fn, global, @attr và phân tích mutates_self)."""

import copy
import re
from .. import ast_nodes as A
from .. import types as T
from .. import target as _tgt
from .. import target as TG
from .. import diag as D
from .common import (
    BUILTINS,
    LIBC_NAMES,
    CheckError,
    CheckErrors,
    _CTAbort,
    _CTReturn,
    _FLOAT_SPECS,
    _FMT_FLAGS_RE,
    _FMT_KEYS,
    _FMT_TYPE_CHARS,
    _HEAP_STR_METHODS,
    _HOSTED_ONLY,
    _INT_SPECS,
    _OS_BIT_SAME,
    _OS_BIT_TO_INT,
    _OS_CR_READ,
    _OS_CR_WRITE,
    _OS_NULLARY_VOID,
    _OS_PORT_OUT,
    _copy_targs,
    count_placeholders,
    edit_distance,
    extract_placeholders,
    suggest,
)


class DeclsMixin:
    # ---------- thuộc tính @ (ABI/bố cục cho phát triển hệ điều hành) ----------
    # tên -> (đích hợp lệ, số đối số, loại đối số)  loại: None | 'int' | 'str'
    _ATTR_TABLE = {
        "packed":    ({"struct"}, 0, None),
        "align":     ({"struct", "fn", "global"}, 1, "int"),
        "aligned":   ({"struct", "fn", "global"}, 1, "int"),
        "naked":     ({"fn"}, 0, None),
        "noreturn":  ({"fn"}, 0, None),
        "interrupt": ({"fn"}, 0, None),
        "inline":    ({"fn"}, 0, None),
        "used":      ({"fn", "global"}, 0, None),
        "section":   ({"fn", "global"}, 1, "str"),
        # FFI: '@link("m")' trên 'extern fn' -> tự thêm '-lm' khi liên kết.
        # Nhờ vậy ràng buộc thư viện nằm NGAY CẠNH khai báo, không phải nhớ
        # truyền cờ ở dòng lệnh mỗi lần build.
        "link":      ({"fn", "global"}, 1, "str"),
        # '@symbol("tên_thật")' — tên ký hiệu ở thư viện khác tên hàm G.
        "symbol":    ({"fn", "global"}, 1, "str"),
        # '@export' — giữ nguyên tên ký hiệu C ABI (không đổi tên) và xuất
        # linkage ngoài (không static) để liên kết từ Assembly / file .g khác.
        "export":    ({"fn", "global"}, 0, None),
    }

    def validate_attrs(self, attrs, kind, node):
        seen = {}
        for a in attrs:
            if a.name in ("link", "symbol") and kind == "fn":
                if not getattr(node, "is_extern", False):
                    self.err(
                        f"'@{a.name}' chỉ dùng cho khai báo 'extern fn' "
                        f"(hàm định nghĩa ở thư viện ngoài)", a)
            if a.name == "export" and getattr(node, "is_extern", False):
                self.err(
                    "'@export' không dùng cho khai báo 'extern' "
                    "(chỉ áp dụng cho hàm/biến định nghĩa tại đây để xuất ký hiệu)", a)
        for a in attrs:
            if a.name in seen:
                self.err(f"thuộc tính '@{a.name}' bị lặp lại", a)
            seen[a.name] = a
            spec = self._ATTR_TABLE.get(a.name)
            if spec is None:
                sug = suggest(a.name, set(self._ATTR_TABLE))
                msg = f"thuộc tính '@{a.name}' không nhận ra"
                if sug:
                    msg += f" — có phải '@{sug}'?"
                self.err(msg, a)
            targets, arity, argkind = spec
            if kind not in targets:
                self.err(
                    f"thuộc tính '@{a.name}' không áp dụng cho {kind} "
                    f"(chỉ: {', '.join(sorted(targets))})", a)
            if len(a.args) != arity:
                self.err(
                    f"thuộc tính '@{a.name}' cần {arity} đối số, nhận {len(a.args)}", a)
            if argkind == "int":
                v = self._fold_const_int(a.args[0])
                if v is None or v <= 0 or (v & (v - 1)) != 0:
                    self.err(
                        f"'@{a.name}' cần một hằng số nguyên dương là LUỸ THỪA CỦA "
                        f"HAI (vd 8, 16, 4096)", a)
            elif argkind == "str":
                if not isinstance(a.args[0], A.StrLit):
                    self.err(f"'@{a.name}' cần một chuỗi literal "
                             f"(vd '@{a.name}(\".text.boot\")')", a)
        if "align" in seen and "aligned" in seen:
            self.err("'@align' và '@aligned' là một — chỉ dùng một trong hai",
                     seen["aligned"])
        if "naked" in seen and "inline" in seen:
            self.err("'@naked' không kết hợp được với '@inline' (hàm naked không "
                     "có prologue/epilogue để inline)", seen["inline"])
        if kind == "fn" and "naked" in seen:
            self._check_naked_fn(node, seen["naked"])

    def _check_naked_fn(self, fn: A.Function, attr):
        """Hàm @naked KHÔNG có prologue/epilogue: C chỉ cho phép thân là asm
        thuần (gcc: 'basic asm' only) — biến cục bộ, biểu thức hay 'return' sẽ
        sinh mã dùng stack/thanh ghi chưa thiết lập (UB / lỗi gcc khó hiểu)."""
        if fn.name == "main":
            self.err("'main' không thể là @naked (điểm vào hosted cần "
                     "prologue/epilogue chuẩn)", attr)
            return
        if fn.is_extern or fn.body is None:
            return
        if fn.ret is not None and self.resolve(fn.ret).kind != "void":
            self.err(f"hàm @naked '{fn.name}' không thể khai báo kiểu trả về — "
                     f"không có epilogue C để trả giá trị; đặt kết quả vào "
                     f"thanh ghi bằng asm và bỏ '-> T'", attr)
        for st in fn.body:
            if not isinstance(st, A.Asm):
                self.err(f"thân hàm @naked '{fn.name}' chỉ được chứa khối "
                         f"'asm {{ ... }}' (gcc không cho phép mã C khác trong "
                         f"hàm naked)", st)
                break


    # ---------- thu thập khai báo ----------
    def _extract_generic_structs(self):
        """Tách KHUÔN struct generic khỏi prog.items (giống hàm generic).

        Khuôn không phải kiểu thật: 'Pair<A,B>' chỉ thành struct khi có bộ kiểu
        cụ thể. Để nó lọt vào collect_types sẽ sinh 'kiểu chưa biết: A'."""
        for it in list(self.prog.items):
            if isinstance(it, A.StructDef) and getattr(it, "type_params", None):
                if it.name in self.generic_structs or it.name in self.generic_enums:
                    self.err(f"struct generic '{it.name}' được định nghĩa "
                             f"nhiều lần", it)
                self.generic_structs[it.name] = it
                self.prog.items.remove(it)
            elif isinstance(it, A.EnumDef) and getattr(it, "type_params", None):
                if it.name in self.generic_enums or it.name in self.generic_structs:
                    self.err(f"enum generic '{it.name}' được định nghĩa "
                             f"nhiều lần", it)
                self.generic_enums[it.name] = it
                self.prog.items.remove(it)
        # 'impl' cho struct/enum generic cũng phải chờ (self là kiểu chưa biết).
        for it in list(self.prog.items):
            if isinstance(it, A.Impl) and (
                    it.struct in self.generic_structs
                    or it.struct in self.generic_enums):
                self.generic_impls.setdefault(it.struct, []).append(it)
                self.prog.items.remove(it)

    def collect_types(self):
        # Lượt 1: đăng ký TÊN struct/enum trước để cho phép tham chiếu tiến (forward).
        for it in self.prog.items:
            if isinstance(it, (A.StructDef, A.EnumDef)):
                self.cur_file = getattr(it, "src_file", None)
                kind = "struct" if isinstance(it, A.StructDef) else "enum"
                # Trùng tên kiểu (struct-struct, enum-enum, struct-enum, hay đè
                # lên kiểu nguyên thuỷ) -> C 'redefinition'/'conflicting types'.
                if it.name in self.structs or it.name in self.enums:
                    prev = "struct" if it.name in self.structs else "enum"
                    self.err(f"{kind} '{it.name}' được định nghĩa nhiều lần "
                             f"(đã có {prev} cùng tên)", it)
                if it.name in T.PRIMITIVES:
                    self.err(f"không thể đặt tên {kind} là '{it.name}' (trùng kiểu "
                             f"nguyên thuỷ)", it)
            if isinstance(it, A.StructDef):
                self.structs.setdefault(it.name, {})
                self.struct_order.setdefault(it.name, [])
            elif isinstance(it, A.EnumDef):
                self.enums.setdefault(it.name, {})
        # 'Allocator' là struct DỰNG SẴN (bảng hàm trong g_runtime.h). Khai báo
        # ở đây để người dùng viết được 'fn f(a: Allocator)' mà không cần import,
        # nhưng KHÔNG cho phép định nghĩa lại (đã bị chặn ở vòng kiểm trùng tên).
        if "Allocator" not in self.structs:
            self.structs["Allocator"] = {"ctx": T.ptr_of(T.U8)}
            self.struct_order["Allocator"] = ["ctx"]
            self._builtin_structs = {"Allocator"}
        self.type_names = (set(T.PRIMITIVES) | set(self.structs) | set(self.enums))
        # Lượt 2: điền nội dung (giờ resolve thấy mọi tên kiểu).
        for it in self.prog.items:
            self.cur_file = getattr(it, "src_file", None)
            if isinstance(it, A.StructDef):
                if getattr(it, "_registered", False):
                    continue
                for f in it.fields:
                    if f.name in self.structs[it.name]:
                        self.err(
                            f"struct '{it.name}' có trường trùng tên '{f.name}'",
                            getattr(f, "type", None) or it)
                    self.structs[it.name][f.name] = self.resolve(f.type)
                    self.struct_order[it.name].append(f.name)
                # Ghi lại @packed/@align(N) cho việc tính BỐ CỤC (layout.py).
                sa = {}
                for a in (getattr(it, "attrs", None) or []):
                    an = getattr(a, "name", "")
                    if an == "packed":
                        sa["packed"] = True
                    elif an == "align":
                        # Attr lưu đối số trong 'args' (danh sách node), không
                        # phải 'arg'. Gấp hằng để lấy N.
                        av = (getattr(a, "args", None) or [None])[0]
                        n = self._fold_const_int(av) if av is not None else None
                        if n:
                            sa["align"] = int(n)
                if sa:
                    self.struct_attrs[it.name] = sa
            elif isinstance(it, A.EnumDef):
                # Ghi DẦN vào chính dict đã tạo ở lượt 1 (không tạo dict mới), để
                # một biến thể tham chiếu được biến thể TRƯỚC trong cùng enum khi
                # gấp hằng (vd 'enum E { A = 1 << 2, B, C = A + 10 }').
                table = self.enums[it.name]
                nxt = 0
                for vname, vval in it.variants:
                    if vname in table:
                        self.err(
                            f"enum '{it.name}' có biến thể trùng tên '{vname}'", it)
                    if vname in self.enum_of_variant:
                        self.err(
                            f"biến thể '{vname}' đã thuộc enum "
                            f"'{self.enum_of_variant[vname]}' — tên biến thể phải "
                            f"duy nhất trên toàn chương trình (C dùng chung không "
                            f"gian tên cho hằng enum)", it)
                    # Giá trị biến thể là một BIỂU THỨC HẰNG (không chỉ literal):
                    # '1 << 2', 'A + 10', '-1', tên hằng... Gấp về số nguyên để
                    # bảng enum của checker KHỚP giá trị C thật. (Trước đây chỉ
                    # nhận IntLit/-IntLit nên mọi biểu thức khác bị ghi sai giá
                    # trị -> sai cỡ mảng '[V]int', sai gấp comptime, và nhãn
                    # 'case' trùng giá trị không được khử -> lỗi biên dịch C.)
                    if vval is not None:
                        folded = self._fold_const_int(vval)
                        if folded is not None:
                            nxt = folded
                        # Không gấp được (vd 'sizeof' struct): giữ bộ đếm tự tăng
                        # như cũ — codegen vẫn phát sinh đúng biểu thức cho C.
                    table[vname] = nxt
                    self.enum_of_variant[vname] = it.name
                    nxt += 1
                raw_pl = getattr(it, "payloads", None) or {}
                pl_map = {}
                for vname, ptypes in raw_pl.items():
                    pl_map[vname] = [self.resolve(pt) for pt in ptypes]
                if pl_map:
                    self.enum_payloads[it.name] = pl_map
                    self.tagged_enums.add(it.name)
        self._check_struct_value_cycles()

    def _check_struct_value_cycles(self):
        """Bắt struct chứa CHÍNH NÓ theo GIÁ TRỊ (trực tiếp hoặc gián tiếp) — kích
        thước vô hạn, C báo 'field has incomplete type' khó hiểu. Trường con trỏ
        (*T), con trỏ phần tử ([N]*T) và con trỏ hàm KHÔNG tạo chu trình (đủ một
        forward-decl). Mảng-theo-giá-trị '[N]T' VẪN nhúng theo giá trị nên tính."""
        tdefs = {it.name: it for it in self.prog.items
                 if isinstance(it, A.StructDef)
                 or (isinstance(it, A.EnumDef) and it.name in self.tagged_enums)}
        # Cạnh phụ thuộc theo-giá-trị: name -> {tên struct/tagged-enum nhúng trực tiếp}.
        deps = {}
        for name, node in tdefs.items():
            d = set()
            if isinstance(node, A.StructDef):
                type_nodes = [f.type for f in node.fields]
            else:
                type_nodes = [pt for pts in (getattr(node, "payloads", None) or {}).values()
                              for pt in pts]
            for ft in type_nodes:
                if (ft.ptr == 0 and getattr(ft, "elem_ptr", 0) == 0
                        and not getattr(ft, "is_fn", False)
                        and ft.name in tdefs):
                    d.add(ft.name)
            deps[name] = d
        # DFS tìm chu trình; báo lỗi tại kiểu đầu tiên (theo thứ tự khai báo).
        WHITE, GRAY, BLACK = 0, 1, 2
        color = {n: WHITE for n in tdefs}

        def visit(n, path):
            color[n] = GRAY
            for m in deps[n]:
                if color[m] == GRAY:
                    cyc = path[path.index(m):] + [m] if m in path else [n, m]
                    chain = " -> ".join(cyc)
                    who = tdefs[n]
                    kind_s = "enum" if isinstance(who, A.EnumDef) else "struct"
                    self.cur_file = getattr(who, "src_file", None)
                    self.err(
                        f"{kind_s} '{n}' chứa chính nó theo giá trị (chu trình "
                        f"{chain}) — kích thước vô hạn; dùng con trỏ '*{m}' để phá "
                        f"vòng", who)
                if color[m] == WHITE:
                    visit(m, path + [m])
            color[n] = BLACK

        for n in tdefs:
            if color[n] == WHITE:
                visit(n, [n])

    def collect_funcs(self):
        # Hàm GENERIC là KHUÔN, không phải hàm thật: tách ra khỏi đường kiểm tra
        # thường (kiểu 'T' chưa phân giải được). Mỗi lời gọi sẽ NHÂN BẢN khuôn
        # với kiểu cụ thể — xem _instantiate_generic.
        for it in list(self.prog.items):
            if isinstance(it, A.Function) and getattr(it, "type_params", None):
                if it.name in self.generic_funcs:
                    self.err(f"hàm generic '{it.name}' được định nghĩa nhiều "
                             f"lần", it)
                self.generic_funcs[it.name] = it
                self.prog.items.remove(it)
        for it in self.prog.items:
            if isinstance(it, A.Function):
                self.cur_file = getattr(it, "src_file", None)
                # Hàm G (có thân, không 'extern') trùng tên hàm libc -> lỗi C khó
                # hiểu về sau. Báo sớm bằng chẩn đoán G rõ ràng.
                _conflict = ({"memcpy", "memmove", "memset", "memcmp", "strlen"}
                             if self.freestanding else LIBC_NAMES)
                if (it.body is not None and not it.is_extern
                        and it.name in _conflict):
                    self.err(
                        f"tên hàm '{it.name}' trùng với hàm thư viện chuẩn C "
                        f"(runtime nạp sẵn) — đổi tên (vd '{it.name}_g' hoặc một "
                        f"tên khác) để tránh xung đột khi biên dịch", it)
                # Định nghĩa trùng (cả hai có thân) sinh lỗi redefinition trong C.
                # Một prototype 'extern' + một định nghĩa thì hợp lệ.
                prev = self.func_defs.get(it.name)
                if (prev is not None and prev.body is not None
                        and it.body is not None):
                    self.err(f"hàm '{it.name}' được định nghĩa nhiều lần", it)
                elif prev is not None and (prev.is_extern or it.is_extern):
                    # Hai khai báo cùng tên (extern + extern / extern + định
                    # nghĩa) phải CÙNG chữ ký — C báo 'conflicting types'.
                    sig_prev = self._sig_text(prev)
                    sig_new = self._sig_text(it)
                    if sig_prev != sig_new:
                        self.err(
                            f"'{it.name}' được khai báo lại với chữ ký khác: "
                            f"trước là 'fn {it.name}{sig_prev}', nay là "
                            f"'fn {it.name}{sig_new}'", it)
                self.register_func(it)
            elif isinstance(it, A.TraitDef):
                self.cur_file = getattr(it, "src_file", None)
                if it.name in self.traits and not getattr(self.traits[it.name], "_builtin", False):
                    self.err(f"trait '{it.name}' được định nghĩa nhiều lần", it)
                if it.name in self.structs or it.name in self.enums:
                    self.err(f"'{it.name}' đã là tên struct/enum — không dùng "
                             f"lại làm tên trait", it)
                self.traits[it.name] = it
            elif isinstance(it, A.Impl):
                if getattr(it, "_registered", False):
                    continue          # bản nhân của struct generic: đã đăng ký
                self.cur_file = getattr(it, "src_file", None)
                if it.trait is not None and it.trait not in self.traits:
                    sug = suggest(it.trait, set(self.traits))
                    msg = f"'impl {it.trait} for {it.struct}': không có trait " \
                          f"tên '{it.trait}'"
                    if sug:
                        msg += f" — có phải '{sug}'?"
                    self.err(msg, it)
                if it.trait is not None:
                    self.trait_impls.setdefault(it.struct, set()).add(it.trait)
                if it.struct not in self.structs and it.struct not in self.enums:
                    sug = suggest(it.struct, set(self.structs) | set(self.enums))
                    msg = f"'impl {it.struct}': không có struct/enum tên '{it.struct}'"
                    if sug:
                        msg += f" — có phải '{sug}'?"
                    self.err(msg, it)
                self.methods.setdefault(it.struct, {})
                self_map = {"Self": A.Type(it.struct, line=it.line, col=it.col)}
                for m in it.methods:
                    for p in m.params:
                        self._subst_type_inplace(p.type, self_map)
                    self._subst_type_inplace(m.ret, self_map)
                    if m.body is not None:
                        self._subst_body(m.body, self_map)
                    if m.name in self.methods[it.struct]:
                        self.err(
                            f"method '{it.struct}.{m.name}' được định nghĩa "
                            f"nhiều lần", m)
                    # Method TĨNH (không có 'self' đầu tiên): gọi qua 'Type.name(...)'.
                    m.is_static = not (m.params and m.params[0].name == "self")
                    if it.struct in self.enums and not m.is_static:
                        # 'self' của method trên enum là *Enum (parser đặt ptr=1)
                        # — giữ nguyên, codegen cast như struct.
                        pass
                    self.methods[it.struct][m.name] = m

    # ---------- phân tích: method có ghi vào *self không? ----------
    def method_mutates_self(self, struct, mname, _stack=None) -> bool:
        """True nếu method ghi vào đối tượng nhận (qua self.field = ..., self[i]=...,
        *self = ..., hoặc gọi method-tự-sửa khác trên self). Dùng để cấm gọi
        method-sửa trên giá trị bất biến ('let'). Có nhớ kết quả (memoize)."""
        cache = getattr(self, "_mut_cache", None)
        if cache is None:
            cache = self._mut_cache = {}
        key = (struct, mname)
        if key in cache:
            return cache[key]
        m = self.methods.get(struct, {}).get(mname)
        if m is None or m.body is None:
            cache[key] = False
            return False
        _stack = _stack or set()
        if key in _stack:          # đệ quy: giả định không-sửa để hội tụ
            return False
        _stack.add(key)
        result = self._body_mutates_self(m.body, struct, _stack)
        _stack.discard(key)
        cache[key] = result
        return result

    def _body_mutates_self(self, body, struct, stack) -> bool:
        for st in body:
            if self._stmt_mutates_self(st, struct, stack):
                return True
        return False

    def _stmt_mutates_self(self, st, struct, stack) -> bool:
        if isinstance(st, A.Assign):
            if self._target_is_self_storage(st.target):
                return True
        if isinstance(st, A.ExprStmt):
            return self._call_mutates_self(st.expr, struct, stack)
        if isinstance(st, A.Let):
            return st.value is not None and self._call_mutates_self(st.value, struct, stack)
        if isinstance(st, A.Return):
            return st.value is not None and self._call_mutates_self(st.value, struct, stack)
        if isinstance(st, A.If):
            return (self._body_mutates_self(st.then, struct, stack)
                    or (st.els is not None and self._body_mutates_self(st.els, struct, stack)))
        if isinstance(st, (A.While, A.Loop, A.For, A.ForEach, A.Block)):
            return self._body_mutates_self(getattr(st, "body", []), struct, stack)
        if isinstance(st, A.Match):
            return any(self._body_mutates_self(b, struct, stack) for _, _, b in st.arms)
        if isinstance(st, A.Defer):
            return self._stmt_mutates_self(st.stmt, struct, stack)
        return False

    @staticmethod
    def _target_is_self_storage(tgt) -> bool:
        """Đích gán có nằm TRONG bộ nhớ của *self không? self.x / self[i] / *self
        thì CÓ (sửa đối tượng nhận). Nhưng self.ptr_field[i] đi qua một con trỏ
        khác -> KHÔNG sửa chính *self."""
        e = tgt
        while True:
            if isinstance(e, A.Ident):
                return e.name == "self"
            if isinstance(e, A.FieldAccess):
                # self.field: nếu field là con trỏ và ta deref nó thì không tính,
                # nhưng FieldAccess trực tiếp (self.x = ...) là sửa self.
                bt = getattr(e.base, "gtype", None)
                if bt is not None and bt.kind == "ptr" and not (
                        isinstance(e.base, A.Ident) and e.base.name == "self"):
                    return False   # ghi qua con trỏ trung gian khác
                e = e.base
                continue
            if isinstance(e, A.Index):
                bt = getattr(e.base, "gtype", None)
                # index qua con trỏ/mảng-động (heap) -> không phải bộ nhớ *self
                if bt is not None and (bt.kind in ("ptr", "str") or
                                       (bt.kind == "array" and bt.n == "dyn")):
                    return False
                e = e.base
                continue
            if isinstance(e, A.Unary) and e.op == "*":
                return isinstance(e.operand, A.Ident) and e.operand.name == "self"
            return False

    def _call_mutates_self(self, e, struct, stack) -> bool:
        """Biểu thức có chứa lời gọi method-tự-sửa trên 'self' không?"""
        if isinstance(e, A.Call) and isinstance(e.func, A.FieldAccess):
            recv = e.func.base
            if isinstance(recv, A.Ident) and recv.name == "self":
                if self.method_mutates_self(struct, e.func.field, stack):
                    return True
        # quét đệ quy các nhánh con để bắt lời gọi lồng
        for child in self._expr_children(e):
            if self._call_mutates_self(child, struct, stack):
                return True
        return False

    @staticmethod
    def _expr_children(e):
        if isinstance(e, A.Binary):
            return [e.left, e.right]
        if isinstance(e, A.Unary):
            return [e.operand]
        if isinstance(e, A.Ternary):
            return [e.cond, e.then, e.els]
        if isinstance(e, A.Call):
            return [e.func] + list(e.args)
        if isinstance(e, A.Index):
            return [e.base, e.index]
        if isinstance(e, A.FieldAccess):
            return [e.base]
        if isinstance(e, A.Cast):
            return [e.expr]
        return []

    def collect_globals(self):
        # Khai báo trước MỌI tên global (UNKNOWN) để tham chiếu chéo không lỗi.
        # Đồng thời bắt KHAI BÁO TRÙNG: hai global cùng tên (hoặc global trùng tên
        # một hàm) sinh 'redefinition'/'redeclared' trong C — báo sớm bằng lỗi G.
        for it in self.prog.items:
            if isinstance(it, A.GlobalVar):
                self.cur_file = getattr(it, "src_file", None)
                if it.name in self.globals:
                    self.err(
                        f"biến toàn cục '{it.name}' được khai báo nhiều lần", it)
                if it.name in self.funcs:
                    self.err(
                        f"biến toàn cục '{it.name}' trùng tên với một hàm đã "
                        f"khai báo", it)
                self.globals[it.name] = (T.UNKNOWN, it.mutable and not it.is_const)
        for it in self.prog.items:
            if isinstance(it, A.GlobalVar):
                self.cur_file = getattr(it, "src_file", None)
                if it.type is not None:
                    gt = self.resolve(it.type)
                    if it.value is not None:
                        vt = self.infer(it.value)
                        if not self.assignable(gt, vt):
                            self.err(
                                f"không thể gán giá trị kiểu '{self.tyname(vt)}' "
                                f"cho '{it.name}: {self.tyname(gt)}'", it)
                        self._check_int_range(it.value, gt, it)
                        self._check_array_lit_shape(it.value, gt, it)
                        self._check_int_div_to_float(it.value, gt, it)
                elif it.value is not None:
                    gt = self.infer(it.value)
                else:
                    gt = T.INT
                it.resolved_type = gt
                self.globals[it.name] = (gt, it.mutable and not it.is_const)
        self._check_global_init_order()

    def _check_global_init_order(self):
        """Initializer của global chỉ được tham chiếu global khai báo TRƯỚC nó.
        Global không-hằng được khởi tạo lúc chạy theo thứ tự khai báo (constructor),
        nên tham chiếu tiến/chu trình ('const A = B + 1; const B = A + 1') đọc giá
        trị 0 chưa khởi tạo một cách âm thầm. Qua lời gọi hàm thì không truy vết
        (hàm có thể đọc global — chấp nhận, như C)."""
        seen = set()
        for it in self.prog.items:
            if not isinstance(it, A.GlobalVar):
                continue
            self.cur_file = getattr(it, "src_file", None)
            if it.value is not None:
                for ref in self._global_refs(it.value):
                    if ref == it.name:
                        self.err(f"global '{it.name}' tự tham chiếu trong giá trị "
                                 f"khởi tạo của chính nó", it)
                    if ref not in seen:
                        self.err(
                            f"giá trị khởi tạo của '{it.name}' dùng global '{ref}' "
                            f"khai báo SAU nó — lúc đó '{ref}' chưa được khởi tạo "
                            f"(đọc 0). Đổi thứ tự khai báo", it)
            seen.add(it.name)

    def _global_refs(self, e):
        """Tên các global được đọc trực tiếp trong biểu thức (không đi vào lời gọi)."""
        out = []
        if isinstance(e, A.Ident):
            if e.name in self.globals:
                out.append(e.name)
        elif isinstance(e, A.Binary):
            out += self._global_refs(e.left) + self._global_refs(e.right)
        elif isinstance(e, A.Unary):
            out += self._global_refs(e.operand)
        elif isinstance(e, A.Ternary):
            out += self._global_refs(e.cond) + self._global_refs(e.then) + self._global_refs(e.els)
        elif isinstance(e, A.Cast):
            out += self._global_refs(e.expr)
        elif isinstance(e, A.Index):
            out += self._global_refs(e.base) + self._global_refs(e.index)
        elif isinstance(e, A.FieldAccess):
            out += self._global_refs(e.base)
        elif isinstance(e, A.ArrayLit):
            for x in e.elements:
                out += self._global_refs(x)
        elif isinstance(e, A.StructLit):
            for _, v in e.fields:
                out += self._global_refs(v)
        return out
