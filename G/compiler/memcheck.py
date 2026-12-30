"""
Phân tích an toàn bộ nhớ trên G-IR CFG (v0.29.0) cho ngôn ngữ G.

Thay thế trình duyệt AST cũ bằng phân tích luồng dữ liệu (dataflow) trên đồ thị
luồng điều khiển (CFG) của G-IR. Vì G-IR đã hạ toàn bộ `if`/`while`/`for`/`loop`/
`match`/`break`/`continue` và nhân bản `defer` vào mọi nhánh thoát, pass này tự
động xử lý đúng toàn bộ cấu trúc điều khiển mà không cần lặp lại logic cú pháp.

Các lỗi phát hiện ở thời điểm biên dịch (gắn vào `checker.warnings`):
  1. use-after-free: giải tham chiếu (*p, p[i], p.f), cộng con trỏ, memcpy/vol_*,
     truyền vào lời gọi hàm, hoặc return con trỏ đã giải phóng (kể cả qua alias
     `let q = p; free(p); *q` hoặc sau khi `realloc(p, ...)` đã tiêu thụ `p`).
  2. double-free: gọi free()/g_free()/free_in() lần hai trên cùng vùng nhớ
     (kể cả qua alias, trong vòng lặp với con trỏ bất biến, hoặc đụng `defer free(p)`).
  3. rò rỉ bộ nhớ (memory leak): vùng nhớ cấp phát từ heap mặc định (`alloc`,
     `g_alloc`, `realloc`, `g_realloc`) chưa được giải phóng và chưa thoát ra
     ngoài hàm (`return`, gán vào trường struct/mảng/global, hoặc truyền cho hàm
     có khả năng giải phóng/lưu giữ) khi hàm kết thúc.
"""

from collections import deque
from dataclasses import dataclass

from . import ir as I
from .diag import Diagnostic, Span, Label


# Trạng thái vòng đời của một vùng nhớ (Region)
OWNED = "OWNED"            # cấp phát từ heap mặc định trong hàm này, đang sống
ALIVE = "ALIVE"            # con trỏ ngoài (tham số, arena, hàm khác), đang sống
ESCAPED = "ESCAPED"        # đã chuyển quyền sở hữu (return, gán vào struct/mảng/global, callee)
FREED = "FREED"            # chắc chắn đã giải phóng trên mọi đường tới đây
MAYBE_FREED = "MAYBE_FREED"  # đã giải phóng trên một số nhánh


@dataclass
class RegionInfo:
    rid: str
    var_hint: str
    line: int
    col: int
    is_heap: bool          # True nếu cấp phát từ heap mặc định (kiểm tra leak)
    in_loop: bool = False  # True nếu cấp phát nằm trong chu trình CFG
    free_line: int = 0     # vị trí gọi free()/realloc() đầu tiên (cho span phụ)
    free_col: int = 0


def _join_reg_state(s1, s2):
    if s1 is None:
        return s2
    if s2 is None:
        return s1
    if s1 == s2:
        return s1
    pair = {s1, s2}
    if FREED in pair or MAYBE_FREED in pair:
        return MAYBE_FREED
    if ESCAPED in pair:
        return ESCAPED
    if OWNED in pair:
        return OWNED
    return ALIVE


def _clone_state(st):
    slot_reg, temp_reg, reg_state = st
    return (
        {k: set(v) for k, v in slot_reg.items()},
        {k: set(v) for k, v in temp_reg.items()},
        dict(reg_state),
    )


def _join_states(states):
    if not states:
        return {}, {}, {}
    slot_reg = {}
    temp_reg = {}
    reg_state = {}
    for sr, tr, rs in states:
        for k, v in sr.items():
            if k not in slot_reg:
                slot_reg[k] = set(v)
            else:
                slot_reg[k] |= v
        for k, v in tr.items():
            if k not in temp_reg:
                temp_reg[k] = set(v)
            else:
                temp_reg[k] |= v
        for r, s in rs.items():
            reg_state[r] = _join_reg_state(reg_state.get(r), s)
    return slot_reg, temp_reg, reg_state


def _state_eq(a, b):
    return a[0] == b[0] and a[1] == b[1] and a[2] == b[2]


