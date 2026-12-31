"""
Trình tối ưu G-IR.

VÌ SAO Ở ĐÂY, KHÔNG PHẢI TRONG BACKEND
======================================
Tối ưu đặt trên IR thì **mọi backend** (C, LLVM, WASM) cùng hưởng. Đặt trong
backend C thì LLVM lại phải làm lại từ đầu — và mỗi lần làm lại là một cơ hội
sai khác.

Lưu ý thực tế: backend C hiện tại đưa mã cho `gcc -O2`, nên các pass dưới đây
KHÔNG nhằm đánh bại gcc. Chúng nhằm (a) làm IR nhỏ và dễ đọc hơn cho các pass
sau, (b) là hạ tầng sẵn sàng cho backend LLVM/WASM nơi không có ai dọn hộ.

TIÊU CHÍ ĐÚNG
=============
Một pass hợp lệ **không được đổi kết quả chạy**. `tests/run_opt_diff.sh` chạy
chương trình trước và sau tối ưu bằng trình thông dịch rồi so từng byte. Đó là
lý do trình thông dịch được viết TRƯỚC trình tối ưu.

CÁC PASS
========
  const-fold      : gấp phép toán trên hằng
  copy-prop       : lan truyền 'temp = temp'
  dce             : xoá lệnh có kết quả không ai dùng (giữ lệnh có TÁC DỤNG PHỤ)
  simplify-cfg    : gộp branch trên hằng, bỏ block không thể tới, nối block

Mỗi pass idempotent và chạy lặp tới điểm bất động (tối đa `MAX_ROUNDS`).
"""

from . import ir as I
from . import types as T

MAX_ROUNDS = 8

#: Lệnh có TÁC DỤNG PHỤ — không bao giờ được xoá dù kết quả không ai dùng.
_EFFECTFUL = {"store", "call", "callptr", "asm", "panic", "check",
              "intrinsic", "memcpy"}


class Stats:
    __slots__ = ("folded", "copies", "dead", "blocks", "branches", "mem",
                 "cse", "hoisted", "inlined", "devirt", "sroa")

    def __init__(self):
        self.folded = self.copies = self.dead = self.blocks = 0
        self.branches = self.mem = self.cse = self.hoisted = 0
        self.inlined = self.devirt = self.sroa = 0

    def total(self):
        return (self.folded + self.copies + self.dead + self.blocks
                + self.branches + self.mem + self.cse + self.hoisted
                + self.inlined + self.devirt + self.sroa)

    def __str__(self):
        return (f"gấp hằng {self.folded}, sao chép {self.copies}, "
                f"lệnh chết {self.dead}, block {self.blocks}, "
                f"nhánh {self.branches}, ô nhớ {self.mem}, CSE {self.cse}, "
                f"LICM {self.hoisted}, inline {self.inlined}, devirt {self.devirt}, "
                f"SROA {self.sroa}")


# ----------------------------------------------------------------------
def _optimize_funcs(mod: I.Module, st: Stats):
    for f in mod.funcs:
        if f.is_extern or not f.blocks:
            continue
        for _ in range(MAX_ROUNDS):
            before = st.total()
            sroa(mod, f, st)
            mem2reg(f, st)
            devirt_callptr(f, st)
            const_fold(f, st)
            copy_prop(f, st)
            local_cse(f, st)
            licm(f, st)
            simplify_cfg(f, st)
            dce(f, st)
            if st.total() == before:
                break


def optimize(mod: I.Module, stats: Stats = None) -> Stats:
    st = stats or Stats()
    _optimize_funcs(mod, st)
    for _ in range(3):
        before = st.total()
        inline_functions(mod, st)
        if st.total() == before:
            break
        _optimize_funcs(mod, st)
    return st


# ----------------------------------------------------------------------
def _is_const(v):
    return isinstance(v, I.Value) and v.kind == "const" and \
        isinstance(v.const, (int, bool)) and not isinstance(v.const, str)


def _cv(v):
    c = v.const
    return int(c) if isinstance(c, bool) else c


_FOLD_BIN = {
    "add": lambda a, b: a + b, "sub": lambda a, b: a - b,
    "mul": lambda a, b: a * b,
    "and": lambda a, b: a & b, "or": lambda a, b: a | b,
    "xor": lambda a, b: a ^ b,
}
_FOLD_CMP = {
    "eq": lambda a, b: a == b, "ne": lambda a, b: a != b,
    "lt": lambda a, b: a < b, "le": lambda a, b: a <= b,
    "gt": lambda a, b: a > b, "ge": lambda a, b: a >= b,
}


def _wrap(v, ty):
    """Cắt về bề rộng kiểu — gấp hằng PHẢI khớp ngữ nghĩa wrap của C."""
    if ty is None or not isinstance(v, int) or isinstance(v, bool):
        return v
    if ty.kind not in ("int", "char"):
        return v
    bits = ty.bits or 32
    v &= (1 << bits) - 1
    if ty.signed and v >= (1 << (bits - 1)):
        v -= 1 << bits
    return v


