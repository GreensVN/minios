"""
G Language - Driver: điều phối toàn bộ pipeline biên dịch.
  nguồn .g  ->  Lexer  ->  Parser  ->  (gộp module)  ->  Checker  ->  Codegen  ->  cc
"""

import os
import re
import sys
import shutil
import subprocess
import tempfile

from .lexer import Lexer, LexError
from .parser import Parser, ParseError
from .checker import Checker, CheckError, CheckErrors
from . import ast_nodes as A
from .diag import Diagnostic, Span, render_text as _render_diag_text

VERSION = "0.36.0"

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RUNTIME_DIR = os.path.join(ROOT, "runtime")
LIB_DIR = os.path.join(ROOT, "lib")


class GError(Exception):
    """Lỗi biên dịch có thông tin vị trí + file nguồn + Diagnostic có cấu trúc."""
    def __init__(self, filename, source, line, col, msg, phase,
                 code=None, end_col=0, labels=(), notes=(), fixes=(), diag=None):
        self.filename = filename
        self.source = source
        self.line = line
        self.col = col
        self.msg = msg
        self.phase = phase
        self.diag = diag or Diagnostic(
            message=msg,
            primary=Span(filename or "", line, col, line, end_col),
            phase=phase,
            severity="error",
            code=code or "",
            labels=list(labels),
            notes=list(notes),
            fixes=list(fixes),
        )


# ---------- chẩn đoán lỗi đẹp ----------
def render_diag(filename, source, line, col, msg, phase, kind="lỗi", diag=None, sources=None):
    d = diag or Diagnostic(
        message=msg,
        primary=Span(filename or "", line, col),
        phase=phase,
        severity="error" if kind == "lỗi" else "warning",
    )
    src_map = dict(sources) if sources else {}
    if filename and source is not None:
        src_map[os.path.abspath(filename)] = (filename, source)
        src_map[filename] = (filename, source)
    return _render_diag_text(d, src_map, color=True)


# ---------- nạp module (import) ----------
def resolve_import(imp, current_file, sources):
    cur_dir = os.path.dirname(os.path.abspath(current_file))
    candidates = []
    if imp.endswith(".g"):
        candidates.append(os.path.join(cur_dir, imp))
        candidates.append(os.path.join(LIB_DIR, imp))
    elif "/" in imp:
        candidates.append(os.path.join(cur_dir, imp))
        candidates.append(os.path.join(cur_dir, imp + ".g"))
        candidates.append(os.path.join(LIB_DIR, imp))
        candidates.append(os.path.join(LIB_DIR, imp + ".g"))
    else:
        candidates.append(os.path.join(cur_dir, imp + ".g"))
        candidates.append(os.path.join(LIB_DIR, imp + ".g"))
    for c in candidates:
        if os.path.isfile(c):
            return c
    return None


def parse_file(path, sources):
    with open(path, "r", encoding="utf-8") as f:
        src = f.read()
    sources[os.path.abspath(path)] = (path, src)
    try:
        tokens = Lexer(src, path).tokenize()
    except LexError as e:
        raise GError(path, src, e.line, e.col, e.msg, "từ vựng",
                     code=getattr(e, "code", None), end_col=getattr(e, "end_col", 0))
    try:
        prog = Parser(tokens, path).parse()
    except ParseError as e:
        raise GError(path, src, e.line, e.col, e.msg, "cú pháp",
                     code=getattr(e, "code", None), end_col=getattr(e, "end_col", 0))
    return prog, tokens


def _has_export_attr(item):
    return any(getattr(a, "name", "") == "export"
               for a in (getattr(item, "attrs", None) or []))


def _extract_module_interface(prog, ap):
    """Trích xuất giao diện công khai (pub / @export) của một module .g cho
    biên dịch tách file (extern import hoặc biên dịch đa tệp)."""
    import copy as _c
    out = []
    for it in prog.items:
        is_pub = bool(getattr(it, "is_pub", False))
        is_exp = _has_export_attr(it)
        if not (is_pub or is_exp):
            continue
        if isinstance(it, A.Function):
            if it.type_params:
                fn_copy = _c.deepcopy(it)
                fn_copy.src_file = ap
                out.append(fn_copy)
            else:
                decl = A.Function(
                    name=it.name,
                    params=_c.deepcopy(it.params),
                    ret=_c.deepcopy(it.ret),
                    body=None,
                    type_params=[],
                    type_bounds={},
                    is_comptime=False,
                    is_extern=True,
                    is_pub=False if is_exp else is_pub,
                    recv=it.recv,
                    attrs=[_c.deepcopy(a) for a in (it.attrs or [])
                           if getattr(a, "name", "") != "export"],
                    line=it.line,
                    col=it.col,
                )
                decl.src_file = ap
                out.append(decl)
        elif isinstance(it, A.GlobalVar):
            if it.is_const:
                gc_copy = _c.deepcopy(it)
                gc_copy.src_file = ap
                out.append(gc_copy)
            else:
                gdecl = A.GlobalVar(
                    name=it.name,
                    type=_c.deepcopy(it.type),
                    value=None,
                    mutable=it.mutable,
                    is_const=False,
                    is_extern=True,
                    is_pub=False if is_exp else is_pub,
                    attrs=[_c.deepcopy(a) for a in (it.attrs or [])
                           if getattr(a, "name", "") != "export"],
                    line=it.line,
                    col=it.col,
                )
                gdecl.src_file = ap
                out.append(gdecl)
        elif isinstance(it, (A.StructDef, A.EnumDef, A.TraitDef)):
            t_copy = _c.deepcopy(it)
            t_copy.src_file = ap
            out.append(t_copy)
    return out


