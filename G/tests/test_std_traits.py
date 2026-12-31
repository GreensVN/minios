"""Kiểm thử bộ traits chuẩn tĩnh G v0.37.0 Chặng 2: Eq, Ord, Copy, Drop + defer LIFO."""

import os
import subprocess
import sys
import tempfile
import unittest

G_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if G_DIR not in sys.path:
    sys.path.insert(0, G_DIR)

from compiler.checker import Checker, CheckError, CheckErrors
from compiler import driver, iropt, irverify
from compiler.lexer import Lexer
from compiler.parser import Parser

GC = [sys.executable, os.path.join(G_DIR, "gc")]


def _check_src(src: str):
    prog = Parser(Lexer(src).tokenize()).parse()
    chk = Checker(prog)
    chk.check()
    return prog, chk


class TestStdTraits(unittest.TestCase):
    def test_copy_and_drop_conflict_rejected(self):
        src = """
struct Res { id: int }
impl Copy for Res {}
impl Drop for Res {
    fn drop(self) { let _ = self.id }
}
fn main() -> int { return 0 }
"""
        with self.assertRaises((CheckError, CheckErrors)) as cm:
            _check_src(src)
        self.assertIn("không thể vừa cài 'Copy' vừa cài 'Drop'", str(cm.exception))

    def test_copy_with_drop_field_rejected(self):
        src = """
struct Guard { id: int }
impl Drop for Guard {
    fn drop(self) { let _ = self.id }
}
struct Wrap { g: Guard }
impl Copy for Wrap {}
fn main() -> int { return 0 }
"""
        with self.assertRaises((CheckError, CheckErrors)) as cm:
            _check_src(src)
        self.assertIn("không thoả 'Copy'", str(cm.exception))

    def test_copy_with_method_rejected(self):
        src = """
struct Pt { x: int }
impl Copy for Pt {
    fn f(self) { let _ = self.x }
}
fn main() -> int { return 0 }
"""
        with self.assertRaises((CheckError, CheckErrors)) as cm:
            _check_src(src)
        self.assertIn("marker trait 'Copy' không có method", str(cm.exception))

    def test_copy_bound_rejects_non_copy_and_drop(self):
        src_plain = """
struct NoCopy { x: int }
fn dup<T: Copy>(v: T) -> T { return v }
fn main() -> int {
    let _ = dup(NoCopy { x: 1 })
    return 0
}
"""
        with self.assertRaises((CheckError, CheckErrors)) as cm1:
            _check_src(src_plain)
        self.assertIn("không thoả ràng buộc 'T: Copy'", str(cm1.exception))

        src_drop = """
struct Guard { x: int }
impl Drop for Guard { fn drop(self) { let _ = self.x } }
fn dup<T: Copy>(v: T) -> T { return v }
fn main() -> int {
    let g = Guard { x: 1 }
    let _ = dup(g)
    return 0
}
"""
        with self.assertRaises((CheckError, CheckErrors)) as cm2:
            _check_src(src_drop)
        self.assertIn("không thoả ràng buộc 'T: Copy'", str(cm2.exception))

    def test_bad_signatures_rejected(self):
        cases = [
            ("struct S { x: int }\nimpl Drop for S { fn drop(self) -> int { return 0 } }\nfn main() -> int { return 0 }", "Drop"),
            ("struct S { x: int }\nimpl Ord for S { fn cmp(self, o: Self) -> bool { return true } }\nfn main() -> int { return 0 }", "Ord"),
            ("struct S { x: int }\nimpl Eq for S { fn eq(self, o: Self) -> int { return 1 } }\nfn main() -> int { return 0 }", "Eq"),
        ]
        for src, tr in cases:
            with self.subTest(trait=tr):
                with self.assertRaises((CheckError, CheckErrors)) as cm:
                    _check_src(src)
                self.assertIn(tr, str(cm.exception))

    def test_user_can_override_builtin_trait_name(self):
        src = """
trait Eq { fn same(self, o: Self) -> bool }
struct S { x: int }
impl Eq for S { fn same(self, o: Self) -> bool { return self.x == o.x } }
fn main() -> int { return 0 }
"""
        _check_src(src)

    def test_ir_verify_and_iropt_std_traits(self):
        case = os.path.join(os.path.dirname(__file__), "cases", "std_traits.g")
        mod, _ = driver.build_ir(case, optimize=False)
        self.assertEqual(irverify.verify(mod), [])
        iropt.optimize(mod)
        self.assertEqual(irverify.verify(mod), [])

    def test_freestanding_x86_32_std_traits(self):
        src = """
struct Tick { v: u32 }
impl Eq for Tick { fn eq(self, other: Self) -> bool { return self.v == other.v } }
impl Ord for Tick { fn cmp(self, other: Self) -> int { return (self.v as int) - (other.v as int) } }
impl Copy for Tick {}

let mut lock_cnt: u32 = 0
struct IrqGuard { delta: u32 }
impl Drop for IrqGuard {
    fn drop(self) { lock_cnt += self.delta }
}

pub fn kernel_trait_check(a: u32, b: u32) -> u32 {
    let g = IrqGuard { delta: 1 }
    let t1 = Tick { v: a }
    let t2 = Tick { v: b }
    let _ = g.delta
    if t1 < t2 && t1 != t2 {
        return lock_cnt + 10
    }
    return lock_cnt
}
"""
        with tempfile.TemporaryDirectory() as td:
            gfile = os.path.join(td, "kern_traits.g")
            ofile = os.path.join(td, "kern_traits.o")
            with open(gfile, "w", encoding="utf-8") as f:
                f.write(src)
            r = subprocess.run(
                GC + [gfile, "-c", "-o", ofile, "--freestanding", "--target", "x86_32-none"],
                capture_output=True, text=True,
            )
            self.assertEqual(r.returncode, 0, msg=r.stdout + r.stderr)
            self.assertTrue(os.path.isfile(ofile))
            with open(ofile, "rb") as f:
                hdr = f.read(20)
            # ELF32 magic + class=1 (32-bit) + e_machine=3 (EM_386)
            self.assertEqual(hdr[:4], b"\x7fELF")
            self.assertEqual(hdr[4], 1)
            self.assertEqual(int.from_bytes(hdr[18:20], "little"), 3)



    def test_core_algo_sort_slice_rejects_non_ord(self):
        src = """
import "core/algo"
struct Opaque { id: int }
fn main() -> int {
    let mut xs: [2]Opaque = [Opaque { id: 2 }, Opaque { id: 1 }]
    sort_slice(xs)
    return 0
}
"""
        with tempfile.TemporaryDirectory() as td:
            gfile = os.path.join(td, "bad_sort.g")
            with open(gfile, "w", encoding="utf-8") as f:
                f.write(src)
            r = subprocess.run(
                GC + [gfile, "--check"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("T: Ord", r.stdout + r.stderr)

    def test_freestanding_x86_32_core_algo_generic(self):
        src = """
import "core/algo"
struct Prio { lvl: u32 }
impl Eq for Prio { fn eq(self, other: Self) -> bool { return self.lvl == other.lvl } }
impl Ord for Prio { fn cmp(self, other: Self) -> int { return (self.lvl as int) - (other.lvl as int) } }

pub fn kernel_sort_and_find(a: u32, b: u32, c: u32) -> int {
    let mut arr: [3]Prio = [Prio { lvl: a }, Prio { lvl: b }, Prio { lvl: c }]
    sort_slice(arr)
    let lo = ord_min(arr[0], arr[2])
    let hi = ord_max(arr[0], arr[2])
    let mid = ord_clamp(Prio { lvl: b }, lo, hi)
    return slice_binary_search(arr, mid)
}
"""
        with tempfile.TemporaryDirectory() as td:
            gfile = os.path.join(td, "kern_algo.g")
            ofile = os.path.join(td, "kern_algo.o")
            with open(gfile, "w", encoding="utf-8") as f:
                f.write(src)
            r = subprocess.run(
                GC + [gfile, "-c", "-o", ofile, "--freestanding", "--target", "x86_32-none"],
                capture_output=True, text=True,
            )
            self.assertEqual(r.returncode, 0, msg=r.stdout + r.stderr)
            self.assertTrue(os.path.isfile(ofile))
            with open(ofile, "rb") as f:
                hdr = f.read(20)
            self.assertEqual(hdr[:4], b"\x7fELF")
            self.assertEqual(hdr[4], 1)
            self.assertEqual(int.from_bytes(hdr[18:20], "little"), 3)


if __name__ == "__main__":
    unittest.main()