def mem2reg(f: I.Func, st: Stats):
    """Bỏ 'alloca' vô hướng chỉ dùng trong MỘT block, thay load/store bằng temp.

    IR sinh ra ở dạng địa chỉ (mọi biến là alloca + load/store) cho đơn giản và
    dễ verify. Phần lớn lệnh trong IR là load/store như vậy, nên đây là pass có
    tác động lớn nhất.

    CỐ Ý bảo thủ — chỉ xử lý alloca thoả TẤT CẢ:
      * kiểu vô hướng (không mảng/struct/slice);
      * chỉ xuất hiện trong load/store (không bị lấy địa chỉ, không truyền đi);
      * mọi lần dùng nằm trong CÙNG một block.
    Vượt ra ngoài các điều kiện này cần phân tích dominance + chèn phi; chưa
    làm, vì một pass sai còn tệ hơn không có pass."""
    # đếm cách dùng của từng alloca
    info = {}
    for b in f.blocks:
        for ins in b.instrs:
            if ins.op == "alloca" and ins.dst is not None:
                ty = ins.type.elem if ins.type is not None else None
                ok = ty is not None and ty.kind in (
                    "int", "float", "bool", "char", "enum", "str", "ptr", "func")
                info[ins.dst.name] = {"ok": ok, "blocks": set(), "other": False}
    for b in f.blocks:
        for ins in b.instrs:
            for k, a in enumerate(ins.args):
                if not (isinstance(a, I.Value) and a.kind == "temp"):
                    continue
                d = info.get(a.name)
                if d is None:
                    continue
                if ins.op == "load" and k == 0:
                    d["blocks"].add(b.label)
                elif ins.op == "store" and k == 0:
                    d["blocks"].add(b.label)
                else:
                    d["other"] = True     # bị dùng theo cách khác -> bỏ qua
        if b.term is not None:
            for a in b.term.args:
                if isinstance(a, I.Value) and a.kind == "temp" \
                        and a.name in info:
                    info[a.name]["other"] = True

    # Mở rộng: ngoài alloca 1-block, cũng promote alloca chỉ-đọc (được store ĐÚNG 1 lần
    # ở entry block và không bao giờ store lại — ví dụ tham số hàm / biến 'let' bất biến).
    entry_label = f.blocks[0].label if f.blocks else None
    store_counts = {n: 0 for n in info}
    entry_store_val = {}
    bad_ro = set()
    for b in f.blocks:
        seen_store = set()
        for ins in b.instrs:
            if not ins.args or not isinstance(ins.args[0], I.Value) or ins.args[0].kind != "temp":
                continue
            nm = ins.args[0].name
            if nm not in info:
                continue
            if ins.op == "store":
                store_counts[nm] += 1
                if b.label == entry_label and store_counts[nm] == 1 and len(ins.args) > 1:
                    val = ins.args[1]
                    # Chỉ nhận giá trị hằng hoặc tham số/temp đã định nghĩa ở entry
                    entry_store_val[nm] = val
                    seen_store.add(nm)
                else:
                    bad_ro.add(nm)
            elif ins.op == "load" and b.label == entry_label and nm not in seen_store:
                bad_ro.add(nm)

    # Alloca 1-block (khác entry) mà load trước store đầu tiên và có store sau đó
    # có thể nằm trong vòng lặp -> không promote; còn nếu store_counts == 0 thì luôn là 0.
    bad_loop_1b = set()
    for b in f.blocks:
        if b.label == entry_label:
            continue
        seen_st = set()
        for ins in b.instrs:
            if not ins.args or not isinstance(ins.args[0], I.Value) or ins.args[0].kind != "temp":
                continue
            nm = ins.args[0].name
            if nm not in info:
                continue
            if ins.op == "store":
                seen_st.add(nm)
            elif ins.op == "load" and nm not in seen_st and store_counts.get(nm, 0) > 0:
                bad_loop_1b.add(nm)

    zero_promo = {n for n, d in info.items()
                  if d["ok"] and not d["other"] and store_counts.get(n, 0) == 0}
    ro_promo = {n for n, d in info.items()
                if d["ok"] and not d["other"] and len(d["blocks"]) > 1
                and store_counts.get(n) == 1 and n in entry_store_val and n not in bad_ro}
    promo = ({n for n, d in info.items()
              if d["ok"] and not d["other"] and len(d["blocks"]) <= 1 and n not in bad_loop_1b}
             | ro_promo | zero_promo)
    # Loại các ô mà load/store dùng KIỂU KHÁC nhau: giá trị cất vào mang kiểu
    # nguồn, còn 'load' mang kiểu đích — chênh lệch đó chính là phép mở rộng
    # dấu/bề rộng mà backend sẽ sinh. Bỏ ô đi thì phép ấy biến mất
    # ('-w' với w: u32 in ra 4294967295 thay vì -1).
    if promo:
        slot_ty = {}
        for b in f.blocks:
            for ins in b.instrs:
                if ins.op == "alloca" and ins.dst is not None \
                        and ins.dst.name in promo:
                    slot_ty[ins.dst.name] = (ins.type.elem
                                             if ins.type is not None else None)
        bad = set()
        for b in f.blocks:
            for ins in b.instrs:
                if not ins.args or not isinstance(ins.args[0], I.Value):
                    continue
                nm = ins.args[0].name
                if ins.args[0].kind != "temp" or nm not in promo:
                    continue
                want = slot_ty.get(nm)
                if ins.op == "load" and not _same_type(ins.type, want):
                    bad.add(nm)
                elif ins.op == "store" and len(ins.args) > 1 \
                        and not _same_type(ins.args[1].type, want):
                    v1 = ins.args[1]
                    if not (v1.kind == "const" and isinstance(v1.const, int)
                            and not isinstance(v1.const, bool)
                            and want is not None and want.kind == "int"
                            and v1.type is not None and v1.type.kind == "int"):
                        bad.add(nm)
        promo -= bad
    if not promo:
        return

    ro_promo &= promo
    ro_vals = {}
    use_map = _build_use_map(f)
    for bi, b in enumerate(f.blocks):
        cur = {} if bi == 0 else dict(ro_vals)  # tên alloca -> Value đang giữ
        out = []
        for ins in b.instrs:
            if ins.op == "alloca" and ins.dst is not None \
                    and ins.dst.name in promo:
                cur[ins.dst.name] = _zero_const(
                    ins.type.elem if ins.type is not None else None)
                st.mem += 1
                continue
            if ins.op == "store" and ins.args and \
                    isinstance(ins.args[0], I.Value) and \
                    ins.args[0].kind == "temp" and ins.args[0].name in promo:
                v1 = ins.args[1]
                want = slot_ty.get(ins.args[0].name)
                if (v1.kind == "const" and isinstance(v1.const, int)
                        and not isinstance(v1.const, bool)
                        and want is not None and want.kind == "int"
                        and not _same_type(v1.type, want)):
                    v1 = I.Value("const", const=_wrap(v1.const, want), type=want)
                cur[ins.args[0].name] = v1
                if bi == 0 and ins.args[0].name in ro_promo:
                    ro_vals[ins.args[0].name] = v1
                st.mem += 1
                continue
            if (ins.op == "load" and ins.args
                    and isinstance(ins.args[0], I.Value)
                    and ins.args[0].kind == "temp"
                    and ins.args[0].name in promo and ins.dst is not None):
                nm = ins.args[0].name
                have = cur.get(nm)
                if have is None and nm in zero_promo:
                    have = _zero_const(slot_ty.get(nm))
                # CHỈ thay khi kiểu KHỚP: 'load : i64' của một ô chứa giá trị
                # u32 mang theo phép mở rộng dấu mà backend sẽ sinh; bỏ ô nhớ
                # đi thì phép đó biến mất ('-w' với w:u32 in 4294967295 thay
                # vì -1).
                if have is not None:
                    _replace_uses_fast(use_map, ins.dst.name, have)
                    st.mem += 1
                    continue
            out.append(ins)
        b.instrs = out


