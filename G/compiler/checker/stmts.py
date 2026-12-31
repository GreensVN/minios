"""Kiểm tra thân hàm, câu lệnh, luồng điều khiển (match/for/defer) và tính khả biến lvalue."""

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


class StmtsMixin:
    def check_function(self, fn: A.Function):
        self.cur_fn = fn.name
        self._cur_params = fn.params
        self.cur_src_file = getattr(fn, "src_file", None) or self.cur_src_file
        self.fn_cnames = set()
        self._local_stack_closures = set()
        self.push()
        seen = set()
        for p in fn.params:
            if p.name in seen:
                self.err(f"tham số trùng tên '{p.name}' trong hàm '{fn.name}'", fn)
            seen.add(p.name)
            # 'self' luôn khả biến (là con trỏ tới đối tượng nhận; việc có được
            # SỬA hay không đã kiểm ở nơi gọi qua _require_mutable_receiver).
            pmut = getattr(p, "mutable", False) or p.name == "self"
            p.c_name = self.declare(p.name, self.resolve(p.type), pmut)
        self.cur_ret = self.resolve(fn.ret)
        if self.cur_ret.kind == "array":
            self.err(
                f"hàm '{fn.name}' không thể trả về mảng theo giá trị "
                f"('{self.tyname(self.cur_ret)}') — hãy bọc mảng trong struct, "
                f"hoặc nhận con trỏ tới bộ đệm đầu ra làm tham số", fn)
        self.check_block(fn.body)
        self.pop()
        # Phân tích đường về: hàm non-void phải trả về trên mọi nhánh.
        if self.cur_ret.kind != "void" and not self._always_returns(fn.body):
            self.err(
                f"hàm '{fn.name}' kiểu '{self.tyname(self.cur_ret)}' có thể kết thúc "
                f"mà không trả về giá trị (thiếu 'return' trên một nhánh)", fn)

    def check_block(self, body):
        self.push()
        for st in body:
            # Phục hồi theo từng câu lệnh: lỗi ở câu này không chặn kiểm tra câu
            # sau (biến 'let' lỗi vẫn được khai báo kiểu 'unknown' — xem check_let).
            self._recover(self.check_stmt, st)
        self.pop()
        self._check_unreachable(body)

    @staticmethod
    def _stmt_pos(st):
        """Nút mang vị trí (line/col) cho một câu lệnh — lần vào biểu thức/câu
        lệnh con với các nút bọc không có line/col riêng (ExprStmt, Defer)."""
        if isinstance(st, A.ExprStmt):
            return st.expr
        if isinstance(st, A.Defer):
            return Checker._stmt_pos(st.stmt)
        return st

    def _hard_diverges(self, st) -> bool:
        """Câu lệnh thoát TƯỜNG MINH (return/break/continue/panic/unreachable/todo).
        Khác _stmt_diverges: KHÔNG tính diverge suy luận (match vét cạn, if-else đều
        thoát, loop vô hạn) — vì mã sau những cấu trúc đó thường là 'return phòng
        thủ' hợp lệ. Chỉ mã sau một terminator tường minh mới chắc chắn là chết."""
        if isinstance(st, (A.Return, A.Break, A.Continue)):
            return True
        if isinstance(st, A.ExprStmt):
            return self._expr_diverges(st.expr)   # panic/unreachable/todo
        return False

    def _check_unreachable(self, body):
        """Báo lỗi nếu một câu lệnh nằm NGAY SAU một câu lệnh thoát tường minh
        ('return'/'break'/'continue'/'panic'...) trong cùng khối — mã đó không bao
        giờ chạy, gần như luôn là sót lại hoặc nhầm luồng."""
        for i in range(len(body) - 1):
            if self._hard_diverges(body[i]):
                self.err(
                    "mã không thể tới được: câu lệnh này nằm sau một câu lệnh luôn "
                    "thoát ('return'/'break'/'continue'/'panic') — hãy xoá hoặc sửa "
                    "lại luồng điều khiển",
                    self._stmt_pos(body[i + 1]))
                return

    # ---------- phân tích đường về (mọi nhánh có return/diverge?) ----------
    def _always_returns(self, body) -> bool:
        """True nếu khối CHẮC CHẮN không rơi xuống cuối (return/panic/loop vô hạn
        /if-else đều thoát/match vét cạn đều thoát). Phân tích bảo toàn (sound)."""
        for st in body:
            if self._stmt_diverges(st):
                return True
        return False

    def _stmt_diverges(self, st) -> bool:
        if isinstance(st, A.Return):
            return True
        if isinstance(st, A.ExprStmt):
            return self._expr_diverges(st.expr)
        if isinstance(st, A.If):
            # cần CẢ then và else, và else phải tồn tại
            if st.els is None:
                return False
            return self._always_returns(st.then) and self._always_returns(st.els)
        if isinstance(st, A.Block):
            return self._always_returns(st.body)
        if isinstance(st, A.Loop):
            # loop { } vô hạn diverge TRỪ KHI có 'break' thoát ra
            return not self._has_break(st.body)
        if isinstance(st, A.While):
            # 'while true' / 'while 1' / 'while <hằng khác 0>' là vòng lặp vô hạn
            # (như 'loop') -> diverge nếu không có 'break' thoát ra. Điều kiện gấp
            # được thành hằng khác 0 lúc biên dịch mới tính (bảo toàn).
            c = self._fold_const_int(st.cond)
            if c is not None and c != 0:
                return not self._has_break(st.body)
            return False
        if isinstance(st, A.Match):
            # vét cạn (có nhánh _, HOẶC match enum phủ hết variant) và mọi nhánh
            # đều diverge. Nhánh có guard KHÔNG được tính là vét cạn (điều kiện có
            # thể sai lúc chạy -> rơi xuống).
            exhaustive = getattr(st, "has_default", False) or any(
                p is None and g is None for p, g, _ in st.arms
            ) or self._match_covers_enum(st)
            if not exhaustive:
                return False
            return all(self._always_returns(b) for _, _, b in st.arms)
        return False

    def _check_return_closure_escape(self, v, vt, st):
        """Chặn trả về closure trỏ tới biến cục bộ trên stack frame sắp huỷ (dangling pointer)."""
        if getattr(v, "_coerce_to_closure", None) is not None:
            self.err(
                "không thể trả về closure 'Fn(...)' bắt biến cục bộ trên stack của hàm hiện tại "
                "(con trỏ môi trường sẽ bị treo sau khi hàm kết thúc)", st)
        if isinstance(v, A.Ident) and v.name in self._local_stack_closures:
            self.err(
                f"không thể trả về closure '{v.name}' trỏ tới môi trường stack của hàm hiện tại "
                f"(dangling pointer)", st)
        if vt is not None and vt.kind == "struct" and vt.name in self.closures:
            if self.closures[vt.name]["has_ref_capture"]:
                self.err(
                    "không thể trả về closure bắt biến cục bộ theo tham chiếu (mut) ra khỏi hàm "
                    "(dangling pointer)", st)

    def _check_return_local_addr(self, v, st):
        """'return &x' / 'return &arr[i]' / 'return arr' với x/arr là BIẾN CỤC BỘ
        (không phải tham số con trỏ/global): trả về con trỏ tới stack frame đã bị
        huỷ -> segfault/rác âm thầm. Bắt tĩnh trường hợp trực tiếp."""
        root = None
        if isinstance(v, A.Unary) and v.op == "&":
            root = v.operand
            # đi về biến gốc qua .field / [i] (không đi qua con trỏ)
            while True:
                if isinstance(root, A.FieldAccess):
                    bt = getattr(root.base, "gtype", None)
                    if bt is not None and bt.kind == "ptr":
                        return
                    root = root.base
                elif isinstance(root, A.Index):
                    bt = getattr(root.base, "gtype", None)
                    if bt is None or bt.kind != "array" or bt.n == "dyn":
                        return
                    root = root.base
                else:
                    break
        elif isinstance(v, A.Ident):
            vt = getattr(v, "gtype", None)
            if vt is not None and self._is_static_array(vt):
                root = v          # mảng tĩnh cục bộ phân rã thành con trỏ
        if not isinstance(root, A.Ident):
            return
        name = root.name
        # cục bộ (trong scopes, KHÔNG phải global)?
        local = any(name in sc for sc in self.scopes)
        if not local:
            return
        info = self.lookup(name)
        if info is None:
            return
        # tham số/biến kiểu con trỏ hoặc []T trỏ ra ngoài frame -> 'return &p[i]'
        # đã bị loại ở trên (bt.kind != array). Còn lại: ô nhớ trong frame.
        self.err(f"trả về địa chỉ của biến cục bộ '{name}' — bộ nhớ này bị huỷ "
                 f"khi hàm kết thúc (con trỏ treo). Cấp phát heap (g_alloc) hoặc "
                 f"nhận con trỏ tới bộ đệm đầu ra làm tham số", st)

    def _match_covers_enum(self, st: A.Match) -> bool:
        """match trên enum có liệt kê HẾT mọi variant không (vét cạn không cần '_')."""
        subj_t = getattr(st, "subject_type", None)
        if subj_t is not None and subj_t.kind == "bool":
            # bool: 'true' và 'false' (không guard) là vét cạn.
            covered = set()
            for pats, guard, _ in st.arms:
                if pats is None or guard is not None:
                    continue
                for p in pats:
                    if isinstance(p, A.BoolLit):
                        covered.add(bool(p.value))
            return covered == {True, False}
        if subj_t is None or subj_t.kind != "enum":
            return False
        all_variants = set(self.enums.get(subj_t.name, {}))
        if not all_variants:
            return False
        covered = set()
        for pats, guard, _ in st.arms:
            if pats is None or guard is not None:
                continue   # nhánh có guard không bảo đảm phủ -> bỏ qua
            for p in pats:
                pv = self._pat_variant(p)
                if pv is not None and pv in all_variants:
                    covered.add(pv)
        return covered >= all_variants

    def _expr_diverges(self, e) -> bool:
        # panic/unreachable/todo không bao giờ trả về
        if isinstance(e, A.Call) and isinstance(e.func, A.Ident):
            if e.func.name in ("panic", "unreachable", "todo"):
                return True
        return False

    def _has_break(self, body) -> bool:
        """Có 'break' nào thuộc vòng lặp HIỆN TẠI (không tính vòng lặp lồng bên trong)."""
        for st in body:
            if isinstance(st, A.Break):
                return True
            if isinstance(st, A.If):
                if self._has_break(st.then):
                    return True
                if st.els and self._has_break(st.els):
                    return True
            elif isinstance(st, A.Block):
                if self._has_break(st.body):
                    return True
            elif isinstance(st, A.Match):
                if any(self._has_break(b) for _, _, b in st.arms):
                    return True
            # KHÔNG đệ quy vào While/For/ForEach/Loop: break ở đó thuộc vòng lặp khác
        return False

    def check_stmt(self, st):
        if isinstance(st, A.Let):
            try:
                self._check_let(st)
            except CheckError:
                # Vẫn khai báo biến (kiểu 'unknown') để các câu sau không báo
                # thêm hàng loạt "chưa khai báo" vô ích khi phục hồi lỗi.
                if self.scopes and st.name not in self.scopes[-1]:
                    gt = T.UNKNOWN
                    if st.type is not None:
                        try:
                            gt = self.resolve(st.type)
                        except CheckError:
                            gt = T.UNKNOWN
                    st.resolved_type = gt
                    self._decl_node = st
                    st.c_name = self.declare(st.name, gt, st.mutable)
                    self._decl_node = None
                raise
            return
        self._check_stmt(st)

    def _check_let(self, st: A.Let):
        # 'let P{...} = v': biến ẩn giữ v — kiểm tên struct khớp để báo lỗi rõ
        # ràng thay vì để lỗi "không có trường" của từng binding.
        dsname = getattr(st, "destructure_of", None)
        if dsname is not None:
            vt = self.infer(st.value)
            if dsname not in self.structs:
                sug = suggest(dsname, set(self.structs))
                msg = f"struct chưa định nghĩa: '{dsname}'"
                if sug:
                    msg += f" — có phải '{sug}'?"
                self.err(msg, st)
            got = vt.name if vt.kind == "struct" else (
                vt.elem.name if vt.kind == "ptr" and vt.elem
                and vt.elem.kind == "struct" else None)
            if got is None:
                self.err(
                    f"'let {dsname}{{...}}' cần một giá trị struct nhưng nhận "
                    f"'{self.tyname(vt)}'", st)
            elif got != dsname:
                self.err(
                    f"'let {dsname}{{...}}' không khớp: giá trị có kiểu "
                    f"'{got}'", st)
        if True:
            # Mảng literal có chú thích kiểu: cho phép phần tử 'null' (kiểu đích
            # là mảng con trỏ) — gắn kiểu mong đợi trước khi suy luận.
            if isinstance(st.value, A.Lambda) and st.type is not None:
                try:
                    self._apply_lambda_hint(st.value, self.resolve(st.type))
                except CheckError:
                    pass
            if isinstance(st.value, A.ArrayLit) and st.type is not None:
                try:
                    st.value.expected = self.resolve(st.type)
                except CheckError:
                    pass
            # 'const N = ...' CỤC BỘ cũng là hằng biên dịch: ghi vào const_ints để
            # dùng được làm cỡ mảng ('[N]int') và số lần lặp ('[v; N]'), giống
            # const toàn cục. Tên bị che (shadow) sẽ ghi đè — đúng phạm vi từ đây.
            if getattr(st, "is_const", False) and st.value is not None:
                cv = self._fold_const_int(st.value)
                if cv is not None:
                    self.const_ints[st.name] = cv
                else:
                    self.const_ints.pop(st.name, None)
            val_t = self.infer(st.value) if st.value is not None else None
            # Gán kết quả của hàm void cho biến là vô nghĩa (C: 'declared void').
            if val_t is not None and val_t.kind == "void":
                fn = (st.value.func.name if isinstance(st.value, A.Call)
                      and isinstance(st.value.func, A.Ident) else "biểu thức")
                self.err(
                    f"không thể gán giá trị từ '{fn}' kiểu void cho biến "
                    f"'{st.name}' (hàm không trả về giá trị)", st)
            if st.type is not None:
                gt = self.resolve(st.type)
                if val_t is not None:
                    self.coerce(st.value, gt, val_t)
                if val_t is not None and not self.assignable(gt, val_t):
                    self.err(
                        f"không thể gán giá trị kiểu '{self.tyname(val_t)}' "
                        f"cho '{st.name}: {self.tyname(gt)}'"
                        + self._closure_raw_fn_hint(gt, val_t), st)
                if st.value is not None:
                    self._check_int_range(st.value, gt, st)
                    self._check_array_lit_shape(st.value, gt, st)
                    self._check_int_div_to_float(st.value, gt, st)
            else:
                gt = val_t if val_t is not None else T.INT
            st.resolved_type = gt
            # Biến ẩn của destructuring không phải do người dùng viết -> miễn
            # cảnh báo "khai báo nhưng không dùng".
            self._decl_node = None if getattr(st, "destructure_of", None) else st
            st.c_name = self.declare(st.name, gt, st.mutable)
            self._decl_node = None
            if st.value is not None and getattr(st.value, "_coerce_to_closure", None) is not None:
                self._local_stack_closures.add(st.name)
            elif (isinstance(st.value, A.Ident)
                  and st.value.name in self._local_stack_closures):
                self._local_stack_closures.add(st.name)
            # Theo dõi biến BẤT BIẾN khởi tạo bằng 'null' để bắt '.field' trên nó.
            nc = getattr(self, "_null_consts", None)
            if nc is None:
                nc = self._null_consts = set()
            if not st.mutable and isinstance(st.value, A.NullLit):
                nc.add(st.name)
            else:
                nc.discard(st.name)

    def _check_stmt(self, st):
        if isinstance(st, A.Return):
            if st.value is not None:
                if isinstance(st.value, A.Lambda):
                    self._apply_lambda_hint(st.value, self.cur_ret)
                vt = self.infer(st.value)
                self.coerce(st.value, self.cur_ret, vt)
                if not self.assignable(self.cur_ret, vt):
                    if self.cur_ret.kind == "void":
                        self.err(
                            f"hàm '{self.cur_fn}' kiểu void không trả về giá trị", st)
                    self.err(
                        f"sai kiểu trả về: hàm '{self.cur_fn}' cần "
                        f"'{self.tyname(self.cur_ret)}' nhưng trả '{self.tyname(vt)}'"
                        + self._closure_raw_fn_hint(self.cur_ret, vt),
                        st)
                self._check_int_range(st.value, self.cur_ret, st)
                self._check_int_div_to_float(st.value, self.cur_ret, st)
                self._check_return_local_addr(st.value, st)
                self._check_return_closure_escape(st.value, vt, st)
            elif self.cur_ret.kind != "void":
                self.err(
                    f"hàm '{self.cur_fn}' cần trả về '{self.tyname(self.cur_ret)}'", st)
        elif isinstance(st, A.If):
            self._check_cond(st.cond, "if")
            self.check_block(st.then)
            if st.els is not None:
                self.check_block(st.els)
        elif isinstance(st, A.While):
            self._check_cond(st.cond, "while")
            self.loop_depth += 1
            self.check_block(st.body)
            self.loop_depth -= 1
        elif isinstance(st, A.Loop):
            self.loop_depth += 1
            self.check_block(st.body)
            self.loop_depth -= 1
        elif isinstance(st, A.For):
            self.check_for(st)
        elif isinstance(st, A.ForEach):
            self.check_foreach(st)
        elif isinstance(st, A.Match):
            self.check_match(st)
        elif isinstance(st, A.Block):
            self.check_block(st.body)
        elif isinstance(st, A.Defer):
            self._check_defer_escape(st)
            self.check_stmt(st.stmt)
        elif isinstance(st, A.Assign):
            self.check_assign(st)
        elif isinstance(st, A.Break):
            if self.loop_depth == 0:
                self.err("'break' nằm ngoài vòng lặp", st)
        elif isinstance(st, A.Continue):
            if self.loop_depth == 0:
                self.err("'continue' nằm ngoài vòng lặp", st)
        elif isinstance(st, A.ExprStmt):
            self.infer(st.expr)
        elif isinstance(st, A.Asm):
            if not st.code.strip() and not st.outputs and not st.inputs:
                self.err("khối 'asm { }' rỗng — cần ít nhất một chuỗi lệnh "
                         "(vd asm { \"cli\" })", st)
            # Ràng buộc toán hạng phải hợp lệ: output bắt đầu bằng '=' hoặc '+',
            # input KHÔNG được có '=' (gcc báo 'invalid lvalue'/'output operand
            # constraint lacks =' khó hiểu).
            for cons, ex in getattr(st, "outputs", []):
                if not cons or cons[0] not in "=+":
                    self.err(f"ràng buộc output asm \"{cons}\" phải bắt đầu bằng "
                             f"'=' (ghi) hoặc '+' (đọc-ghi)", st)
            for cons, ex in getattr(st, "inputs", []):
                if cons and cons[0] in "=+":
                    self.err(f"ràng buộc input asm \"{cons}\" không được có '='/'+' "
                             f"(chỉ output mới ghi)", st)
            # asm mở rộng: phân giải các toán hạng (gắn gtype/c_name, bắt biến chưa
            # khai báo). Toán hạng output phải là ô nhớ (lvalue) khả biến.
            for cons, ex in getattr(st, "outputs", []):
                self.infer(ex)
                if not self._is_lvalue(ex):
                    self.err("toán hạng output ('=...') của asm phải là một ô nhớ "
                             "(biến/trường/phần tử/*con_trỏ)", st)
                self._check_lvalue_mutable(ex, st)
            for cons, ex in getattr(st, "inputs", []):
                self.infer(ex)

    def check_for(self, st: A.For):
        st_t = self.infer(st.start)
        en_t = self.infer(st.end)
        if st.step is not None:
            self.infer(st.step)
            sv = self._fold_const_int(st.step)
            if sv is not None and sv == 0:
                self.err("bước lặp 'step 0' không hợp lệ (vòng lặp sẽ không bao giờ "
                         "tiến — lặp vô hạn hoặc không chạy)", st)
        if st_t.is_numeric() and en_t.is_numeric():
            vt = T.common_numeric(st_t, en_t)
            if vt.kind == "float":
                vt = T.I64
        else:
            vt = T.INT
        self.loop_depth += 1
        self.push()
        # Biến đếm của 'for i in a..b' là BẤT BIẾN (như Rust): gán vào nó sẽ làm
        # hỏng chính vòng lặp (nó là biến đếm C). Muốn sửa thì 'let mut j = i'.
        st.c_name = self.declare(st.var, vt, False)
        rv = getattr(self, "_range_vars", None)
        if rv is None:
            rv = self._range_vars = set()
        rv.add(st.var)
        for s in st.body:
            self._recover(self.check_stmt, s)
        rv.discard(st.var)
        self.pop()
        self.loop_depth -= 1
        self._check_unreachable(st.body)

    def check_foreach(self, st: A.ForEach):
        it_t = self.infer(st.iterable)
        if it_t.kind == "array":
            elem = it_t.elem
            iter_kind = "array"
        elif it_t.kind == "str":
            elem = T.CHAR
            iter_kind = "str"
        elif it_t.kind == "ptr" and it_t.elem is not None and it_t.elem.kind == "char":
            elem = T.CHAR
            iter_kind = "str"
        else:
            self.err(
                "chỉ có thể 'for x in ...' trên mảng tĩnh hoặc chuỗi "
                "(con trỏ/[]T thiếu độ dài — hãy dùng vòng lặp theo chỉ số)", st)
            return
        if iter_kind == "array" and not isinstance(
                st.iterable, (A.Ident, A.FieldAccess, A.Index, A.ArrayLit)):
            self.err("'for x in <mảng>' cần một biến mảng hoặc mảng literal "
                     "(để biết độ dài)", st)
        elem_type = elem or T.INT
        # 'for mut x in arr': x là THAM CHIẾU tới phần tử (như 'iter_mut' của
        # Rust) — sửa x ghi thẳng vào mảng. Chỉ áp dụng cho mảng có thể ghi:
        # duyệt chuỗi ('str' chỉ đọc) hay mảng literal tạm thì vô nghĩa.
        by_ref = False
        by_ref_deref = True
        if st.mutable:
            if iter_kind != "array" or isinstance(st.iterable, A.ArrayLit):
                self.err(
                    "'for mut x in ...' chỉ dùng được khi duyệt một biến MẢNG có "
                    "thể ghi (chuỗi là chỉ đọc, mảng literal là giá trị tạm) — bỏ "
                    "'mut' nếu chỉ cần đọc", st)
            else:
                self._check_lvalue_mutable(st.iterable, st)
                self._mark_written(st.iterable)
                by_ref = True
                # Phần tử là mảng (hàng của mảng nhiều chiều): trong C nó đã là
                # con trỏ tới hàng, ghi 'row[i] = v' xuyên thẳng vào mảng gốc —
                # không cần (và không được) thêm một tầng deref nữa.
                if elem_type.kind == "array":
                    by_ref_deref = False
        self.loop_depth += 1
        self.push()
        st.c_name = self.declare(st.var, elem_type, st.mutable)
        needs_deref = by_ref and by_ref_deref
        if needs_deref:
            rb = getattr(self, "_by_ref_vars", None)
            if rb is None:
                rb = self._by_ref_vars = set()
            rb.add(st.var)
        for s in st.body:
            self.check_stmt(s)
        if needs_deref:
            self._by_ref_vars.discard(st.var)
        self.pop()
        self.loop_depth -= 1
        self._check_unreachable(st.body)

    def _binding_name(self, pats, subj_t: T.GType = None):
        """Một pattern là *binding* (kiểu Rust: 'x => ...' / 'x if x>0 => ...')
        khi nó là MỘT định danh trần CHƯA mang nghĩa nào khác — không phải biến
        thể enum, hằng/biến đã khai báo, tên hàm/kiểu. Khi đó nó bắt giá trị
        subject vào tên mới (dùng được trong guard và thân). Trả về tên, hoặc None."""
        if pats is None or len(pats) != 1:
            return None
        p = pats[0]
        if not isinstance(p, A.Ident):
            return None
        nm = p.name
        if subj_t is not None and subj_t.kind == "enum" and nm in self.enums.get(subj_t.name, {}):
            return None
        if (nm in self.enum_of_variant or nm in self.funcs or nm in self.enums
                or nm in self.structs or nm in T.PRIMITIVES or nm in BUILTINS):
            return None
        if self.lookup(nm) is not None:
            return None
        return nm

    def _pat_variant(self, p):
        """Tên biến thể enum của một pattern ('Red', 'Color.Red', 'Circle(r)'), hoặc None."""
        vp = getattr(p, "variant_pat", None)
        if vp is not None:
            return vp[1]
        if isinstance(p, A.Ident) and p.name in self.enum_of_variant:
            return p.name
        ev = getattr(p, "enum_variant", None)
        if ev is not None:
            return ev[1]
        return None

    def _extract_variant_pat(self, p, subj_t: T.GType):
        """Nhận diện pattern giải nén biến thể enum: 'Circle(r)' / 'Shape::Rect(w, _)'."""
        if subj_t.kind != "enum" or not isinstance(p, A.Call):
            return None
        if isinstance(p.func, A.FieldAccess) and isinstance(p.func.base, A.Ident):
            en = self._resolve_type_path_base(p.func)
            if en is not None and en in self.enums:
                return en, p.func.field, p.args
        if isinstance(p.func, A.Ident):
            v = p.func.name
            if v in self.enum_of_variant:
                return self.enum_of_variant[v], v, p.args
            if v in self.enums.get(subj_t.name, {}):
                return subj_t.name, v, p.args
            # Tên viết hoa không có trong enum (gõ sai tên biến thể có payload)
            if v[:1].isupper() and v not in self.funcs and self.lookup(v) is None:
                return subj_t.name, v, p.args
        return None

    def check_match(self, st: A.Match):
        subj_t = self.infer(st.subject)
        # 'match self' trong method của enum (self: *Enum): tự giải tham chiếu.
        if subj_t.kind == "ptr" and subj_t.elem is not None and subj_t.elem.kind == "enum":
            st.deref_subject = True
            subj_t = subj_t.elem
        has_default = False
        str_subj = subj_t.kind == "str" or (
            subj_t.kind == "ptr" and subj_t.elem and subj_t.elem.kind == "char")
        st.bindings = []
        for pats, guard, body in st.arms:
            bind = self._binding_name(pats, subj_t)
            # Subject là enum mà nhánh là một tên VIẾT HOA chưa biết ('C' khi enum
            # chỉ có A, B): gần như chắc chắn là gõ sai tên biến thể — nếu coi là
            # binding thì nó bắt-tất cả và nuốt luôn các nhánh sau (bẫy Rust).
            if (bind is not None and subj_t.kind == "enum" and bind[:1].isupper()):
                sug = suggest(bind, set(self.enums.get(subj_t.name, {})))
                msg = (f"'{bind}' không phải biến thể của enum '{subj_t.name}' "
                       f"(sẽ bị hiểu là binding bắt mọi giá trị)")
                if sug:
                    msg += f" — có phải '{sug}'?"
                self.err(msg, pats[0])
            self.push()
            bind_cname = None
            if bind is not None:
                bind_cname = self.declare(bind, subj_t, False)
                pats[0].c_name = bind_cname
                # binding KHÔNG guard = bắt mọi giá trị -> mặc định tuyệt đối.
                if guard is None:
                    has_default = True
            elif pats is None:
                if guard is None:
                    has_default = True
            else:
                for p in pats:
                    if isinstance(p, A.RangePat):
                        lo = self.infer(p.lo)
                        hi = self.infer(p.hi)
                        if not (lo.is_numeric() and hi.is_numeric()):
                            self.err("pattern khoảng (lo..hi) cần hai biên là số", p)
                        if str_subj:
                            self.err("không thể dùng pattern khoảng cho match chuỗi", p)
                    elif self._extract_variant_pat(p, subj_t) is not None:
                        en, vname, pargs = self._extract_variant_pat(p, subj_t)
                        if en != subj_t.name:
                            self.err(
                                f"biến thể '{vname}' thuộc enum '{en}' nhưng "
                                f"subject của match là kiểu '{subj_t.name}'", p)
                            continue
                        if vname not in self.enums.get(en, {}):
                            sug = suggest(vname, set(self.enums.get(en, {})))
                            msg = f"enum '{en}' không có biến thể '{vname}'"
                            if sug:
                                msg += f" — có phải '{sug}'?"
                            self.err(msg, p)
                            continue
                        ptypes = self.enum_payloads.get(en, {}).get(vname, [])
                        if not ptypes:
                            self.err(
                                f"biến thể '{vname}' của enum '{en}' không có "
                                f"payload — bỏ dấu '()'", p)
                            continue
                        if len(pargs) != len(ptypes):
                            self.err(
                                f"biến thể '{vname}' của enum '{en}' có "
                                f"{len(ptypes)} payload nhưng pattern có "
                                f"{len(pargs)}", p)
                            continue
                        vbinds = []
                        seen_b = set()
                        for arg_node, pt in zip(pargs, ptypes):
                            if not isinstance(arg_node, A.Ident):
                                self.err(
                                    "pattern payload trong match chỉ hỗ trợ tên "
                                    "biến hoặc '_'", arg_node)
                                vbinds.append((None, None, pt))
                                continue
                            if arg_node.name == "_":
                                vbinds.append((None, None, pt))
                                continue
                            if len(pats) > 1:
                                self.err(
                                    f"không thể kết hợp pattern có binding biến "
                                    f"'{arg_node.name}' với '|' trong cùng một nhánh",
                                    arg_node)
                            if arg_node.name in seen_b:
                                self.err(
                                    f"biến binding '{arg_node.name}' bị lặp trong "
                                    f"cùng pattern '{vname}'", arg_node)
                            seen_b.add(arg_node.name)
                            cname = self.declare(arg_node.name, pt, False)
                            arg_node.c_name = cname
                            vbinds.append((arg_node.name, cname, pt))
                        p.variant_pat = (en, vname, vbinds)
                    else:
                        # Pattern biến thể có payload nhưng viết thiếu '(...)'
                        if subj_t.kind == "enum" and subj_t.name in self.tagged_enums:
                            bare_v = None
                            if isinstance(p, A.Ident) and p.name in self.enums.get(subj_t.name, {}):
                                bare_v = p.name
                            elif (isinstance(p, A.FieldAccess)
                                  and isinstance(p.base, A.Ident)
                                  and p.base.name == subj_t.name
                                  and p.field in self.enums.get(subj_t.name, {})):
                                bare_v = p.field
                            if bare_v is not None:
                                ptypes = self.enum_payloads.get(subj_t.name, {}).get(bare_v, [])
                                if ptypes:
                                    wild = ", ".join("_" for _ in ptypes)
                                    self.err(
                                        f"biến thể '{bare_v}' của enum '{subj_t.name}' "
                                        f"có {len(ptypes)} payload — viết "
                                        f"'{bare_v}({wild})' để giải nén hoặc bỏ qua", p)
                                    continue
                                # Biến thể đơn vị trần (vd 'None' của Option<i32>): gắn trực tiếp enum_variant
                                # vì generic enum không đăng ký biến thể vào bảng toàn cục enum_of_variant.
                                if isinstance(p, A.Ident):
                                    p.enum_variant = (subj_t.name, bare_v)
                                    continue
                        self.infer(p)
                        # Biến thể enum làm pattern phải thuộc ĐÚNG enum của
                        # subject — 'match sign { Red => }' (Red thuộc Color) gần
                        # như luôn là lỗi; C lại so hai số enum nên chạy sai âm thầm.
                        pv = self._pat_variant(p)
                        pe = (getattr(p, "enum_variant", (None,))[0]
                              or (self.enum_of_variant.get(pv) if pv else None))
                        if (subj_t.kind == "enum" and pv is not None
                                and pe != subj_t.name):
                            self.err(
                                f"biến thể '{pv}' thuộc enum "
                                f"'{pe}' nhưng subject của "
                                f"match là kiểu '{subj_t.name}'", p)
            if guard is not None:
                gt = self.infer(guard)
                if gt.kind not in ("bool", "unknown", "int", "char"):
                    self.err("điều kiện 'if' trong match phải là biểu thức luận lý", guard)
            if getattr(st, "is_expr", False):
                # match-BIỂU THỨC: 'body' là một biểu thức giá trị, không phải
                # danh sách câu lệnh. Suy kiểu trong phạm vi có binding.
                st.arm_types.append(self.infer(body))
            else:
                for s in body:
                    self.check_stmt(s)
            self.pop()
            if not getattr(st, "is_expr", False):
                self._check_unreachable(body)
            st.bindings.append(bind_cname)
        st.subject_type = subj_t
        st.has_default = has_default
        self._check_match_arms_reachable(st, subj_t)
        # match trên enum KHÔNG có nhánh bắt-tất ('_'/binding trần) phải phủ HẾT
        # mọi biến thể; nếu thiếu, có giá trị rơi qua âm thầm (không nhánh nào chạy).
        if subj_t.kind == "enum" and not has_default:
            all_v = set(self.enums.get(subj_t.name, {}))
            covered = set()
            for pats, guard, _ in st.arms:
                if pats is None or guard is not None:
                    continue
                for p in pats:
                    pv = self._pat_variant(p)
                    if pv is not None and pv in all_v:
                        covered.add(pv)
            missing = all_v - covered
            if all_v and missing:
                self.err(
                    f"match trên enum '{subj_t.name}' chưa vét cạn — thiếu biến "
                    f"thể: {', '.join(sorted(missing))} (liệt kê đủ hoặc thêm nhánh "
                    f"'_')", st)

    def infer_match_expr(self, e: A.MatchExpr) -> T.GType:
        """'let v = match x { p => val, ... }'. Dùng lại toàn bộ kiểm tra của
        match-câu-lệnh (vét cạn, nhánh chết, binding, guard) qua cờ 'is_expr',
        rồi hợp nhất kiểu của các nhánh. Vì biểu thức LUÔN phải cho một giá trị,
        match-biểu thức bắt buộc vét cạn (enum/bool đủ nhánh, hoặc có '_')."""
        e.arm_types = []
        e.is_expr = True
        self.check_match(e)
        subj_t = e.subject_type
        exhaustive = e.has_default
        if not exhaustive and subj_t.kind in ("enum", "bool"):
            exhaustive = self._match_covers_enum(e)
        if not exhaustive:
            self.err(
                "'match' ở vị trí biểu thức phải vét cạn (luôn cho một giá trị) — "
                "thêm nhánh '_ => ...' để bắt các trường hợp còn lại", e)
        ts = [t for t in e.arm_types if t.kind != "unknown"]
        if not ts:
            return T.UNKNOWN
        # Mảng theo giá trị: xem chú thích ở nhánh Ternary — C phân rã thành con
        # trỏ nên ngữ nghĩa sao chép của G bị mất âm thầm.
        for t in ts:
            if self._is_static_array(t):
                self.err(
                    f"'match' ở vị trí biểu thức không thể cho một MẢNG theo giá "
                    f"trị ('{self.tyname(t)}') — C sẽ phân rã thành con trỏ và mất "
                    f"ngữ nghĩa sao chép; dùng 'match' dạng câu lệnh để gán vào "
                    f"mảng đã khai báo, hoặc bọc mảng trong struct", e)
                return T.UNKNOWN
        res = ts[0]
        for i, t in enumerate(ts[1:], start=2):
            if res.is_numeric() and t.is_numeric():
                res = T.common_numeric(res, t)
                continue
            if not (self.assignable(res, t) or self.assignable(t, res)):
                self.err(
                    f"các nhánh của 'match' phải cùng kiểu: nhánh 1 cho "
                    f"'{self.tyname(res)}' nhưng nhánh {i} cho '{self.tyname(t)}'",
                    e)
                break
        return res

    def _check_match_arms_reachable(self, st: A.Match, subj_t: T.GType):
        """Bắt nhánh match KHÔNG BAO GIỜ chạy: (1) nhánh sau một nhánh bắt-tất
        ('_' hoặc binding trần, không guard); (2) pattern hằng lặp lại một
        pattern đã có ở nhánh trước (không guard) — nhánh đầu luôn thắng."""
        seen = {}          # khoá pattern -> chỉ số nhánh
        ranges = []        # [(lo, hi, idx)] các khoảng số nguyên đã gặp (không guard)
        catch_all_at = None
        bools_seen = set()
        for idx, (pats, guard, _body) in enumerate(st.arms):
            if catch_all_at is not None:
                self.err(
                    f"nhánh match thứ {idx + 1} không bao giờ chạy — nhánh "
                    f"{catch_all_at + 1} ('_'/binding) đã bắt mọi giá trị", st)
            bind = self._binding_name(pats, subj_t)
            if (pats is None or bind is not None) and guard is None:
                catch_all_at = idx
                continue
            if pats is None or bind is not None:
                continue
            for p in pats:
                if isinstance(p, A.RangePat):
                    lo = self._fold_const_int(p.lo)
                    hi = self._fold_const_int(p.hi)
                    if lo is None or hi is None:
                        continue
                    if not p.inclusive:
                        hi -= 1
                    if lo > hi:
                        self.err(f"khoảng pattern rỗng ({lo}..{'=' if p.inclusive else ''}"
                                 f"{self._fold_const_int(p.hi)}) — không giá trị nào khớp", p)
                    if guard is None:
                        for (plo, phi, pidx) in ranges:
                            if plo <= lo and hi <= phi:
                                self.err(f"khoảng pattern này nằm trọn trong khoảng ở "
                                         f"nhánh {pidx + 1} — nhánh này không bao giờ "
                                         f"chạy", p)
                                break
                        ranges.append((lo, hi, idx))
                    continue
                key = self._pat_key(p, subj_t)
                if key is None:
                    continue
                if key in seen and guard is None:
                    self.err(
                        f"pattern '{key[1]}' lặp lại (đã có ở nhánh {seen[key] + 1}) "
                        f"— nhánh này không bao giờ chạy", p)
                if key[0] in ("int", "char") and guard is None:
                    v = key[1] if key[0] == "int" else (
                        ord(key[1]) if isinstance(key[1], str) and len(key[1]) == 1 else None)
                    for (plo, phi, pidx) in ranges:
                        if v is not None and plo <= v <= phi:
                            self.err(f"pattern '{key[1]}' đã nằm trong khoảng ở nhánh "
                                     f"{pidx + 1} — nhánh này không bao giờ chạy", p)
                            break
                if guard is None:
                    if key[0] == "bool":
                        bools_seen.add(key[1])
                    seen.setdefault(key, idx)
        # match trên bool phải vét cạn (true & false hoặc '_'), như enum.
        if (subj_t.kind == "bool" and catch_all_at is None
                and bools_seen != {True, False}):
            missing = ", ".join(str(b).lower() for b in ({True, False} - bools_seen))
            self.err(f"match trên bool chưa vét cạn — thiếu: {missing} "
                     f"(thêm nhánh hoặc '_')", st)

    def _pat_key(self, p, subj_t: T.GType):
        """Khoá so trùng cho pattern hằng: ('int', giá trị) / ('str', chuỗi) /
        ('enum', tên biến thể). None nếu không phải hằng đơn giản."""
        if isinstance(p, A.RangePat):
            return None
        pv = self._pat_variant(p)
        if pv is not None:
            return ("enum", pv)
        if isinstance(p, A.StrLit):
            return ("str", p.value)
        if isinstance(p, A.CharLit):
            return ("char", p.value)
        if isinstance(p, A.BoolLit):
            return ("bool", bool(p.value))
        v = self._fold_const_int(p)
        if v is not None and not isinstance(p, A.Ident):
            return ("int", v)
        return None

    def check_assign(self, st: A.Assign):
        tgt = st.target
        tt = self.infer(tgt)
        if st.op == "=" and isinstance(st.value, A.Lambda):
            self._apply_lambda_hint(st.value, tt)
        vt = self.infer(st.value)
        self._check_lvalue_mutable(tgt, st)
        # C cấm gán cả mảng tĩnh bằng '=' (kiểu mảng không phải lvalue gán được).
        # Bắt sớm để báo lỗi rõ ràng thay vì rò lỗi C khó hiểu.
        if self._is_static_array(tt):
            self.err(
                f"không thể gán cả mảng tĩnh '{self.tyname(tt)}' bằng '=' "
                f"(sao chép từng phần tử, hoặc dùng con trỏ/[]T)", st)
        # Số học con trỏ qua '+='/'-=' : 'p += n' / 'p -= n' với p là con trỏ (hoặc
        # []T phân rã) và n nguyên — hợp lệ trong C, di chuyển con trỏ n phần tử.
        if st.op in ("+=", "-=") and self._ptrlike(tt) and vt.is_integer():
            return
        if st.op == "=":
            self.coerce(st.value, tt, vt)
        if not self.assignable(tt, vt):
            self.err(
                f"không thể gán giá trị kiểu '{self.tyname(vt)}' cho ô nhớ kiểu "
                f"'{self.tyname(tt)}'" + self._closure_raw_fn_hint(tt, vt), st)
        if st.op == "=":
            self._check_int_range(st.value, tt, st)
            self._check_int_div_to_float(st.value, tt, st)

    def _is_range_loop_var(self, name) -> bool:
        return name in getattr(self, "_range_vars", set())

    def _mark_written(self, e):
        """Đánh dấu biến gốc của 'e' là ĐÃ BỊ GHI (cho cảnh báo 'mut' thừa):
        '&x', receiver của method tự-sửa, 'for mut x in a' đều là ghi gián tiếp."""
        while True:
            if isinstance(e, A.Ident):
                info = self.lookup(e.name)
                if info is not None:
                    self._assigned_cnames.add(info[2])
                return
            if isinstance(e, (A.FieldAccess, A.Index)):
                e = e.base
                continue
            if isinstance(e, A.Unary) and e.op == "*":
                e = e.operand
                continue
            return

    def _check_lvalue_mutable(self, tgt, stmt):
        """Đi từ ô nhớ đích về biến gốc để kiểm tra tính bất biến.
        Ghi qua con trỏ (deref/index trên ptr) luôn được phép."""
        # Đích phải là ô nhớ (lvalue): biến, trường, phần tử, hoặc *con_trỏ.
        if not isinstance(tgt, (A.Ident, A.FieldAccess, A.Index)) and not (
                isinstance(tgt, A.Unary) and tgt.op == "*"):
            self.err("vế trái của phép gán phải là ô nhớ (biến/trường/phần tử/"
                     "*con_trỏ), không thể gán cho biểu thức này", stmt)
        # Đánh dấu biến gốc là ĐÃ GHI trước khi đi sâu: các nhánh "ghi qua con
        # trỏ" bên dưới return sớm, mà 'p[i] = v' / 'p.f = v' vẫn là dùng 'p' để
        # ghi — nếu bỏ qua sẽ báo nhầm "'mut' thừa".
        self._mark_written(tgt)
        e = tgt
        while True:
            if isinstance(e, A.Ident):
                info = self.lookup(e.name)
                if info is None:
                    self.err(f"biến chưa khai báo: '{e.name}'", e)
                mutable = info[1]
                e.c_name = info[2]
                if not mutable:
                    # Tham số hàm sửa bằng 'fn f(mut x: T)', không phải 'let mut'.
                    if self._is_param(e.name):
                        self.err(
                            f"không thể gán cho tham số '{e.name}' (bất biến) — "
                            f"khai báo 'mut {e.name}: ...' trong danh sách tham "
                            f"số nếu hàm cần ghi vào nó", stmt)
                        return
                    self.err(
                        f"không thể gán cho '{e.name}' (bất biến — dùng 'let mut'"
                        + ("; biến đếm 'for i in a..b' không sửa được — sao chép ra "
                           "'let mut j = i'" if self._is_range_loop_var(e.name) else "")
                        + ")",
                        stmt)
                return
            if isinstance(e, A.FieldAccess):
                bt = getattr(e.base, "gtype", None)
                if bt is not None and bt.kind == "ptr":
                    return  # qua con trỏ struct -> cho phép
                e = e.base
                continue
            if isinstance(e, A.Index):
                bt = getattr(e.base, "gtype", None)
                if bt is not None and bt.kind == "str":
                    # 'str' là 'const char*' (literal nằm trong vùng chỉ đọc):
                    # ghi 's[i] = c' là lỗi C / segfault. Cần bộ đệm char riêng.
                    self.err("không thể ghi vào phần tử của 'str' (chuỗi chỉ đọc) "
                             "— sao chép sang bộ đệm '[N]char' hoặc dùng "
                             "'*char' cấp phát riêng rồi ghi", stmt)
                # Ghi qua SLICE: quyền ghi nằm ở KIỂU slice ('mut slice<T>'), không
                # ở tính khả biến của biến giữ slice. 'xs[i] = v' sửa vùng nhớ
                # được trỏ tới, không sửa chính handle (ptr+len) — nên không được
                # đòi 'mut xs'.
                if bt is not None and bt.kind == "slice":
                    if not bt.mutable_slice:
                        self.err(
                            "không thể ghi qua slice CHỈ ĐỌC "
                            f"('{self.tyname(bt)}') — khai báo tham số kiểu "
                            f"'mut slice<{self.tyname(bt.elem)}>' nếu hàm cần "
                            f"sửa dữ liệu", stmt)
                    return
                # index qua con trỏ / mảng động (đều là con trỏ heap) -> cho phép
                if bt is not None and (bt.kind == "ptr"
                                       or self._is_dyn_array(bt)):
                    return
                e = e.base
                continue
            if isinstance(e, A.Unary) and e.op == "*":
                return  # deref con trỏ -> cho phép
            return  # trường hợp khác: không xác định, cho qua
