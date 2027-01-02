"""Kiểm thử G v0.41.0 Chặng 1:
1. RingBuf<T> generic (wraparound, push/pop/peek/peek_back/get/push_overwrite,
   struct payload) và tương thích ngược RingBuf64.
2. BitSet đa từ > 64 bit (set/clear/toggle/test, count_ones/count_zeros,
   first_zero/first_one, alloc_bit, set_all/clear_all).
3. FixedMap<K, V> (insert/update/CapacityExceeded/get/contains_key/remove,
   tái sử dụng slot sau remove, for_each với closure capture, struct value).
4. Biên dịch freestanding x86_32-none và kiểm thử ngang hàng LLVM IR (-O0 & -O2).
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


class TestV041Collections(unittest.TestCase):
    def test_ringbuf_generic_and_ringbuf64(self):
        out = compile_and_run("""
import "core/ringbuf"

struct Event {
    code: int,
    arg: int,
}

fn main() -> int {
    // 1. RingBuf<int> wraparound + push_overwrite
    let raw: [3]int = [0; 3];
    let mut rb = RingBuf<int>::from_slice(raw[0..3]);
    assert(rb.is_empty());
    assert_eq(rb.capacity(), 3 as usize);
    assert_eq(rb.remaining(), 3 as usize);

    assert(rb.push(10).is_ok());
    assert(rb.push(20).is_ok());
    assert(rb.push(30).is_ok());
    assert(rb.is_full());
    assert(rb.push(40).is_err());

    assert_eq(rb.peek().unwrap(), 10);
    assert_eq(rb.peek_back().unwrap(), 30);
    assert_eq(rb.get(1 as usize).unwrap(), 20);
    assert(rb.get(3 as usize).is_none());

    // Overwrite evicts 10, leaves [20, 30, 40]
    assert_eq(rb.push_overwrite(40).unwrap(), 10);
    assert_eq(rb.len(), 3 as usize);
    assert_eq(rb.peek().unwrap(), 20);
    assert_eq(rb.peek_back().unwrap(), 40);
    assert_eq(rb.pop().unwrap(), 20);
    assert_eq(rb.pop().unwrap(), 30);
    assert_eq(rb.pop().unwrap(), 40);
    assert(rb.pop().is_none());

    // 2. RingBuf<Event> struct payload
    let evs: [2]Event = [Event { code: 0, arg: 0 }; 2];
    let mut erb = RingBuf<Event>::from_slice(evs[0..2]);
    assert(erb.push(Event { code: 1, arg: 100 }).is_ok());
    assert(erb.push(Event { code: 2, arg: 200 }).is_ok());
    let e1 = erb.pop().unwrap();
    assert_eq(e1.code, 1);
    assert_eq(e1.arg, 100);

    // 3. Tương thích ngược RingBuf64
    let mut r64 = RingBuf64::new();
    assert(r64.push(0x41 as u8));
    let mut b: u8 = 0 as u8;
    assert(r64.pop(&b));
    assert_eq(b, 0x41 as u8);

    println("RINGBUF_OK");
    return 0;
}
""")
        self.assertIn("RINGBUF_OK", out)

    def test_bitset_multiword(self):
        out = compile_and_run("""
import "core/collections"

fn main() -> int {
    let words: [2]u64 = [0 as u64; 2];
    let mut bs = BitSet::from_slice(words[0..2]);
    assert_eq(bs.bit_capacity(), 128 as usize);
    assert_eq(bs.count_ones(), 0 as usize);
    assert_eq(bs.count_zeros(), 128 as usize);
    assert(bs.first_one().is_none());
    assert_eq(bs.first_zero().unwrap(), 0 as usize);

    assert(bs.set(0 as usize));
    assert(bs.set(63 as usize));
    assert(bs.set(64 as usize));
    assert(bs.set(127 as usize));
    assert(!bs.set(128 as usize)); // out of bounds

    assert(bs.test(0 as usize));
    assert(bs.test(64 as usize));
    assert(bs.test(127 as usize));
    assert(!bs.test(65 as usize));
    assert_eq(bs.count_ones(), 4 as usize);
    assert_eq(bs.count_zeros(), 124 as usize);
    assert_eq(bs.first_one().unwrap(), 0 as usize);
    assert_eq(bs.first_zero().unwrap(), 1 as usize);

    // alloc_bit cấp bit 0 trống tiếp theo (1, rồi 2)
    assert_eq(bs.alloc_bit().unwrap(), 1 as usize);
    assert_eq(bs.alloc_bit().unwrap(), 2 as usize);
    assert_eq(bs.count_ones(), 6 as usize);

    assert(bs.toggle(1 as usize));
    assert(!bs.test(1 as usize));
    assert(bs.clear(0 as usize));
    assert_eq(bs.first_zero().unwrap(), 0 as usize);
    assert_eq(bs.first_one().unwrap(), 2 as usize);

    bs.set_all();
    assert_eq(bs.count_ones(), 128 as usize);
    assert(bs.first_zero().is_none());
    assert(bs.alloc_bit().is_none());

    assert(bs.clear(99 as usize));
    assert_eq(bs.first_zero().unwrap(), 99 as usize);
    assert_eq(bs.alloc_bit().unwrap(), 99 as usize);

    bs.clear_all();
    assert_eq(bs.count_ones(), 0 as usize);

    println("BITSET_OK");
    return 0;
}
""")
        self.assertIn("BITSET_OK", out)

    def test_fixed_map_crud_and_for_each(self):
        out = compile_and_run("""