def const_fold(f: I.Func, st: Stats):
    """Gấp phép toán mà MỌI toán hạng đều là hằng."""
    use_map = _build_use_map(f)
    for b in f.blocks:
        for k, ins in enumerate(b.instrs):
            if ins.dst is None or len(ins.args) < 1:
                continue
            if not all(_is_const(a) for a in ins.args):
                # Rút gọn đại số (algebraic identities) an toàn kiểu
                if len(ins.args) == 2 and ins.type is not None and ins.type.kind in ("int", "char"):
                    a0, a1 = ins.args[0], ins.args[1]
                    c0, c1 = _is_const(a0), _is_const(a1)
                    v0 = _cv(a0) if c0 else None
                    v1 = _cv(a1) if c1 else None
                    alg = None
                    if ins.op == "add":
                        if c1 and v1 == 0 and _same_type(ins.type, a0.type): alg = a0
                        elif c0 and v0 == 0 and _same_type(ins.type, a1.type): alg = a1
                    elif ins.op == "sub":
                        if c1 and v1 == 0 and _same_type(ins.type, a0.type): alg = a0
                        elif a0.kind == "temp" and a1.kind == "temp" and a0.name == a1.name:
                            alg = I.Value("const", const=0, type=ins.type)
                    elif ins.op == "mul":
                        if c1 and v1 == 1 and _same_type(ins.type, a0.type): alg = a0
                        elif c0 and v0 == 1 and _same_type(ins.type, a1.type): alg = a1
                        elif (c1 and v1 == 0) or (c0 and v0 == 0):
                            alg = I.Value("const", const=0, type=ins.type)
                    elif ins.op == "and":
                        if (c1 and v1 == 0) or (c0 and v0 == 0):
                            alg = I.Value("const", const=0, type=ins.type)
                    elif ins.op == "or":
                        if c1 and v1 == 0 and _same_type(ins.type, a0.type): alg = a0
                        elif c0 and v0 == 0 and _same_type(ins.type, a1.type): alg = a1
                    elif ins.op == "xor":
                        if c1 and v1 == 0 and _same_type(ins.type, a0.type): alg = a0
                        elif c0 and v0 == 0 and _same_type(ins.type, a1.type): alg = a1
                        elif a0.kind == "temp" and a1.kind == "temp" and a0.name == a1.name:
                            alg = I.Value("const", const=0, type=ins.type)
                    elif ins.op in ("shl", "shr"):
                        if c1 and v1 == 0 and _same_type(ins.type, a0.type): alg = a0
                    if alg is not None:
                        _replace_uses_fast(use_map, ins.dst.name, alg)
                        b.instrs[k] = I.Instr("__nop", line=ins.line, col=ins.col)
                        st.folded += 1
                continue
            op = ins.op
            try:
                if op in _FOLD_BIN:
                    r = _FOLD_BIN[op](_cv(ins.args[0]), _cv(ins.args[1]))
                    nv = I.Value("const", const=_wrap(r, ins.type),
                                 type=ins.type)
                elif op in _FOLD_CMP:
                    r = _FOLD_CMP[op](_cv(ins.args[0]), _cv(ins.args[1]))
                    nv = I.Value("const", const=bool(r), type=T.BOOL)
                elif op in ("div", "mod"):
                    a, d = _cv(ins.args[0]), _cv(ins.args[1])
                    if d == 0:
                        continue          # chia 0: để runtime panic, ĐỪNG gấp
                    q = abs(a) // abs(d)
                    if (a < 0) != (d < 0):
                        q = -q
                    r = q if op == "div" else a - q * d
                    nv = I.Value("const", const=_wrap(r, ins.type),
                                 type=ins.type)
                elif op in ("shl", "shr"):
                    a, k2 = _cv(ins.args[0]), _cv(ins.args[1])
                    if k2 < 0 or k2 > 63:
                        continue
                    r = (a << k2) if op == "shl" else (a >> k2)
                    nv = I.Value("const", const=_wrap(r, ins.type),
                                 type=ins.type)
                elif op == "neg":
                    nv = I.Value("const", const=_wrap(-_cv(ins.args[0]),
                                                      ins.type), type=ins.type)
                elif op == "lnot":
                    nv = I.Value("const", const=not _cv(ins.args[0]),
                                 type=T.BOOL)
                elif op in ("land", "lor"):
                    a, c = bool(_cv(ins.args[0])), bool(_cv(ins.args[1]))
                    nv = I.Value("const", const=(a and c) if op == "land"
                                 else (a or c), type=T.BOOL)
                else:
                    continue
            except (TypeError, ValueError, ZeroDivisionError):
                continue
            _replace_uses_fast(use_map, ins.dst.name, nv)
            b.instrs[k] = I.Instr("__nop", line=ins.line, col=ins.col)
            st.folded += 1