def load_program(path, sources, visited, separate_units=None, interface_only=False):
    ap = os.path.abspath(path)
    key = (ap, bool(interface_only))
    if key in visited:
        return []
    if interface_only and (ap, False) in visited:
        return []
    visited.add(key)
    prog, _ = parse_file(path, sources)
    items = []
    for imp in prog.imports:
        if isinstance(imp, tuple):
            if len(imp) >= 4:
                imp_name, iline, icol, is_ext_imp = imp[0], imp[1], imp[2], bool(imp[3])
            else:
                imp_name, iline, icol, is_ext_imp = imp[0], imp[1], imp[2], False
        else:
            imp_name, iline, icol, is_ext_imp = imp, 1, 1, False
        ipath = resolve_import(imp_name, path, sources)
        if ipath is None:
            raise GError(path, sources[ap][1], iline, icol,
                         f"không tìm thấy module để import: '{imp_name}'", "module")
        iap = os.path.abspath(ipath)
        want_iface = (
            is_ext_imp
            or interface_only
            or (separate_units is not None and iap in separate_units)
        )
        items.extend(load_program(
            ipath, sources, visited,
            separate_units=separate_units,
            interface_only=want_iface,
        ))
    if interface_only:
        items.extend(_extract_module_interface(prog, ap))
    else:
        for it in prog.items:
            try:
                it.src_file = ap
            except Exception:
                pass
        items.extend(prog.items)
    return items


def build_program(main_path, sources, separate_units=None):
    items = load_program(main_path, sources, set(), separate_units=separate_units)
    return A.Program(items=items, imports=[])


# ---------- pipeline ----------
def has_main(prog):
    return any(isinstance(it, A.Function) and it.name == "main" and it.body is not None
               for it in prog.items)


def _norm_warning_diag(w, sources, main_path, main_ap, warnings_as_errors=False):
    """Chuẩn hóa một cảnh báo (Diagnostic hoặc tuple cũ) thành `Diagnostic`."""
    if isinstance(w, Diagnostic):
        wpath, _ = sources.get(w.primary.file or main_ap, (w.primary.file or main_path, ""))
        sev = "error" if warnings_as_errors else w.severity
        return Diagnostic(
            message=w.message,
            primary=Span(wpath, w.primary.line, w.primary.col, w.primary.end_line, w.primary.end_col),
            phase=w.phase,
            severity=sev,
            code=w.code,
            labels=list(w.labels),
            notes=list(w.notes),
            fixes=list(w.fixes),
        )
    msg, wline, wcol, wfile = w
    wpath, _ = sources.get(wfile or main_ap, (main_path, ""))
    return Diagnostic(
        message=msg,
        primary=Span(wpath, wline, wcol),
        phase="kiểu/ngữ nghĩa",
        severity="error" if warnings_as_errors else "warning",
    )


def _emit_warnings(ck, sources, main_path, main_ap, main_src,
                   no_warnings=False, warnings_as_errors=False, diag_sink=None):
    """In cảnh báo từ Checker và G-IR memcheck; dừng biên dịch nếu bật -W."""
    if ck.warnings and not no_warnings:
        diags = [_norm_warning_diag(w, sources, main_path, main_ap, warnings_as_errors)
                 for w in ck.warnings]
        if diag_sink is not None:
            diag_sink.extend(diags)
        else:
            for d in diags:
                print(_render_diag_text(d, sources, color=True), file=sys.stderr)
        if warnings_as_errors:
            if diag_sink is None:
                n = len(diags)
                print(f"gc: \033[1;31m{n} cảnh báo bị coi là lỗi\033[0m (-W)",
                      file=sys.stderr)
                sys.exit(1)
            return True
    return False


def _run_checker(main_path, freestanding=False, target=None, separate_units=None):
    """Chạy parse -> gộp module -> Checker (chưa in cảnh báo)."""
    sources = {}
    main_ap = os.path.abspath(main_path)
    prog = build_program(main_path, sources, separate_units=separate_units)
    main_src = sources[main_ap][1]

    def _to_gerror(e):
        fpath, fsrc = sources.get(e.file or main_ap, (main_path, main_src))
        return GError(
            fpath, fsrc, e.line, e.col, e.msg, "kiểu/ngữ nghĩa",
            code=getattr(e, "code", None),
            end_col=getattr(e, "end_col", 0),
            labels=getattr(e, "labels", ()),
            notes=getattr(e, "notes", ()),
            fixes=getattr(e, "fixes", ()),
        )

    ck = Checker(prog, freestanding=freestanding, target=target)
    try:
        ck.check()
    except CheckErrors as e:
        errs = [_to_gerror(x) for x in e.errors]
        first = errs[0]
        first.more = errs[1:]
        raise first
    except CheckError as e:
        raise _to_gerror(e)
    return prog, ck, sources, main_ap, main_src


def collect_diagnostics(main_path, freestanding=False, target=None,
                        no_warnings=False, warnings_as_errors=False):
    """Chạy toàn bộ kiểm tra và trả về `(diags: list[Diagnostic], has_error: bool)`.
    Dùng cho `--diag-format=json|lsp` và làm điểm vào trực tiếp cho LSP server."""
    diags = []
    has_err = False
    try:
        from .irgen import IRGen, IRGenError
        from . import memcheck
        prog, ck, sources, main_ap, main_src = _run_checker(
            main_path, freestanding=freestanding, target=target)
        try:
            mod = IRGen(prog, module_name=os.path.basename(main_path),
                        enum_values=ck.enums, target=ck.target).generate()
        except IRGenError as e:
            raise GError(main_path, main_src, 0, 0, str(e), "hạ mã IR")
        memcheck.check_module(mod, ck)
        if _emit_warnings(ck, sources, main_path, main_ap, main_src,
                          no_warnings=no_warnings,
                          warnings_as_errors=warnings_as_errors,
                          diag_sink=diags):
            has_err = True
    except GError as e:
        has_err = True
        diags.append(e.diag)
        for x in getattr(e, "more", []):
            diags.append(x.diag)
    return diags, has_err


