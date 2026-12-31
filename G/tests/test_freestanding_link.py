"""Kiểm thử Chặng 1 (G v0.31.0): @export không đổi tên ký hiệu, thuộc tính ABI
và biên dịch/liên kết đa tệp freestanding."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from compiler.lexer import Lexer
from compiler.parser import Parser
from compiler.checker import Checker, CheckErrors
from compiler.irgen import IRGen
from compiler.backend_c_ir import CIRBackend
from compiler import driver


def _compile_to_c(src: str, freestanding: bool = True) -> str:
    tokens = Lexer(src, "<test>").tokenize()
    prog = Parser(tokens).parse()
    ch = Checker(prog, freestanding=freestanding)
    ch.check()
    mod = IRGen(prog, ch).generate()
    return CIRBackend().emit(mod)


class TestExportAndFreestandingLink(unittest.TestCase):
    def test_export_fn_unmangled_and_external(self):
        # Tên 'exit' và 'round' bình thường bị đổi tên thành g_exit/g_round;
        # với @export trong freestanding chúng phải giữ nguyên tên C ABI và không static.
        src = """
fn helper(x: u32) -> u32 { return x + 1 }

@export
fn exit(code: u32) -> u32 { return helper(code) }

@export
fn kernel_main() -> u32 { return exit(41) }
"""
        c = _compile_to_c(src, freestanding=True)
        self.assertIn("static __attribute__((unused)) uint32_t helper(", c)
        self.assertIn("uint32_t exit(uint32_t code)", c)
        self.assertNotIn("static uint32_t exit(", c)
        self.assertNotIn("g_exit(", c)
        self.assertIn("uint32_t kernel_main(void)", c)
        self.assertIn("exit(41)", c)

    def test_export_global_unmangled_and_external(self):
        src = """
let mut priv_val: u32 = 1

@export
let mut time: u32 = 7

@export
fn read_time() -> u32 {
    time = time + priv_val
    return time
}
"""
        c = _compile_to_c(src, freestanding=True)
        self.assertIn("static uint32_t priv_val = 1;", c)
        self.assertIn("\nuint32_t time = 7;", c)
        self.assertNotIn("static uint32_t time", c)
        self.assertNotIn("g_time", c)
        self.assertIn("(&time)", c)

    def test_attrs_emitted_on_fn_and_global(self):
        src = """
@export
@align(16)
@section(".bss.kstack")
let mut boot_stack: [64]u8 = [0; 64]

@export
@noreturn
@section(".text.boot")
fn halt_forever() {
    while true { pause() }
}
"""
        c = _compile_to_c(src, freestanding=True)
        self.assertIn('aligned(16)', c)
        self.assertIn('section(".bss.kstack")', c)
        self.assertIn('uint8_t boot_stack[64]', c)
        self.assertIn('noreturn', c)
        self.assertIn('section(".text.boot")', c)
        self.assertIn('void halt_forever(void)', c)

    def test_export_validation_errors(self):
        bad_cases = [
            "@export extern fn foo()",
            "@export extern let x: u32",
            "@export struct S { a: u32 }",
            "@export(1) fn bar() {}",
        ]
        for src in bad_cases:
            with self.subTest(src=src):
                tokens = Lexer(src, "<test>").tokenize()
                prog = Parser(tokens).parse()
                ch = Checker(prog, freestanding=True)
                with self.assertRaises(CheckErrors):
                    ch.check()

    def test_freestanding_separate_objects_and_link(self):
        cc = shutil.which("gcc") or shutil.which("clang")
        nm = shutil.which("nm")
        if not cc:
            self.skipTest("không có gcc/clang")

        with tempfile.TemporaryDirectory() as td:
            drv_g = os.path.join(td, "drv.g")
            kern_g = os.path.join(td, "kern.g")
            drv_o = os.path.join(td, "drv.o")
            kern_o = os.path.join(td, "kern.o")
            linked_elf = os.path.join(td, "kernel.elf")

            # Cả 2 file cùng định nghĩa hàm nội bộ 'helper', cùng dùng memset/memcpy
            # để kiểm tra không xung đột ký hiệu (static helper + weak runtime stubs).
            with open(drv_g, "w") as f:
                f.write("""
@export
let mut drv_ticks: u32 = 10

fn helper(x: u32) -> u32 { return x * 2 }

@export
fn drv_bump(n: u32) -> u32 {
    let mut buf: [16]u8 = [0; 16]
    memset(&buf[0] as *u8, 1 as u8, 16)
    drv_ticks = drv_ticks + helper(n) + (buf[0] as u32)
    return drv_ticks
}
""")
            with open(kern_g, "w") as f:
                f.write("""
extern fn drv_bump(n: u32) -> u32
extern let mut drv_ticks: u32

fn helper(x: u32) -> u32 { return x + 100 }

