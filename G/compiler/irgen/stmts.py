"""G Language - Hạ mã câu lệnh (let, assign, if, while, loop, for, foreach)."""

from .. import ast_nodes as A
from .. import ir as I
from .. import types as T
from .common import IRGenError, _AutoDrop


class StmtsMixin:
    # ------------------------------------------------------------------
    # câu lệnh
    # ------------------------------------------------------------------
    def gen_stmt(self, st, in_defer=False):
        # Vùng chết: mọi nhánh trước đó đã thoát nên câu lệnh này không bao giờ
        # chạy. KHÔNG hạ mã cho nó — sinh IR cho mã không thể tới chẳng mang
        # thêm ngữ nghĩa nào, mà chỉ tạo block/nhãn mồ côi. Checker đã cảnh báo
        # "mã không thể tới được" ở tầng nguồn.
        if self._dead:
            return
        if isinstance(st, _AutoDrop):
            if self._skip_drop_addr is not None and st.addr is self._skip_drop_addr:
                return
            self._emit_drop(st.addr, st.ty, st.node)
            return
        if isinstance(st, A.Let):
            self.gen_let(st)
        elif isinstance(st, A.Multi):
            for s in st.stmts:
                self.gen_stmt(s)
        elif isinstance(st, A.Return):
            # Chốt giá trị TRƯỚC khi xả defer (ngữ nghĩa Zig/Go).
            # Nếu trả về trực tiếp một biến cục bộ có Drop, chuyển quyền sở hữu
            # cho bên gọi (không drop trong hàm hiện tại để tránh double-drop).
            skip_addr = None
            if isinstance(st.value, A.Ident):
                found = self.lookup(st.value.name)
                if found is not None and self._type_needs_drop(found[1]):
                    skip_addr = found[0]
            val = self.gen_expr(st.value) if st.value is not None else None
            prev_skip = self._skip_drop_addr
            self._skip_drop_addr = skip_addr
            self._flush_defers_upto(0)
            self._skip_drop_addr = prev_skip
            self.term(I.Term("ret", [val] if val is not None else [],
                             line=st.line, col=st.col))
        elif isinstance(st, A.ExprStmt):
            self.gen_expr(st.expr, want_value=False)
        elif isinstance(st, A.Assign):
            self.gen_assign(st)
        elif isinstance(st, A.If):
            self.gen_if(st)
        elif isinstance(st, A.While):
            self.gen_while(st)
        elif isinstance(st, A.Loop):
            self.gen_loop(st)
        elif isinstance(st, A.For):
            self.gen_for(st)
        elif isinstance(st, A.ForEach):
            self.gen_foreach(st)
        elif isinstance(st, A.Match):
            self.gen_match(st)
        elif isinstance(st, A.Block):
            self.push_scope()
            for s in st.body:
                self.gen_stmt(s)
            for d in reversed(self.pop_scope()):
                self.gen_stmt(d, in_defer=True)
        elif isinstance(st, A.Defer):
            if in_defer:
                raise IRGenError("defer lồng trong defer")
            self.defers[-1].append(st.stmt)
        elif isinstance(st, A.Break):
            if self.loops:
                cont, brk, depth = self.loops[-1]
                self._flush_defers_upto(depth)
                self.term(I.Term("jump", labels=[brk], line=st.line, col=st.col))
        elif isinstance(st, A.Continue):
            if self.loops:
                cont, brk, depth = self.loops[-1]
                self._flush_defers_upto(depth)
                self.term(I.Term("jump", labels=[cont], line=st.line, col=st.col))
        elif isinstance(st, A.Asm):
            # asm MỞ RỘNG có toán hạng: output là ĐỊA CHỈ (ghi vào), input là
            # giá trị. Trước đây IR chỉ giữ template và vứt toán hạng, nên
            # '%0' trong template không còn gì để tham chiếu.
            vals, cons = [], []
            for c, ex in st.outputs:
                addr, _ = self.gen_addr(ex)
                vals.append(addr)
                cons.append(c)
            n_out = len(st.outputs)
            for c, ex in st.inputs:
                vals.append(self.gen_expr(ex))
                cons.append(c)
            self.emit("asm", vals, node=st, template=st.code,
                      constraints=cons, n_out=n_out,
                      clobbers=list(st.clobbers),
                      extended=getattr(st, "extended", False))
        else:
            raise IRGenError(f"chưa hạ được câu lệnh {type(st).__name__}")

    def gen_let(self, st: A.Let):
        ty = getattr(st, "resolved_type", None) or (
            self.gtype(st.value) if st.value is not None else T.I32)
        pty = T.GType("ptr", elem=ty)
        addr = self.emit_val("alloca", [], ty=pty, node=st, hint="v", name=st.name)
        if st.value is not None:
            if ty.kind == "array":
                # Mảng có ngữ nghĩa GIÁ TRỊ: sao chép, không chia sẻ con trỏ.
                if isinstance(st.value, A.ArrayLit):
                    self._store_array_lit(addr, st.value, ty)
                else:
                    src = self.gen_expr(st.value)
                    self.emit("memcpy", [addr, src], node=st)
            else:
                self.emit("store", [addr, self.gen_expr(st.value)], node=st)
        self.declare(st.name, addr, ty)
        if self._type_needs_drop(ty):
            self.defers[-1].append(_AutoDrop(addr, ty, st))

    def _store_array_lit(self, addr, lit: A.ArrayLit, ty):
        elem = ty.elem if ty.elem is not None else T.UNKNOWN
        eptr = T.GType("ptr", elem=elem)
        elems = lit.elements
        rep = getattr(lit, "repeat", None)
        if rep is not None and len(elems) == 1:
            n = ty.n if isinstance(ty.n, int) else 0
            v = self.gen_expr(elems[0])
            for i in range(n):
                slot = self.emit_val("elemaddr", [addr, I.const_int(i)],
                                     ty=eptr, node=lit, hint="ea")
                self.emit("store", [slot, v], node=lit)
            return
        for i, x in enumerate(elems):
            slot = self.emit_val("elemaddr", [addr, I.const_int(i)],
                                 ty=eptr, node=lit, hint="ea")
            if isinstance(x, A.ArrayLit) and elem.kind == "array":
                self._store_array_lit(slot, x, elem)
            else:
                self.emit("store", [slot, self.gen_expr(x)], node=lit)

    def gen_assign(self, st: A.Assign):
        addr, ty = self.gen_addr(st.target)
        if st.op == "=":
            rhs = self.gen_expr(st.value)
            if ty is not None and self._type_needs_drop(ty):
                self._emit_drop(addr, ty, st)
            if ty is not None and ty.kind == "array":
                self.emit("memcpy", [addr, rhs], node=st)
            else:
                self.emit("store", [addr, rhs], node=st)
            return
        # gán phức hợp: đọc - tính - ghi
        cur = self.emit_val("load", [addr], ty=ty, node=st, hint="ld")
        rhs = self.gen_expr(st.value)
        op = {"+=": "add", "-=": "sub", "*=": "mul", "/=": "div", "%=": "mod",
              "&=": "and", "|=": "or", "^=": "xor",
              "<<=": "shl", ">>=": "shr"}[st.op]
        if op in ("div", "mod"):
            self.emit("check", [rhs], node=st, kind="divzero")
        res = self.emit_val(op, [cur, rhs], ty=ty, node=st, hint="ar")
        self.emit("store", [addr, res], node=st)

    # ---- điều khiển ----
    def gen_if(self, st: A.If):
        cond = self.gen_expr(st.cond)
        Lt, Le, Lend = self.label("then"), self.label("else"), self.label("endif")
        self.term(I.Term("branch", [cond], [Lt, Le if st.els else Lend],
                         line=st.line, col=st.col))
        self.start(self.block(Lt))
        self.push_scope()
        for s in st.then:
            self.gen_stmt(s)
        for d in reversed(self.pop_scope()):
            self.gen_stmt(d, in_defer=True)
        self.term(I.Term("jump", labels=[Lend]))
        if st.els:
            self.start(self.block(Le))
            self.push_scope()
            for s in st.els:
                self.gen_stmt(s)
            for d in reversed(self.pop_scope()):
                self.gen_stmt(d, in_defer=True)
            self.term(I.Term("jump", labels=[Lend]))
        self.start(self.block(Lend))

    def gen_while(self, st: A.While):
        Lc, Lb, Le = self.label("wcond"), self.label("wbody"), self.label("wend")
        self.term(I.Term("jump", labels=[Lc]))
        self.start(self.block(Lc))
        cond = self.gen_expr(st.cond)
        self.term(I.Term("branch", [cond], [Lb, Le], line=st.line, col=st.col))
        self.start(self.block(Lb))
        self.loops.append((Lc, Le, len(self.defers)))
        self.push_scope()
        for s in st.body:
            self.gen_stmt(s)
        for d in reversed(self.pop_scope()):
            self.gen_stmt(d, in_defer=True)
        self.loops.pop()
        self.term(I.Term("jump", labels=[Lc]))
        self.start(self.block(Le))

    def gen_loop(self, st: A.Loop):
        Lb, Le = self.label("lbody"), self.label("lend")
        self.term(I.Term("jump", labels=[Lb]))
        self.start(self.block(Lb))
        self.loops.append((Lb, Le, len(self.defers)))
        self.push_scope()
        for s in st.body:
            self.gen_stmt(s)
        for d in reversed(self.pop_scope()):
            self.gen_stmt(d, in_defer=True)
        self.loops.pop()
        self.term(I.Term("jump", labels=[Lb]))
        # 'loop { }' KHÔNG có break là vòng lặp vô hạn (vd 'fn hang()' của
        # kernel): block thoát không ai nhảy tới. Chỉ tạo nó khi thật sự có
        # break — nếu không sẽ thành block không thể tới.
        if self._targets_label(Le):
            self.start(self.block(Le))
        else:
            self.blk = None
            self._dead = True

    def gen_for(self, st: A.For):
        """for i in a..b [step N] — hạ thành khởi tạo + while."""
        ity = self.gtype(st.start)
        if ity.kind not in ("int", "char"):
            ity = T.I32
        pty = T.GType("ptr", elem=ity)
        self.push_scope()
        iv = self.emit_val("alloca", [], ty=pty, node=st, hint="i", name=st.var)
        self.emit("store", [iv, self.gen_expr(st.start)], node=st)
        self.declare(st.var, iv, ity)
        endv = self.emit_val("alloca", [], ty=pty, node=st, hint="e", name="__end")
        self.emit("store", [endv, self.gen_expr(st.end)], node=st)
        stepv = None
        if st.step is not None:
            stepv = self.emit_val("alloca", [], ty=pty, node=st, hint="st",
                                  name="__step")
            self.emit("store", [stepv, self.gen_expr(st.step)], node=st)

        Lc, Lb, Ls, Le = (self.label("fcond"), self.label("fbody"),
                          self.label("fstep"), self.label("fend"))
        self.term(I.Term("jump", labels=[Lc]))
        self.start(self.block(Lc))
        cur = self.emit_val("load", [iv], ty=ity, node=st, hint="ld")
        lim = self.emit_val("load", [endv], ty=ity, node=st, hint="ld")
        # CHIỀU so sánh phụ thuộc DẤU CỦA BƯỚC: 'for i in 5..0 step -1' phải
        # dùng '>' chứ không phải '<' (nếu không vòng lặp không chạy lần nào).
        # Bước hằng -> quyết định lúc biên dịch; bước động -> chọn lúc chạy.
        sign = self._step_sign(st.step)
        if sign < 0:
            cmp_op = "ge" if st.inclusive else "gt"
            cond = self.emit_val(cmp_op, [cur, lim], ty=T.BOOL, node=st, hint="c")
        elif sign > 0:
            cmp_op = "le" if st.inclusive else "lt"
            cond = self.emit_val(cmp_op, [cur, lim], ty=T.BOOL, node=st, hint="c")
        else:
            up = self.emit_val("le" if st.inclusive else "lt", [cur, lim],
                               ty=T.BOOL, node=st, hint="cu")
            dn = self.emit_val("ge" if st.inclusive else "gt", [cur, lim],
                               ty=T.BOOL, node=st, hint="cd")
            sv = self.emit_val("load", [stepv], ty=ity, node=st, hint="ls")
            pos = self.emit_val("ge", [sv, I.const_int(0, ity)], ty=T.BOOL,
                                node=st, hint="sp")
            cond = self.emit_val("select", [pos, up, dn], ty=T.BOOL, node=st,
                                 hint="c")
        self.term(I.Term("branch", [cond], [Lb, Le], line=st.line, col=st.col))

        self.start(self.block(Lb))
        self.loops.append((Ls, Le, len(self.defers)))
        self.push_scope()
        for s in st.body:
            self.gen_stmt(s)
        for d in reversed(self.pop_scope()):
            self.gen_stmt(d, in_defer=True)
        self.loops.pop()
        self.term(I.Term("jump", labels=[Ls]))

        # Thân LUÔN thoát (vd kết thúc bằng 'break'/'return'): khối tăng biến
        # đếm không ai nhảy tới. Vẫn phải sinh nó vì 'continue' trỏ tới đó —
        # nhưng chỉ khi thật sự có ai nhảy tới, nếu không verifier báo block
        # không thể tới được.
        if not self._targets_label(Ls):
            self.start(self.block(Le))
            self.pop_scope()
            return
        self.start(self.block(Ls))
        c2 = self.emit_val("load", [iv], ty=ity, node=st, hint="ld")
        step = (self.emit_val("load", [stepv], ty=ity, node=st, hint="ls")
                if stepv is not None else I.const_int(1, ity))
        nxt = self.emit_val("add", [c2, step], ty=ity, node=st, hint="nx")
        self.emit("store", [iv, nxt], node=st)
        self.term(I.Term("jump", labels=[Lc]))
        self.start(self.block(Le))
        self.pop_scope()

    @staticmethod
    def _step_sign(step):
        """Dấu của bước nếu biết LÚC BIÊN DỊCH: -1 / +1, hoặc 0 nếu không rõ."""
        if step is None:
            return 1
        cv = getattr(step, "const_value", None)
        if cv is None and isinstance(step, A.IntLit):
            try:
                cv = int(step.value, 0)
            except ValueError:
                cv = None
        if cv is None and isinstance(step, A.Unary) and step.op == "-":
            inner = step.operand
            iv = getattr(inner, "const_value", None)
            if iv is None and isinstance(inner, A.IntLit):
                try:
                    iv = int(inner.value, 0)
                except ValueError:
                    iv = None
            if iv is not None:
                cv = -iv
        if cv is None:
            return 0
        return -1 if cv < 0 else 1

    def gen_foreach(self, st: A.ForEach):
        """for [mut] x in arr — duyệt theo CHỈ SỐ; 'mut' ghi thẳng qua elemaddr."""
        ity = T.I32
        pity = T.GType("ptr", elem=ity)
        aty = self.gtype(st.iterable)
        is_str = aty.kind == "str" or (aty.kind == "ptr" and aty.elem is not None
                                       and aty.elem.kind == "char")
        if is_str:
            # Duyệt CHUỖI: số lần lặp = strlen (biết lúc chạy), phần tử là char.
            elem = T.CHAR
        else:
            elem = (aty.elem if aty.kind == "array" and aty.elem is not None
                    else T.UNKNOWN)
        n = aty.n if aty.kind == "array" and isinstance(aty.n, int) else 0

        self.push_scope()
        base, _ = self.gen_addr_or_value(st.iterable)
        limv = None
        if is_str:
            limv = self.emit_val("alloca", [], ty=pity, node=st, hint="sn",
                                 name="__len")
            ln = self.emit_val("call", [base], ty=T.I64, node=st, hint="sl",
                               callee="g_str_len_i")
            self.emit("store", [limv, ln], node=st)
        idx = self.emit_val("alloca", [], ty=pity, node=st, hint="i", name="__idx")
        self.emit("store", [idx, I.const_int(0)], node=st)

        Lc, Lb, Ls, Le = (self.label("ecnd"), self.label("ebdy"),
                          self.label("estp"), self.label("eend"))
        self.term(I.Term("jump", labels=[Lc]))
        self.start(self.block(Lc))
        cur = self.emit_val("load", [idx], ty=ity, node=st, hint="ld")
        lim = (self.emit_val("load", [limv], ty=ity, node=st, hint="ll")
               if limv is not None else I.const_int(n))
        cond = self.emit_val("lt", [cur, lim], ty=T.BOOL, node=st, hint="c")
        self.term(I.Term("branch", [cond], [Lb, Le], line=st.line, col=st.col))

        self.start(self.block(Lb))
        eptr = T.GType("ptr", elem=elem)
        slot = self.emit_val("elemaddr", [base, cur], ty=eptr, node=st, hint="ea")
        if st.mutable:
            # ghi xuyên vào mảng: biến lặp CHÍNH LÀ ô nhớ phần tử
            self.declare(st.var, slot, elem)
        else:
            # bản sao chỉ đọc
            cp = self.emit_val("alloca", [], ty=eptr, node=st, hint="x", name=st.var)
            if elem.kind == "array":
                self.emit("memcpy", [cp, slot], node=st)
            else:
                v = self.emit_val("load", [slot], ty=elem, node=st, hint="ld")
                self.emit("store", [cp, v], node=st)
            self.declare(st.var, cp, elem)
        self.loops.append((Ls, Le, len(self.defers)))
        self.push_scope()
        for s in st.body:
            self.gen_stmt(s)
        for d in reversed(self.pop_scope()):
            self.gen_stmt(d, in_defer=True)
        self.loops.pop()
        self.term(I.Term("jump", labels=[Ls]))

        if not self._targets_label(Ls):
            self.start(self.block(Le))
            self.pop_scope()
            return
        self.start(self.block(Ls))
        c2 = self.emit_val("load", [idx], ty=ity, node=st, hint="ld")
        nxt = self.emit_val("add", [c2, I.const_int(1)], ty=ity, node=st, hint="nx")
        self.emit("store", [idx, nxt], node=st)
        self.term(I.Term("jump", labels=[Lc]))
        self.start(self.block(Le))
        self.pop_scope()