def check_program(main_path, freestanding=False, no_warnings=False,
                  warnings_as_errors=False, target=None, separate_units=None):
    """Chạy toàn bộ kiểm tra: Checker -> hạ G-IR -> memcheck CFG -> cảnh báo."""
    mod, prog = build_ir(
        main_path, freestanding=freestanding, target=target, separate_units=separate_units, optimize=False,
        no_warnings=no_warnings, warnings_as_errors=warnings_as_errors)
    return prog, mod


def build_ir(main_path, freestanding=False, target=None, optimize=False,
             no_warnings=False, warnings_as_errors=False, separate_units=None):
    """Chạy frontend -> hạ G-IR -> phân tích an toàn bộ nhớ CFG -> cảnh báo."""
    from .irgen import IRGen, IRGenError
    from . import memcheck
    prog, ck, sources, main_ap, main_src = _run_checker(
        main_path, freestanding=freestanding, target=target, separate_units=separate_units)
    try:
        mod = IRGen(prog, module_name=os.path.basename(main_path),
                    enum_values=ck.enums, target=ck.target).generate()
    except IRGenError as e:
        raise GError(main_path, main_src, 0, 0, str(e), "hạ mã IR")
    memcheck.check_module(mod, ck)
    _emit_warnings(ck, sources, main_path, main_ap, main_src,
                   no_warnings=no_warnings,
                   warnings_as_errors=warnings_as_errors)
    if optimize:
        from . import iropt
        iropt.optimize(mod)
    return mod, prog


def _target_names():
    from . import target as _t
    return _t.available()


def list_targets():
    from . import target as _t
    cur = _t.default_target()
    print("Target khả dụng (★ = mặc định trên máy này):")
    for name in _t.available():
        tg = _t.TARGETS[name]
        mark = "★" if tg.name == cur.name else " "
        caps = ", ".join(sorted(tg.caps)) or "(không có năng lực phần cứng thô)"
        print(f" {mark} {name:<16} {tg.arch:<9} {tg.ptr_bits}-bit  {caps}")
    return 0


def _backend_names():
    from . import backend as B
    return B.available()


def build_llvm(args, extra, llvm_ir, prog, tgt):
    """Dịch LLVM IR -> object -> chương trình chạy được.

    Runtime của G là header C toàn 'static inline', nên object LLVM cần một
    shim C nhỏ cung cấp các ký hiệu mà mã sinh ra tham chiếu (g_panic,
    g_bounds_fail, g_get_stream...)."""
    if args.emit_c or args.output and args.output.endswith(".ll"):
        out = args.output or "out.ll"
        with open(out, "w") as f:
            f.write(llvm_ir)
        print(f"gc: đã ghi LLVM IR vào {out}")
        return 0
    try:
        import llvmlite.binding as llvm
    except ImportError:
        print("gc: \033[1;31mlỗi\033[0m: backend llvm cần gói 'llvmlite' "
              "(pip install llvmlite)", file=sys.stderr)
        return 1
    llvm.initialize_native_target()
    llvm.initialize_native_asmprinter()
    try:
        mod = llvm.parse_assembly(llvm_ir)
        mod.verify()
    except RuntimeError as e:
        print("gc: \033[1;31mLLVM IR không hợp lệ\033[0m (lỗi nội bộ của G):",
              file=sys.stderr)
        print(str(e)[:2000], file=sys.stderr)
        return 1
    # reloc='pic' + codemodel='default': object mặc định của llvmlite dùng
    # relocation tuyệt đối, khiến linker cảnh báo/ từ chối khi tạo PIE.
    tm = llvm.Target.from_default_triple().create_target_machine(
        reloc="pic", codemodel="default")
    with tempfile.TemporaryDirectory() as d:
        obj = os.path.join(d, "g.o")
        with open(obj, "wb") as f:
            f.write(tm.emit_object(mod))
        if args.emit_asm:
            out = args.output or "out.s"
            with open(out, "w") as f:
                f.write(tm.emit_assembly(mod))
            print(f"gc: đã xuất assembly -> {out}")
            return 0
        shim = os.path.join(d, "shim.c")
        with open(shim, "w") as f:
            f.write(_llvm_shim())
        if args.compile_obj:
            out = args.output or "out.o"
            shutil.copy(obj, out)
            print(f"gc: đã tạo đối tượng -> {out}")
            return 0
        out = args.output or "a.out"
        cc = find_cc(args.cc)
        cmd = ([cc, obj, shim, "-I", RUNTIME_DIR, "-o", out, "-lm", "-ldl",
                "-w"]
               + link_flags(args, prog))
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            print("gc: \033[1;31mlỗi liên kết\033[0m (backend llvm):",
                  file=sys.stderr)
            print(r.stderr[:2000], file=sys.stderr)
            return 1
        print(f"gc: \033[32mđã biên dịch\033[0m -> {out}")
        if args.run:
            return subprocess.run([os.path.abspath(out)]).returncode
    return 0


