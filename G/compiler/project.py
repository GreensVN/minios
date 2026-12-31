"""
G Language - Trình quản lý dự án (g.toml) cho các lệnh:
    gc init   [tên] [--dir DIR] [--freestanding] [--force]
    gc build  [--manifest PATH] [-C DIR] [--release|--debug] [--target T]
    gc run    [--manifest PATH] [-C DIR] [--release|--debug] [-- args...]
    gc check  [--manifest PATH] [-C DIR] [--target T]
    gc test   [--manifest PATH] [-C DIR] [--filter SUBSTR] [--target T]

Đọc `g.toml` bằng `tomllib` (thư viện chuẩn Python 3.11+, không phụ thuộc ngoài).
"""

import argparse
import fnmatch
import os
import subprocess
import sys
import tempfile
import time

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    tomllib = None


MANIFEST_NAME = "g.toml"


class ProjectError(Exception):
    pass


def find_manifest(start_dir=None, explicit=None):
    """Tìm tệp g.toml từ thư mục hiện tại đi ngược lên thư mục cha."""
    if explicit:
        p = os.path.abspath(explicit)
        if os.path.isdir(p):
            p = os.path.join(p, MANIFEST_NAME)
        if not os.path.isfile(p):
            raise ProjectError(f"không tìm thấy tệp cấu hình dự án: '{explicit}'")
        return p
    cur = os.path.abspath(start_dir or os.getcwd())
    while True:
        cand = os.path.join(cur, MANIFEST_NAME)
        if os.path.isfile(cand):
            return cand
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    raise ProjectError(
        f"không tìm thấy '{MANIFEST_NAME}' trong thư mục hiện tại hoặc thư mục cha "
        f"(dùng 'gc init' để khởi tạo dự án mới)"
    )


def load_manifest(path):
    """Đọc và chuẩn hoá cấu hình từ tệp g.toml."""
    if tomllib is None:
        raise ProjectError("cần Python 3.11+ (module chuẩn 'tomllib') để đọc g.toml")
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except Exception as e:
        raise ProjectError(f"lỗi cú pháp trong '{path}': {e}")

    pkg = data.get("package")
    if not isinstance(pkg, dict) or not pkg.get("name"):
        raise ProjectError(f"'{path}' thiếu mục bắt buộc [package].name")

    root = os.path.dirname(os.path.abspath(path))
    bld = data.get("build") or {}
    tst = data.get("test") or {}
    if not isinstance(bld, dict) or not isinstance(tst, dict):
        raise ProjectError(f"'{path}': mục [build] và [test] phải là bảng TOML")

    name = str(pkg["name"]).strip()
    version = str(pkg.get("version", "0.1.0")).strip()
    entry = pkg.get("entry", "src/main.g")
    raw_sources = pkg.get("sources") or []
    if isinstance(raw_sources, str):
        raw_sources = [raw_sources]

    if raw_sources:
        sources = [os.path.normpath(os.path.join(root, s)) for s in raw_sources]
    else:
        sources = [os.path.normpath(os.path.join(root, str(entry)))]

    out_dir = os.path.normpath(os.path.join(root, str(bld.get("out_dir", "build"))))
    output = bld.get("output") or ""
    if output:
        output = os.path.normpath(os.path.join(root, str(output)))
    else:
        ext = ".o" if bld.get("compile_obj", False) else ""
        output = os.path.join(out_dir, name + ext)

    test_dir = os.path.normpath(os.path.join(root, str(tst.get("dir", "tests"))))
    test_pattern = str(tst.get("pattern", "")).strip()

    return {
        "manifest": os.path.abspath(path),
        "root": root,
        "name": name,
        "version": version,
        "sources": sources,
        "target": bld.get("target") or None,
        "freestanding": bool(bld.get("freestanding", False)),
        "opt": str(bld.get("opt", "2")),
        "opt_ir": bool(bld.get("opt_ir", False)),
        "compile_obj": bool(bld.get("compile_obj", False)),
        "warnings_as_errors": bool(bld.get("warnings_as_errors", False)),
        "no_checks": bool(bld.get("no_checks", False)),
        "out_dir": out_dir,
        "output": output,
        "libs": [str(x) for x in (bld.get("libs") or [])],
        "libdirs": [os.path.normpath(os.path.join(root, str(x))) for x in (bld.get("libdirs") or [])],
        "cflags": [str(x) for x in (bld.get("cflags") or [])],
        "test_dir": test_dir,
        "test_pattern": test_pattern,
    }