def copy_prop(f: I.Func, st: Stats):
    """Lan truyền 'x = select(true, a, b)' và các phép gán tầm thường."""
    use_map = _build_use_map(f)
    for b in f.blocks:
        for k, ins in enumerate(b.instrs):
            if ins.dst is None:
                continue
            repl = None
            if ins.op == "select" and _is_const(ins.args[0]):
                repl = ins.args[1] if _cv(ins.args[0]) else ins.args[2]
            elif ins.op == "cast" and ins.type is not None \
                    and ins.args[0].type is not None \
                    and _same_type(ins.type, ins.args[0].type):
                repl = ins.args[0]        # ép kiểu về CHÍNH kiểu đó
            if repl is None:
                continue
            _replace_uses_fast(use_map, ins.dst.name, repl)
            b.instrs[k] = I.Instr("__nop", line=ins.line, col=ins.col)
            st.copies += 1


def _same_type(a, b):
    if a is None or b is None:
        return False
    if (a.kind != b.kind or a.name != b.name or a.bits != b.bits
            or a.signed != b.signed or a.n != b.n
            or getattr(a, "mutable_slice", False) != getattr(b, "mutable_slice", False)):
        return False
    if a.elem is not None or b.elem is not None:
        return _same_type(a.elem, b.elem)
    return True


def dce(f: I.Func, st: Stats):
    """Xoá lệnh có kết quả KHÔNG AI DÙNG và không có tác dụng phụ."""
    used = set()
    for b in f.blocks:
        for ins in b.instrs:
            for a in ins.args:
                if isinstance(a, I.Value) and a.kind == "temp":
                    used.add(a.name)
        if b.term is not None:
            for a in b.term.args:
                if isinstance(a, I.Value) and a.kind == "temp":
                    used.add(a.name)
    for b in f.blocks:
        keep = []
        for ins in b.instrs:
            if ins.op == "__nop":
                continue
            if (ins.dst is not None and ins.dst.name not in used
                    and ins.op not in _EFFECTFUL and ins.op != "alloca"):
                st.dead += 1
                continue
            keep.append(ins)
        b.instrs = keep


def simplify_cfg(f: I.Func, st: Stats):
    """Đơn giản hoá đồ thị luồng: nhánh hằng, block không tới, nối block."""
    labels = {b.label: b for b in f.blocks}

    # 1) 'branch <hằng>' -> 'jump'
    for b in f.blocks:
        t = b.term
        if t is not None and t.op == "branch" and _is_const(t.args[0]):
            tgt = t.labels[0] if _cv(t.args[0]) else t.labels[1]
            b.term = I.Term("jump", labels=[tgt], line=t.line, col=t.col)
            st.branches += 1
        elif (t is not None and t.op == "branch"
              and t.labels[0] == t.labels[1]):
            b.term = I.Term("jump", labels=[t.labels[0]], line=t.line,
                            col=t.col)
            st.branches += 1

    # 2) bỏ block KHÔNG THỂ TỚI (trừ entry)
    reach = set()
    stack = [f.blocks[0].label] if f.blocks else []
    while stack:
        lb = stack.pop()
        if lb in reach or lb not in labels:
            continue
        reach.add(lb)
        if labels[lb].term is not None:
            stack.extend(labels[lb].term.labels)
    if len(reach) < len(f.blocks):
        st.blocks += len(f.blocks) - len(reach)
        f.blocks = [b for b in f.blocks if b.label in reach]
        labels = {b.label: b for b in f.blocks}

    # 3) NỐI block: A kết thúc bằng 'jump B' và B chỉ có MỘT nguồn vào.
    preds = {}
    for b in f.blocks:
        if b.term is not None:
            for lb in b.term.labels:
                preds.setdefault(lb, set()).add(b.label)
    merged = True
    while merged:
        merged = False
        for b in list(f.blocks):
            t = b.term
            if t is None or t.op != "jump":
                continue
            tgt = labels.get(t.labels[0])
            if tgt is None or tgt is b or tgt.label == f.blocks[0].label:
                continue
            if preds.get(tgt.label) != {b.label}:
                continue
            b.instrs.extend(tgt.instrs)
            b.term = tgt.term
            f.blocks = [x for x in f.blocks if x is not tgt]
            labels.pop(tgt.label, None)
            # cập nhật preds cho các đích của block vừa gộp
            preds = {}
            for x in f.blocks:
                if x.term is not None:
                    for lb in x.term.labels:
                        preds.setdefault(lb, set()).add(x.label)
            st.blocks += 1
            merged = True
            break


_PURE_CSE_OPS = {
    "add", "sub", "mul", "and", "or", "xor",
    "eq", "ne", "lt", "le", "gt", "ge",
    "neg", "not", "bitnot", "cast",
}
_COMMUTATIVE_OPS = {"add", "mul", "and", "or", "xor", "eq", "ne"}


def _val_key(v):
    if isinstance(v, I.Value):
        if v.kind == "const":
            return ("c", type(v.const).__name__, v.const, repr(v.type))
        return (v.kind, v.name, repr(v.type))
    return ("raw", repr(v))


def _build_use_map(f: I.Func):
    """Xây bảng use-def: temp_name -> list[(instr_or_term, arg_idx)] để thay thế O(uses)."""
    uses = {}
    for b in f.blocks:
        for ins in b.instrs:
            for idx, a in enumerate(ins.args):
                if isinstance(a, I.Value) and a.kind == "temp":
                    uses.setdefault(a.name, []).append((ins, idx))
        if b.term is not None:
            for idx, a in enumerate(b.term.args):
                if isinstance(a, I.Value) and a.kind == "temp":
                    uses.setdefault(a.name, []).append((b.term, idx))
    return uses