#: Shim C cho backend LLVM: runtime của G là header 'static inline' nên object
#: LLVM không thấy được. Vài hàm ngoài-dòng ở đây là đủ.
def _llvm_shim() -> str:
    """Shim C cho backend LLVM.

    Runtime của G là header toàn 'static inline' nên object LLVM KHÔNG thấy các
    ký hiệu đó. Thay vì chép tay danh sách hàm (chắc chắn sẽ trôi lệch mỗi lần
    runtime đổi), ta biên dịch CHÍNH header ấy ở chế độ 'G_RUNTIME_OUTLINE' —
    macro G_INL khi đó rỗng nên mọi hàm được phát ra ngoài-dòng. Một nguồn duy
    nhất, không có danh sách song song.
    """
    return """
#define G_RUNTIME_OUTLINE 1
#include "g_runtime.h"
/* Vài thứ mã sinh ra gọi bằng tên riêng (hàm _Noreturn không bọc trực tiếp
   được, và stdout/stderr là macro nên phải lấy qua hàm). */
void* g_get_stream(int which) { return which ? (void*)stderr : (void*)stdout; }
void g_panic_ext(const char* m) { g_panic(m); }
void g_bounds_fail_ext(long long i, long long n, const char* w)
    { g_bounds_fail(i, n, w); }
void g_div_zero_fail_ext(const char* w) { g_div_zero_fail(w); }
void* g_dl_open_ext(const char* p) { return g_dl_open(p); }
void* g_dl_sym_ext(void* h, const char* n) { return g_dl_sym(h, n); }
int   g_dl_close_ext(void* h) { return g_dl_close(h); }
const char* g_dl_error_ext(void) { return g_dl_error(); }
int g_ll_popcount(unsigned long long v) { return __builtin_popcountll(v); }
int g_ll_clz(unsigned long long v) { return v ? __builtin_clzll(v) : 64; }
int g_ll_ctz(unsigned long long v) { return v ? __builtin_ctzll(v) : 64; }
unsigned long long g_ll_bswap(unsigned long long v) { return __builtin_bswap64(v); }
unsigned long long g_ll_rotl(unsigned long long v, unsigned n) { return g_rotl64(v, n); }
unsigned long long g_ll_rotr(unsigned long long v, unsigned n) { return g_rotr64(v, n); }
void* g_ll_calloc(unsigned long long n) { return calloc((size_t)n, 1); }
void  g_ll_free(void* p) { free(p); }
"""


def run_interp(main_path, freestanding=False, target=None, opt=False):
    """Chạy chương trình bằng trình thông dịch IR (hiện thực THAM CHIẾU)."""
    from . import interp as _in
    mod, _ = build_ir(main_path, freestanding, target, opt)
    try:
        return _in.run(mod)
    except _in.GPanic as e:
        print(f"\033[1;31mG panic:\033[0m {e.msg}", file=sys.stderr)
        return 101
    except _in.InterpError as e:
        print(f"gc: \033[1;33mthông dịch:\033[0m {e}", file=sys.stderr)
        return 3


def emit_ir(main_path, freestanding=False, target=None, opt=False):
    mod, _ = build_ir(main_path, freestanding, target, opt)
    print(str(mod))
    return 0


def verify_ir(main_path, freestanding=False, target=None, opt=False):
    from . import irverify
    mod, _ = build_ir(main_path, freestanding, target, opt)
    errs = irverify.verify(mod)
    if errs:
        for e in errs[:20]:
            print(f"gc: \033[1;31mIR không hợp lệ:\033[0m {e}", file=sys.stderr)
        if len(errs) > 20:
            print(f"gc: ... và {len(errs) - 20} lỗi IR nữa", file=sys.stderr)
        return 1
    nf = len(mod.funcs)
    nb = sum(len(f.blocks) for f in mod.funcs)
    ni = sum(len(b.instrs) for f in mod.funcs for b in f.blocks)
    print(f"gc: \033[32mIR hợp lệ\033[0m — {nf} hàm, {nb} block, {ni} lệnh")
    return 0


def dump_tokens(main_path):
    sources = {}
    _, tokens = parse_file(main_path, sources)
    for t in tokens:
        print(f"  {t.line:>4}:{t.col:<3} {t.kind:<6} {t.value!r}")


def dump_ast(main_path):
    sources = {}
    prog = build_program(main_path, sources)
    for it in prog.items:
        print(pprint_node(it))


def pprint_node(node, depth=0):
    import dataclasses
    pad = "  " * depth
    if dataclasses.is_dataclass(node):
        name = type(node).__name__
        parts = [f"{pad}{name}"]
        for f in dataclasses.fields(node):
            if f.name in ("line", "col"):
                continue
            val = getattr(node, f.name)
            parts.append(pprint_field(f.name, val, depth + 1))
        return "\n".join(parts)
    return f"{pad}{node!r}"


def pprint_field(name, val, depth):
    import dataclasses
    pad = "  " * depth
    if dataclasses.is_dataclass(val):
        return f"{pad}{name}:\n" + pprint_node(val, depth + 1)
    if isinstance(val, list):
        if not val:
            return f"{pad}{name}: []"
        out = [f"{pad}{name}:"]
        for v in val:
            if dataclasses.is_dataclass(v):
                out.append(pprint_node(v, depth + 1))
            else:
                out.append(f"{'  ' * (depth + 1)}{v!r}")
        return "\n".join(out)
    return f"{pad}{name}: {val!r}"


def find_cc(preferred=None):
    order = [preferred] if preferred else []
    order += ["cc", "gcc", "clang"]
    for cc in order:
        if cc and shutil.which(cc):
            return cc
    return "cc"


def collect_link_libs(prog):
    """Thư viện khai báo bằng '@link("x")' trong nguồn.

    Đặt ràng buộc thư viện NGAY CẠNH khai báo extern giúp một module tự mô tả
    phụ thuộc của nó — người dùng module không phải nhớ thêm cờ khi build."""
    libs, dirs = [], []
    for it in getattr(prog, "items", []):
        for a in (getattr(it, "attrs", None) or []):
            if getattr(a, "name", "") != "link":
                continue
            av = (getattr(a, "args", None) or [None])[0]
            v = getattr(av, "value", None)
            if not isinstance(v, str) or not v:
                continue
            # '@link("dir:name")' cho phép kèm thư mục tìm kiếm.
            if ":" in v:
                d, _, nm = v.partition(":")
                if d and d not in dirs:
                    dirs.append(d)
                v = nm
            if v and v not in libs:
                libs.append(v)
    return libs, dirs


def link_flags(args, prog=None):
    """Cờ '-L'/'-l' gộp từ dòng lệnh và '@link' trong nguồn."""
    libs = list(getattr(args, "lib", []) or [])
    dirs = list(getattr(args, "libdir", []) or [])
    if prog is not None:
        plibs, pdirs = collect_link_libs(prog)
        for d in pdirs:
            if d not in dirs:
                dirs.append(d)
        for l in plibs:
            if l not in libs:
                libs.append(l)
    return [f"-L{d}" for d in dirs] + [f"-l{l}" for l in libs]