def _collect_escaping_callees(mod: I.Module) -> set:
    """Tóm tắt liên-hàm nhẹ (1 pass): hàm nào có thể giải phóng hoặc giữ lại
    con trỏ truyền vào (extern, có gọi free/realloc, có lưu tham số con trỏ vào
    vùng nhớ ngoài/struct/global, hoặc trả về con trỏ)?

    Hàm chỉ đọc/ghi phần tử tại chỗ (vd `tong(p, n)`) KHÔNG nằm trong tập này,
    nên truyền con trỏ heap vào chúng không làm tắt cảnh báo leak ở hàm gọi."""
    escaping = set()
    for fn in mod.funcs:
        if fn.is_extern or not fn.blocks:
            escaping.add(fn.name)
            continue
        allocas = set()
        for b in fn.blocks:
            for ins in b.instrs:
                if ins.op == "alloca" and ins.dst is not None:
                    allocas.add(ins.dst.name)
        may_escape = False
        for b in fn.blocks:
            for ins in b.instrs:
                if ins.op == "intrinsic":
                    nm = ins.extra.get("name", "")
                    if nm in ("free", "g_free", "realloc", "g_realloc"):
                        may_escape = True
                        break
                elif ins.op == "call":
                    callee = ins.extra.get("callee", "")
                    if not ins.extra.get("is_print") and callee != "g_print_raw":
                        # Nếu gọi hàm khác có truyền con trỏ -> bảo thủ coi có thể escape
                        for arg in ins.args:
                            if arg.type is not None and arg.type.kind in ("ptr", "slice"):
                                may_escape = True
                                break
                elif ins.op == "callptr":
                    may_escape = True
                    break
                elif ins.op == "store" and len(ins.args) >= 2:
                    dst, val = ins.args[0], ins.args[1]
                    if (dst.kind != "temp" or dst.name not in allocas):
                        if val.type is not None and val.type.kind in ("ptr", "slice"):
                            may_escape = True
                            break
            if may_escape:
                break
            if b.term is not None and b.term.op == "ret" and b.term.args:
                rv = b.term.args[0]
                if rv.type is not None and rv.type.kind in ("ptr", "slice"):
                    may_escape = True
                    break
        if may_escape:
            escaping.add(fn.name)
    return escaping


def _find_loop_blocks(fn: I.Func) -> set:
    """Tìm các block nằm trong ít nhất một chu trình (vòng lặp) của CFG."""
    bmap = {b.label: b for b in fn.blocks}
    succs = {}
    for b in fn.blocks:
        succs[b.label] = list(b.term.labels) if b.term is not None else []
    # Với mỗi block u, nếu u tới được chính nó qua >= 1 cạnh thì u thuộc chu trình.
    in_loop = set()
    for start in bmap:
        visited = set()
        q = deque(succs[start])
        while q:
            cur = q.popleft()
            if cur == start:
                in_loop.add(start)
                break
            if cur in visited or cur not in bmap:
                continue
            visited.add(cur)
            q.extend(succs[cur])
    return in_loop


def _find_modified_slots_in_loops(fn: I.Func, loop_blocks: set, allocas: dict) -> set:
    """Tập các slot `alloca` bị gán lại giá trị bên trong vòng lặp."""
    mod_slots = set()
    for b in fn.blocks:
        if b.label not in loop_blocks:
            continue
        for ins in b.instrs:
            if ins.op == "store" and ins.args:
                d = ins.args[0]
                if d.kind == "temp" and d.name in allocas:
                    mod_slots.add(d.name)
    return mod_slots