@export
fn kernel_main() -> u32 {
    let mut tmp: [16]u8 = [0; 16]
    memset(&tmp[0] as *u8, 2 as u8, 16)
    let v = drv_bump(5)
    return v + drv_ticks + helper(tmp[0] as u32)
}
""")
            rc1 = driver.main(["--freestanding", "-c", drv_g, "-o", drv_o])
            self.assertEqual(rc1, 0)
            rc2 = driver.main(["--freestanding", "-c", kern_g, "-o", kern_o])
            self.assertEqual(rc2, 0)

            # Liên kết 2 file .o freestanding bằng -nostdlib (không xung đột memcpy/memset/helper)
            proc = subprocess.run(
                [cc, "-nostdlib", "-Wl,-e,kernel_main", drv_o, kern_o, "-o", linked_elf],
                capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertTrue(os.path.exists(linked_elf))

            if nm:
                nm_out = subprocess.check_output([nm, "-g", linked_elf], text=True)
                self.assertIn(" kernel_main\n", nm_out)
                self.assertIn(" drv_bump\n", nm_out)
                self.assertIn(" drv_ticks\n", nm_out)
                # helper là static nên không xuất hiện ở bảng global (-g)
                self.assertNotIn(" helper\n", nm_out)

    def test_cli_multifile_freestanding_and_hosted(self):
        cc = shutil.which("gcc") or shutil.which("clang")
        if not cc:
            self.skipTest("không có gcc/clang")

        with tempfile.TemporaryDirectory() as td:
            # 1) Freestanding multi-file trong một lệnh gc duy nhất
            mod_g = os.path.join(td, "mod.g")
            entry_g = os.path.join(td, "entry.g")
            out_elf = os.path.join(td, "os.elf")

            with open(mod_g, "w") as f:
                f.write("""
fn local_fn() -> u32 { return 7 }
@export
fn get_magic() -> u32 { return local_fn() + 35 }
""")
            with open(entry_g, "w") as f:
                f.write("""
extern fn get_magic() -> u32
fn local_fn() -> u32 { return 1 }
@export
fn kstart() -> u32 { return get_magic() + local_fn() }
""")
            rc = driver.main([
                "--freestanding", mod_g, entry_g, "-o", out_elf, "-Wl,-e,kstart"
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(os.path.exists(out_elf))

            # 2) Hosted multi-file thực thi thật sự để xác minh gọi hàm & chia sẻ global qua @export
            lib_g = os.path.join(td, "lib_part.g")
            app_g = os.path.join(td, "app_main.g")
            app_bin = os.path.join(td, "app_bin")

            with open(lib_g, "w") as f:
                f.write("""
@export
let mut shared_acc: int = 10

fn helper(x: int) -> int { return x * 3 }

@export
fn add_scaled(a: int, b: int) -> int {
    shared_acc = shared_acc + a
    return shared_acc + helper(b)
}
""")
            with open(app_g, "w") as f:
                f.write("""
extern fn add_scaled(a: int, b: int) -> int
extern let mut shared_acc: int

fn helper(x: int) -> int { return x + 1 }

fn main() -> int {
    let r = add_scaled(5, 4)
    println("{} {} {}", r, shared_acc, helper(1))
    return 0
}
""")
            rc_app = driver.main([lib_g, app_g, "-o", app_bin])
            self.assertEqual(rc_app, 0)
            run_out = subprocess.check_output([app_bin], text=True).strip()
            # shared_acc = 10 + 5 = 15; r = 15 + 4*3 = 27; helper(1) = 2
            self.assertEqual(run_out, "27 15 2")

            # 3) --check nhiều file
            rc_chk = driver.main(["--check", lib_g, app_g])
            self.assertEqual(rc_chk, 0)

            # 4) -c nhiều file không có -o -> tạo từng .o; có -o -> báo lỗi
            rc_c_bad = driver.main(["--freestanding", "-c", mod_g, entry_g, "-o", os.path.join(td, "bad.o")])
            self.assertNotEqual(rc_c_bad, 0)
            rc_c_ok = driver.main(["--freestanding", "-c", mod_g, entry_g])
            self.assertEqual(rc_c_ok, 0)
            self.assertTrue(os.path.exists(os.path.join(td, "mod.o")))
            self.assertTrue(os.path.exists(os.path.join(td, "entry.o")))



    def test_void_fn_ptr_and_halt_intrinsic(self):
        src = """
extern fn isr0()
fn reg(h: fn()) -> u32 { return (h as usize) as u32 }
@export
fn boot_entry() -> u32 {
    let a = reg(isr0)
    halt()
    return a
}
"""
        c = _compile_to_c(src, freestanding=True)
        self.assertIn("g_halt();", c)
        self.assertIn("uint32_t boot_entry(void)", c)

    def test_x86_32_none_target_and_top_static_assert(self):
        src = """
@packed
struct Desc {
    a: u32,
    b: u32,
}
static_assert(sizeof(usize) == 4, "32-bit usize")
static_assert(sizeof(Desc) == 8, "8-byte packed desc")