def _cc_common_flags(args, cc=None):
    """Cờ cc dùng chung cho mọi chế độ biên dịch native (exe/obj/asm)."""
    flags = [f"-O{args.O}", "-I", RUNTIME_DIR, "-std=gnu11", "-w"]
    if args.no_checks:
        flags.append("-DG_NO_CHECKS")   # tắt kiểm tra biên mảng/chia 0 lúc chạy
    if args.freestanding:
        # Không phụ thuộc libc/môi trường lưu trữ — dùng cho kernel/firmware.
        # Tắt bảo vệ stack & PIC vì kernel tự quản lý mọi thứ; bật runtime
        # freestanding (memcpy/memset tự cài, panic = dừng CPU).
        flags += ["-ffreestanding", "-fno-stack-protector", "-fno-pic",
                  "-DG_FREESTANDING"]
    # Cross-compile: trên máy x86_64 dùng gcc bản thường, target x86_32 dùng
    # '-m32' (gcc hiểu trực tiếp, còn '--target=' chỉ clang hỗ trợ).
    tgt = getattr(args, "_target", None)
    if tgt is not None:
        from . import target as _t
        host = _t.default_target()
        if tgt.name != host.name:
            cc_base = os.path.basename(cc or "").lower()
            is_clang = "clang" in cc_base
            if tgt.arch == "x86_32" and host.arch == "x86_64" and not is_clang:
                if not (tgt.triple and tgt.triple in cc_base):
                    flags.append("-m32")
            elif tgt.triple:
                if is_clang or not (tgt.triple in cc_base):
                    flags.append(f"--target={tgt.triple}")
    return flags


def build_native(args, extra, result):
    """Biên dịch mã C đã sinh ra: file thực thi (mặc định), file đối tượng .o
    (-c, để ghép với bootloader/linker script), hoặc assembly .s (-S).
    Trả về mã thoát."""
    c_code = result["c"]
    mode = "obj" if args.compile_obj else ("asm" if args.emit_asm else "exe")

    # Chỉ chế độ 'exe' HOSTED mới bắt buộc có 'main' (cần điểm vào để liên kết).
    # Freestanding/đối tượng/asm: điểm vào do người dùng/linker quyết định.
    if mode == "exe" and not args.freestanding and not result["has_main"]:
        print("gc: \033[1;31mlỗi:\033[0m không tìm thấy hàm 'main' "
              "(cần 'fn main() -> int { ... }' để tạo file thực thi; hoặc dùng "
              "'-c' để xuất file đối tượng, hoặc '--freestanding' cho kernel)",
              file=sys.stderr)
        return 1

    base = os.path.splitext(os.path.basename(args.input))[0]
    out_dir = os.path.dirname(os.path.abspath(args.input)) or "."
    default_ext = {"obj": ".o", "asm": ".s", "exe": ""}[mode]
    out_path = args.output or os.path.join(out_dir, base + default_ext)

    cc = find_cc(args.cc)
    if args.keep_c:
        c_path = os.path.join(out_dir, base + ".c")
        with open(c_path, "w") as f:
            f.write(c_code)
        keep = True
    else:
        tf = tempfile.NamedTemporaryFile("w", suffix=".c", delete=False)
        tf.write(c_code); tf.close()
        c_path = tf.name
        keep = False

    cmd = [cc, c_path, "-o", out_path] + _cc_common_flags(args, cc=cc)
    if mode == "obj":
        cmd.append("-c")
    elif mode == "asm":
        cmd.append("-S")
    cmd += extra
    if mode == "exe":
        # Liên kết: freestanding bỏ libc; hosted cần libm cho lib/std (toán f64).
        # '-ldl' cho FFI động (dlopen). glibc mới đã gộp vào libc nên cờ này
        # vô hại ở đó; các hệ khác vẫn cần.
        cmd += (["-nostdlib"] if args.freestanding else ["-lm", "-ldl"])
        cmd += link_flags(args, result.get("prog"))
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True)
    finally:
        if not keep and os.path.exists(c_path):
            os.unlink(c_path)

    if proc.returncode != 0:
        # 'extern fn' khai báo hàm libc với chữ ký lệch header (vd 'srand(int)'
        # thay vì 'u32', 'puts(*char)' thay vì 'str') -> gcc 'conflicting types'.
        # Đây là lỗi của mã G, không phải lỗi nội bộ — giải thích cho rõ.
        m = re.search(r"conflicting types for [‘'](\w+)[’']", proc.stderr)
        if m:
            print(f"gc: \033[31mlỗi\033[0m: 'extern fn {m.group(1)}' có chữ ký khác "
                  f"với khai báo trong header thư viện C — sửa kiểu tham số/kiểu "
                  f"trả về cho khớp (xem 'note: previous declaration' bên dưới; "
                  f"'str' = const char*, 'u32' = unsigned int, 'usize' = size_t):",
                  file=sys.stderr)
        elif ("--target=" in proc.stderr
              or "unrecognized command-line option" in proc.stderr):
            # Cross-compile thất bại vì TOOLCHAIN, không phải lỗi của G.
            tg = getattr(args, "_target", None)
            triple = getattr(tg, "triple", "?") if tg else "?"
            print(f"gc: \033[31mlỗi\033[0m: trình biên dịch C '{cc}' không "
                  f"biên dịch chéo được sang '{tg}'.\n"
                  f"    Cần một toolchain cho {triple}, ví dụ:\n"
                  f"      gc ... --target={tg} --cc={triple}-gcc\n"
                  f"      gc ... --target={tg} --cc=clang\n"
                  f"    (gcc bản thường không hiểu '--target='; clang thì có.)",
                  file=sys.stderr)
            print(proc.stderr, file=sys.stderr)
            return 1
        else:
            print("gc: lỗi biên dịch C backend (đây thường là lỗi nội bộ của G):",
                  file=sys.stderr)
        print(proc.stderr, file=sys.stderr)
        return 1

    label = {"obj": "đã tạo đối tượng", "asm": "đã xuất assembly",
             "exe": "đã biên dịch"}[mode]
    print(f"gc: \033[32m{label}\033[0m -> {out_path}"
          + (f"  (giữ {c_path})" if keep else ""))

    if args.run and mode == "exe" and not args.freestanding:
        print(f"gc: chạy {out_path}\n" + "-" * 44)
        sys.stdout.flush()
        rc = subprocess.run([out_path]).returncode
        print("-" * 44 + f"\ngc: chương trình kết thúc với mã {rc}")
        return rc
    return 0

