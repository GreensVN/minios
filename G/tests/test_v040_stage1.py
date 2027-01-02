"""Kiểm thử G v0.40.0 Chặng 1:
1. Mở rộng combinators trên Option<T> (or, or_else, and, xor, ok_or_else,
   map_or, map_or_else, is_some_and, inspect, option_some, option_none,
   option_flatten, option_zip_with) kèm closure có capture & chuỗi gọi.
2. Mở rộng combinators trên Result<T, E> (or, or_else, and, map_or, map_or_else,
   is_ok_and, is_err_and, inspect, inspect_err, result_transpose).
3. Biên dịch freestanding x86_32-none cho Option/Result combinators.
4. Kiểm thử ngang hàng LLVM IR (irverify + LLVMBackend) cho các combinators mới.
"""
import os
import subprocess
import sys
import tempfile
import unittest

G_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if G_DIR not in sys.path:
    sys.path.insert(0, G_DIR)

from compiler import driver, irgen, irverify, backend_llvm  # noqa: E402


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


class TestV040Stage1(unittest.TestCase):
    def test_option_combinators(self):
        out = compile_and_run("""
import "core/option"
import "core/result"

fn main() -> int {
    let base = 10;
    let s1 = option_some<int>(5);
    let n1 = option_none<int>();

    // or / or_else / and / xor
    assert_eq(s1.or(option_some<int>(99)).unwrap(), 5);
    assert_eq(n1.or(option_some<int>(99)).unwrap(), 99);
    assert_eq(n1.or_else(|| -> Option<int> { return option_some<int>(base + 7); }).unwrap(), 17);
    assert_eq(s1.and<int>(option_some<int>(42)).unwrap(), 42);
    assert(n1.and<int>(option_some<int>(42)).is_none());

    assert_eq(s1.xor(n1).unwrap(), 5);
    assert_eq(n1.xor(s1).unwrap(), 5);
    assert(s1.xor(option_some<int>(6)).is_none());
    assert(n1.xor(option_none<int>()).is_none());

    // ok_or_else
    let r_ok = s1.ok_or_else<int>(|| -> int { return -1; });
    assert(r_ok.is_ok());
    assert_eq(r_ok.unwrap(), 5);
    let r_err = n1.ok_or_else<int>(|| -> int { return base * 2; });
    assert(r_err.is_err());
    assert_eq(r_err.unwrap_err(), 20);

    // map_or / map_or_else / is_some_and
    assert_eq(s1.map_or<int>(0, |x: int| -> int { return x + base; }), 15);
    assert_eq(n1.map_or<int>(77, |x: int| -> int { return x + base; }), 77);
    assert_eq(
        s1.map_or_else<int>(
            || -> int { return -99; },
            |x: int| -> int { return x * base; }
        ),
        50
    );
    assert_eq(
        n1.map_or_else<int>(
            || -> int { return base + 3; },
            |x: int| -> int { return x * base; }
        ),
        13
    );
    assert(s1.is_some_and(|x: int| -> bool { return x > 3; }));
    assert(!s1.is_some_and(|x: int| -> bool { return x > 10; }));
    assert(!n1.is_some_and(|x: int| -> bool { return x > 0; }));

    // inspect (with capturing closure mutating via pointer)
    let mut seen = 0;
    let p_seen = &seen;
    let s2 = s1.inspect(|x: int| { *p_seen = x + 1; });
    assert_eq(s2.unwrap(), 5);
    assert_eq(seen, 6);
    let n2 = n1.inspect(|x: int| { *p_seen = x + 100; });
    assert(n2.is_none());
    assert_eq(seen, 6);

    // option_flatten & option_zip_with
    let nested = Option<Option<int> >::Some(option_some<int>(123));
    assert_eq(option_flatten<int>(nested).unwrap(), 123);
    let nested_none = Option<Option<int> >::Some(option_none<int>());
    assert(option_flatten<int>(nested_none).is_none());

    let zipped = option_zip_with<int, int, int>(
        option_some<int>(6),
        option_some<int>(7),
        |a: int, b: int| -> int { return a * b; }
    );
    assert_eq(zipped.unwrap(), 42);
    let zipped_none = option_zip_with<int, int, int>(
        option_some<int>(6),
        option_none<int>(),
        |a: int, b: int| -> int { return a * b; }
    );
    assert(zipped_none.is_none());

    println("OPTION_COMBINATORS_OK");
    return 0;
}
""")
        self.assertIn("OPTION_COMBINATORS_OK", out)

    def test_result_combinators_and_transpose(self):
        out = compile_and_run("""
import "core/result"

fn main() -> int {
    let offset = 100;
    let ok1 = Result<int, int>::Ok(8);
    let er1 = Result<int, int>::Err(3);

    // or / or_else / and
    assert_eq(ok1.or(Result<int, int>::Ok(99)).unwrap(), 8);
    assert_eq(er1.or(Result<int, int>::Ok(99)).unwrap(), 99);
    let recovered = er1.or_else<int>(|e: int| -> Result<int, int> {
        return Result<int, int>::Ok(e + offset);
    });
    assert_eq(recovered.unwrap(), 103);
    assert_eq(ok1.and<int>(Result<int, int>::Ok(55)).unwrap(), 55);
    assert_eq(er1.and<int>(Result<int, int>::Ok(55)).unwrap_err(), 3);

    // map_or / map_or_else
    assert_eq(ok1.map_or<int>(0, |x: int| -> int { return x * 3; }), 24);
    assert_eq(er1.map_or<int>(-1, |x: int| -> int { return x * 3; }), -1);
    assert_eq(
        ok1.map_or_else<int>(
            |e: int| -> int { return e * 10; },
            |x: int| -> int { return x + offset; }
        ),
        108
    );
    assert_eq(
        er1.map_or_else<int>(
            |e: int| -> int { return e * 10; },
            |x: int| -> int { return x + offset; }
        ),
        30
    );

    // is_ok_and / is_err_and
    assert(ok1.is_ok_and(|x: int| -> bool { return x == 8; }));
    assert(!er1.is_ok_and(|x: int| -> bool { return x == 3; }));
    assert(er1.is_err_and(|e: int| -> bool { return e == 3; }));
    assert(!ok1.is_err_and(|e: int| -> bool { return e == 8; }));

    // inspect / inspect_err
    let mut trace = 0;
    let p_trace = &trace;
    let _ = ok1.inspect(|x: int| { *p_trace = *p_trace + x; });
    let _ = er1.inspect(|x: int| { *p_trace = *p_trace + x; });
    let _ = er1.inspect_err(|e: int| { *p_trace = *p_trace + e * 10; });
    let _ = ok1.inspect_err(|e: int| { *p_trace = *p_trace + e * 10; });
    assert_eq(trace, 38);

    // result_transpose (dual of result_transpose_opt)
    let r_some = Result<Option<int>, int>::Ok(Option<int>::Some(77));
    let t_some = result_transpose<int, int>(r_some);
    assert(t_some.is_some());
    assert_eq(t_some.unwrap().unwrap(), 77);

    let r_none = Result<Option<int>, int>::Ok(Option<int>::None);
    let t_none = result_transpose<int, int>(r_none);
    assert(t_none.is_none());

    let r_err = Result<Option<int>, int>::Err(9);
    let t_err = result_transpose<int, int>(r_err);
    assert(t_err.is_some());
    assert_eq(t_err.unwrap().unwrap_err(), 9);

    println("RESULT_COMBINATORS_OK");
    return 0;
}
""")
        self.assertIn("RESULT_COMBINATORS_OK", out)

    def test_freestanding_x86_32_combinators(self):
        with tempfile.TemporaryDirectory() as td:
            gpath = os.path.join(td, "fs_comb.g")
            opath = os.path.join(td, "fs_comb.o")
            with open(gpath, "w", encoding="utf-8") as f:
                f.write("""
import "core/result"

@export
fn kernel_comb_smoke(x: int) -> int {
    let opt = if x > 0 { Option<int>::Some(x) } else { Option<int>::None };
    let v = opt
        .filter(|n: int| -> bool { return n < 100; })
        .map<int>(|n: int| -> int { return n * 2; })
        .ok_or_else<CoreError>(|| -> CoreError { return CoreError::InvalidInput; })
        .map_or_else<int>(
            |_: CoreError| -> int { return -1; },
            |n: int| -> int { return n + 1; }
        );
    return v;
}
""")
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

    def test_llvm_backend_parity_combinators(self):
        with tempfile.TemporaryDirectory() as td:
            gpath = os.path.join(td, "llvm_comb.g")
            with open(gpath, "w", encoding="utf-8") as f:
                f.write("""
import "core/result"

fn main() -> int {
    let a = option_some<int>(10)
        .or_else(|| -> Option<int> { return option_some<int>(0); })
        .map_or<int>(0, |x: int| -> int { return x + 5; });
    let b = Result<int, int>::Err(2)
        .or_else<int>(|e: int| -> Result<int, int> { return Result<int, int>::Ok(e + a); })
        .unwrap_or(0);
    return b - 17;
}
""")
            for opt in (False, True):
                mod, _ = driver.build_ir(gpath, optimize=opt)
                irverify.verify(mod)
                ll = backend_llvm.LLVMBackend().emit(mod)
                self.assertIn("define ", ll)
                self.assertIn("@main(", ll)


if __name__ == "__main__":
    unittest.main()