def _common_gc_flags(cfg, target_override=None, release=False, debug=False):
    flags = []
    tgt = target_override or cfg["target"]
    if tgt:
        flags += ["--target", tgt]
    if cfg["freestanding"]:
        flags.append("--freestanding")
    opt = "3" if release else ("0" if debug else cfg["opt"])
    flags += ["-O", opt]
    if release or cfg["opt_ir"]:
        flags.append("--opt-ir")
    if cfg["warnings_as_errors"]:
        flags.append("-W")
    if cfg["no_checks"]:
        flags.append("--no-checks")
    for lib in cfg["libs"]:
        flags += ["-l", lib]
    for ld in cfg["libdirs"]:
        flags += ["-L", ld]
    flags += list(cfg["cflags"])
    return flags


def _check_sources_exist(sources):
    for s in sources:
        if not os.path.isfile(s):
            raise ProjectError(f"không tìm thấy tệp nguồn khai báo trong g.toml: '{s}'")


def cmd_init(argv):
    ap = argparse.ArgumentParser(prog="gc init", description="Khởi tạo dự án ngôn ngữ G (g.toml)")
    ap.add_argument("name", nargs="?", default=None, help="tên dự án (mặc định: tên thư mục)")
    ap.add_argument("--dir", "-C", default=".", help="thư mục khởi tạo dự án")
    ap.add_argument("--freestanding", action="store_true",
                    help="khởi tạo dự án bare-metal/freestanding (target x86_32-none)")
    ap.add_argument("--force", action="store_true", help="ghi đè nếu g.toml đã tồn tại")
    args = ap.parse_args(argv)

    root = os.path.abspath(args.dir)
    os.makedirs(root, exist_ok=True)
    name = args.name or os.path.basename(root) or "g_project"
    manifest = os.path.join(root, MANIFEST_NAME)
    if os.path.exists(manifest) and not args.force:
        print(f"gc init: \033[1;31mlỗi:\033[0m '{manifest}' đã tồn tại (dùng --force để ghi đè)",
              file=sys.stderr)
        return 1

    os.makedirs(os.path.join(root, "src"), exist_ok=True)
    os.makedirs(os.path.join(root, "tests"), exist_ok=True)

    if args.freestanding:
        toml_txt = (
            f'[package]\nname = "{name}"\nversion = "0.1.0"\nentry = "src/main.g"\n\n'
            f'[build]\ntarget = "x86_32-none"\nfreestanding = true\n'
            f'compile_obj = true\nopt = "2"\nout_dir = "build"\n\n'
            f'[test]\ndir = "tests"\n'
        )
        main_txt = (
            "import \"core/bits\"\n\n"
            "static_assert(sizeof(usize) == 4, \"target 32-bit\")\n\n"
            "@export\n"
            "fn kernel_entry() -> u32 {\n"
            "    return align_up(4097, 4096) as u32\n"
            "}\n"
        )
        test_txt = (
            "import \"core/bits\"\n\n"
            "static_assert(sizeof(usize) == 4)\n\n"
            "@export\n"
            "fn test_align() -> u32 {\n"
            "    return align_up(100, 16) as u32\n"
            "}\n"
        )
    else:
        toml_txt = (
            f'[package]\nname = "{name}"\nversion = "0.1.0"\nentry = "src/main.g"\n\n'
            f'[build]\nopt = "2"\nout_dir = "build"\n\n'
            f'[test]\ndir = "tests"\n'
        )
        main_txt = (
            "import core\n\n"
            "fn main() -> int {\n"
            f'    println("Xin chào từ {name}! gcd(48, 18) = {{}}", gcd(48, 18))\n'
            "    return 0\n"
            "}\n"
        )
        test_txt = (
            "import core\n\n"
            "fn main() -> int {\n"
            '    assert_eq(gcd(48, 18), 6)\n'
            '    assert_eq(align_up(4097, 4096), 8192)\n'
            "    return 0\n"
            "}\n"
        )

    with open(manifest, "w", encoding="utf-8") as f:
        f.write(toml_txt)
    with open(os.path.join(root, "src", "main.g"), "w", encoding="utf-8") as f:
        f.write(main_txt)
    with open(os.path.join(root, "tests", "basic_test.g"), "w", encoding="utf-8") as f:
        f.write(test_txt)

    print(f"gc: \033[32mđã khởi tạo dự án '{name}'\033[0m tại {root}")
    return 0