def _split_extra_flags(extra):
    """Tách cờ dành cho bước biên dịch (.c -> .o) khỏi cờ chỉ dùng lúc liên kết
    (-T linker.ld, -Wl,..., -e entry, -nostartfiles, ...)."""
    compile_flags = []
    link_only = []
    i = 0
    while i < len(extra):
        tok = extra[i]
        if tok in ("-T", "-e", "-Map", "--entry") and i + 1 < len(extra):
            link_only.extend([tok, extra[i + 1]])
            i += 2
            continue
        if (tok.startswith("-T") or tok.startswith("-Wl,")
                or tok in ("-nostartfiles", "-nodefaultlibs", "-static",
                           "-shared", "-r", "-pie", "-no-pie")
                or tok.endswith((".o", ".a", ".ld", ".so"))):
            link_only.append(tok)
        else:
            compile_flags.append(tok)
        i += 1
    return compile_flags, link_only


def build_native_multi(args, extra, g_results, other_inputs):
    """Biên dịch từng file .g thành .o rồi liên kết chung (hỗ trợ đa tệp
    freestanding/kernel kèm file .s/.o/.c và linker script)."""
    mode = "obj" if args.compile_obj else ("asm" if args.emit_asm else "exe")
    if mode in ("obj", "asm") and args.output:
        print("gc: \033[1;31mlỗi:\033[0m không thể dùng '-o' với '-c'/'-S' khi có nhiều file nguồn",
              file=sys.stderr)
        return 1
    if mode == "exe" and not args.freestanding:
        if not any(r["has_main"] for r in g_results):
            print("gc: \033[1;31mlỗi:\033[0m không tìm thấy hàm 'main' trong các file nguồn "
                  "(hoặc dùng '-c' / '--freestanding')", file=sys.stderr)
            return 1

    cc = find_cc(args.cc)
    common = _cc_common_flags(args, cc=cc)
    compile_extra, link_only = _split_extra_flags(extra)

    temp_files = []
    obj_paths = []
    try:
        for item in g_results:
            src_path = item["path"]
            base = os.path.splitext(os.path.basename(src_path))[0]
            out_dir = os.path.dirname(os.path.abspath(src_path)) or "."
            if args.keep_c:
                c_path = os.path.join(out_dir, base + ".c")
                with open(c_path, "w") as f:
                    f.write(item["c"])
            else:
                tf = tempfile.NamedTemporaryFile("w", suffix=".c", delete=False)
                tf.write(item["c"])
                tf.close()
                c_path = tf.name
                temp_files.append(c_path)

            if mode == "asm":
                s_path = os.path.join(out_dir, base + ".s")
                cmd = [cc, c_path, "-o", s_path] + common + ["-S"] + compile_extra
                proc = subprocess.run(cmd, capture_output=True, text=True)
                if proc.returncode != 0:
                    print(f"gc: lỗi biên dịch {src_path}:\n{proc.stderr}", file=sys.stderr)
                    return 1
                print(f"gc: \033[32mđã xuất assembly\033[0m -> {s_path}")
                continue

            if mode == "obj":
                o_path = os.path.join(out_dir, base + ".o")
            else:
                tf_o = tempfile.NamedTemporaryFile(suffix=".o", delete=False)
                tf_o.close()
                o_path = tf_o.name
                temp_files.append(o_path)

            cmd = [cc, c_path, "-o", o_path] + common + ["-c"] + compile_extra
            proc = subprocess.run(cmd, capture_output=True, text=True)
            if proc.returncode != 0:
                print(f"gc: lỗi biên dịch {src_path}:\n{proc.stderr}", file=sys.stderr)
                return 1
            obj_paths.append(o_path)
            if mode == "obj":
                print(f"gc: \033[32mđã tạo đối tượng\033[0m -> {o_path}")

        if mode in ("obj", "asm"):
            return 0

        first = g_results[0]["path"]
        base = os.path.splitext(os.path.basename(first))[0]
        out_dir = os.path.dirname(os.path.abspath(first)) or "."
        out_path = args.output or os.path.join(out_dir, base)

        cmd = [cc] + obj_paths + list(other_inputs) + ["-o", out_path] + common + compile_extra + link_only
        cmd += (["-nostdlib"] if args.freestanding else ["-lm", "-ldl"])
        seen_flags = set()
        for item in g_results:
            for fl in link_flags(args, item.get("prog")):
                if fl not in seen_flags:
                    seen_flags.add(fl)
                    cmd.append(fl)
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            print("gc: lỗi liên kết đa tệp:", file=sys.stderr)
            print(proc.stderr, file=sys.stderr)
            return 1
    finally:
        for p in temp_files:
            if os.path.exists(p):
                os.unlink(p)

    print(f"gc: \033[32mđã biên dịch\033[0m -> {out_path}")
    if args.run and not args.freestanding:
        print(f"gc: chạy {out_path}\n" + "-" * 44)
        sys.stdout.flush()
        rc = subprocess.run([out_path]).returncode
        print("-" * 44 + f"\ngc: chương trình kết thúc với mã {rc}")
        return rc
    return 0



