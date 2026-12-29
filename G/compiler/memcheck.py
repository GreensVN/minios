"""
Phân tích dòng dữ liệu nội-hàm (definite-free tracking) cho ngôn ngữ G.

Phát hiện các lỗi bộ nhớ phổ biến ở thời điểm biên dịch và phát cảnh báo
vào danh sách `checker.warnings`:
  - use-after-free: giải tham chiếu (*p), truy cập chỉ số (p[i]), truy cập
    trường (p.f), truyền vào lời gọi hàm, hoặc return con trỏ đã gọi free().
  - double-free: gọi free()/g_free()/free_in() lần thứ hai trên con trỏ đã giải phóng.
Tái gán con trỏ (`p = malloc(...)`) sẽ tự động xoá khỏi tập đã giải phóng.
"""

from . import ast_nodes as A


def _stmts_of(node):
    if node is None:
        return []
    if isinstance(node, list):
        return node
    if isinstance(node, A.Block):
        return node.body or []
    return [node]


def check_function(fn: A.Function, warn_fn):
    """Kiểm tra một hàm đơn lẻ và gọi `warn_fn(msg, node)` cho mỗi cảnh báo."""
    if getattr(fn, "body", None) is None:
        return

    def check_expr(e, freed):
        if e is None:
            return
        if isinstance(e, A.Unary) and e.op == "*":
            if isinstance(e.operand, A.Ident) and e.operand.name in freed:
                warn_fn(
                    f"use-after-free: giải tham chiếu con trỏ '{e.operand.name}' sau khi đã gọi free()",
                    e,
                )
            check_expr(e.operand, freed)
            return
        if isinstance(e, A.Index):
            if isinstance(e.base, A.Ident) and e.base.name in freed:
                warn_fn(
                    f"use-after-free: truy cập phần tử qua con trỏ '{e.base.name}' sau khi đã gọi free()",
                    e,
                )
            check_expr(e.base, freed)
            check_expr(e.index, freed)
            return
        if isinstance(e, A.FieldAccess):
            if isinstance(e.base, A.Ident) and e.base.name in freed:
                warn_fn(
                    f"use-after-free: truy cập trường qua con trỏ '{e.base.name}' sau khi đã gọi free()",
                    e,
                )
            check_expr(e.base, freed)
            return
        if isinstance(e, A.Call):
            cname = e.func.name if isinstance(e.func, A.Ident) else ""
            if cname in ("free", "g_free", "free_in"):
                parg = e.args[-1] if e.args else None
                if isinstance(parg, A.Ident):
                    if parg.name in freed:
                        warn_fn(
                            f"double-free: gọi {cname}() lần hai trên con trỏ '{parg.name}'",
                            e,
                        )
                    else:
                        freed.add(parg.name)
                for a in e.args:
                    if a is not parg:
                        check_expr(a, freed)
                return
            check_expr(e.func, freed)
            for a in e.args:
                if isinstance(a, A.Ident) and a.name in freed:
                    warn_fn(
                        f"use-after-free: truyền con trỏ '{a.name}' đã bị giải phóng vào lời gọi hàm",
                        a,
                    )
                check_expr(a, freed)
            return
        for attr in ("left", "right", "operand", "value", "base", "cond", "then", "els", "expr"):
            sub = getattr(e, attr, None)
            if sub is not None and not isinstance(sub, (str, int, float, bool, list)):
                check_expr(sub, freed)

    def walk_stmts(stmts, freed):
        for s in _stmts_of(stmts):
            if isinstance(s, A.Let):
                check_expr(s.value, freed)
                if s.name:
                    freed.discard(s.name)
            elif isinstance(s, A.Assign):
                check_expr(s.value, freed)
                if isinstance(s.target, A.Ident):
                    freed.discard(s.target.name)
                else:
                    check_expr(s.target, freed)
            elif isinstance(s, A.ExprStmt):
                check_expr(s.expr, freed)
            elif isinstance(s, A.Return):
                if isinstance(s.value, A.Ident) and s.value.name in freed:
                    warn_fn(
                        f"use-after-free: trả về con trỏ '{s.value.name}' sau khi đã gọi free()",
                        s.value,
                    )
                check_expr(s.value, freed)
            elif isinstance(s, A.If):
                check_expr(s.cond, freed)
                f_then = set(freed)
                walk_stmts(s.then, f_then)
                if s.els is not None:
                    f_else = set(freed)
                    walk_stmts(s.els, f_else)
                    freed.clear()
                    freed.update(f_then & f_else)
            elif isinstance(s, A.While):
                check_expr(s.cond, freed)
                f_body = set(freed)
                walk_stmts(s.body, f_body)
            elif isinstance(s, A.Block):
                walk_stmts(s.body, freed)

    walk_stmts(fn.body, set())


def check_program(prog: A.Program, checker):
    """Quét mọi hàm và phương thức trong chương trình, gắn cảnh báo vào `checker`."""
    warn_fn = checker.warn
    for decl in getattr(prog, "items", []) or []:
        if isinstance(decl, A.Function):
            check_function(decl, warn_fn)
        elif hasattr(decl, "methods"):
            for m in getattr(decl, "methods", []) or []:
                if isinstance(m, A.Function):
                    check_function(m, warn_fn)