def _build_project(cfg, target_override=None, release=False, debug=False, extra=None):
    from . import driver
    _check_sources_exist(cfg["sources"])
    os.makedirs(cfg["out_dir"], exist_ok=True)

    argv = list(cfg["sources"])
    flags = _common_gc_flags(cfg, target_override=target_override,
                             release=release, debug=debug)
    if cfg["compile_obj"]:
        flags.append("-c")
        if len(cfg["sources"]) == 1:
            flags += ["-o", cfg["output"]]
    else:
        flags += ["-o", cfg["output"]]
    if extra:
        flags += list(extra)

    return driver.main(argv + flags)


def cmd_build(argv):
    ap = argparse.ArgumentParser(prog="gc build", description="Biên dịch dự án theo g.toml")
    ap.add_argument("--manifest", default=None, help="đường dẫn tới g.toml")
    ap.add_argument("-C", "--dir", default=None, help="thư mục dự án")
    ap.add_argument("--release", action="store_true", help="biên dịch tối ưu cao (-O3 --opt-ir)")
    ap.add_argument("--debug", action="store_true", help="biên dịch không tối ưu (-O0)")
    ap.add_argument("--target", default=None, help="ghi đè target trong g.toml")
    args, extra = ap.parse_known_args(argv)
    if extra and extra[0] == "--":
        extra = extra[1:]

    mpath = find_manifest(args.dir, args.manifest)
    cfg = load_manifest(mpath)
    return _build_project(cfg, target_override=args.target,
                          release=args.release, debug=args.debug, extra=extra)


def cmd_run(argv):
    ap = argparse.ArgumentParser(prog="gc run", description="Biên dịch và chạy dự án theo g.toml")
    ap.add_argument("--manifest", default=None, help="đường dẫn tới g.toml")
    ap.add_argument("-C", "--dir", default=None, help="thư mục dự án")
    ap.add_argument("--release", action="store_true", help="biên dịch tối ưu cao trước khi chạy")
    ap.add_argument("--debug", action="store_true", help="biên dịch -O0 trước khi chạy")
    ap.add_argument("--target", default=None, help="ghi đè target trong g.toml")
    if "--" in argv:
        idx = argv.index("--")
        own_argv, prog_args = argv[:idx], argv[idx + 1:]
    else:
        own_argv, prog_args = argv, []
    args = ap.parse_args(own_argv)

    mpath = find_manifest(args.dir, args.manifest)
    cfg = load_manifest(mpath)
    if cfg["freestanding"] or cfg["compile_obj"]:
        raise ProjectError(
            "không thể dùng 'gc run' cho dự án freestanding/compile_obj — "
            "hãy dùng 'gc build' hoặc 'gc test'"
        )
    rc = _build_project(cfg, target_override=args.target,
                        release=args.release, debug=args.debug)
    if rc != 0:
        return rc
    out = cfg["output"]
    print(f"gc: chạy {out}\n" + "-" * 44)
    sys.stdout.flush()
    proc = subprocess.run([out] + prog_args)
    print("-" * 44 + f"\ngc: chương trình kết thúc với mã {proc.returncode}")
    return proc.returncode


def _discover_tests(cfg, filt=None):
    tdir = cfg["test_dir"]
    if not os.path.isdir(tdir):
        return []
    pat = cfg["test_pattern"]
    found = []
    for root, _, files in os.walk(tdir):
        for fn in sorted(files):
            if not fn.endswith(".g"):
                continue
            if pat:
                matched = fnmatch.fnmatch(fn, pat)
            else:
                matched = fnmatch.fnmatch(fn, "*_test.g") or fnmatch.fnmatch(fn, "test_*.g")
            if not matched:
                continue
            full = os.path.join(root, fn)
            rel = os.path.relpath(full, cfg["root"])
            if filt and filt not in rel and filt not in fn:
                continue
            found.append((rel, full))
    return sorted(found, key=lambda x: x[0])


