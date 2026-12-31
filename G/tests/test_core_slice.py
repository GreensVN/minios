"""Kiểm thử G/lib/core/slice.g (find, position, any, all, count, fold) cả hosted & freestanding."""

import os
import struct
import subprocess
import sys
import tempfile
import unittest

G_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GC = [sys.executable, os.path.join(G_DIR, "gc")]


def _run(cmd, cwd=None):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)


class CoreSliceTests(unittest.TestCase):
    def test_hosted_verify_ir_and_opt(self):
        """core_slice.g vượt qua --verify-ir và chạy đúng với --opt-ir -O2."""
        case = os.path.join(G_DIR, "tests", "cases", "core_slice.g")
        rv = _run(GC + [case, "--verify-ir"])
        self.assertEqual(rv.returncode, 0, rv.stderr)
        with tempfile.TemporaryDirectory() as td:
            exe = os.path.join(td, "core_slice")
            rb = _run(GC + [case, "-o", exe, "--opt-ir", "-O2"])
            self.assertEqual(rb.returncode, 0, rb.stderr)
            rr = _run([exe])
            self.assertEqual(rr.returncode, 0, rr.stderr)
            self.assertEqual(rr.stdout.strip(), "core_slice ok")

    def test_freestanding_x86_32_opt_ir(self):
        """slice_find/position/any/all/count/fold biên dịch sạch sang ELF32/EM_386 freestanding."""
        code = """
import "core/slice"

@export
pub fn scan_irqs(mask: slice<u8>) -> u32 {
    let first = slice_find(mask, |b| b != 0).unwrap_or(0) as u32;
    let pos = slice_position(mask, |b| b == 7).unwrap_or(0) as u32;
    let n = slice_count(mask, |b| b > 0) as u32;
    let sum = slice_fold(mask, 0 as u32, |acc, b| acc + (b as u32));
    if slice_any(mask, |b| b == 7) && slice_all(mask, |b| b < 255) {
        return first + pos + n + sum;
    }
    return sum;
}
"""
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "fs_slice_ho.g")
            obj = os.path.join(td, "fs_slice_ho.o")
            with open(src, "w", encoding="utf-8") as f:
                f.write(code)
            r = _run(GC + [src, "-c", "--freestanding", "--target=x86_32-none", "--opt-ir", "-o", obj])
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(obj, "rb") as f:
                hdr = f.read(20)
            self.assertEqual(hdr[:4], b"\x7fELF")
            self.assertEqual(hdr[4], 1, "Phải là ELF32")
            self.assertEqual(struct.unpack("<H", hdr[18:20])[0], 3, "Phải là EM_386")


if __name__ == "__main__":
    unittest.main()
