"""Kiểm thử G v0.34.0: tệp cấu hình dự án g.toml và các lệnh gc init/build/run/check/test."""

import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from compiler import driver  # noqa: E402


class TestProjectManifestAndCLI(unittest.TestCase):
    def test_init_build_run_check_test_hosted(self):
        with tempfile.TemporaryDirectory() as td:
            proj_dir = os.path.join(td, "demo_app")
            self.assertEqual(driver.main(["init", "demo_app", "--dir", proj_dir]), 0)
            self.assertTrue(os.path.isfile(os.path.join(proj_dir, "g.toml")))
            self.assertTrue(os.path.isfile(os.path.join(proj_dir, "src", "main.g")))
            self.assertTrue(os.path.isfile(os.path.join(proj_dir, "tests", "basic_test.g")))

            # Không cho ghi đè nếu thiếu --force
            self.assertNotEqual(driver.main(["init", "demo_app", "--dir", proj_dir]), 0)

            self.assertEqual(driver.main(["check", "-C", proj_dir]), 0)
            self.assertEqual(driver.main(["build", "-C", proj_dir]), 0)
            out_bin = os.path.join(proj_dir, "build", "demo_app")
            self.assertTrue(os.path.isfile(out_bin))
            out = subprocess.check_output([out_bin], text=True).strip()
            self.assertIn("gcd(48, 18) = 6", out)

            self.assertEqual(driver.main(["run", "-C", proj_dir]), 0)
            self.assertEqual(driver.main(["test", "-C", proj_dir]), 0)

    def test_multifile_project_with_pub_and_test_filter(self):
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, "src"))
            os.makedirs(os.path.join(td, "tests"))
            with open(os.path.join(td, "g.toml"), "w", encoding="utf-8") as f:
                f.write(
                    '[package]\nname = "calc"\nversion = "0.2.0"\n'
                    'sources = ["src/ops.g", "src/main.g"]\n\n'
                    '[build]\nopt = "2"\nout_dir = "out"\n\n'
                    '[test]\ndir = "tests"\n'
                )
            with open(os.path.join(td, "src", "ops.g"), "w", encoding="utf-8") as f:
                f.write("pub fn mul_add(a: int, b: int, c: int) -> int { return a * b + c }\n")
            with open(os.path.join(td, "src", "main.g"), "w", encoding="utf-8") as f:
                f.write(
                    'import ops\nfn main() -> int {\n'
                    '    println("res={}", mul_add(6, 7, 1))\n'
                    '    return 0\n}\n'
                )
            with open(os.path.join(td, "tests", "ok_test.g"), "w", encoding="utf-8") as f:
                f.write('import core\nfn main() -> int { assert_eq(gcd(12, 8), 4); return 0 }\n')
            with open(os.path.join(td, "tests", "fail_test.g"), "w", encoding="utf-8") as f:
                f.write('fn main() -> int { return 1 }\n')

            self.assertEqual(driver.main(["build", "-C", td]), 0)
            bin_p = os.path.join(td, "out", "calc")
            self.assertEqual(subprocess.check_output([bin_p], text=True).strip(), "res=43")

            # Chạy toàn bộ test -> thất bại vì fail_test.g trả mã 1
            self.assertNotEqual(driver.main(["test", "-C", td]), 0)
            # Lọc chỉ chạy ok_test -> pass
            self.assertEqual(driver.main(["test", "-C", td, "--filter", "ok"]), 0)

    def test_freestanding_x86_32_project(self):
        with tempfile.TemporaryDirectory() as td:
            proj_dir = os.path.join(td, "mini_kern")
            self.assertEqual(
                driver.main(["init", "mini_kern", "--dir", proj_dir, "--freestanding"]),
                0,
            )
            self.assertEqual(driver.main(["build", "-C", proj_dir]), 0)
            obj_p = os.path.join(proj_dir, "build", "mini_kern.o")
            self.assertTrue(os.path.isfile(obj_p))
            with open(obj_p, "rb") as f:
                hdr = f.read(20)
            self.assertEqual(hdr[:4], b"\x7fELF")
            self.assertEqual(hdr[4], 1)  # ELFCLASS32
            self.assertEqual(int.from_bytes(hdr[18:20], "little"), 3)  # EM_386

            # gc test trên dự án freestanding biên dịch kiểm chứng sạch
            self.assertEqual(driver.main(["test", "-C", proj_dir]), 0)
            # gc run từ chối dự án freestanding một cách rõ ràng
            self.assertNotEqual(driver.main(["run", "-C", proj_dir]), 0)

    def test_missing_manifest_error(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertNotEqual(driver.main(["build", "-C", td]), 0)


if __name__ == "__main__":
    unittest.main()