def cmd_check(argv):
    from . import driver
    ap = argparse.ArgumentParser(prog="gc check", description="Kiểm tra kiểu toàn bộ dự án theo g.toml")
    ap.add_argument("--manifest", default=None, help="đường dẫn tới g.toml")
    ap.add_argument("-C", "--dir", default=None, help="thư mục dự án")
    ap.add_argument("--target", default=None, help="ghi đè target trong g.toml")
    args = ap.parse_args(argv)

    mpath = find_manifest(args.dir, args.manifest)
    cfg = load_manifest(mpath)
    _check_sources_exist(cfg["sources"])

    flags = ["--check"]
    tgt = args.target or cfg["target"]
    if tgt:
        flags += ["--target", tgt]
    if cfg["freestanding"]:
        flags.append("--freestanding")
    if cfg["warnings_as_errors"]:
        flags.append("-W")

    g_sources = [s for s in cfg["sources"] if s.endswith(".g")]
    rc = driver.main(g_sources + flags)
    if rc != 0:
        return rc
    for _, tpath in _discover_tests(cfg):
        rc = driver.main([tpath] + flags)
        if rc != 0:
            return rc
    return 0


def cmd_test(argv):
    from . import driver
    ap = argparse.ArgumentParser(prog="gc test", description="Chạy bộ kiểm thử dự án theo g.toml")
    ap.add_argument("--manifest", default=None, help="đường dẫn tới g.toml")
    ap.add_argument("-C", "--dir", default=None, help="thư mục dự án")
    ap.add_argument("--filter", "-k", default=None, help="chỉ chạy các tệp test chứa chuỗi này")
    ap.add_argument("--target", default=None, help="ghi đè target trong g.toml")
    args = ap.parse_args(argv)

    mpath = find_manifest(args.dir, args.manifest)
    cfg = load_manifest(mpath)
    tests = _discover_tests(cfg, filt=args.filter)
    if not tests:
        print(f"gc test: không tìm thấy tệp kiểm thử nào trong '{cfg['test_dir']}'")
        return 0

    base_flags = _common_gc_flags(cfg, target_override=args.target)
    passed = 0
    failed = 0
    t0 = time.monotonic()

    with tempfile.TemporaryDirectory(prefix="gc_test_") as td:
        for idx, (rel, tpath) in enumerate(tests):
            out_bin = os.path.join(td, f"t{idx}" + (".o" if cfg["freestanding"] else ""))
            build_flags = list(base_flags)
            if cfg["freestanding"]:
                build_flags += ["-c", "-o", out_bin]
            else:
                build_flags += ["-o", out_bin]
            rc = driver.main([tpath] + build_flags)
            if rc != 0:
                print(f"\033[1;31mFAIL\033[0m  {rel}  (lỗi biên dịch)")
                failed += 1
                continue
            if cfg["freestanding"]:
                print(f"\033[32mPASS\033[0m  {rel}  (freestanding compile)")
                passed += 1
                continue
            proc = subprocess.run([out_bin], capture_output=True, text=True)
            if proc.returncode == 0:
                print(f"\033[32mPASS\033[0m  {rel}")
                passed += 1
            else:
                print(f"\033[1;31mFAIL\033[0m  {rel}  (mã thoát {proc.returncode})")
                if proc.stdout.strip():
                    print(proc.stdout.rstrip())
                if proc.stderr.strip():
                    print(proc.stderr.rstrip(), file=sys.stderr)
                failed += 1

    dt = time.monotonic() - t0
    print("-" * 44)
    print(f"gc test ({cfg['name']} v{cfg['version']}): "
          f"\033[32m{passed} pass\033[0m, \033[1;31m{failed} fail\033[0m  ({dt:.2f}s)")
    return 0 if failed == 0 else 1


def run_subcommand(cmd, argv):
    handlers = {
        "init": cmd_init,
        "build": cmd_build,
        "run": cmd_run,
        "check": cmd_check,
        "test": cmd_test,
    }
    try:
        return handlers[cmd](argv)
    except ProjectError as e:
        print(f"gc {cmd}: \033[1;31mlỗi:\033[0m {e}", file=sys.stderr)
        return 1