def check_function(fn: I.Func, escaping_callees: set, emit_warn):
    """Phân tích luồng dữ liệu trên CFG của một hàm G-IR."""
    if fn.is_extern or not fn.blocks:
        return

    bmap = {b.label: b for b in fn.blocks}
    entry_label = fn.blocks[0].label

    # 1. Thu thập các slot alloca (biến cục bộ) và tên người đọc được
    allocas = {}  # temp_name -> human_var_name
    for b in fn.blocks:
        for ins in b.instrs:
            if ins.op == "alloca" and ins.dst is not None:
                vname = ins.extra.get("name") or ins.dst.name
                allocas[ins.dst.name] = vname

    loop_blocks = _find_loop_blocks(fn)
    loop_mod_slots = _find_modified_slots_in_loops(fn, loop_blocks, allocas)

    # 2. Gán Region ID cố định cho từng điểm cấp phát và từng tham số con trỏ
    regions: dict[str, RegionInfo] = {}
    alloc_site_rid: dict[int, str] = {}

    param_names = {p.name for p in fn.params}
    for p in fn.params:
        if p.type is not None and p.type.kind in ("ptr", "str", "slice"):
            rid = f"param:{p.name}"
            regions[rid] = RegionInfo(rid=rid, var_hint=p.name, line=0, col=0, is_heap=False)

    site_idx = 0
    for b in fn.blocks:
        in_lp = b.label in loop_blocks
        for ins in b.instrs:
            if ins.op == "intrinsic" and ins.extra.get("name") in (
                "alloc", "g_alloc", "realloc", "g_realloc"
            ):
                site_idx += 1
                nm = ins.extra.get("name")
                with_alloc = bool(ins.extra.get("with_alloc"))
                is_heap = (not with_alloc) and nm in ("alloc", "g_alloc", "realloc", "g_realloc")
                rid = f"alloc#{site_idx}"
                alloc_site_rid[id(ins)] = rid
                regions[rid] = RegionInfo(
                    rid=rid, var_hint="", line=ins.line, col=ins.col,
                    is_heap=is_heap, in_loop=in_lp,
                )

    # Map ngược: temp vừa load từ slot nào (để thông điệp báo đúng tên biến G)
    def _build_initial_state():
        sr = {}
        tr = {}
        rs = {}
        for p in fn.params:
            rid = f"param:{p.name}"
            if rid in regions:
                tr[p.name] = {rid}
                rs[rid] = ALIVE
        return sr, tr, rs

    def _val_regs(v: I.Value, tr: dict) -> set:
        if v is None:
            return set()
        if v.kind == "temp":
            return set(tr.get(v.name, ()))
        return set()

    def _mark_escaped(regs: set, rs: dict):
        for r in regs:
            cur = rs.get(r)
            if cur in (OWNED, ALIVE):
                rs[r] = ESCAPED

    def _region_label(r: str, hint: str = "") -> str:
        if hint:
            return f"'{hint}'"
        info = regions.get(r)
        if info and info.var_hint:
            return f"'{info.var_hint}'"
        return "vùng nhớ"

    # Tìm tên biến gần nhất gắn với một temp trong block
    def _step_block(b: I.Block, state, report: bool, reported: set):
        sr, tr, rs = _clone_state(state)
        temp_hint = {}  # temp_name -> human var name
        for p in fn.params:
            temp_hint[p.name] = p.name

        def warn_once(key, msg, line, col, code="", labels=(), notes=()):
            if not report:
                return
            if key in reported:
                return
            reported.add(key)
            emit_warn(msg, line, col, fn.src_file, code=code, labels=labels, notes=notes)

        def check_uaf(val: I.Value, action_desc: str, line: int, col: int):
            if not report or val is None or val.kind != "temp":
                return
            regs = tr.get(val.name, ())
            hint = temp_hint.get(val.name, "")
            for r in regs:
                st = rs.get(r)
                info = regions.get(r)
                sec = []
                if info is not None and info.free_line > 0:
                    sec.append(Label(
                        Span(fn.src_file or "", info.free_line, info.free_col),
                        "đã giải phóng tại đây",
                    ))
                if st == FREED:
                    lbl = _region_label(r, hint)
                    warn_once(
                        ("uaf", line, col, r),
                        f"use-after-free: {action_desc} {lbl} sau khi đã giải phóng",
                        line, col, code="W0201", labels=sec,
                    )
                elif st == MAYBE_FREED:
                    # Bỏ qua nếu là vùng nhớ cấp phát trong vòng lặp đã escape (vd linked list)
                    if info and info.in_loop:
                        continue
                    lbl = _region_label(r, hint)
                    warn_once(
                        ("uaf", line, col, r),
                        f"có thể use-after-free: {action_desc} {lbl} (đã giải phóng trên một nhánh trước đó)",
                        line, col, code="W0204", labels=sec,
                    )

        def do_free(ptr_val: I.Value, cname: str, ins: I.Instr):
            regs = _val_regs(ptr_val, tr)
            hint = temp_hint.get(ptr_val.name, "") if ptr_val and ptr_val.kind == "temp" else ""
            src_slot = temp_hint.get(f"__slot:{ptr_val.name}") if ptr_val and ptr_val.kind == "temp" else None
            # Nếu con trỏ chưa gắn region nhưng đọc trực tiếp từ biến cục bộ
            # (vd trả về từ format()/hàm ngoài), gắn region ký hiệu theo slot.
            # Bỏ qua phần tử mảng/trường struct (src_slot is None) để tránh
            # gộp nhầm các phần tử khác nhau trong vòng lặp (vd free(nodes[i])).
            if not regs and src_slot is not None:
                rid = f"ext:{src_slot}"
                if rid not in regions:
                    regions[rid] = RegionInfo(
                        rid=rid, var_hint=hint, line=ins.line, col=ins.col, is_heap=False
                    )
                regs = {rid}
                tr[ptr_val.name] = set(regs)
                sr[src_slot] = set(regs)
            for r in regs:
                st = rs.get(r)
                info = regions.get(r)
                sec = []
                if info is not None and info.free_line > 0 and (info.free_line, info.free_col) != (ins.line, ins.col):
                    sec.append(Label(
                        Span(fn.src_file or "", info.free_line, info.free_col),
                        "đã giải phóng trước đó tại đây",
                    ))
                if st == FREED:
                    lbl = _region_label(r, hint)
                    warn_once(
                        ("dfree", ins.line, ins.col, r),
                        f"double-free: gọi {cname}() lần hai trên {lbl}",
                        ins.line, ins.col, code="W0202", labels=sec,
                    )
                elif st == MAYBE_FREED:
                    # Tránh báo nhầm khi duyệt và free danh sách liên kết trong vòng lặp
                    src_slot = temp_hint.get(f"__slot:{ptr_val.name}") if ptr_val and ptr_val.kind == "temp" else None
                    if not (info and info.in_loop and src_slot in loop_mod_slots):
                        lbl = _region_label(r, hint)
                        warn_once(
                            ("dfree", ins.line, ins.col, r),
                            f"có thể double-free: gọi {cname}() trên {lbl} (đã giải phóng trên một nhánh trước đó)",
                            ins.line, ins.col, code="W0204", labels=sec,
                        )
                if info is not None and info.free_line == 0:
                    info.free_line, info.free_col = ins.line, ins.col
                rs[r] = FREED

        for ins in b.instrs:
            op = ins.op
            dst_name = ins.dst.name if ins.dst is not None else None

            if op == "alloca":
                if dst_name is not None:
                    sr.setdefault(dst_name, set())
                continue

            if op == "load":
                ptr = ins.args[0]
                if ptr.kind == "temp" and ptr.name in allocas:
                    # Đọc biến cục bộ
                    vname = allocas[ptr.name]
                    if dst_name is not None:
                        tr[dst_name] = set(sr.get(ptr.name, ()))
                        temp_hint[dst_name] = vname
                        temp_hint[f"__slot:{dst_name}"] = ptr.name
                else:
                    # Giải tham chiếu con trỏ (*p)
                    check_uaf(ptr, "giải tham chiếu con trỏ", ins.line, ins.col)
                    if dst_name is not None:
                        tr[dst_name] = set()
                continue

            if op == "store":
                dst, val = ins.args[0], ins.args[1]
                vregs = _val_regs(val, tr)
                if dst.kind == "temp" and dst.name in allocas:
                    # Gán vào biến cục bộ: cập nhật alias + reset region ký hiệu cũ nếu bị ghi đè
                    vname = allocas[dst.name]
                    ext_rid = f"ext:{dst.name}"
                    if ext_rid in rs and ext_rid not in vregs:
                        rs[ext_rid] = ALIVE
                    sr[dst.name] = set(vregs)
                    for r in vregs:
                        info = regions.get(r)
                        if info is not None and not info.var_hint and not vname.startswith("__"):
                            info.var_hint = vname
                else:
                    # Ghi qua con trỏ (*p = v, p[i] = v, p.f = v, @global = v)
                    check_uaf(dst, "ghi qua con trỏ", ins.line, ins.col)
                    check_uaf(val, "lưu con trỏ", ins.line, ins.col)
                    # Con trỏ được lưu vào struct/mảng/global -> thoát khỏi hàm
                    _mark_escaped(vregs, rs)
                continue

            if op in ("elemaddr", "fieldaddr", "ptradd"):
                base = ins.args[0]
                if base.kind == "temp" and base.name in allocas:
                    # Địa chỉ trường/phần tử của biến stack -> không phải heap region
                    if dst_name is not None:
                        tr[dst_name] = set()
                else:
                    desc = {
                        "elemaddr": "truy cập phần tử qua con trỏ",
                        "fieldaddr": "truy cập trường qua con trỏ",
                        "ptradd": "tính toán địa chỉ trên con trỏ",
                    }[op]
                    check_uaf(base, desc, ins.line, ins.col)
                    if dst_name is not None:
                        tr[dst_name] = _val_regs(base, tr)
                        if base.kind == "temp" and base.name in temp_hint:
                            temp_hint[dst_name] = temp_hint[base.name]
                continue

            if op in ("cast", "bitcast"):
                src = ins.args[0]
                if dst_name is not None:
                    tr[dst_name] = _val_regs(src, tr)
                    if src.kind == "temp" and src.name in temp_hint:
                        temp_hint[dst_name] = temp_hint[src.name]
                continue

            if op == "select":
                if dst_name is not None:
                    tr[dst_name] = _val_regs(ins.args[1], tr) | _val_regs(ins.args[2], tr)
                continue

            if op == "memcpy":
                check_uaf(ins.args[0], "sao chép vào con trỏ", ins.line, ins.col)
                check_uaf(ins.args[1], "sao chép từ con trỏ", ins.line, ins.col)
                continue

            if op == "intrinsic":
                nm = ins.extra.get("name", "")
                if nm in ("alloc", "g_alloc"):
                    rid = alloc_site_rid[id(ins)]
                    info = regions[rid]
                    rs[rid] = OWNED if info.is_heap else ALIVE
                    if dst_name is not None:
                        tr[dst_name] = {rid}
                    continue
                if nm in ("realloc", "g_realloc"):
                    with_alloc = bool(ins.extra.get("with_alloc"))
                    old_ptr = ins.args[1] if with_alloc else ins.args[0]
                    check_uaf(old_ptr, "gọi realloc() trên con trỏ", ins.line, ins.col)
                    # realloc tiêu thụ vùng nhớ cũ (không báo leak cho vùng cũ,
                    # và mọi truy cập sau đó qua con trỏ cũ bị coi là UAF)
                    for r in _val_regs(old_ptr, tr):
                        rinfo = regions.get(r)
                        if rinfo is not None and rinfo.free_line == 0:
                            rinfo.free_line, rinfo.free_col = ins.line, ins.col
                        rs[r] = FREED
                    rid = alloc_site_rid[id(ins)]
                    info = regions[rid]
                    rs[rid] = OWNED if info.is_heap else ALIVE
                    if dst_name is not None:
                        tr[dst_name] = {rid}
                    continue
                if nm in ("free", "g_free"):
                    with_alloc = bool(ins.extra.get("with_alloc"))
                    ptr_arg = ins.args[1] if with_alloc else ins.args[0]
                    cname = "free_in" if with_alloc else nm
                    do_free(ptr_arg, cname, ins)
                    continue
                if nm in ("memcpy", "memmove", "memset", "memcmp",
                          "vol_read", "vol_write", "makeslice"):
                    for a in ins.args:
                        check_uaf(a, f"truyền con trỏ vào {nm}()", ins.line, ins.col)
                    if nm == "makeslice" and dst_name is not None and ins.args:
                        tr[dst_name] = _val_regs(ins.args[0], tr)
                    continue
                if nm == "slice_ptr" and dst_name is not None and ins.args:
                    tr[dst_name] = _val_regs(ins.args[0], tr)
                    continue
                continue

            if op in ("call", "callptr"):
                callee = ins.extra.get("callee", "") if op == "call" else ""
                if callee == "free" and ins.args:
                    do_free(ins.args[0], "free", ins)
                    continue
                is_print = bool(ins.extra.get("is_print")) or callee == "g_print_raw"
                arg_list = ins.args[1:] if op == "callptr" else ins.args
                for a in arg_list:
                    check_uaf(a, "truyền con trỏ vào lời gọi hàm", ins.line, ins.col)
                    if not is_print and (op == "callptr" or callee in escaping_callees):
                        _mark_escaped(_val_regs(a, tr), rs)
                if dst_name is not None:
                    tr[dst_name] = set()
                continue

        # Terminator
        term = b.term
        if term is not None and term.op == "ret":
            if term.args:
                rv = term.args[0]
                check_uaf(rv, "trả về con trỏ", term.line or (b.instrs[-1].line if b.instrs else 0),
                          term.col)
                _mark_escaped(_val_regs(rv, tr), rs)
            # Kiểm tra rò rỉ bộ nhớ (heap region vẫn còn OWNED khi hàm kết thúc)
            if report:
                for r, st in rs.items():
                    if st == OWNED:
                        info = regions.get(r)
                        if info is not None and info.is_heap:
                            lbl = f"'{info.var_hint}'" if info.var_hint else "vùng nhớ"
                            ret_line = term.line or (b.instrs[-1].line if b.instrs else 0)
                            ret_col = term.col or (b.instrs[-1].col if b.instrs else 0)
                            sec = ([Label(Span(fn.src_file or "", ret_line, ret_col),
                                          "thoát hàm tại đây mà chưa giải phóng")]
                                   if ret_line > 0 else [])
                            warn_once(
                                ("leak", info.line, info.col, r),
                                f"rò rỉ bộ nhớ: {lbl} được cấp phát nhưng không được giải phóng trước khi thoát hàm",
                                info.line, info.col, code="W0203", labels=sec,
                                notes=[f"thêm 'free({info.var_hint})' hoặc 'defer free({info.var_hint})'"
                                       if info.var_hint else "thêm lời gọi free() hoặc defer free()"],
                            )

        return sr, tr, rs

    # 3. Phase 1: Worklist đạt điểm bất động (fixed-point) trên CFG
    preds = {b.label: [] for b in fn.blocks}
    for b in fn.blocks:
        if b.term is not None:
            for lbl in b.term.labels:
                if lbl in preds:
                    preds[lbl].append(b.label)

    in_states = {entry_label: _build_initial_state()}
    out_states = {}
    work = deque([entry_label])
    in_work = {entry_label}
    max_iters = max(64, len(fn.blocks) * 16)
    iters = 0

    while work and iters < max_iters:
        iters += 1
        lbl = work.popleft()
        in_work.discard(lbl)
        b = bmap[lbl]

        if lbl == entry_label:
            p_outs = [out_states[p] for p in preds[lbl] if p in out_states]
            st_in = _join_states([_build_initial_state()] + p_outs) if p_outs else _build_initial_state()
        else:
            p_outs = [out_states[p] for p in preds[lbl] if p in out_states]
            if not p_outs:
                continue
            st_in = _join_states(p_outs)

        in_states[lbl] = st_in
        st_out = _step_block(b, st_in, report=False, reported=set())

        if lbl not in out_states or not _state_eq(out_states[lbl], st_out):
            out_states[lbl] = st_out
            if b.term is not None:
                for nxt in b.term.labels:
                    if nxt in bmap and nxt not in in_work:
                        work.append(nxt)
                        in_work.add(nxt)

    # 4. Phase 2: Duyệt báo cáo đúng một lần trên mỗi block đạt được
    reported = set()
    for b in fn.blocks:
        if b.label not in in_states:
            continue
        _step_block(b, in_states[b.label], report=True, reported=reported)


def check_module(mod: I.Module, checker):
    """Chạy phân tích an toàn bộ nhớ trên toàn bộ module G-IR, gắn cảnh báo vào `checker`."""
    escaping_callees = _collect_escaping_callees(mod)

    def emit_warn(msg, line, col, src_file, code="", labels=(), notes=()):
        sf = src_file or checker.cur_src_file or ""
        d = Diagnostic(
            message=msg,
            primary=Span(sf, line, col),
            phase="kiểu/ngữ nghĩa",
            severity="warning",
            code=code,
            labels=list(labels),
            notes=list(notes),
        )
        if hasattr(checker, "warn_diag"):
            checker.warn_diag(d)
        else:
            checker.warnings.append(d)

    for fn in mod.funcs:
        check_function(fn, escaping_callees, emit_warn)
