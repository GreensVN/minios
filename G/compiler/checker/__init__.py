"""G Language - Gói kiểm tra kiểu và ngữ nghĩa (Type & Semantic Checker).
Được tách từ checker.py đơn khối (v0.32.0) thành các module chuyên trách.
"""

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
from .builtins import BuiltinsMixin
from .comptime import ComptimeMixin
from .decls import DeclsMixin
from .closures import ClosuresMixin
from .exprs import ExprsMixin
from .ops import OpsMixin
from .generics import GenericsMixin
from .stmts import StmtsMixin
from .typesys import TypeSysMixin


class Checker(
    ComptimeMixin,
    DeclsMixin,
    GenericsMixin,
    TypeSysMixin,
    StmtsMixin,
    ExprsMixin,
    OpsMixin,
    ClosuresMixin,
    BuiltinsMixin,
):
    def __init__(self, program: A.Program, freestanding: bool = False,
                 target=None):
        self.prog = program
        self.freestanding = freestanding
        self.target = target if target is not None else _tgt.default_target()
        # 'usize'/'isize' theo BỀ RỘNG CON TRỎ của target (wasm32 -> 32-bit).
        # Trước đây cả hai bảng đều hardcode 64-bit, nên trên target 32-bit
        # 'let n: usize = 5_000_000_000' lọt qua rồi tràn âm thầm lúc chạy.
        self.primitives = T.sized_primitives(self.target.ptr_bits)
        self.int_bounds = T.int_bounds(self.target.ptr_bits)
        self.warnings = []         # [(msg, line, col, file)] — không chặn biên dịch
        self._decl_nodes = {}      # id(info) -> node khai báo (cho cảnh báo không dùng)
        self._used_names = set()   # tên đã được ĐỌC ở đâu đó
        self._assigned_cnames = set()  # tên C đã bị GHI (gán/++/for mut/&mut)
        self._decl_node = None     # node đang khai báo (đặt quanh declare())
        self.cur_src_file = None
        self.structs = {}          # name -> {field: GType}
        self.struct_order = {}     # name -> [field names]
        self.struct_attrs = {}     # name -> {"packed": bool, "align": int}
        self.traits = {}           # tên trait -> A.TraitDef
        self.trait_impls = {}      # tên kiểu -> {tên trait đã impl}
        self.generic_funcs = {}    # tên -> A.Function (KHUÔN generic)
        self.generic_structs = {}  # tên -> A.StructDef (KHUÔN struct generic)
        self.generic_enums = {}    # tên -> A.EnumDef (KHUÔN enum generic)
        self.generic_impls = {}    # tên struct/enum generic -> [A.Impl]
        self.struct_insts = {}     # (tên, bộ kiểu) -> tên struct đã nhân bản
        self.enum_insts = {}       # (tên, bộ kiểu) -> tên enum đã nhân bản
        self._pending_struct_impls = []   # impl của struct generic, kiểm sau
        self._inst_type_args = {}         # mangled_name -> (tmpl_name, tuple[GType])
        self._lambda_counter = 0
        self._enclosing_locals = set()
        self._enclosing_vars = {}        # name -> (GType, mutable, c_name)
        self.closures = {}               # __closure_env_N -> metadata dict
        self.closure_types = {}          # (params, ret) -> __g_closure_N
        self._closure_adapters = {}      # key -> __closure_adapt_N
        self._local_stack_closures = set()  # biến Fn(...) trỏ env trên stack hàm hiện tại
        self.generic_insts = {}    # (tên, bộ kiểu) -> tên hàm đã nhân bản
        self._mono_depth = 0
        self._layout_cache = None  # engine bố cục (layout.py), dựng lười
        self._layout_gen = -1
        self.enums = {}            # name -> {variant: value_int}
        self.enum_of_variant = {}  # variant -> enum name
        self.enum_payloads = {}    # name -> {variant: [GType, ...]}
        self.tagged_enums = set()  # các enum có ít nhất một biến thể mang payload
        self.methods = {}          # struct -> {method: Function}
        self.funcs = {}            # name -> GType(func)
        self.func_defs = {}        # name -> Function (để kiểm tra tên tham số)
        self.globals = {}          # name -> (GType, mutable)
        self.scopes = []           # ngăn xếp scope cục bộ
        self.type_names = set()    # mọi tên kiểu hợp lệ (gợi ý lỗi)
        self.cur_ret = T.VOID
        self.cur_fn = "<global>"
        self.cur_file = None       # file đang kiểm tra (chẩn đoán đa module)
        self.loop_depth = 0        # độ sâu vòng lặp (kiểm tra break/continue)
        self.fn_cnames = set()     # mọi tên C đã dùng trong hàm hiện tại (chống shadow)

    # ---------- tiện ích lỗi ----------
    def err(self, msg, node=None):
        line = getattr(node, "line", 0) if node is not None else 0
        col = getattr(node, "col", 0) if node is not None else 0
        raise CheckError(msg, line, col, self.cur_file)

    # ---------- API ----------
    def check(self):
        # Đăng ký sớm thân MỌI hàm cho bộ thông dịch comptime (chỉ cần tên +
        # params + body, KHÔNG cần phân giải kiểu) — nhờ vậy việc gấp lời gọi
        # hàm thành hằng (cỡ mảng '[sq(3)]int', giá trị const) hoạt động ở mọi
        # giai đoạn, kể cả trước khi collect_funcs() chạy. (Trước đây '_all_funcs'
        # không bao giờ được gán -> toàn bộ trình thông dịch comptime là mã chết.)
        self._all_funcs = {
            it.name: it for it in self.prog.items
            if isinstance(it, A.Function) and it.body is not None
        }
        self.collect_const_values()
        self._extract_generic_structs()
        self.collect_types()
        self._register_builtin_traits()
        # Chia sẻ bảng giá trị enum cho codegen (để sinh hàm tên-biến-thể, khử
        # trùng nhãn 'case' theo giá trị) — tránh phụ thuộc ngược checker<-codegen.
        self.collect_funcs()
        self.collect_globals()
        self._recover(self.check_trait_impls)
        self._errors = []
        # Kiểm tra thuộc tính @ (đích hợp lệ, số/kiểu đối số) trước khi sinh mã
        # (phục hồi theo từng mục để báo hết một lượt).
        for it in self.prog.items:
            self.cur_file = getattr(it, "src_file", None)
            if isinstance(it, A.Function):
                self._recover(self.validate_attrs, getattr(it, "attrs", []), "fn", it)
            elif isinstance(it, A.StructDef):
                self._recover(self.validate_attrs, getattr(it, "attrs", []), "struct", it)
            elif isinstance(it, A.GlobalVar):
                self._recover(self.validate_attrs, getattr(it, "attrs", []), "global", it)
            elif isinstance(it, A.Impl):
                for m in it.methods:
                    self._recover(self.validate_attrs, getattr(m, "attrs", []), "fn", m)
        for it in self.prog.items:
            if isinstance(it, A.StaticAssert):
                self.cur_file = getattr(it, "src_file", None)
                self._recover(self._check_static_assert, it.args, it)
        for it in self.prog.items:
            self.cur_file = getattr(it, "src_file", None)
            if (isinstance(it, A.Function) and it.body is not None
                    and not getattr(it, "_already_checked", False)):
                self._recover(self.check_function, it)
            elif isinstance(it, A.Impl):
                for m in it.methods:
                    if m.body is not None and not getattr(m, "type_params", None):
                        self._recover(self.check_function, m)
        # Method của struct generic được sinh LƯỜI trong lúc kiểm, nên kiểm
        # thân của chúng ở đây (lặp tới khi không còn bản nhân mới).
        seen = 0
        while self._pending_struct_impls and seen < 64:
            batch = self._pending_struct_impls
            self._pending_struct_impls = []
            for im in batch:
                seen += 1
                self.cur_file = getattr(im, "src_file", None)
                if im.trait is not None:
                    self._recover(self._check_single_trait_impl, im)
                for m in im.methods:
                    if m.body is not None and not getattr(m, "type_params", None):
                        self._recover(self.check_function, m)
        if self._errors:
            raise CheckErrors(self._errors)
        return self.prog

    def _recover(self, fn, *args):
        """Chạy 'fn' và NUỐT CheckError: ghi lại lỗi rồi tiếp tục để báo được
        nhiều lỗi trong một lần biên dịch. Phạm vi/scope được khôi phục về độ sâu
        trước khi gọi (câu lệnh lỗi có thể đã push mà chưa pop). Dừng thu thập
        khi vượt CheckErrors.MAX. Chỉ dùng ở ranh giới câu lệnh/hàm — bên trong
        biểu thức vẫn ném để không suy luận tiếp trên AST hỏng."""
        depth = len(self.scopes)
        loop_depth = self.loop_depth
        try:
            return fn(*args)
        except CheckError as e:
            errs = getattr(self, "_errors", None)
            if errs is None:
                raise
            del self.scopes[depth:]
            self.loop_depth = loop_depth
            errs.append(e)
            if len(errs) >= CheckErrors.MAX:
                raise CheckErrors(errs)
            return None

__all__ = [
    "Checker",
    "CheckError",
    "CheckErrors",
    "BUILTINS",
    "LIBC_NAMES",
    "extract_placeholders",
    "count_placeholders",
    "edit_distance",
    "suggest",
]
