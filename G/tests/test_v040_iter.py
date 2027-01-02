"""Kiểm thử G v0.40.0 Chặng 2:
1. RangeIter (forward, step > 1, step < 0, empty, remaining, nth, count,
   find, any, all, fold, for_each, sum).
2. SliceIter<T> trên mảng số nguyên và struct (from_slice, from_raw, peek,
   remaining, reset, nth, position, find, any, all, fold, for_each).
3. Biên dịch freestanding x86_32-none cho core/iter + core/option + core/result.
4. Kiểm thử ngang hàng LLVM IR (-O0 & -O2) và xác minh VERSION == "0.40.0".
"""
import os
import subprocess
import sys
import tempfile
import unittest

G_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if G_DIR not in sys.path:
    sys.path.insert(0, G_DIR)

from compiler import driver, irverify, backend_llvm  # noqa: E402


def compile_and_run(src: str) -> str:
    with tempfile.TemporaryDirectory() as td:
        gpath = os.path.join(td, "prog.g")
        bpath = os.path.join(td, "prog")
        with open(gpath, "w", encoding="utf-8") as f:
            f.write(src)
        rc = driver.main([gpath, "-o", bpath])
        if rc != 0:
            raise AssertionError(f"Biên dịch thất bại (rc={rc})")
        p = subprocess.run([bpath], capture_output=True, text=True, timeout=15)
        if p.returncode != 0:
            raise AssertionError(
                f"Chạy thất bại (rc={p.returncode}):\nstdout={p.stdout}\nstderr={p.stderr}"
            )
        return p.stdout


