"""Kiểm thử đơn vị cho `tools/gbind.py` (header C + hợp ngữ NASM + CLI)."""

import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tools import gbind  # noqa: E402


class TestGBindC(unittest.TestCase):
    def test_parse_c_header_structs_enums_fnptrs_and_skipped(self):
        hdr = """
        typedef unsigned int u32_t;
        typedef enum { MODE_A = 0, MODE_B = 1 } Mode;
        typedef struct {
            u32_t id;
            const char *name;
        } Item;
        int item_init(Item *it, void (*cb)(int code));
        int log_printf(const char *fmt, ...);
        """
        type_decls, fns, skipped = gbind.parse_header_full(hdr)
        self.assertEqual(len(type_decls), 2)
        self.assertEqual(len(fns), 1)
        name, params, ret = fns[0]
        self.assertEqual(name, "item_init")
        self.assertEqual(params, ["it: *Item", "cb: fn(int)"])
        self.assertEqual(ret, "int")
        self.assertEqual(len(skipped), 1)
        self.assertEqual(skipped[0][0], "log_printf")


class TestGBindNasm(unittest.TestCase):
    def test_parse_nasm_macros_globals_and_annotations(self):
        asm = """
        [BITS 32]
        %macro ISR_NOERRCODE 1
            global isr%1
            isr%1:
                jmp isr_common
        %endmacro

        %macro IRQ 2
            global irq%1
            irq%1:
                jmp irq_common
        %endmacro

        ISR_NOERRCODE 0
        ISR_NOERRCODE 1
        IRQ 0, 32

        global syscall_int:function

        ; @gbind: fn(ptr: *u8)
        global load_gdt

        global load_idt ; @gbind: fn(ptr: *u8)
        global fast_memcpy ; @gbind: fn(dst: *u8, src: *u8, n: u32) -> void
        global read_tsc ; @gbind: fn() -> u64
        global halt ; @gbind: ignore
        """
        fns, skipped = gbind.parse_nasm(asm)
        by_name = {n: (p, r) for n, p, r in fns}
        self.assertIn("isr0", by_name)
        self.assertIn("isr1", by_name)
        self.assertIn("irq0", by_name)
        self.assertEqual(by_name["syscall_int"], ([], "void"))
        self.assertEqual(by_name["load_gdt"], (["ptr: *u8"], "void"))
        self.assertEqual(by_name["load_idt"], (["ptr: *u8"], "void"))
        self.assertEqual(by_name["fast_memcpy"], (["dst: *u8", "src: *u8", "n: u32"], "void"))
        self.assertEqual(by_name["read_tsc"], ([], "u64"))
        self.assertNotIn("halt", by_name)
        self.assertTrue(any(n == "halt" for n, _ in skipped))

    def test_cli_pub_exclude_and_multi_input(self):
        with tempfile.TemporaryDirectory() as td:
            asm_path = os.path.join(td, "stubs.asm")
            hdr_path = os.path.join(td, "ext.h")
            out_path = os.path.join(td, "bindings.g")
            with open(asm_path, "w", encoding="utf-8") as f:
                f.write("global isr0\nglobal halt\n; @gbind: fn(ptr: *u8)\nglobal load_idt\n")
            with open(hdr_path, "w", encoding="utf-8") as f:
                f.write("unsigned int c_helper(int x);\n")

            proc = subprocess.run(
                [
                    sys.executable,
                    os.path.join(ROOT, "tools", "gbind.py"),
                    asm_path,
                    hdr_path,
                    "--pub",
                    "--exclude",
                    "halt",
                    "-o",
                    out_path,
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            with open(out_path, encoding="utf-8") as f:
                out = f.read()
            self.assertIn("extern fn isr0()", out)
            self.assertIn("extern fn load_idt(ptr: *u8)", out)
            self.assertIn("extern fn c_helper(x: int) -> u32", out)
            self.assertNotIn("extern fn halt()", out)


if __name__ == "__main__":
    unittest.main()