import "core/collections"

struct Entry {
    port: int,
    flags: int,
}

fn main() -> int {
    let ks: [3]int = [0; 3];
    let vs: [3]Entry = [Entry { port: 0, flags: 0 }; 3];
    let us: [3]u8 = [0 as u8; 3];
    let mut m = FixedMap<int, Entry>::from_slices(ks[0..3], vs[0..3], us[0..3]);

    assert(m.is_empty());
    assert_eq(m.capacity(), 3 as usize);

    // Insert 3 entries
    assert(m.insert(10, Entry { port: 80, flags: 1 }).unwrap().is_none());
    assert(m.insert(20, Entry { port: 443, flags: 2 }).unwrap().is_none());
    assert(m.insert(30, Entry { port: 22, flags: 4 }).unwrap().is_none());
    assert(m.is_full());
    assert_eq(m.len(), 3 as usize);

    // Full -> CapacityExceeded for new key, but updating existing key succeeds!
    assert(m.insert(40, Entry { port: 8080, flags: 8 }).is_err());
    let prev = m.insert(20, Entry { port: 8443, flags: 3 }).unwrap();
    assert_eq(prev.unwrap().port, 443);
    assert_eq(m.get(20).unwrap().port, 8443);
    assert(m.contains_key(10));
    assert(!m.contains_key(99));

    // Remove + reuse freed slot
    let rem = m.remove(10).unwrap();
    assert_eq(rem.port, 80);
    assert_eq(m.len(), 2 as usize);
    assert(!m.contains_key(10));
    assert(m.remove(10).is_none());

    assert(m.insert(40, Entry { port: 8080, flags: 8 }).unwrap().is_none());
    assert_eq(m.len(), 3 as usize);

    // for_each with capturing closure
    let mut sum_ports = 0;
    let p_sum = &sum_ports;
    m.for_each(|_k: int, v: Entry| { *p_sum = *p_sum + v.port; });
    assert_eq(sum_ports, 8443 + 22 + 8080);

    m.clear();
    assert(m.is_empty());
    assert(m.get(20).is_none());

    println("FIXED_MAP_OK");
    return 0;
}
""")
        self.assertIn("FIXED_MAP_OK", out)

    def test_freestanding_x86_32_and_llvm_parity(self):
        self.assertGreaterEqual(tuple(int(x) for x in driver.VERSION.split(".")), (0, 41, 0))
        src = """
import "core/ringbuf"
import "core/collections"

@export
fn kernel_collections_smoke() -> usize {
    let words: [2]u64 = [0 as u64; 2];
    let mut bs = BitSet::from_slice(words[0..2]);
    let b0 = bs.alloc_bit().unwrap_or(99 as usize);

    let rbuf: [4]u32 = [0 as u32; 4];
    let mut rb = RingBuf<u32>::from_slice(rbuf[0..4]);
    let _ = rb.push(b0 as u32);
    let _ = rb.push(7 as u32);

    let ks: [4]u32 = [0 as u32; 4];
    let vs: [4]u32 = [0 as u32; 4];
    let us: [4]u8 = [0 as u8; 4];
    let mut fm = FixedMap<u32, u32>::from_slices(ks[0..4], vs[0..4], us[0..4]);
    let _ = fm.insert(1 as u32, rb.pop().unwrap_or(0 as u32));
    return fm.len() + bs.count_ones();
}
"""
        with tempfile.TemporaryDirectory() as td:
            gpath = os.path.join(td, "fs_col.g")
            opath = os.path.join(td, "fs_col.o")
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
                self.assertIn("@kernel_collections_smoke(", ll)


if __name__ == "__main__":
    unittest.main()