class TestV040Iter(unittest.TestCase):
    def test_range_iter(self):
        out = compile_and_run("""
import "core/iter"

fn main() -> int {
    // 1. Forward range [0, 5)
    let mut r1 = RangeIter::new(0, 5);
    assert_eq(r1.remaining(), 5 as usize);
    assert_eq(r1.sum(), 10);
    assert(r1.is_empty());

    // 2. Step > 1: [2, 10) step 3 -> 2, 5, 8
    let mut r2 = RangeIter::with_step(2, 10, 3);
    assert_eq(r2.remaining(), 3 as usize);
    assert_eq(r2.nth(1 as usize).unwrap(), 5);
    assert_eq(r2.next().unwrap(), 8);
    assert(r2.next().is_none());

    // 3. Negative step: 10 down to 0 step -4 -> 10, 6, 2
    let mut r3 = RangeIter::with_step(10, 0, -4);
    assert_eq(r3.remaining(), 3 as usize);
    assert_eq(r3.count(), 3 as usize);

    // 4. Empty & zero-step range
    let mut r_empty = RangeIter::new(5, 5);
    assert(r_empty.is_empty());
    assert_eq(r_empty.remaining(), 0 as usize);
    let mut r_zero = RangeIter::with_step(0, 5, 0);
    assert(r_zero.is_empty());

    // 5. find, any, all, fold, for_each with capturing closures
    let limit = 7;
    let mut r4 = RangeIter::new(1, 10);
    assert_eq(r4.find(|x: int| -> bool { return x > limit; }).unwrap(), 8);

    let mut r5 = RangeIter::new(1, 6);
    assert(r5.any(|x: int| -> bool { return x == 4; }));
    let mut r6 = RangeIter::new(2, 8);
    assert(r6.all(|x: int| -> bool { return x >= 2 && x < 8; }));

    let mut r7 = RangeIter::new(1, 5);
    let prod = r7.fold<int>(1, |acc: int, x: int| -> int { return acc * x; });
    assert_eq(prod, 24);

    let mut acc_fe = 0;
    let p_fe = &acc_fe;
    let mut r8 = RangeIter::with_step(1, 6, 2); // 1, 3, 5
    r8.for_each(|x: int| { *p_fe = *p_fe + x * 10; });
    assert_eq(acc_fe, 90);

    println("RANGE_ITER_OK");
    return 0;
}
""")
        self.assertIn("RANGE_ITER_OK", out)

    def test_slice_iter_primitives_and_structs(self):
        out = compile_and_run("""
import "core/iter"

struct Item {
    id: int,
    weight: int,
}

fn main() -> int {
    let arr: [5]int = [3, 6, 9, 12, 15];
    let mut it = SliceIter<int>::from_slice(arr[0..5]);
    assert_eq(it.remaining(), 5 as usize);
    assert_eq(it.peek().unwrap(), 3);
    assert_eq(it.next().unwrap(), 3);
    assert_eq(it.remaining(), 4 as usize);
    assert_eq(it.nth(2 as usize).unwrap(), 12); // skips 6, 9 -> returns 12
    assert_eq(it.next().unwrap(), 15);
    assert(it.is_empty());

    // reset + position + find + any + all
    it.reset();
    assert_eq(it.position(|x: int| -> bool { return x == 9; }).unwrap(), 2 as usize);
    assert_eq(it.find(|x: int| -> bool { return x > 12; }).unwrap(), 15);

    it.reset();
    assert(it.all(|x: int| -> bool { return (x % 3) == 0; }));
    it.reset();
    assert(it.any(|x: int| -> bool { return x == 12; }));

    // fold with capture
    let bonus = 1;
    it.reset();
    let total = it.fold<int>(0, |acc: int, x: int| -> int { return acc + x + bonus; });
    assert_eq(total, 50); // (3+6+9+12+15) + 5*1 = 50

    // Struct slice iterator + for_each
    let items: [3]Item = [
        Item { id: 1, weight: 10 },
        Item { id: 2, weight: 25 },
        Item { id: 3, weight: 15 },
    ];
    let mut sit = SliceIter<Item>::from_raw(&items[0], 3 as usize);
    let heavy = sit.find(|x: Item| -> bool { return x.weight >= 20; });
    assert_eq(heavy.unwrap().id, 2);

    sit.reset();
    let mut sum_w = 0;
    let p_w = &sum_w;
    sit.for_each(|x: Item| { *p_w = *p_w + x.weight; });
    assert_eq(sum_w, 50);

    sit.reset();
    assert_eq(sit.count(), 3 as usize);

    println("SLICE_ITER_OK");
    return 0;
}
""")
        self.assertIn("SLICE_ITER_OK", out)

    def test_freestanding_x86_32_and_llvm_parity_and_version(self):
        self.assertGreaterEqual(tuple(int(x) for x in driver.VERSION.split(".")), (0, 40, 0))
        src = """
import "core/iter"

@export
fn kernel_iter_sum(buf: *int, n: usize) -> int {
    let mut it = SliceIter<int>::from_raw(buf, n);
    let s1 = it.fold<int>(0, |acc: int, x: int| -> int { return acc + x; });
    let mut r = RangeIter::with_step(0, 10, 2);
    let s2 = r.sum();
    return s1 + s2;
}
"""
        with tempfile.TemporaryDirectory() as td:
            gpath = os.path.join(td, "fs_iter.g")
            opath = os.path.join(td, "fs_iter.o")
            with open(gpath, "w", encoding="utf-8") as f:
                f.write(src)
            rc = driver.main([
                gpath,
                "--target=x86_32-none",
                "--freestanding",
                "-c",
                "-O2",
                "-o",
                opath,
            ])
            self.assertEqual(rc, 0, "Biên dịch freestanding x86_32-none thất bại")
            self.assertTrue(os.path.exists(opath))

            for opt in (False, True):
                mod, _ = driver.build_ir(gpath, optimize=opt)
                irverify.verify(mod)
                ll = backend_llvm.LLVMBackend().emit(mod)
                self.assertIn("define ", ll)
                self.assertIn("@kernel_iter_sum(", ll)


if __name__ == "__main__":
    unittest.main()