def local_cse(f: I.Func, st: Stats):
    """Loại biểu thức con chung (Common Subexpression Elimination) trong cùng block."""
    use_map = _build_use_map(f)
    for b in f.blocks:
        seen = {}
        new_instrs = []
        for ins in b.instrs:
            if ins.op in _PURE_CSE_OPS and ins.dst is not None and ins.op not in _EFFECTFUL:
                akeys = tuple(_val_key(a) for a in ins.args)
                if ins.op in _COMMUTATIVE_OPS and len(akeys) == 2 and akeys[0] > akeys[1]:
                    akeys = (akeys[1], akeys[0])
                expr_key = (ins.op, repr(ins.type), akeys)
                prev_val = seen.get(expr_key)
                if prev_val is not None:
                    _replace_uses_fast(use_map, ins.dst.name, prev_val)
                    st.cse += 1
                    continue
                seen[expr_key] = ins.dst
            new_instrs.append(ins)
        b.instrs = new_instrs


def licm(f: I.Func, st: Stats):
    """Loop-Invariant Code Motion bảo thủ cho vòng lặp tự nhiên 1 preheader."""
    if len(f.blocks) < 2:
        return
    lbl_to_idx = {b.label: i for i, b in enumerate(f.blocks)}
    preds = {b.label: set() for b in f.blocks}
    for b in f.blocks:
        if b.term is not None:
            for lb in b.term.labels:
                if lb in preds:
                    preds[lb].add(b.label)

    # Tìm backedge (b -> h) nơi h xuất hiện trước hoặc bằng b trong danh sách block
    for bi, b in enumerate(f.blocks):
        if b.term is None:
            continue
        for h_lbl in b.term.labels:
            hi = lbl_to_idx.get(h_lbl)
            if hi is None or hi > bi or hi == 0:
                continue
            # Thu thập thân vòng lặp tự nhiên giữa hi..bi (đơn giản & an toàn: mọi block trong [hi..bi])
            loop_blocks = f.blocks[hi:bi + 1]
            loop_labels = {x.label for x in loop_blocks}
            outside_preds = [p for p in preds[h_lbl] if p not in loop_labels]
            if len(outside_preds) != 1:
                continue
            preheader = f.blocks[lbl_to_idx[outside_preds[0]]]
            if preheader.term is None or preheader.term.op != "jump":
                continue

            # Tập mọi temp chắc chắn đã có giá trị tại cuối preheader
            # (an toàn tuyệt đối: entry block + chính preheader)
            pre_defs = {p[0] if isinstance(p, tuple) else getattr(p, "name", p) for p in (f.params or ())}
            pre_defs |= {
                ins.dst.name for ins in f.blocks[0].instrs if ins.dst is not None
            }
            if preheader is not f.blocks[0]:
                pre_defs |= {
                    ins.dst.name for ins in preheader.instrs if ins.dst is not None
                }
            # Hoist lệnh thuần tuý trong header và thân vòng lặp đơn giản (không thể trap)
            # khi mọi toán hạng temp nằm trong pre_defs.
            cand_blocks = [f.blocks[hi]]
            if len(loop_blocks) == 2 and f.blocks[hi + 1] is b:
                cand_blocks.append(f.blocks[hi + 1])
            for blk in cand_blocks:
                kept = []
                for ins in blk.instrs:
                    if (ins.op in _PURE_CSE_OPS and ins.dst is not None
                            and ins.op not in _EFFECTFUL):
                        invariant = all(
                            (not (isinstance(a, I.Value) and a.kind == "temp"))
                            or (a.name in pre_defs)
                            for a in ins.args
                        )
                        if invariant:
                            preheader.instrs.append(ins)
                            pre_defs.add(ins.dst.name)
                            st.hoisted += 1
                            continue
                    kept.append(ins)
                blk.instrs = kept


def _replace_uses_fast(use_map, name, newv):
    targets = use_map.pop(name, ())
    if not targets:
        return
    new_is_temp = isinstance(newv, I.Value) and newv.kind == "temp"
    for owner, idx in targets:
        owner.args[idx] = newv
        if new_is_temp:
            use_map.setdefault(newv.name, []).append((owner, idx))


def _replace_uses(f: I.Func, name, newv):
    use_map = _build_use_map(f)
    _replace_uses_fast(use_map, name, newv)


# ======================================================================
# Devirtualization (callptr trên con trỏ hàm hằng -> call trực tiếp)
# ======================================================================

def devirt_callptr(f: I.Func, st: Stats):
    """Đổi 'callptr @fn, args...' thành 'call @fn(args...)' để mở đường inline."""
    for b in f.blocks:
        for ins in b.instrs:
            if (ins.op == "callptr" and ins.args
                    and isinstance(ins.args[0], I.Value)
                    and ins.args[0].kind == "func"):
                callee = ins.args[0].name
                ins.op = "call"
                ins.args = list(ins.args[1:])
                ins.extra = dict(ins.extra, callee=callee)
                st.devirt += 1


# ======================================================================
# Function Inlining (inline hàm nhỏ & lambda vào điểm gọi)
# ======================================================================

_INLINE_MAX_INSTRS = 32
_INLINE_LAMBDA_MAX_INSTRS = 40
_INLINE_MAX_BLOCKS = 8
_INLINE_MAX_PER_CALLER = 16
_INLINE_MAX_CALLER_INSTRS = 260
_NOINLINE_ATTRS = {"noinline", "naked", "interrupt"}


def _func_attr_names(f: I.Func) -> set:
    out = set()
    for a in (getattr(f, "attrs", None) or ()):
        nm = getattr(a, "name", None)
        if nm:
            out.add(nm)
        elif isinstance(a, str):
            out.add(a)
    return out