@export
fn k32_entry(p: *u8) -> usize {
    outb(0x3F8, 65)
    return p as usize
}
"""
        with tempfile.TemporaryDirectory() as td:
            g_path = os.path.join(td, "k32.g")
            o_path = os.path.join(td, "k32.o")
            with open(g_path, "w", encoding="utf-8") as f:
                f.write(src)
            rc = driver.main(["--target=x86_32-none", "--freestanding", "-c", g_path, "-o", o_path])
            self.assertEqual(rc, 0)
            self.assertTrue(os.path.exists(o_path))
            # Kiểm tra trực tiếp ELF header: EI_CLASS == 1 (ELF32), e_machine == 3 (EM_386)
            with open(o_path, "rb") as f:
                hdr = f.read(20)
            self.assertEqual(hdr[:4], b"\x7fELF")
            self.assertEqual(hdr[4], 1)   # ELFCLASS32
            self.assertEqual(int.from_bytes(hdr[18:20], "little"), 3)  # EM_386

    def test_core_lib_freestanding_x86_32(self):
        src = """
import core

static_assert(sizeof(usize) == 4, "32-bit target")

@export
fn core_os_entry() -> u32 {
    let p = align_up(4097, 4096)
    let mut rb = RingBuf64.new()
    rb.push(71)
    let mut ch: u8 = 0
    rb.pop(&ch)
    return (p as u32) + (ch as u32) + (gcd(36, 24) as u32)
}
"""
        with tempfile.TemporaryDirectory() as td:
            g_path = os.path.join(td, "core32.g")
            o_path = os.path.join(td, "core32.o")
            with open(g_path, "w", encoding="utf-8") as f:
                f.write(src)
            rc = driver.main(["--target=x86_32-none", "--freestanding", "-c", g_path, "-o", o_path])
            self.assertEqual(rc, 0)
            self.assertTrue(os.path.exists(o_path))
            with open(o_path, "rb") as f:
                hdr = f.read(20)
            self.assertEqual(hdr[:4], b"\x7fELF")
            self.assertEqual(hdr[4], 1)   # ELFCLASS32
            self.assertEqual(int.from_bytes(hdr[18:20], "little"), 3)  # EM_386


    def test_pub_extern_import_and_encapsulation(self):
        mod_src = """
pub const BASE_VAL: u32 = 100
pub struct Pair { a: u32, b: u32 }
pub let mut shared_hits: u32 = 5

fn secret_helper(x: u32) -> u32 {
    return x * 2
}

pub fn compute_pair(p: Pair) -> u32 {
    shared_hits = shared_hits + 1
    return BASE_VAL + p.a + secret_helper(p.b)
}
"""
        app_src = """
extern import mymod

fn main() -> int {
    let p = Pair { a: 7, b: 4 }
    let r = compute_pair(p)
    println("{} {}", r, shared_hits)
    return 0
}
"""
        bad_src = """
extern import mymod

fn main() -> int {
    return secret_helper(3) as int
}
"""
        with tempfile.TemporaryDirectory() as td:
            mod_g = os.path.join(td, "mymod.g")
            app_g = os.path.join(td, "app.g")
            bad_g = os.path.join(td, "bad.g")
            mod_o = os.path.join(td, "mymod.o")
            app_o = os.path.join(td, "app.o")
            bin_p = os.path.join(td, "app_bin")
            with open(mod_g, "w", encoding="utf-8") as f:
                f.write(mod_src)
            with open(app_g, "w", encoding="utf-8") as f:
                f.write(app_src)
            with open(bad_g, "w", encoding="utf-8") as f:
                f.write(bad_src)

            # 1) Biên dịch tách từng .o rồi liên kết — không cần viết tay extern fn
            self.assertEqual(driver.main(["-c", mod_g, "-o", mod_o]), 0)
            self.assertEqual(driver.main(["-c", app_g, "-o", app_o]), 0)
            cc = driver.find_cc(None)
            link = subprocess.run([cc, mod_o, app_o, "-o", bin_p, "-lm", "-ldl"],
                                  capture_output=True, text=True)
            self.assertEqual(link.returncode, 0, link.stderr)
            out = subprocess.check_output([bin_p], text=True).strip()
            # 100 + 7 + 4*2 = 115; shared_hits = 5 + 1 = 6
            self.assertEqual(out, "115 6")

            # 2) Hàm riêng tư (không pub) phải bị ẩn khi extern import
            self.assertNotEqual(driver.main(["--check", bad_g]), 0)

    def test_multi_file_auto_pub_interface(self):
        mod_src = """
pub fn triple(x: int) -> int {
    return x * 3
}
"""
        app_src = """
import mathmod

fn main() -> int {
    println("{}", triple(14))
    return 0
}
"""
        with tempfile.TemporaryDirectory() as td:
            mod_g = os.path.join(td, "mathmod.g")
            app_g = os.path.join(td, "app.g")
            bin_p = os.path.join(td, "auto_bin")
            with open(mod_g, "w", encoding="utf-8") as f:
                f.write(mod_src)
            with open(app_g, "w", encoding="utf-8") as f:
                f.write(app_src)
            # Biên dịch đa tệp: `import mathmod` tự động chuyển thành interface, không trùng symbol
            self.assertEqual(driver.main([mod_g, app_g, "-o", bin_p]), 0)
            out = subprocess.check_output([bin_p], text=True).strip()
            self.assertEqual(out, "42")


if __name__ == "__main__":
    unittest.main()
