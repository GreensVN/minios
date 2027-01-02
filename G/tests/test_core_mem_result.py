"""Kiểm thử G/lib/core/result.g và G/lib/core/mem.g (Allocator, BumpAllocator, FixedVec) — G v0.38.0 Chặng 1."""

import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GC = os.path.join(ROOT, "gc")


def compile_and_run(src: str) -> str:
    with tempfile.TemporaryDirectory() as td:
        gpath = os.path.join(td, "test.g")
        binpath = os.path.join(td, "test_bin")
        with open(gpath, "w", encoding="utf-8") as f:
            f.write(src)
        c = subprocess.run([sys.executable, GC, gpath, "-o", binpath],
                           capture_output=True, text=True)
        if c.returncode != 0:
            raise AssertionError(f"Biên dịch thất bại:\n{c.stdout}\n{c.stderr}")
        r = subprocess.run([binpath], capture_output=True, text=True)
        if r.returncode != 0:
            raise AssertionError(f"Chạy thất bại (rc={r.returncode}):\n{r.stdout}\n{r.stderr}")
        return r.stdout


class TestCoreResultAndMem(unittest.TestCase):
    def test_core_result_combinators_and_try(self):
        out = compile_and_run("""
import "core/result"

fn parse_pos(x: int) -> Result<int, CoreError> {
    if x < 0 {
        return result_err<int, CoreError>(CoreError::InvalidInput);
    }
    return result_ok<int, CoreError>(x * 2);
}

fn pipeline(x: int) -> Result<int, CoreError> {
    let a = parse_pos(x) try;
    let b = parse_pos(a + 1) try;
    return result_ok<int, CoreError>(b);
}

fn main() -> int {
    let r1 = pipeline(3);
    assert(r1.is_ok());
    assert_eq(r1.unwrap(), 14);

    let r2 = pipeline(-5);
    assert(r2.is_err());
    assert(r2.unwrap_err() == CoreError::InvalidInput);

    // result_or / result_or_else / result_and
    let fb = result_or<int, CoreError>(r2, result_ok<int, CoreError>(99));
    assert_eq(fb.unwrap(), 99);

    let bonus = 10;
    let recovered = result_or_else<int, CoreError, int>(r2, |e: CoreError| -> Result<int, int> {
        if e == CoreError::InvalidInput {
            return Result<int, int>::Ok(bonus + 5);
        }
        return Result<int, int>::Err(1);
    });
    assert_eq(recovered.unwrap(), 15);

    let chained = result_and<int, int, CoreError>(r1, result_ok<int, CoreError>(77));
    assert_eq(chained.unwrap(), 77);

    // result_flatten
    let nested = Result<Result<int, CoreError>, CoreError>::Ok(result_ok<int, CoreError>(42));
    assert_eq(result_flatten<int, CoreError>(nested).unwrap(), 42);

    // result_transpose_opt
    let opt_ok = Option<Result<int, CoreError> >::Some(result_ok<int, CoreError>(7));
    let tr1 = result_transpose_opt<int, CoreError>(opt_ok);
    assert_eq(tr1.unwrap().unwrap(), 7);

    let opt_none = Option<Result<int, CoreError> >::None;
    let tr2 = result_transpose_opt<int, CoreError>(opt_none);
    assert(tr2.unwrap().is_none());

    // result_inspect / result_inspect_err
    let mut seen_ok = 0;
    let mut seen_err = 0;
    let p_ok = &seen_ok;
    let p_err = &seen_err;
    let _ = result_inspect<int, CoreError>(result_ok<int, CoreError>(21), |v: int| -> void {
        *p_ok = v;
    });
    let _ = result_inspect_err<int, CoreError>(r2, |e: CoreError| -> void {
        if e == CoreError::InvalidInput { *p_err = 1; }
    });
    assert_eq(seen_ok, 21);
    assert_eq(seen_err, 1);

    println("RESULT_OK");
    return 0;
}
""")
        self.assertIn("RESULT_OK", out)

    def test_alignment_and_bump_allocator(self):
        out = compile_and_run("""
import "core/mem"

fn alloc_from_trait<A: MemAllocator>(a: *A, n: usize) -> Result<*u8, CoreError> {
    return a.alloc_bytes(n, 8);
}

fn main() -> int {
    assert(mem_is_power_of_two(1));
    assert(mem_is_power_of_two(16));
    assert(!mem_is_power_of_two(0));
    assert(!mem_is_power_of_two(12));
    assert_eq(mem_align_up(13, 8), 16 as usize);
    assert_eq(mem_align_up(16, 8), 16 as usize);
    assert_eq(mem_align_down(19, 8), 16 as usize);
    assert(mem_is_aligned(32, 16));
    assert(!mem_is_aligned(34, 16));

    let mut arena: [64]u8 = [0 as u8; 64];
    let mut bump = BumpAllocator::from_slice(arena[0..64]);
    assert_eq(bump.capacity(), 64 as usize);
    assert_eq(bump.remaining(), 64 as usize);

    // Lỗi align không phải luỹ thừa 2
    let bad = bump.alloc_bytes(8, 3);
    assert(bad.is_err());
    assert(bad.unwrap_err() == CoreError::InvalidAlign);

    // Cấp phát căn lề 8 byte
    let mut p1 = bump.alloc_bytes(5, 8).unwrap();
    assert(mem_is_aligned(p1 as usize, 8));
    p1[0] = 0xAA as u8;
    p1[4] = 0x55 as u8;

    let p2 = bump.alloc_bytes(16, 16).unwrap();
    assert(mem_is_aligned(p2 as usize, 16));
    assert_eq(bump.alloc_count(), 2 as usize);

    // Thu hồi LIFO khối trên cùng
    let used_before = bump.used();
    bump.dealloc_bytes(p2, 16, 16);
    assert(bump.used() < used_before);
    assert_eq(bump.alloc_count(), 1 as usize);

    // Cấp phát vùng nhớ đã xoá về 0
    let pz = bump.alloc_zeroed(10, 4).unwrap();
    assert_eq(pz[0] as int, 0);
    assert_eq(pz[9] as int, 0);

    // Tràn dung lượng -> OutOfMemory
    let oom = bump.alloc_bytes(128, 8);
    assert(oom.is_err());
    assert(oom.unwrap_err() == CoreError::OutOfMemory);

    // Reset dùng lại toàn bộ arena
    bump.reset();
    assert_eq(bump.used(), 0 as usize);
    assert_eq(bump.remaining(), 64 as usize);

    println("BUMP_OK");
    return 0;
}
""")
        self.assertIn("BUMP_OK", out)

    def test_fixed_vec_and_algo_interop(self):
        out = compile_and_run("""
import "core/mem"
import "core/algo"
import "core/slice"

fn main() -> int {
    let mut backing: [5]int = [0; 5];
    let mut v = FixedVec<int>::from_slice(backing[0..5]);
    assert(v.is_empty());
    assert_eq(v.capacity(), 5 as usize);

    let n1 = v.push(40).unwrap();
    let n2 = v.push(10).unwrap();
    let n3 = v.push(30).unwrap();
    let n4 = v.push(20).unwrap();
    let n5 = v.push(50).unwrap();
    assert_eq(n1, 1 as usize);
    assert_eq(n2, 2 as usize);
    assert_eq(n3, 3 as usize);
    assert_eq(n4, 4 as usize);
    assert_eq(n5, 5 as usize);
    assert(v.is_full());

    // Vượt sức chứa -> CapacityExceeded
    let over = v.push(60);
    assert(over.is_err());
    assert(over.unwrap_err() == CoreError::CapacityExceeded);

    // Sắp xếp trực tiếp qua as_slice() + core/algo::sort_slice
    sort_slice<int>(v.as_mut_slice());
    assert_eq(v.first().unwrap(), 10);
    assert_eq(v.last().unwrap(), 50);

    // Kết hợp core/slice::slice_fold trên FixedVec
    let total = slice_fold<int, int>(v.as_slice(), 0, |acc: int, x: int| -> int {
        return acc + x;
    });
    assert_eq(total, 150);

    // set / get / swap_remove / pop
    assert(v.set(1, 15).is_ok());
    assert(v.set(99, 0).unwrap_err() == CoreError::OutOfBounds);
    assert_eq(v.get(1).unwrap(), 15);
    let sr = v.swap_remove(0).unwrap();
    assert_eq(sr, 10);
    assert_eq(v.len(), 4 as usize);
    let popped = v.pop().unwrap();
    assert_eq(popped, 40);
    assert_eq(v.len(), 3 as usize);

    v.clear();
    assert(v.is_empty());
    assert(v.pop().is_none());

    println("FIXEDVEC_OK");
    return 0;
}
""")
        self.assertIn("FIXEDVEC_OK", out)

    def test_freestanding_x86_32_compile(self):
        """Xác nhận core/result.g và core/mem.g biên dịch sạch cho x86_32-none freestanding."""
        src = """
import "core/result"
import "core/mem"

pub fn k_mem_smoke() -> int {
    let mut buf: [128]u8 = [0 as u8; 128];
    let mut bump = BumpAllocator::from_slice(buf[0..128]);
    let r = bump.alloc_bytes(32, 16);
    if r.is_err() {
        return -1;
    }
    let mut items: [4]int = [0; 4];
    let mut v = FixedVec<int>::from_slice(items[0..4]);
    let _ = v.push(7);
    let _ = v.push(9);
    return v.pop().unwrap_or(0);
}
"""
        with tempfile.TemporaryDirectory() as td:
            gpath = os.path.join(td, "fs_mem.g")
            objpath = os.path.join(td, "fs_mem.o")
            with open(gpath, "w", encoding="utf-8") as f:
                f.write(src)
            c = subprocess.run(
                [sys.executable, GC, "--freestanding", "--target=x86_32-none", "-c", gpath, "-o", objpath],
                capture_output=True, text=True,
            )
            self.assertEqual(c.returncode, 0, f"Freestanding compile lỗi:\n{c.stdout}\n{c.stderr}")
            self.assertTrue(os.path.exists(objpath))



    def test_pool_allocator_alloc_free_reuse_and_errors(self):
        out = compile_and_run("""
import "core/mem"

fn main() -> int {
    let mut raw: [128]u8 = [0 as u8; 128];

    // block_size < 8 -> InvalidAlign
    let bad = PoolAllocator::from_slice(raw[0..128], 4 as usize);
    assert(bad.is_err());
    assert(bad.unwrap_err() == CoreError::InvalidAlign);

    // 128 byte, block 32 byte -> 3..4 khối (tùy căn lề 8 byte của raw)
    let mut pool = PoolAllocator::from_slice(raw[0..128], 32 as usize).unwrap();
    let total = pool.total_blocks();
    assert(total >= (3 as usize));
    assert_eq(pool.free_blocks(), total);
    assert_eq(pool.used_blocks(), 0 as usize);
    assert_eq(pool.block_size(), 32 as usize);

    // Cấp phát hết toàn bộ khối
    let b0 = pool.alloc_block().unwrap();
    b0[0] = 0x11 as u8;
    let b1 = pool.alloc_block().unwrap();
    b1[0] = 0x22 as u8;
    assert_eq(pool.used_blocks(), 2 as usize);

    // Giải phóng b0 rồi cấp phát lại -> tái sử dụng đúng địa chỉ b0 (O(1) LIFO)
    let ok_free = pool.free_block(b0);
    assert(ok_free.is_ok());
    let b0_again = pool.alloc_block().unwrap();
    assert_eq(b0_again as usize, b0 as usize);

    // Giải phóng con trỏ lệch biên -> OutOfBounds
    let bad_ptr = ((b0 as usize) + 3) as *u8;
    let bad_free = pool.free_block(bad_ptr);
    assert(bad_free.is_err());
    assert(bad_free.unwrap_err() == CoreError::OutOfBounds);

    // Kiểm tra qua giao diện MemAllocator
    let over = pool.alloc_bytes(64 as usize, 8 as usize);
    assert(over.is_err());
    assert(over.unwrap_err() == CoreError::OutOfMemory);

    let bad_al = pool.alloc_bytes(16 as usize, 3 as usize);
    assert(bad_al.is_err());
    assert(bad_al.unwrap_err() == CoreError::InvalidAlign);

    pool.reset();
    assert_eq(pool.free_blocks(), total);
    assert_eq(pool.remaining(), total * (32 as usize));

    println("POOL_OK");
    return 0;
}
""")
        self.assertIn("POOL_OK", out)

    def test_fixed_string_formatting_and_bounds(self):
        out = compile_and_run("""
import "core/mem"

fn main() -> int {
    let mut buf: [24]u8 = [0 as u8; 24];
    let mut fs = FixedString::from_slice(buf[0..24]);
    assert(fs.is_empty());
    assert_eq(fs.capacity(), 23 as usize);
    assert_eq(fs.remaining(), 23 as usize);

    let n1 = fs.push_cstr("G v").unwrap();
    assert_eq(n1, 3 as usize);
    let _ = fs.push_u32(0 as u32).unwrap();
    let _ = fs.push_byte(46 as u8).unwrap(); // '.'
    let _ = fs.push_u32(38 as u32).unwrap();
    assert_eq(fs.len(), 7 as usize);

    // Kiểm tra NUL-terminated ở cuối
    let cs = fs.as_cstr();
    assert_eq(cs[0] as u8, 71 as u8);  // 'G'
    assert_eq(cs[6] as u8, 56 as u8);  // '8'
    assert_eq(cs[7] as u8, 0 as u8);   // NUL

    let bs = fs.as_bytes();
    assert_eq(len(bs), 7 as usize);

    // Đẩy quá sức chứa -> CapacityExceeded (không làm hỏng độ dài cũ)
    let over = fs.push_cstr("01234567890123456789");
    assert(over.is_err());
    assert(over.unwrap_err() == CoreError::CapacityExceeded);
    assert_eq(fs.len(), 7 as usize);

    fs.clear();
    assert(fs.is_empty());
    assert_eq(fs.as_cstr()[0] as u8, 0 as u8);

    println("FIXEDSTR_OK");
    return 0;
}
""")
        self.assertIn("FIXEDSTR_OK", out)


if __name__ == "__main__":
    unittest.main()