def _is_inlinable(callee: I.Func) -> bool:
    if callee.is_extern or not callee.blocks:
        return False
    if callee.name in ("main", "_g_init_globals"):
        return False
    attrs = _func_attr_names(callee)
    if attrs & _NOINLINE_ATTRS:
        return False
    if len(callee.blocks) > _INLINE_MAX_BLOCKS:
        return False
    limit = (_INLINE_LAMBDA_MAX_INSTRS
             if (callee.name.startswith(("__lambda_", "__closure_fn_", "__closure_adapt_"))
                 or "inline" in attrs)
             else _INLINE_MAX_INSTRS)
    total_ins = 0
    for b in callee.blocks:
        for ins in b.instrs:
            total_ins += 1
            if ins.op in ("phi", "asm"):
                return False
            # Không inline hàm tự đệ quy trực tiếp
            if ins.op == "call" and ins.extra.get("callee") == callee.name:
                return False
    return total_ins <= limit


def _inline_call_site(caller: I.Func, blk_idx: int, ins_idx: int,
                      callee: I.Func, site_id: int) -> bool:
    b = caller.blocks[blk_idx]
    call_ins = b.instrs[ins_idx]
    if len(call_ins.args) != len(callee.params):
        return False

    pfx = f"inl{site_id}_"
    pre_instrs = list(b.instrs[:ins_idx])
    post_instrs = list(b.instrs[ins_idx + 1:])
    orig_term = b.term
    orig_label = b.label
    cont_label = f"{pfx}cont"

    hoisted_allocas = []
    ret_slot = None
    if (call_ins.dst is not None and callee.ret is not None
            and callee.ret.kind != "void"):
        ret_ty = call_ins.dst.type
        ret_slot = I.temp(f"{pfx}ret", T.GType("ptr", elem=ret_ty))
        hoisted_allocas.append(
            I.Instr("alloca", dst=ret_slot, args=[], type=ret_slot.type,
                    line=call_ins.line, col=call_ins.col)
        )
        post_instrs.insert(
            0,
            I.Instr("load", dst=call_ins.dst, args=[ret_slot], type=ret_ty,
                    line=call_ins.line, col=call_ins.col)
        )

    # Bản đồ giá trị: tham số callee -> đối số tại điểm gọi; temp nội bộ -> prefix mới
    val_map = {}
    for p, arg in zip(callee.params, call_ins.args):
        val_map[p.name] = arg
    for cb in callee.blocks:
        for ci in cb.instrs:
            if ci.dst is not None:
                val_map[ci.dst.name] = I.temp(f"{pfx}{ci.dst.name}", ci.dst.type)

    label_map = {cb.label: f"{pfx}{cb.label}" for cb in callee.blocks}

    def remap_val(v):
        if isinstance(v, I.Value) and v.kind == "temp" and v.name in val_map:
            return val_map[v.name]
        return v

    cloned_blocks = []
    for cb in callee.blocks:
        new_instrs = []
        for ci in cb.instrs:
            new_dst = val_map[ci.dst.name] if ci.dst is not None else None
            new_args = [remap_val(a) for a in ci.args]
            new_extra = dict(ci.extra)
            cloned = I.Instr(ci.op, dst=new_dst, args=new_args, type=ci.type,
                             extra=new_extra, line=ci.line, col=ci.col)
            if ci.op == "alloca":
                hoisted_allocas.append(cloned)
            else:
                new_instrs.append(cloned)

        ct = cb.term
        if ct is None:
            new_term = I.Term("unreach")
        elif ct.op == "ret":
            if ret_slot is not None and ct.args:
                new_instrs.append(
                    I.Instr("store", dst=None,
                            args=[ret_slot, remap_val(ct.args[0])],
                            line=ct.line, col=ct.col)
                )
            new_term = I.Term("jump", labels=[cont_label],
                              line=ct.line, col=ct.col)
        elif ct.op in ("jump", "branch", "switch"):
            new_term = I.Term(
                ct.op,
                args=[remap_val(a) for a in ct.args],
                labels=[label_map[lb] for lb in ct.labels],
                extra=dict(ct.extra),
                line=ct.line, col=ct.col,
            )
        else:
            new_term = I.Term(ct.op, args=[remap_val(a) for a in ct.args],
                              labels=list(ct.labels), extra=dict(ct.extra),
                              line=ct.line, col=ct.col)
        cloned_blocks.append(I.Block(label=label_map[cb.label],
                                     instrs=new_instrs, term=new_term))

    cont_blk = I.Block(label=cont_label, instrs=post_instrs, term=orig_term)

    # Đặt các alloca được kéo lên ngay đầu block entry của caller
    if hoisted_allocas:
        if blk_idx == 0:
            pre_instrs = hoisted_allocas + pre_instrs
        else:
            caller.blocks[0].instrs = hoisted_allocas + caller.blocks[0].instrs

    b.instrs = pre_instrs
    b.term = I.Term("jump", labels=[cloned_blocks[0].label],
                    line=call_ins.line, col=call_ins.col)
    caller.blocks[blk_idx + 1:blk_idx + 1] = cloned_blocks + [cont_blk]

    # Cập nhật nhãn đầu vào phi ở các block kế tiếp (nếu có)
    for blk in caller.blocks:
        for ins in blk.instrs:
            if ins.op == "phi" and "labels" in ins.extra:
                ins.extra["labels"] = [
                    cont_label if lb == orig_label else lb
                    for lb in ins.extra["labels"]
                ]
    return True


def inline_functions(mod: I.Module, st: Stats):
    """Inline các hàm nhỏ & lambda vào điểm gọi trực tiếp trong toàn module."""
    funcs_map = {f.name: f for f in mod.funcs if not f.is_extern and f.blocks}
    inlinable = {nm: f for nm, f in funcs_map.items() if _is_inlinable(f)}
    if not inlinable:
        return

    site_id = st.inlined
    for caller in mod.funcs:
        if caller.is_extern or not caller.blocks:
            continue
        inlined_here = 0
        caller_instrs = sum(len(b.instrs) for b in caller.blocks)
        bi = 0
        while bi < len(caller.blocks) and inlined_here < _INLINE_MAX_PER_CALLER:
            if caller_instrs > _INLINE_MAX_CALLER_INSTRS:
                break
            b = caller.blocks[bi]
            did_inline = False
            for ii, ins in enumerate(b.instrs):
                if ins.op != "call":
                    continue
                cname = ins.extra.get("callee")
                if not cname or cname == caller.name or cname not in inlinable:
                    continue
                callee = inlinable[cname]
                if _inline_call_site(caller, bi, ii, callee, site_id):
                    site_id += 1
                    st.inlined += 1
                    inlined_here += 1
                    caller_instrs += sum(len(cb.instrs) for cb in callee.blocks)
                    did_inline = True
                    break
            if not did_inline:
                bi += 1