def main(argv):
    if (argv and argv[0] in ("init", "build", "run", "check", "test")
            and not os.path.isfile(argv[0])):
        from . import project as _proj
        return _proj.run_subcommand(argv[0], argv[1:])
    import argparse
    ap = argparse.ArgumentParser(prog="gc", description="Trình biên dịch ngôn ngữ G")
    # nargs="*" hỗ trợ 0 file ('--list-targets'/'--version'), 1 file, hoặc
    # nhiều file (.g và tuỳ chọn .o/.s/.c) để biên dịch và liên kết cùng nhau.
    ap.add_argument("inputs", nargs="*",
                    help="file nguồn .g (một hoặc nhiều file; có thể kèm .o/.s/.c khi liên kết)")
    ap.add_argument("-o", "--output", help="tên file thực thi đầu ra")
    ap.add_argument("--emit-c", action="store_true", help="xuất mã C, không biên dịch")
    ap.add_argument("--keep-c", action="store_true", help="giữ lại file .c trung gian")
    ap.add_argument("-r", "--run", action="store_true", help="biên dịch rồi chạy")
    ap.add_argument("--check", action="store_true", help="chỉ kiểm tra kiểu, không sinh mã")
    ap.add_argument("--tokens", action="store_true", help="in danh sách token")
    ap.add_argument("--ast", action="store_true", help="in cây cú pháp AST")
    ap.add_argument("--cc", default=None, help="trình biên dịch C (mặc định tự dò)")
    ap.add_argument("-w", "--no-warnings", action="store_true",
                    help="tắt cảnh báo (vd biến khai báo mà không dùng)")
    ap.add_argument("-W", "--warnings-as-errors", action="store_true",
                    help="coi cảnh báo là lỗi (dừng biên dịch)")
    ap.add_argument("--freestanding", action="store_true",
                    help="chế độ không libc (kernel/firmware): -ffreestanding "
                         "-nostdlib, không cần 'main', runtime tự cài memcpy/panic")
    ap.add_argument("-c", "--compile-obj", action="store_true",
                    help="biên dịch thành file đối tượng .o (không liên kết) — "
                         "để ghép với bootloader/linker script")
    ap.add_argument("-S", "--emit-asm", action="store_true",
                    help="xuất mã assembly .s của chương trình")
    ap.add_argument("-O", default="2", help="mức tối ưu (0,1,2,3,s,g), mặc định 2")
    ap.add_argument("--no-checks", action="store_true",
                    help="tắt kiểm tra lúc chạy (biên mảng tĩnh, chia cho 0) — "
                         "nhanh hơn, nhưng lỗi trở thành hành vi không xác định")
    ap.add_argument("--target", default=None,
                    help="kiến trúc đích: " + ", ".join(_target_names())
                         + " (mặc định: máy hiện tại)")
    ap.add_argument("--list-targets", action="store_true",
                    help="liệt kê target và năng lực phần cứng của chúng")
    ap.add_argument("-l", "--lib", action="append", default=[],
                    metavar="TÊN",
                    help="liên kết thư viện ngoài (như '-lm' của cc); lặp lại "
                         "được. Cũng có thể khai báo bằng '@link(\"m\")'")
    ap.add_argument("-L", "--libdir", action="append", default=[],
                    metavar="THƯ_MỤC",
                    help="thư mục tìm thư viện khi liên kết")
    ap.add_argument("--opt-ir", action="store_true",
                    help="chạy các pass tối ưu trên G-IR trước khi sinh mã")
    ap.add_argument("--interp", action="store_true",
                    help="chạy chương trình bằng trình thông dịch G-IR "
                         "(hiện thực tham chiếu, không qua C)")
    ap.add_argument("--emit-ir", action="store_true",
                    help="xuất G-IR dạng văn bản (biểu diễn trung gian)")
    ap.add_argument("--verify-ir", action="store_true",
                    help="hạ sang G-IR rồi chạy trình kiểm bất biến IR")
    ap.add_argument("--backend", default="c",
                    help="backend sinh mã: " + ", ".join(_backend_names()))
    ap.add_argument("--diag-format", choices=("text", "json", "lsp"),
                    default="text",
                    help="định dạng chẩn đoán: text (mặc định), json, hoặc lsp")
    ap.add_argument("--debug", action="store_true",
                    help="in traceback đầy đủ khi gặp lỗi nội bộ")
    ap.add_argument("--version", action="version", version=f"gc (ngôn ngữ G) {VERSION}")
    # Tách cờ '-Wl,...' trước khi argparse chạy (nếu không argparse sẽ tách
    # '-Wl,...' thành '-W' + '-l ...' làm hỏng cờ truyền cho linker).
    wl_flags = [a for a in argv if a.startswith("-Wl,")]
    argv_clean = [a for a in argv if not a.startswith("-Wl,")]
    args, extra = ap.parse_known_args(argv_clean)
    extra = extra + wl_flags

    if args.list_targets:
        return list_targets()

    if not args.inputs:
        ap.print_usage(sys.stderr)
        print("gc: thiếu file nguồn .g", file=sys.stderr)
        return 1

    g_inputs = [p for p in args.inputs if p.endswith(".g")]
    other_inputs = [p for p in args.inputs if not p.endswith(".g")]
    if not g_inputs:
        g_inputs = list(args.inputs)
        other_inputs = []
    args.input = g_inputs[0]

    # Phân giải target một lần rồi truyền xuống checker/backend.
    from . import target as _t
    try:
        tgt = _t.get(args.target)
    except KeyError:
        print(f"gc: target không tồn tại: '{args.target}' — có: "
              f"{', '.join(_t.available())}", file=sys.stderr)
        return 1

    for p in args.inputs:
        if not os.path.exists(p):
            print(f"gc: không tìm thấy file: {p}", file=sys.stderr)
            return 1
    if args.O not in ("0", "1", "2", "3", "s", "g", "z", "fast"):
        print(f"gc: mức tối ưu không hợp lệ: -O{args.O} (dùng 0,1,2,3,s,g)",
              file=sys.stderr)
        return 1

    try:
        if args.tokens:
            dump_tokens(args.input)
            return 0
        if args.ast:
            dump_ast(args.input)
            return 0
        # Backend phải tồn tại — trước đây '--backend=nope' bị bỏ qua âm thầm.
        from . import backend as _B
        try:
            _B.get(args.backend)
        except _B.BackendError as e:
            print(f"gc: {e}", file=sys.stderr)
            return 1
        if args.interp:
            return run_interp(args.input, args.freestanding, tgt, args.opt_ir)
        if args.emit_ir or args.backend == "ir":
            return emit_ir(args.input, args.freestanding, tgt, args.opt_ir)
        if args.verify_ir:
            return verify_ir(args.input, args.freestanding, tgt, args.opt_ir)
        if args.diag_format in ("json", "lsp"):
            import json
            diags, has_err = collect_diagnostics(
                args.input, args.freestanding, tgt,
                no_warnings=args.no_warnings,
                warnings_as_errors=args.warnings_as_errors,
            )
            payload = {
                "version": VERSION,
                "format": args.diag_format,
                "diagnostics": [
                    d.to_lsp() if args.diag_format == "lsp" else d.to_dict()
                    for d in diags
                ],
            }
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 1 if has_err else 0
        if args.check:
            sep = {os.path.abspath(x) for x in g_inputs} if len(g_inputs) > 1 else None
            for p in g_inputs:
                check_program(p, args.freestanding, args.no_warnings,
                              args.warnings_as_errors, tgt, separate_units=sep)
                print(f"gc: \033[32mOK\033[0m — không phát hiện lỗi kiểu trong {p}")
            return 0

        # Mọi backend sinh mã đều đi qua G-IR: frontend -> IRGen -> verify -> emit.
        from . import irverify
        multi_mode = len(g_inputs) > 1 or bool(other_inputs)
        if multi_mode:
            if args.emit_c:
                print("gc: \033[1;31mlỗi:\033[0m '--emit-c' chỉ hỗ trợ một file .g mỗi lần",
                      file=sys.stderr)
                return 1
            if args.backend == "llvm":
                print("gc: \033[1;31mlỗi:\033[0m biên dịch đa tệp hiện hỗ trợ backend C (mặc định)",
                      file=sys.stderr)
                return 1
            g_results = []
            sep = {os.path.abspath(x) for x in g_inputs} if len(g_inputs) > 1 else None
            for p in g_inputs:
                mod, prog = build_ir(
                    p, args.freestanding, tgt, args.opt_ir,
                    no_warnings=args.no_warnings,
                    warnings_as_errors=args.warnings_as_errors,
                    separate_units=sep)
                errs = irverify.verify(mod)
                if errs:
                    print(f"gc: \033[1;31mIR không hợp lệ ({p}):\033[0m {errs[0]}",
                          file=sys.stderr)
                    return 1
                try:
                    code = _B.get(args.backend).emit(mod)
                except _B.BackendError as e:
                    print(f"gc: \033[1;31mlỗi backend {args.backend} ({p}):\033[0m {e}",
                          file=sys.stderr)
                    return 1
                g_results.append({"path": p, "c": code, "has_main": has_main(prog), "prog": prog})
            args._target = tgt
            return build_native_multi(args, extra, g_results, other_inputs)

        mod, prog = build_ir(
            args.input, args.freestanding, tgt, args.opt_ir,
            no_warnings=args.no_warnings,
            warnings_as_errors=args.warnings_as_errors)
        errs = irverify.verify(mod)
        if errs:
            print(f"gc: \033[1;31mIR không hợp lệ:\033[0m {errs[0]}",
                  file=sys.stderr)
            return 1
        try:
            code = _B.get(args.backend).emit(mod)
        except _B.BackendError as e:
            print(f"gc: \033[1;31mlỗi backend {args.backend}:\033[0m {e}",
                  file=sys.stderr)
            return 1
        if args.backend == "llvm":
            return build_llvm(args, extra, code, prog, tgt)
        result = {"c": code, "has_main": has_main(prog), "prog": prog}
    except GError as e:
        print(render_diag(e.filename, e.source, e.line, e.col, e.msg, e.phase, diag=e.diag),
              file=sys.stderr)
        more = getattr(e, "more", [])
        for x in more:
            print(render_diag(x.filename, x.source, x.line, x.col, x.msg, x.phase, diag=x.diag),
                  file=sys.stderr)
        if more:
            n = len(more) + 1
            tail = (" (dừng sau %d lỗi)" % n) if n >= CheckErrors.MAX else ""
            print(f"gc: \033[1;31m{n} lỗi\033[0m{tail}", file=sys.stderr)
        return 1
    except RecursionError:
        print("gc: \033[1;31mlỗi:\033[0m đệ quy quá sâu khi biên dịch "
              "(biểu thức/cấu trúc lồng quá phức tạp?)", file=sys.stderr)
        return 2
    except Exception as e:  # lỗi nội bộ không lường trước -> không xả traceback thô
        if args.debug:
            raise
        print(f"gc: \033[1;31mlỗi nội bộ trình biên dịch:\033[0m {type(e).__name__}: {e}",
              file=sys.stderr)
        print("    (chạy lại với --debug để xem traceback; đây là bug của G, "
              "vui lòng báo cáo)", file=sys.stderr)
        return 2

    if args.emit_c:
        if args.output:
            with open(args.output, "w") as f:
                f.write(result["c"])
            print(f"gc: đã ghi mã C vào {args.output}")
        else:
            print(result["c"])
        return 0

    args._target = tgt
    return build_native(args, extra, result)
