"""
Bộ kiểm thử đơn vị cho pass phân tích an toàn bộ nhớ trên G-IR CFG (compiler/memcheck.py).

Chạy: python3 -m unittest tests/test_memcheck.py -v
"""

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from compiler.driver import _run_checker
from compiler.irgen import IRGen
from compiler import memcheck


def analyze(src: str):
    """Biên dịch đoạn mã G sang G-IR, chạy memcheck và trả về danh sách thông điệp cảnh báo."""
    with tempfile.NamedTemporaryFile("w", suffix=".g", delete=False, encoding="utf-8") as f:
        f.write(src)
        path = f.name
    try:
        prog, ck, _, _, _ = _run_checker(path)
        mod = IRGen(prog, module_name=os.path.basename(path),
                    enum_values=ck.enums, target=ck.target).generate()
        ck.warnings.clear()
        memcheck.check_module(mod, ck)
        return [w.message if hasattr(w, 'message') else w[0] for w in ck.warnings]
    finally:
        if os.path.exists(path):
            os.unlink(path)


class TestIRMemcheck(unittest.TestCase):
    # ---- 1. Use-after-free ----
    def test_uaf_deref_and_index(self):
        warns = analyze("""
fn main() -> int {
    let p = alloc(int, 4)
    free(p)
    let x = p[0]
    return x
}
""")
        self.assertTrue(any("use-after-free" in w for w in warns), warns)

    def test_uaf_via_alias(self):
        warns = analyze("""
fn main() -> int {
    let p = alloc(int, 4)
    let q = p
    free(p)
    let x = q[0]
    return x
}
""")
        self.assertTrue(any("use-after-free" in w for w in warns), warns)

    def test_uaf_after_realloc_old_ptr(self):
        warns = analyze("""
fn main() -> int {
    let p = alloc(int, 4)
    let q = realloc(p, int, 8)
    let x = p[0]
    free(q)
    return x
}
""")
        self.assertTrue(any("use-after-free" in w for w in warns), warns)

    def test_uaf_return_freed(self):
        warns = analyze("""
fn bad() -> *int {
    let p = alloc(int, 4)
    free(p)
    return p
}
fn main() -> int { return 0 }
""")
        self.assertTrue(any("use-after-free" in w for w in warns), warns)

    def test_uaf_field_access(self):
        warns = analyze("""
struct Pair { a: int, b: int }
fn main() -> int {
    let p = alloc(Pair, 1)
    p.a = 7
    free(p)
    return p.a
}
""")
        self.assertTrue(any("use-after-free" in w for w in warns), warns)

    # ---- 2. Double-free ----
    def test_double_free_direct(self):
        warns = analyze("""
fn main() -> int {
    let p = alloc(int, 4)
    free(p)
    free(p)
    return 0
}
""")
        self.assertTrue(any("double-free" in w for w in warns), warns)

    def test_double_free_alias(self):
        warns = analyze("""
fn main() -> int {
    let p = alloc(int, 4)
    let q = p
    free(p)
    free(q)
    return 0
}
""")
        self.assertTrue(any("double-free" in w for w in warns), warns)

    def test_double_free_with_defer(self):
        warns = analyze("""
fn main() -> int {
    let p = alloc(int, 4)
    defer free(p)
    free(p)
    return 0
}
""")
        self.assertTrue(any("double-free" in w for w in warns), warns)

    def test_double_free_in_loop_invariant_ptr(self):
        warns = analyze("""
fn main() -> int {
    let p = alloc(int, 4)
    for i in 0..3 {
        free(p)
    }
    return 0
}
""")
        self.assertTrue(any("double-free" in w for w in warns), warns)

    def test_conditional_branch_maybe_uaf_and_dfree(self):
        warns = analyze("""
fn f(c: bool) -> int {
    let p = alloc(int, 4)
    if c { free(p) }
    let x = p[0]
    free(p)
    return x
}
fn main() -> int { return f(false) }
""")
        self.assertTrue(any("có thể use-after-free" in w for w in warns), warns)
        self.assertTrue(any("có thể double-free" in w for w in warns), warns)

    # ---- 3. Rò rỉ bộ nhớ (Leak) ----
    def test_leak_simple(self):
        warns = analyze("""
fn main() -> int {
    let p = alloc(int, 4)
    p[0] = 42
    return p[0]
}
""")
        self.assertTrue(any("rò rỉ bộ nhớ" in w for w in warns), warns)

    def test_leak_on_early_return(self):
        warns = analyze("""
fn f(c: bool) -> int {
    let p = alloc(int, 4)
    if c { return 1 }
    free(p)
    return 0
}
fn main() -> int { return f(false) }
""")
        self.assertTrue(any("rò rỉ bộ nhớ" in w for w in warns), warns)

    def test_leak_after_borrowing_callee(self):
        warns = analyze("""
fn read_first(p: *int) -> int { return p[0] }
fn main() -> int {
    let p = alloc(int, 4)
    p[0] = 9
    return read_first(p)
}
""")
        self.assertTrue(any("rò rỉ bộ nhớ" in w for w in warns), warns)

    # ---- 4. Các trường hợp SẠCH (0 cảnh báo) ----
    def test_clean_defer_multi_return(self):
        warns = analyze("""
fn f(c: bool) -> int {
    let p = alloc(int, 4)
    defer free(p)
    if c { return 1 }
    return 2
}
fn main() -> int { return f(true) }
""")
        self.assertEqual(warns, [])

    def test_clean_reassign_after_free(self):
        warns = analyze("""
fn main() -> int {
    let mut p = alloc(int, 4)
    free(p)
    p = alloc(int, 4)
    p[0] = 5
    let x = p[0]
    free(p)
    return x
}
""")
        self.assertEqual(warns, [])

    def test_clean_factory_return_escapes(self):
        warns = analyze("""
fn make_buf() -> *int {
    let p = alloc(int, 4)
    p[0] = 1
    return p
}
fn main() -> int {
    let b = make_buf()
    let x = b[0]
    free(b)
    return x
}
""")
        self.assertEqual(warns, [])

    def test_clean_alloc_free_inside_loop(self):
        warns = analyze("""
fn main() -> int {
    let mut s = 0
    for i in 0..4 {
        let p = alloc(int, 2)
        p[0] = i
        s = s + p[0]
        free(p)
    }
    return s
}
""")
        self.assertEqual(warns, [])

    def test_clean_realloc_transfer(self):
        warns = analyze("""
fn main() -> int {
    let p = alloc(int, 4)
    let q = realloc(p, int, 8)
    q[7] = 10
    let x = q[7]
    free(q)
    return x
}
""")
        self.assertEqual(warns, [])

    def test_clean_ownership_transfer_to_callee(self):
        warns = analyze("""
fn destroy(p: *int) { free(p) }
fn main() -> int {
    let p = alloc(int, 4)
    p[0] = 3
    let x = p[0]
    destroy(p)
    return x
}
""")
        self.assertEqual(warns, [])

    def test_clean_arena_allocator_no_leak(self):
        warns = analyze("""
fn main() -> int {
    let mut raw: [64]u8
    let a = arena_allocator(raw[0..64])
    let p = alloc_in(a, int, 4)
    p[0] = 11
    return p[0]
}
""")
        self.assertEqual(warns, [])


if __name__ == "__main__":
    unittest.main()