# ======================================================================
# 10. SROA (Scalar Replacement of Aggregates) cho struct và tagged enum
# ======================================================================

def _zero_const(ty):
    if ty is None:
        return I.Value("const", const=0, type=None)
    if ty.kind == "bool":
        return I.const_bool(False)
    if ty.kind == "float":
        return I.const_float(0.0, ty)
    if ty.kind == "str":
        return I.const_str("")
    if ty.kind in ("ptr", "func"):
        return I.const_null(ty)
    return I.Value("const", const=0, type=ty)


def _aggregate_fields(mod: I.Module, ty):
    """Trả về danh sách [(field_name, field_type), ...] cho struct hoặc tagged enum.
    Trả về None nếu không phải kiểu tổng hợp có thể tách SROA."""
    if ty is None:
        return None
    if ty.kind in ("struct", "closure"):
        for s in mod.structs:
            if s.name == ty.name:
                if not s.fields:
                    return None
                return list(s.fields)
        return None
    if ty.kind == "enum":
        for en in mod.enums:
            if en.name == ty.name:
                if not en.is_tagged:
                    return None
                fields = [("tag", T.I32)]
                for vname, _ in en.variants:
                    for idx, pt in enumerate(en.payloads.get(vname, ())):
                        fields.append((f"data.{vname}._{idx}", pt))
                return fields
        return None
    return None


def _sroa_safe_ident(field_name: str) -> str:
    return field_name.replace(".", "_")


