"""Phân giải kiểu, quản lý phạm vi (scope), tương thích kiểu và kiểm tra năng lực target."""

import copy
import re
from .. import ast_nodes as A
from .. import types as T
from .. import target as _tgt
from .. import target as TG
from .. import diag as D
from .common import (
    BUILTINS,
    TARGET_CAPS,
    TARGET_HINTS,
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


class TypeSysMixin:
    # ---------- phân giải kiểu cú pháp -> GType ----------
    def resolve(self, ty: A.Type) -> T.GType:
        if ty is None:
            return T.UNKNOWN
        # ----- chiều mảng: fold về số nguyên & ghi lại vào node (cho codegen) -----
        # Bọc từ chiều TRONG ra NGOÀI: [N][M]T = array(N, array(M, T)).
        dims = ty.dims if ty.dims is not None else (
            [ty.array] if ty.array is not None else [])
        dims = [self._fold_dim(d, ty) for d in dims]
        if ty.dims is not None:
            ty.dims = dims
            ty.array = dims[0] if dims else None
        elif ty.array is not None and dims:
            ty.array = dims[0]
        # Nếu node kiểu đã được gán sẵn resolved (vd từ _gtype_to_syntax) và không có bọc thêm
        if (getattr(ty, "resolved", None) is not None
                and not dims and not ty.ptr and not getattr(ty, "elem_ptr", 0)):
            return ty.resolved
        # ----- kiểu cơ sở -----
        if getattr(ty, "is_fn", False):
            pts = tuple(self.resolve(p) for p in (ty.fn_params or []))
            rt = self.resolve(ty.fn_ret) if ty.fn_ret is not None else T.VOID
            if getattr(ty, "is_closure", False):
                g = self._ensure_closure_type(pts, rt)
            else:
                g = T.GType("func", params=pts, ret=rt)
        elif getattr(ty, "slice_elem", None) is not None:
            el = self.resolve(ty.slice_elem)
            if el.kind == "void":
                self.err("slice<void> không hợp lệ — slice cần kiểu phần tử "
                         "có kích thước", ty)
            if el.kind == "array" and el.n == "dyn":
                self.err("slice<[]T> không hợp lệ — phần tử phải có kích thước "
                         "biết trước", ty)
            g = T.slice_of(el, mutable=getattr(ty, "slice_mut", False))
        else:
            base = ty.name
            # 'Pair<int, str>' -> nhân bản khuôn thành struct cụ thể rồi dùng
            # tên đã sinh. Làm ngay trong resolve nên MỌI vị trí kiểu (tham số,
            # trường, biến, kiểu trả về) đều hoạt động mà không phải sửa từng nơi.
            if base in self.generic_structs:
                inst = self._instantiate_struct(base, ty, ty.type_args)
                base = inst if inst is not None else base
            elif base in self.generic_enums:
                inst = self._instantiate_enum(base, ty, ty.type_args)
                base = inst if inst is not None else base
            if base in self.primitives:
                g = self.primitives[base]
            elif base in self.structs:
                g = T.GType("struct", name=base)
            elif base in self.enums:
                g = T.GType("enum", name=base)
            else:
                sug = suggest(base, self.type_names)
                msg = f"kiểu chưa biết: '{base}'"
                if sug:
                    msg += f" — có phải '{sug}'?"
                raise CheckError(msg, ty.line, ty.col, self.cur_file)
        # con trỏ-phần-tử ([N]*T) -> bọc mảng (trong->ngoài) -> con trỏ ngoài (*[N]T)
        for _ in range(getattr(ty, "elem_ptr", 0)):
            g = T.ptr_of(g)
        for d in reversed(dims):
            g = T.array_of(g, d)
        for _ in range(ty.ptr):
            g = T.ptr_of(g)
        # Ghi lại kết quả lên chính node cú pháp: irgen (và mọi pass sau) dùng
        # nó thay vì tự phân giải lại. Trước đây irgen có bản phân giải RÚT GỌN
        # riêng, và nó trôi lệch — 'fn(int)->int' bị suy thành 'int'.
        try:
            ty.resolved = g
        except Exception:
            pass
        return g

    def _fold_dim(self, d, ty):
        """Chuyển một chiều mảng thành số nguyên dương. Chấp nhận: số, tên hằng,
        hoặc biểu thức hằng (literal/tên hằng/phép toán giữa hằng). 'dyn' giữ
        nguyên. Không fold được hoặc không dương -> lỗi rõ ràng."""
        if d == "dyn":
            return d
        if isinstance(d, int):
            v = d
        elif isinstance(d, str):   # tên hằng trần (đường cũ, giữ tương thích)
            v = getattr(self, "const_ints", {}).get(d)
            if v is None:
                raise CheckError(
                    f"cỡ mảng '{d}' phải là hằng số nguyên đã biết "
                    f"(const/let bất biến gán giá trị hằng)", ty.line, ty.col,
                    self.cur_file)
        else:                      # nút biểu thức AST: '[N+1]', '[2*CAP]'...
            v = self._fold_const_int(d)
            if v is None:
                raise CheckError(
                    "cỡ mảng phải là biểu thức hằng số nguyên (literal, tên hằng, "
                    "hoặc phép toán giữa các hằng đã biết)", ty.line, ty.col,
                    self.cur_file)
        if v <= 0:
            raise CheckError(
                f"cỡ mảng = {v} phải là số dương", ty.line, ty.col, self.cur_file)
        return v

    # ---------- scope ----------
    def push(self):
        self.scopes.append({})

    def pop(self):
        """Rời scope: báo các biến khai báo mà KHÔNG hề được đọc. Tên bắt đầu
        bằng '_' được miễn (quy ước 'cố ý bỏ qua', như Rust/Go)."""
        sc = self.scopes.pop()
        for name, info in sc.items():
            if name.startswith("_") or name == "self":
                continue
            node = self._decl_nodes.pop(id(info), None)
            if node is None:
                continue
            if name not in self._used_names:
                from ..diag import Diagnostic, Span, FixIt
                wfile = getattr(node, "src_file", None) or self.cur_src_file or ""
                wline = getattr(node, "line", 0)
                wcol = getattr(node, "col", 0)
                sp = Span(wfile, wline, wcol, wline, wcol + len(name) if wcol else 0)
                self.warn_diag(Diagnostic(
                    message=(f"biến '{name}' được khai báo nhưng không dùng — bỏ đi, hoặc "
                             f"đổi tên thành '_{name}' nếu cố ý"),
                    primary=sp,
                    phase="kiểu/ngữ nghĩa",
                    severity="warning",
                    code="W0101",
                    fixes=[FixIt(f"Đổi tên thành '_{name}'", sp, f"_{name}")],
                ))
            elif info[1] and info[2] not in self._assigned_cnames:
                # 'let mut' mà không bao giờ bị GHI: 'mut' thừa (và che mất ý
                # định thật sự của biến). Đối chiếu theo tên C nên shadowing
                # không lẫn lộn.
                from ..diag import Diagnostic, Span
                wfile = getattr(node, "src_file", None) or self.cur_src_file or ""
                wline = getattr(node, "line", 0)
                wcol = getattr(node, "col", 0)
                sp = Span(wfile, wline, wcol, wline, wcol + len(name) if wcol else 0)
                self.warn_diag(Diagnostic(
                    message=(f"biến '{name}' khai báo 'mut' nhưng không bao giờ được gán "
                             f"lại — bỏ 'mut'"),
                    primary=sp,
                    phase="kiểu/ngữ nghĩa",
                    severity="warning",
                    code="W0102",
                    notes=["Bỏ từ khóa 'mut' để giữ biến bất biến"],
                ))

    def warn(self, msg, node=None, code=None, labels=(), notes=(), fixes=()):
        from ..diag import Diagnostic, Span
        wfile = getattr(node, "src_file", None) or self.cur_src_file or ""
        wline = getattr(node, "line", 0)
        wcol = getattr(node, "col", 0)
        self.warnings.append(Diagnostic(
            message=msg,
            primary=Span(wfile, wline, wcol),
            phase="kiểu/ngữ nghĩa",
            severity="warning",
            code=code or "",
            labels=list(labels),
            notes=list(notes),
            fixes=list(fixes),
        ))

    def warn_diag(self, diag):
        self.warnings.append(diag)

    def declare(self, name, gt, mutable):
        """Khai báo biến cục bộ; cấp một tên C duy nhất để cho phép shadowing
        (C cấm khai báo lại trong cùng scope). Trả về tên C đã cấp."""
        cname = self.safe_c_name(name)
        if (cname in self.fn_cnames or name in self.globals
                or name in self.funcs or name in self.func_defs):
            # Trùng với tên đã dùng trong hàm, với GLOBAL hoặc với HÀM toàn cục:
            # cấp tên mới. (Nếu giữ nguyên, 'let x = x + 1' với x global sẽ thành
            # 'int x = x + 1' trong C — tự tham chiếu biến chưa khởi tạo.)
            k = 1
            while (f"{cname}_s{k}" in self.fn_cnames or f"{cname}_s{k}" in self.globals
                   or f"{cname}_s{k}" in self.funcs):
                k += 1
            cname = f"{cname}_s{k}"
        self.fn_cnames.add(cname)
        info = (gt, mutable, cname)
        self.scopes[-1][name] = info
        if self._decl_node is not None:
            self._decl_nodes[id(info)] = self._decl_node
        return cname

    # Từ khoá / định danh dành riêng của C (và tên macro/hàm libc hay gặp) không
    # được dùng làm tên C: đổi tên bằng hậu tố '_g' (người dùng G không thấy).
    C_RESERVED = frozenset("""
        auto break case char const continue default do double else enum extern
        float for goto if inline int long register restrict return short signed
        sizeof static struct switch typedef union unsigned void volatile while
        _Bool _Complex _Imaginary _Static_assert _Noreturn _Alignas _Alignof
        _Atomic _Generic _Thread_local
        NULL EOF stdin stdout stderr errno bool true false
        main printf puts putchar malloc calloc realloc free exit abort memcpy
        memset memmove memcmp strlen strcmp strcpy strcat strncpy strncmp
        abs labs llabs div atoi atol atof time clock rand srand
        isatty fileno fprintf sprintf snprintf sscanf scanf getchar fgets fputs
        fopen fclose fread fwrite fflush
        int8_t int16_t int32_t int64_t uint8_t uint16_t uint32_t uint64_t
        size_t ptrdiff_t intptr_t uintptr_t
        strstr strchr strrchr strtol strtoul strtod strdup strndup strtok
        qsort bsearch getenv system atexit setjmp longjmp va_list
        remove rename tmpfile perror ferror feof fseek ftell rewind ungetc
        signal raise assert offsetof
        y0 y1 yn j0 j1 jn gamma index
    """.split()) | frozenset("""
        sin cos tan asin acos atan atan2 sinh cosh tanh asinh acosh atanh
        exp exp2 expm1 log log2 log10 log1p pow sqrt cbrt hypot
        ceil floor round trunc rint nearbyint fmod remainder fabs fma fdim
        fmax fmin frexp ldexp modf scalbn ilogb logb copysign nan nextafter
        erf erfc lgamma tgamma
    """.split()) | frozenset(
        # cùng các biến thể hậu tố f/l của <math.h> (sinf, powl, ...)
        n + suf
        for n in """
            sin cos tan asin acos atan atan2 sinh cosh tanh asinh acosh atanh
            exp exp2 expm1 log log2 log10 log1p pow sqrt cbrt hypot
            ceil floor round trunc rint nearbyint fmod remainder fabs fma fdim
            fmax fmin frexp ldexp modf scalbn ilogb logb copysign nan nextafter
            erf erfc lgamma tgamma
        """.split()
        for suf in ("f", "l"))

    @classmethod
    def safe_c_name(cls, name: str) -> str:
        """Tên C an toàn cho một định danh G (biến/trường/biến thể enum)."""
        if name in cls.C_RESERVED or name.startswith("_g") or name.startswith("__"):
            return name + "_g"
        return name

    def lookup(self, name):
        for s in reversed(self.scopes):
            if name in s:
                self._used_names.add(name)
                return s[name]
        if name in self.globals:
            g = self.globals[name]
            return (g[0], g[1], self.safe_c_name(name))   # global: tên C = chính nó (đã làm sạch)
        return None

    # ---------- tương thích kiểu ----------
    @staticmethod
    def _is_dyn_array(t: T.GType) -> bool:
        return t is not None and t.kind == "array" and t.n == "dyn"

    @staticmethod
    def _is_static_array(t: T.GType) -> bool:
        return t is not None and t.kind == "array" and t.n != "dyn"

    def _ptrlike(self, t: T.GType) -> bool:
        # Trong C: *T, str, null và []T (mảng động) đều là con trỏ.
        return t.kind in ("ptr", "str", "null") or self._is_dyn_array(t)

    def _same_elem(self, a: T.GType, b: T.GType) -> bool:
        """Hai kiểu phần tử của slice có TRÙNG KHỚP không? Cố ý nghiêm ngặt
        (không nới như assignable): slice<i64> và slice<i32> có bố cục bộ nhớ
        khác nhau nên không thể hoán đổi."""
        if a is None or b is None:
            return True
        if a.kind == "unknown" or b.kind == "unknown":
            return True
        if a.kind != b.kind:
            return False
        if a.kind in ("struct", "enum"):
            return a.name == b.name
        if a.kind == "closure":
            return self._func_compatible(a, b)
        if a.kind in ("int", "float"):
            return a.name == b.name and a.signed == b.signed
        if a.kind in ("ptr", "array", "slice"):
            return self._same_elem(a.elem, b.elem)
        return True

    def coerce(self, node, dst: T.GType, src: T.GType):
        """Ghi nhận việc CHUYỂN NGẦM tại 'node' (mảng tĩnh -> slice).

        Checker là nơi duy nhất biết kiểu ĐÍCH mong đợi, nên nó phải đánh dấu;
        codegen chỉ đọc dấu đó. Nếu để codegen tự đoán, mỗi vị trí gọi hàm/gán/
        return sẽ phải lặp lại logic suy luận đích — nguồn gốc của đúng loại lỗi
        mà G-IR sinh ra để loại bỏ."""
        if node is None or dst is None or src is None:
            return
        if dst.kind == "slice" and src.kind == "array" and isinstance(src.n, int):
            if dst.mutable_slice:
                # Không thể MƯỢN quyền ghi từ một mảng bất biến: 'mut slice<T>'
                # cho phép hàm sửa dữ liệu, nên mảng gốc phải là 'let mut'.
                if not self._array_is_mutable(node):
                    nm = node.name if isinstance(node, A.Ident) else "mảng"
                    self.err(
                        f"không thể truyền '{nm}' (bất biến) cho tham số "
                        f"'mut slice<{self.tyname(dst.elem)}>' — khai báo "
                        f"'let mut' nếu hàm được phép sửa dữ liệu", node)
                else:
                    # Mảng bị sửa GIÁN TIẾP qua slice: tính là đã ghi, nếu không
                    # sẽ cảnh báo nhầm "'mut' không bao giờ được gán lại".
                    self._mark_written(node)
            node.to_slice = (src.n, dst.mutable_slice)
        if dst.kind == "closure":
            if src.kind == "struct" and src.name in self.closures:
                cinfo = self.closures[src.name]
                if self._func_compatible(dst, cinfo["sig"]):
                    node._coerce_to_closure = (dst, cinfo["fn_name"])
            elif src.kind == "func" and self._func_compatible(dst, src):
                target_fn = None
                if isinstance(node, A.Lambda) and getattr(node, "lifted_name", None):
                    target_fn = node.lifted_name
                elif (isinstance(node, A.Ident) and node.name in self.funcs
                      and self.lookup(node.name) is None):
                    target_fn = node.name
                if target_fn is not None:
                    adapt = self._ensure_closure_adapter(target_fn, src, dst)
                    node._coerce_to_closure_static = (dst, adapt)
                else:
                    adapt = self._ensure_dyn_closure_adapter(src, dst)
                    node._coerce_to_closure_dyn = (dst, adapt)

    def _ensure_closure_type(self, pts: tuple, rt: T.GType) -> T.GType:
        """Đăng ký/tái dùng struct 2 từ '{ __fn, __env }' cho kiểu 'Fn(P...) -> R'."""
        key = (tuple(self.tyname(p) for p in pts), self.tyname(rt))
        cname = self.closure_types.get(key)
        if cname is None:
            cname = f"__g_closure_{len(self.closure_types)}"
            self.closure_types[key] = cname
            void_ptr = T.ptr_of(T.VOID)
            fn_field_gt = T.GType("func", params=(void_ptr,) + tuple(pts), ret=rt)
            f_fn = A.Param("__fn", self._gtype_to_syntax(fn_field_gt))
            f_env = A.Param("__env", self._gtype_to_syntax(void_ptr))
            sdef = A.StructDef(cname, [f_fn, f_env])
            sdef.src_file = self.cur_src_file
            sdef._registered = True
            self.structs[cname] = {"__fn": fn_field_gt, "__env": void_ptr}
            self.struct_order[cname] = ["__fn", "__env"]
            self.type_names.add(cname)
            self.prog.items.append(sdef)
            self._layout_cache = None
        return T.GType("closure", name=cname, params=tuple(pts), ret=rt)

    def _ensure_closure_adapter(self, target_name: str, fn_gt: T.GType,
                                closure_gt: T.GType) -> str:
        """Sinh hàm cầu nối bỏ qua '__env: *void' để gọi hàm thường/lambda không bắt biến."""
        key = ("static", target_name, closure_gt.name)
        hit = self._closure_adapters.get(key)
        if hit is not None:
            return hit
        aname = f"__closure_adapt_{len(self._closure_adapters)}"
        self._closure_adapters[key] = aname
        void_ptr = T.ptr_of(T.VOID)
        params = [A.Param("__env", self._gtype_to_syntax(void_ptr))]
        call_args = []
        for i, pt in enumerate(closure_gt.params):
            pn = f"__p{i}"
            params.append(A.Param(pn, self._gtype_to_syntax(pt)))
            call_args.append(A.Ident(pn))
        call_node = A.Call(A.Ident(target_name), call_args)
        ret_gt = closure_gt.ret if closure_gt.ret is not None else T.VOID
        body = [A.ExprStmt(call_node)] if ret_gt.kind == "void" else [A.Return(call_node)]
        fn = A.Function(aname, params, self._gtype_to_syntax(ret_gt), body)
        fn.src_file = self.cur_src_file
        self._register_and_check_synth_fn(fn, (void_ptr,) + tuple(closure_gt.params), ret_gt)
        return aname

    def _ensure_dyn_closure_adapter(self, fn_gt: T.GType, closure_gt: T.GType) -> str:
        """Sinh hàm cầu nối cho giá trị con trỏ hàm động 'fn(...)' ép sang 'Fn(...)'."""
        key = ("dyn", closure_gt.name)
        hit = self._closure_adapters.get(key)
        if hit is not None:
            return hit
        aname = f"__closure_adapt_dyn_{len(self._closure_adapters)}"
        self._closure_adapters[key] = aname
        void_ptr = T.ptr_of(T.VOID)
        params = [A.Param("__env", self._gtype_to_syntax(void_ptr))]
        call_args = []
        for i, pt in enumerate(closure_gt.params):
            pn = f"__p{i}"
            params.append(A.Param(pn, self._gtype_to_syntax(pt)))
            call_args.append(A.Ident(pn))
        fp_ty = T.GType("func", params=tuple(closure_gt.params), ret=closure_gt.ret)
        fp_syn = self._gtype_to_syntax(fp_ty)
        let_f = A.Let("__f", fp_syn, A.Cast(A.Ident("__env"), fp_syn), False)
        call_node = A.Call(A.Ident("__f"), call_args)
        ret_gt = closure_gt.ret if closure_gt.ret is not None else T.VOID
        tail = A.ExprStmt(call_node) if ret_gt.kind == "void" else A.Return(call_node)
        fn = A.Function(aname, params, self._gtype_to_syntax(ret_gt), [let_f, tail])
        fn.src_file = self.cur_src_file
        self._register_and_check_synth_fn(fn, (void_ptr,) + tuple(closure_gt.params), ret_gt)
        return aname

    def _register_and_check_synth_fn(self, fn: A.Function, param_types: tuple, ret_gt: T.GType):
        saved = (
            self.cur_fn,
            getattr(self, "_cur_params", ()),
            self.scopes,
            self.cur_ret,
            getattr(self, "fn_cnames", set()),
            self.loop_depth,
            self._enclosing_locals,
            self._enclosing_vars,
            self._local_stack_closures,
        )
        self.scopes = []
        self.loop_depth = 0
        self._enclosing_locals = set()
        self._enclosing_vars = {}
        self._local_stack_closures = set()
        try:
            self.check_function(fn)
        finally:
            (
                self.cur_fn,
                self._cur_params,
                self.scopes,
                self.cur_ret,
                self.fn_cnames,
                self.loop_depth,
                self._enclosing_locals,
                self._enclosing_vars,
                self._local_stack_closures,
            ) = saved
        fn._already_checked = True
        self.prog.items.append(fn)
        self._all_funcs[fn.name] = fn
        self.funcs[fn.name] = T.GType("func", params=param_types, ret=ret_gt)
        self.func_defs[fn.name] = fn

    def _closure_raw_fn_hint(self, dst: T.GType, src: T.GType) -> str:
        if (dst is not None and src is not None and dst.kind == "func"
                and src.kind == "struct" and src.name in self.closures):
            caps = ", ".join(c[0] for c in self.closures[src.name]["captures"])
            ps = ", ".join(self.tyname(p) for p in dst.params)
            r = self.tyname(dst.ret) if dst.ret is not None else "void"
            return (f" — lambda có bắt biến cục bộ ({caps}) không thể ép sang con trỏ hàm trần "
                    f"'{self.tyname(dst)}'; hãy dùng kiểu closure 'Fn({ps}) -> {r}'")
        return ""

    def assignable(self, dst: T.GType, src: T.GType) -> bool:
        """Có thể gán/chuyển 'src' cho nơi cần 'dst'? Nới lỏng kiểu C, chỉ
        từ chối các trường hợp rõ ràng sai (chuỗi<->số, struct lệch...)."""
        if dst is None or src is None:
            return True
        if dst.kind == "unknown" or src.kind in ("unknown", "null"):
            return True
        if dst.kind == "void":
            return False
        # ----- closure Fn(...) -----
        if dst.kind == "closure":
            if src.kind in ("closure", "func"):
                return self._func_compatible(dst, src)
            if src.kind == "struct" and src.name in self.closures:
                return self._func_compatible(dst, self.closures[src.name]["sig"])
            return False
        if src.kind == "closure":
            return False
        # ----- slice -----
        if dst.kind == "slice":
            # Mảng tĩnh [N]T tự chuyển thành slice<T> (mang theo N). Đây là điểm
            # mấu chốt: độ dài KHÔNG bị mất như khi phân rã sang '*T'/'[]T'.
            if src.kind == "array" and isinstance(src.n, int):
                if not self._same_elem(dst.elem, src.elem):
                    return False
                return True
            if src.kind == "slice":
                if not self._same_elem(dst.elem, src.elem):
                    return False
                # 'mut slice' dùng được ở nơi cần slice chỉ đọc, không ngược lại.
                return dst.mutable_slice <= src.mutable_slice
            return False
        if src.kind == "slice":
            # Slice KHÔNG tự rã thành con trỏ trần: làm vậy là vứt bỏ độ dài,
            # đúng thứ slice sinh ra để ngăn. Dùng '.ptr' nếu thật sự cần.
            return False
        # Mảng tĩnh phân rã thành con trỏ -> gán được cho *T hoặc []T.
        if self._ptrlike(dst) and (self._ptrlike(src) or self._is_static_array(src)):
            return True
        if dst.kind == src.kind:
            if dst.kind in ("struct", "enum"):
                return dst.name == src.name
            if dst.kind == "array":
                return self.assignable(dst.elem, src.elem)
            if dst.kind == "func":
                return self._func_compatible(dst, src)
            return True
        # Số thực -> số nguyên/char/bool NGẦM: mất phần lẻ âm thầm ('let n: int
        # = 1.5' -> 1). Bắt buộc ép kiểu tường minh 'x as int' (như Rust/Go).
        if src.kind == "float" and dst.kind in ("int", "char", "bool"):
            return False
        # Số -> bool ngầm ('let b: bool = 5') cũng từ chối: viết 'x != 0'.
        if dst.kind == "bool" and src.kind in ("int", "float", "char"):
            return False
        numeric = ("int", "float", "char", "bool")
        if dst.kind in numeric and src.kind in numeric:
            return True
        # enum -> số: cho phép ngầm (giá trị enum là số nguyên). Số -> enum thì
        # KHÔNG (có thể tạo giá trị không thuộc biến thể nào; 'match' rơi qua âm
        # thầm) — yêu cầu 'x as E' tường minh.
        if src.kind == "enum" and dst.kind in ("int", "char"):
            return src.name not in self.tagged_enums
        return False

    def _func_compatible(self, dst: T.GType, src: T.GType) -> bool:
        """Hai kiểu con trỏ hàm có tương thích để gán/truyền không? Cần KHỚP cả
        số tham số, kiểu từng tham số, lẫn kiểu trả về (gán một hàm sai chữ ký vào
        biến/tham số fn(...)->R sinh lời gọi sai ABI -> hành vi không xác định ở C).
        Kiểm theo hai chiều (mỗi vị trí phải gán được cả tới lẫn lui) để không nới
        quá lỏng — vd không cho lẫn lộn 'int' với 'str'. 'unknown' được bỏ qua."""
        if len(dst.params) != len(src.params):
            return False
        for dp, sp in zip(dst.params, src.params):
            if dp.kind == "unknown" or sp.kind == "unknown":
                continue
            if not (self.assignable(dp, sp) and self.assignable(sp, dp)):
                return False
        dr = dst.ret if dst.ret is not None else T.VOID
        sr = src.ret if src.ret is not None else T.VOID
        if dr.kind == "unknown" or sr.kind == "unknown":
            return True
        if dr.kind == "void" and sr.kind == "void":
            return True
        return self.assignable(dr, sr) and self.assignable(sr, dr)

    def tyname(self, t: T.GType) -> str:
        return str(t) if t is not None else "?"

    # ---------- kiểm tra hàm ----------
    def structs_ordered(self):
        """{tên: [(trường, GType)]} theo ĐÚNG thứ tự khai báo — bố cục phụ thuộc
        thứ tự nên không dùng được dict thường."""
        out = {}
        for sname, fields in self.structs.items():
            order = self.struct_order.get(sname) or list(fields)
            out[sname] = [(f, fields[f]) for f in order if f in fields]
        return out

    def _check_target_cap(self, name, node):
        """Từ chối intrinsic mà TARGET hiện tại không có năng lực tương ứng."""
        cap = TARGET_CAPS.get(name)
        if cap is None or self.target is None or self.target.has(cap):
            return
        hint = TARGET_HINTS.get(cap, "")
        self.err(
            f"'{name}()' không dùng được trên target '{self.target}' — {hint}",
            node)

    def _is_param(self, name) -> bool:
        """'name' là một tham số của hàm đang kiểm? (để gợi ý 'mut x: T' thay vì
        'let mut')."""
        fd = self.func_defs.get(self.cur_fn)
        params = getattr(fd, "params", None) if fd is not None else None
        if params is None:
            params = getattr(self, "_cur_params", ())
        return any(p.name == name for p in params)
