"""Kiểm thử G v0.39.0 Chặng 1: struct chứa Fn(...), core/sync.g, core/fmt.g và ngang hàng LLVM."""

import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
GC = os.path.join(ROOT, "gc")

from compiler import backend_llvm, driver, irverify  # noqa: E402
from tests.test_memcheck import analyze  # noqa: E402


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


class TestV039Stage1(unittest.TestCase):
    def test_struct_with_closure_field_and_escape(self):
        out = compile_and_run("""
struct Handler {
    tag: int,
    cb: Fn(int) -> int,
}

fn run_handler(h: Handler, v: int) -> int {
    return h.tag + (h.cb)(v);
}

fn main() -> int {
    let factor = 3;
    let h1 = Handler {
        tag: 10,
        cb: |x: int| -> int { return x * factor; },
    };
    let h2 = Handler {
        tag: 5,
        cb: |x: int| -> int { return x + 1; },
    };
    assert_eq(run_handler(h1, 4), 22);
    assert_eq(run_handler(h2, 4), 10);
    println("STRUCT_CLOSURE_OK");
    return 0;
}
""")
        self.assertIn("STRUCT_CLOSURE_OK", out)

        # Kiểm tra memcheck W0205 bắt được struct bọc closure có capture thoát qua return
        warns = analyze("""
struct Handler {
    cb: Fn(int) -> int,
}

fn make_bad_handler() -> Handler {
    let secret = 99;
    let h = Handler { cb: |a: int| -> int { return secret + a; } };
    return h;
}

fn make_ok_handler() -> Handler {
    let h = Handler { cb: |a: int| -> int { return a * 2; } };
    return h;
}

fn main() -> int { return 0; }
""")
        w205 = [w for w in warns if "stack-escape" in w]
        self.assertEqual(len(w205), 1, f"Chỉ make_bad_handler được cảnh báo W0205: {warns}")

    def test_core_sync_atomic_and_spinlock(self):
        out = compile_and_run("""
import "core/sync"

fn main() -> int {
    let mut a = AtomicU32::new(10 as u32);
    assert_eq(a.load(), 10 as u32);
    a.store(25 as u32);
    assert_eq(a.load(), 25 as u32);

    let prev = a.swap(40 as u32);
    assert_eq(prev, 25 as u32);
    assert_eq(a.load(), 40 as u32);

    let cas_ok = a.compare_exchange(40 as u32, 50 as u32);
    assert(cas_ok.is_ok());
    assert_eq(cas_ok.unwrap(), 40 as u32);
    assert_eq(a.load(), 50 as u32);

    let cas_err = a.compare_exchange(99 as u32, 100 as u32);
    assert(cas_err.is_err());
    assert_eq(cas_err.unwrap_err(), 50 as u32);

    let before_add = a.fetch_add(7 as u32);
    assert_eq(before_add, 50 as u32);
    let before_sub = a.fetch_sub(3 as u32);
    assert_eq(before_sub, 57 as u32);
    assert_eq(a.load(), 54 as u32);

    let mut flag = AtomicBool::new(false);
    assert(!flag.load());
    let old_b = flag.swap(true);
    assert(!old_b);
    assert(flag.load());
    flag.store(false);
    assert(!flag.load());

    let mut lk = SpinLock::new();
    assert(!lk.is_locked());
    assert(lk.try_lock());
    assert(lk.is_locked());
    assert(!lk.try_lock());
    lk.unlock();
    assert(!lk.is_locked());
    lk.lock();
    assert(lk.is_locked());
    lk.unlock();

    println("SYNC_OK");
    return 0;
}
""")
        self.assertIn("SYNC_OK", out)

    def test_core_fmt_helpers(self):
        out = compile_and_run("""
import "core/fmt"

fn eq_cstr(a: *char, b: *char) -> bool {
    let mut i: usize = 0;
    while true {
        let ca = a[i] as u8;
        let cb = b[i] as u8;
        if ca != cb { return false; }
        if ca == (0 as u8) { return true; }
        i += 1;
    }
    return false;
}

fn main() -> int {
    let buf: [64]u8 = [0 as u8; 64];
    let mut fs = FixedString::from_slice(buf[0..64]);

    let _ = fmt_bool(&fs, true).unwrap();
    let _ = fs.push_cstr("|").unwrap();
    let _ = fmt_i64(&fs, -12345 as i64).unwrap();
    let _ = fs.push_cstr("|").unwrap();
    let _ = fmt_hex32(&fs, 0xDEADBEEF as u32, true).unwrap();
    assert(eq_cstr(fs.as_cstr(), "true|-12345|0xDEADBEEF"));

    fs.clear();
    let _ = fmt_hex64(&fs, 0x0123456789ABCDEF as u64, false).unwrap();
    assert(eq_cstr(fs.as_cstr(), "0123456789ABCDEF"));

    fs.clear();
    let _ = fmt_pad_left(&fs, "42", 5 as usize, 48 as u8).unwrap();
    assert(eq_cstr(fs.as_cstr(), "00042"));

    // Kiểm tra INT64_MIN không bị tràn dấu
    fs.clear();
    let min64: i64 = (-9223372036854775807 as i64) - (1 as i64);
    let _ = fmt_i64(&fs, min64).unwrap();
    assert(eq_cstr(fs.as_cstr(), "-9223372036854775808"));

    // Con trỏ null -> InvalidInput
    let bad = fmt_bool(null as *FixedString, false);
    assert(bad.is_err());
    assert(bad.unwrap_err() == CoreError::InvalidInput);

    println("FMT_OK");
    return 0;
}
""")
        self.assertIn("FMT_OK", out)

    def test_freestanding_x86_32_sync_and_fmt(self):
        src = """
import "core/sync"
import "core/fmt"

let mut G_LOCK: SpinLock = SpinLock { locked: AtomicU32 { val: 0 as u32 } };
let mut G_BUF: [64]u8 = [0 as u8; 64];

@export
fn kernel_sync_fmt_check(code: u32) -> *char {
    if !G_LOCK.try_lock() {
        return null as *char;
    }
    let mut fs = FixedString::from_raw(&G_BUF[0], 64 as usize);
    let _ = fs.push_cstr("IRQ=");
    let _ = fmt_hex32(&fs, code, true);
    G_LOCK.unlock();
    return fs.as_cstr();
}
"""
        with tempfile.TemporaryDirectory() as td:
            gpath = os.path.join(td, "fs_sync_fmt.g")
            opath = os.path.join(td, "fs_sync_fmt.o")
            with open(gpath, "w", encoding="utf-8") as f:
                f.write(src)
            c = subprocess.run(
                [sys.executable, GC, gpath, "--target=x86_32-none", "--freestanding", "-c", "-O2", "-o", opath],
                capture_output=True, text=True,
            )
            self.assertEqual(c.returncode, 0, f"Freestanding compile lỗi:\n{c.stdout}\n{c.stderr}")
            self.assertTrue(os.path.exists(opath))

    def test_llvm_backend_parity_core_modules(self):
        src = """
import "core/result"
import "core/mem"
import "core/sync"
import "core/fmt"

fn main() -> int {
    let raw: [128]u8 = [0 as u8; 128];
    let mut b = BumpAllocator::from_slice(raw[0..128]);
    let p = b.alloc_zeroed(16 as usize, 8 as usize).unwrap();
    p[0] = 7 as u8;

    let mut lk = SpinLock::new();
    let _ = lk.try_lock();
    lk.unlock();

    let sbuf: [32]u8 = [0 as u8; 32];
    let mut fs = FixedString::from_slice(sbuf[0..32]);
    let _ = fmt_hex32(&fs, 0xCAFEBABE as u32, true);
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as td:
            gpath = os.path.join(td, "llvm_parity.g")
            with open(gpath, "w", encoding="utf-8") as f:
                f.write(src)
            for opt in (False, True):
                mod, _ = driver.build_ir(gpath, optimize=opt)
                irverify.verify(mod)
                ll = backend_llvm.LLVMBackend().emit(mod)
                self.assertIn("load volatile", ll)
                self.assertIn("store volatile", ll)
                self.assertGreater(ll.count("define "), 10)


    def test_v039_version_and_no_false_positive_try_escape(self):
        import compiler.driver as drv
        self.assertGreaterEqual(tuple(int(x) for x in drv.VERSION.split(".")), (0, 39, 0))

        warns = analyze("""
import "core/result"
import "core/mem"
import "core/fmt"

let mut BUF: [64]u8 = [0 as u8; 64]

fn format_status(n: u64) -> Result<bool, CoreError> {
    let mut msg = FixedString::from_raw(&BUF[0], 64 as usize);
    let _ = fmt_u64(&msg, n) try;
    let _ = fmt_bool(&msg, true) try;
    let _ = fmt_hex32(&msg, 0xCAFEBABE as u32, true) try;
    return Result<bool, CoreError>::Ok(true);
}

fn main() -> int {
    let _ = format_status(42 as u64);
    return 0;
}
""")
        w205 = [w for w in warns if "stack-escape" in w]
        self.assertEqual(w205, [], f"Không được báo W0205 dương tính giả trên Result<bool, CoreError>: {w205}")


if __name__ == "__main__":
    unittest.main()