def sroa(mod: I.Module, f: I.Func, st: Stats):
    """Tách các alloca struct và tagged enum không thoát phạm vi thành các alloca trường rời.

    Khi một alloca struct/tagged-enum ở entry block chỉ được truy cập qua:
      * `fieldaddr` rồi `load`/`store` (không volatile, không truyền con trỏ đi);
      * sao chép toàn khối (`v = load src` -> `store dst, v`) giữa các alloca SROA cùng kiểu;
    pass sẽ thay bằng các alloca con theo từng trường. Sau đó `mem2reg` + `const_fold`
    + `simplify_cfg` sẽ tự động gấp hằng `tag`, xoá nhánh `match` chết và rút gọn
    chuỗi `Option::map`/`unwrap_or` về phép tính vô hướng trực tiếp."""
    if not f.blocks:
        return

    entry = f.blocks[0]
    # 1. Thu thập mọi alloca ứng viên ở entry block
    cand_ty = {}       # alloca_name -> GType (struct hoặc tagged enum)
    cand_fields = {}   # alloca_name -> dict[field_name, field_type]
    cand_order = {}    # alloca_name -> list[(field_name, field_type)]
    for ins in entry.instrs:
        if ins.op != "alloca" or ins.dst is None or ins.type is None:
            continue
        aty = ins.type.elem
        flist = _aggregate_fields(mod, aty)
        if not flist:
            continue
        nm = ins.dst.name
        cand_ty[nm] = aty
        cand_order[nm] = flist
        cand_fields[nm] = dict(flist)

    if not cand_ty:
        return

    # 2. Thu thập định nghĩa và cách dùng toàn hàm
    temp_def = {}      # temp_name -> Instr
    temp_uses = {}     # temp_name -> list[(Instr, arg_idx, is_term)]
    all_names = set()
    for b in f.blocks:
        for ins in b.instrs:
            if ins.dst is not None:
                temp_def[ins.dst.name] = ins
                all_names.add(ins.dst.name)
            for k, a in enumerate(ins.args):
                if isinstance(a, I.Value) and a.kind == "temp":
                    temp_uses.setdefault(a.name, []).append((ins, k, False))
                    all_names.add(a.name)
        if b.term is not None:
            for k, a in enumerate(b.term.args):
                if isinstance(a, I.Value) and a.kind == "temp":
                    temp_uses.setdefault(a.name, []).append((b.term, k, True))
                    all_names.add(a.name)

    # 3. Kiểm tra điểm bất động (fixed-point) các ứng viên hợp lệ
    cands = set(cand_ty.keys())
    changed = True
    while changed and cands:
        changed = False
        drop = set()
        for nm in cands:
            aty = cand_ty[nm]
            fmap = cand_fields[nm]
            uses = temp_uses.get(nm, [])
            if not uses:
                drop.add(nm)
                continue
            ok = True
            for ins, k, is_term in uses:
                if is_term:
                    ok = False
                    break
                if ins.op == "fieldaddr" and k == 0 and ins.dst is not None:
                    fname = ins.extra.get("field")
                    if fname not in fmap:
                        ok = False
                        break
                    if ins.type is None or ins.type.kind != "ptr" or not _same_type(ins.type.elem, fmap[fname]):
                        ok = False
                        break
                    # Mọi lần dùng của kết quả fieldaddr chỉ được là load/store hoặc chuỗi fieldaddr con không thoát
                    work = [ins.dst.name]
                    seen_fa = {ins.dst.name}
                    while work and ok:
                        cur_fa = work.pop()
                        for fu, fk, fterm in temp_uses.get(cur_fa, []):
                            if fterm or fu.extra.get("volatile"):
                                ok = False
                                break
                            if fu.op == "load" and fk == 0:
                                continue
                            if fu.op == "store" and fk == 0:
                                continue
                            if fu.op == "fieldaddr" and fk == 0 and fu.dst is not None:
                                if fu.dst.name not in seen_fa:
                                    seen_fa.add(fu.dst.name)
                                    work.append(fu.dst.name)
                                continue
                            ok = False
                            break
                    if not ok:
                        break
                elif ins.op == "load" and k == 0 and ins.dst is not None and not ins.extra.get("volatile"):
                    # load toàn khối: mọi lần dùng phải là store vào một ứng viên SROA cùng kiểu
                    luses = temp_uses.get(ins.dst.name, [])
                    for lu, lk, lterm in luses:
                        if lterm or lu.op != "store" or lk != 1 or lu.extra.get("volatile"):
                            ok = False
                            break
                        dst_v = lu.args[0] if lu.args else None
                        if not (isinstance(dst_v, I.Value) and dst_v.kind == "temp"
                                and dst_v.name in cands
                                and _same_type(cand_ty[dst_v.name], aty)):
                            ok = False
                            break
                    if not ok:
                        break
                elif ins.op == "store" and k == 0 and not ins.extra.get("volatile"):
                    # store toàn khối: giá trị ghi phải đến từ load của một ứng viên SROA cùng kiểu
                    src_v = ins.args[1] if len(ins.args) > 1 else None
                    if not (isinstance(src_v, I.Value) and src_v.kind == "temp"):
                        ok = False
                        break
                    sdef = temp_def.get(src_v.name)
                    if (sdef is None or sdef.op != "load" or sdef.extra.get("volatile")
                            or not sdef.args or not isinstance(sdef.args[0], I.Value)
                            or sdef.args[0].kind != "temp"):
                        ok = False
                        break
                    src_alloca = sdef.args[0].name
                    if src_alloca not in cands or not _same_type(cand_ty[src_alloca], aty):
                        ok = False
                        break
                else:
                    ok = False
                    break
            if not ok:
                drop.add(nm)
        if drop:
            cands -= drop
            changed = True

    if not cands:
        return

    # 4. Sinh tên temp duy nhất cho các alloca trường và bản sao toàn khối
    counter = [0]
    def fresh(prefix: str, ty) -> I.Value:
        while True:
            counter[0] += 1
            cand = f"sroa_{prefix}_{counter[0]}"
            if cand not in all_names:
                all_names.add(cand)
                return I.temp(cand, ty)

    # Tạo alloca trường cho từng ứng viên SROA
    field_allocas = {}  # (alloca_name, field_name) -> I.Value(temp, ptr(ftype))
    new_entry_allocas = []
    for ins in entry.instrs:
        if ins.op == "alloca" and ins.dst is not None and ins.dst.name in cands:
            nm = ins.dst.name
            for fname, fty in cand_order[nm]:
                slot = fresh(f"{nm}_{_sroa_safe_ident(fname)}", T.ptr_of(fty))
                field_allocas[(nm, fname)] = slot
                new_entry_allocas.append(I.Instr("alloca", dst=slot, args=[], type=T.ptr_of(fty)))

    # Bản đồ thay thế: fieldaddr_temp -> field_alloca_val
    fa_replace = {}
    for b in f.blocks:
        for ins in b.instrs:
            if (ins.op == "fieldaddr" and ins.dst is not None
                    and ins.args and isinstance(ins.args[0], I.Value)
                    and ins.args[0].kind == "temp" and ins.args[0].name in cands):
                fa_replace[ins.dst.name] = field_allocas[(ins.args[0].name, ins.extra["field"])]

    # Bản đồ load toàn khối: load_temp -> dict[field_name, loaded_field_val]
    load_field_vals = {}

    # 5. Viết lại lệnh trong từng block
    for bi, b in enumerate(f.blocks):
        out = []
        if bi == 0:
            out.extend(new_entry_allocas)
        for ins in b.instrs:
            # Xoá alloca tổng hợp cũ
            if ins.op == "alloca" and ins.dst is not None and ins.dst.name in cands:
                st.sroa += 1
                continue
            # Xoá fieldaddr của alloca tổng hợp cũ (đã map sang field_allocas)
            if ins.op == "fieldaddr" and ins.dst is not None and ins.dst.name in fa_replace:
                st.sroa += 1
                continue
            # Thay load toàn khối bằng chuỗi load từng trường tại đúng vị trí load
            if (ins.op == "load" and ins.dst is not None
                    and ins.args and isinstance(ins.args[0], I.Value)
                    and ins.args[0].kind == "temp" and ins.args[0].name in cands):
                src_nm = ins.args[0].name
                fvals = {}
                for fname, fty in cand_order[src_nm]:
                    slot = field_allocas[(src_nm, fname)]
                    lv = fresh(f"{ins.dst.name}_{_sroa_safe_ident(fname)}", fty)
                    out.append(I.Instr("load", dst=lv, args=[slot], type=fty,
                                       line=ins.line, col=ins.col))
                    fvals[fname] = lv
                load_field_vals[ins.dst.name] = fvals
                st.sroa += 1
                continue
            # Thay store toàn khối bằng chuỗi store từng trường
            if (ins.op == "store" and len(ins.args) >= 2
                    and isinstance(ins.args[0], I.Value) and ins.args[0].kind == "temp"
                    and ins.args[0].name in cands):
                dst_nm = ins.args[0].name
                src_tmp = ins.args[1].name
                fvals = load_field_vals[src_tmp]
                for fname, fty in cand_order[dst_nm]:
                    slot = field_allocas[(dst_nm, fname)]
                    out.append(I.Instr("store", dst=None, args=[slot, fvals[fname]],
                                       line=ins.line, col=ins.col))
                st.sroa += 1
                continue
            # Thay toán hạng là kết quả fieldaddr bằng alloca trường tương ứng
            if ins.args:
                for k, a in enumerate(ins.args):
                    if isinstance(a, I.Value) and a.kind == "temp" and a.name in fa_replace:
                        ins.args[k] = fa_replace[a.name]
            out.append(ins)
        b.instrs = out
