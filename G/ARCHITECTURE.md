# Kiến trúc trình biên dịch G (v0.42.0)

Tài liệu này mô tả **kiến trúc hiện tại** của trình biên dịch ngôn ngữ G sau khi hoàn tất chuyển đổi sang pipeline trung tâm hóa qua IR, tách gói các mô-đun lõi (`checker/`, `irgen/`, `glsp/`), hỗ trợ Capturing Closures không dùng heap và bộ Traits chuẩn tĩnh (`Eq`, `Ord`, `Copy`, `Drop`).

---

## 1. Tổng quan Pipeline biên dịch

```text
nguồn .g  (+ asm/C header qua gbind.py)
   ↓  lexer.py            (330 dòng)    token + ASI (tự động chèn dấu chấm phẩy)
   ↓  parser.py         (1.256 dòng)    AST, khử đường cú pháp (if-expr, destructuring, ::, lambda)
   ↓  driver.py         (1.105 dòng)    nạp module (import / project.py g.toml), điều phối pipeline
   ↓  checker/          (6.618 dòng)    kiểm tra kiểu, comptime, generics/monomorph, traits, closure env
   ↓  memcheck.py         (608 dòng)    kiểm tra an toàn bộ nhớ, sử dụng sau di chuyển / thoát stack
   ↓  irgen/            (2.818 dòng)    hạ AST + chú thích kiểu → SSA-like IR (ir.py, irverify.py)
   ↓  iropt.py          (1.141 dòng)    tối ưu IR: SROA, devirtualize closure, inlining, constant folding, DCE
   ├→ backend_c_ir.py   (1.209 dòng)    IR → C99 + g_runtime.h → gcc/clang (Host & MiniOS-G x86_32-none)
   ├→ backend_llvm.py   (1.071 dòng)    IR → LLVM IR dạng văn bản (.ll) → clang/llc
   └→ interp.py         (1.251 dòng)    thông dịch trực tiếp IR (dùng cho kiểm chứng opt-diff)
```

### Quy ước phân tầng cốt lõi
- **`types.py` (227 dòng)** định nghĩa `GType` (biểu diễn kiểu đã phân giải), dùng chung giữa `checker/`, `layout.py`, `irgen/` và các backend.
- **`target.py` (208 dòng) & `layout.py` (215 dòng)** tính kích thước, căn lề (`@packed`, `@align(N)`) và độ rộng con trỏ (`usize`/`isize`) theo đích biên dịch (bao gồm `x86_32-none` freestanding cho `MiniOS-G`).
- **`ir.py` (343 dòng) & `irverify.py` (252 dòng)** là ranh giới cứng giữa frontend và backend: mọi tính năng ngôn ngữ bậc cao (generic, trait, tagged enum, closure, `defer`/`Drop`) đều được hạ hoàn toàn trước khi rời `irgen/`, nên cả 3 backend chỉ cần dịch tập lệnh IR gọn và thống nhất.

---

## 2. Cấu trúc các gói & mô-đun chính

### 2.1. `G/compiler/checker/` (11 mô-đun, 6.618 dòng)
Tách từ `checker.py` đơn khối theo kiến trúc Mixin hợp nhất trong `Checker`:

| Mô-đun | Dòng | Trách nhiệm chính |
| --- | ---: | --- |
| `__init__.py` | 214 | Khởi tạo bảng ký hiệu (`Checker`), thứ tự chạy các pha, cơ chế phục hồi đa lỗi `_recover`. |
| `common.py` | 233 | Hằng số builtin/libc/OS intrinsics, lớp `CheckError`/`CheckErrors`, gợi ý tên gần đúng (`suggest`). |
| `comptime.py` | 354 | Bộ thông dịch `comptime` (gấp hằng cho cỡ mảng, `const`, `@static_assert`). |
| `decls.py` | 588 | Thu thập khai báo kiểu, hàm, biến toàn cục, đăng ký 4 Traits chuẩn tĩnh (`Eq`, `Ord`, `Copy`, `Drop`), kiểm tra `impl` và `Self`. |
| `typesys.py` | 595 | Phân giải `TypeNode` → `GType`, tương thích kiểu, kiểm tra loại trừ lẫn nhau `Copy` vs `Drop` và kiểm tra đệ quy trường `Copy`. |
| `generics.py` | 767 | Nhân bản đơn hình hóa (monomorphization) cho hàm, struct, enum và `impl` generic kèm kiểm tra ràng buộc trait (`T: Ord + Eq`). |
| `builtins.py` | 951 | Kiểm tra builtin, format string (`fmt_spec.py`), OS intrinsics (port I/O, CR0–CR4, MSR, `invlpg`, `wbinvd`). |
| `stmts.py` | 1.013 | Kiểm tra thân hàm, câu lệnh điều khiển, `match` (kiểm tra vét cạn tagged enum), `defer`, `for`, gán giá trị. |
| `exprs.py` | 745 | Suy luận kiểu biểu thức lõi, truy cập trường/mảng/slice, khởi tạo struct, `try` và method dựng sẵn trên `str`. |
| `closures.py` | 704 | Suy luận kiểu Lambda và Capturing Closures (quét/viết lại biến capture, tổng hợp `__closure_env_N` / `__closure_fn_N`). |
| `ops.py` | 403 | Toán tử hai ngôi/một ngôi, kiểm tra miền số nguyên, điều kiện rẽ nhánh và dispatch tĩnh `Eq::eq` / `Ord::cmp`. |

### 2.2. `G/compiler/irgen/` (8 mô-đun, 2.818 dòng)
Hạ AST đã được `Checker` kiểm duyệt sang IR tuyến tính:

| Mô-đun | Dòng | Trách nhiệm chính |
| --- | ---: | --- |
| `__init__.py` | 172 | Điều phối sinh IR cấp chương trình, sinh khai báo struct/tagged enum/closure env. |
| `common.py` | 91 | Tiện ích quản lý thanh ghi ảo, nhãn khối cơ bản và ánh xạ kiểu IR. |
| `decls.py` | 400 | Sinh IR cho hàm, phương thức, biến toàn cục, adapter closure không capture. |
| `stmts.py` | 396 | Sinh IR cho câu lệnh, quản lý ngăn xếp `self.defers` LIFO và tự động chèn `_AutoDrop` (gọi `Drop::drop` khi rời scope, chuyển quyền sở hữu ở `return x`, huỷ giá trị cũ khi gán lại, dọn dẹp sớm ở `try`). |
| `exprs.py` | 593 | Sinh IR cho biểu thức, truy cập trường/mảng/slice, khởi tạo struct và closure environment trên stack. |
| `calls.py` | 269 | Sinh lời gọi hàm trực tiếp, lời gọi qua con trỏ hàm 1-word `fn(...)`, lời gọi fat closure 2-word `Fn(...)` và trait method. |
| `match.py` | 500 | Sinh bảng nhảy / chuỗi kiểm tra thẻ (tag) và giải nén payload cho `match` trên tagged enum. |
| `fmt.py` | 399 | Hạ lệnh định dạng chuỗi (`print`/`println`/`format`) xuống lời gọi runtime tối giản. |

### 2.3. Tối ưu IR, Backend & Runtime
- **`iropt.py` (1.141 dòng)**: Chạy các pass tối ưu trên IR gồm SROA (tách struct/closure env cục bộ thành thanh ghi vô hướng), devirtualization cho closure đã biết đích gọi, function inlining, gấp hằng (kể cả tagged enum) và loại bỏ mã chết (DCE).
- **`backend_c_ir.py` (1.209 dòng)** + **`G/runtime/g_runtime.h` (893 dòng)**: Backend mặc định, hỗ trợ cả host và biên dịch freestanding (`--freestanding --target=x86_32-none`) không phụ thuộc libc.
- **`backend_llvm.py` (1.071 dòng)**: Sinh LLVM IR dạng văn bản (không khoá cứng API `llvmlite`), đã hỗ trợ tagged enum và capturing closures.
- **`interp.py` (1.251 dòng)**: Thực thi trực tiếp IR trong Python, dùng làm oracle đối chiếu trong bộ kiểm thử `opt-diff` (so sánh kết quả trước và sau `iropt`).

### 2.4. Thư viện chuẩn & Công cụ (`G/lib/`, `G/tools/`)
- **`G/lib/`**: Tách thành `core.g` (100% freestanding, không libc/heap, chạy trực tiếp trong `MiniOS-G`) gồm `core/algo.g`, `core/bits.g` (popcount SWAR không libgcc), `core/char.g`, `core/math.g`, `core/option.g` & `core/result.g` (đầy đủ combinators `Option<T>`/`Result<T, E>`), `core/mem.g` (`MemAllocator`, `BumpAllocator`, `PoolAllocator`, `FixedVec<T>`, `FixedString`), `core/sync.g` (`AtomicU32`, `AtomicBool`, `SpinLock`), `core/fmt.g`, `core/iter.g` (`RangeIter`, `SliceIter<T>`), `core/ringbuf.g` (`RingBuf64`, `RingBuf<T>`), `core/collections.g` (`BitSet`, `FixedMap<K, V>`), `core/slice.g`, và `std.g` cho môi trường host.
- **`G/tools/glsp/` (8 mô-đun)**: Language Server chuẩn LSP 3.17 (diagnostics, quickfix, hover, go-to-definition, completion, documentSymbol, references, rename, signatureHelp, formatting, semanticTokens/full, `textDocument/inlayHint`, `workspace/symbol`).
- **`G/tools/gbind.py` (556 dòng)**: Đọc biểu tượng từ tệp NASM (`.asm`) và C header để tự động sinh khai báo `extern fn` (đã thay thế toàn bộ 60 khai báo thủ công trong `MiniOS-G/kernel/asm_bindings.g`).
- **`G/tools/gfmt.py`**: Công cụ định dạng mã nguồn G chuẩn thống nhất (hỗ trợ lời gọi generic `<T>(...)`/`<T>::`, thụt lề chuỗi `.method(...)` nhiều dòng, chế độ `--check`/`--diff`/`--stdin`).

---

## 3. Quy ước ABI cho các tính năng cốt lõi (v0.42.0)

1. **Capturing Closures không dùng heap (`Fn` vs `fn`)**:
   - `fn(P...) -> R` giữ nguyên là con trỏ hàm 1-word tương thích hoàn toàn C-ABI (truyền trực tiếp sang C/NASM hoặc làm interrupt handler).
   - `Fn(P...) -> R` là kiểu fat closure 2-word `{ __fn, __env }`. Khi closure bắt biến cục bộ, `Checker` tổng hợp struct môi trường `__closure_env_N` cấp phát ngay trên stack và hàm cầu nối `__closure_fn_N(env*, P...) -> R`. Hàm thường truyền vào vị trí `Fn(...)` tự động đi qua adapter bỏ qua `__env`.
2. **Traits chuẩn tĩnh (`Eq`, `Ord`, `Copy`, `Drop`)**:
   - Được đăng ký sẵn trong `Checker` (vẫn cho phép người dùng tự khai báo đè) và phân giải hoàn toàn lúc biên dịch (static dispatch, không vtable động).
   - `Copy` và `Drop` loại trừ lẫn nhau ở thời điểm kiểm kiểu; `Copy` kiểm tra đệ quy mọi trường thành viên.
   - `Drop::drop` gắn trực tiếp vào ngăn xếp `defer` LIFO trong `irgen/stmts.py`, bảo đảm thứ tự huỷ xen kẽ chính xác giữa `defer` tường minh và `_AutoDrop` tự động.

---

## 4. Đích kiểm chứng Freestanding (`MiniOS-G`) & Bộ kiểm thử

- **`MiniOS-G/`**: Hạt nhân x86-32 viết bằng G (`vga.g`, `serial.g`, `gdt.g`, `pic_pit.g`, `idt.g`, `kmem.g`, `main.g`, `asm_bindings.g`) liên kết với bootloader và stub ngắt NASM (`Bootloader.asm`, `entry.asm`, `interrupts.asm`), biên dịch hoàn toàn bằng `G` ở chế độ `--freestanding --target=x86_32-none` (`kernel.bin` = 77.840 byte <= 448 KiB).
- **Bộ kiểm thử (590/590 ca đạt)**: Gồm 187 kiểm thử đơn vị (`unittest`), 258 kiểm thử ngôn ngữ (`run_tests.sh`), 104 ca đối chiếu tối ưu (`run_opt_diff.sh`), 25 kiểm thử target/freestanding (`run_target.sh`) và 16 kiểm tra nhị phân/ELF trên `MiniOS-G`.

---

## 5. Nợ kỹ thuật hiện tại & hướng phát triển (v0.38.0 – v0.40.0)

1. **Tách quản lý dự án khỏi `G/compiler/driver.py` (1.105 dòng)**: Chuyển logic phân giải đồ thị module và `g.toml` sang `project.py`.
2. **v0.38.0 – v0.38.5**: Nâng cấp escape analysis trong `memcheck.py` (chặn tham chiếu closure/slice thoát stack), bổ sung `core/result.g`, `core/mem.g` (Trait `Allocator`, `BumpAllocator`, `FixedVec<T, N>`), `core/iter.g` và `core/str.g`.
3. **v0.39.0 – v0.40.0**: Đồng bộ 100% parity giữa `backend_llvm.py` và `backend_c_ir.py`, phát thông tin gỡ lỗi DWARF (`-g`) cho GDB/QEMU và nâng cấp `glsp` + `g.toml` workspace.

## 6. Tiến hóa kiến trúc G (v0.38.0 – v0.42.0)

* **v0.38.0**: Tách `checker/exprs.py` thành `exprs.py`, `closures.py`, `ops.py`; bổ sung `core/result.g`, `core/mem.g` (`MemAllocator`, `BumpAllocator`, `PoolAllocator`, `FixedVec<T>`, `FixedString`), phân tích thoát stack `W0205` (`memcheck.py`) và tích hợp `MiniOS-G/kernel/kmem.g`.
* **v0.39.0**: Hỗ trợ đầy đủ `struct` chứa trường `Fn(...)` closure (kèm `W0205` và phát mã C/LLVM); bổ sung `core/sync.g` (`AtomicU32`, `AtomicBool`, `SpinLock`), `core/fmt.g`, `vol_read`/`vol_write` trong `backend_llvm.py`, lọc dương tính giả `W0205` theo kiểu (`_type_may_hold_ref`), và tích hợp `SpinLock` + `core/fmt` vào `MiniOS-G/kernel/kmem.g`.
* **v0.40.0**: Hoàn thiện bộ combinators cho `Option<T>` và `Result<T, E>` (`or`, `or_else`, `and`, `xor`, `ok_or_else`, `map_or`, `map_or_else`, `is_some_and`, `is_ok_and`, `is_err_and`, `inspect`, `inspect_err`, `option_flatten`, `option_zip_with`, `result_transpose`); bổ sung `core/iter.g` (`RangeIter`, `SliceIter<T>`); hỗ trợ chuỗi gọi `.method(...)` nhiều dòng trong `lexer.py` và sửa lỗi đánh giá hai lần đối số `assert_*`/`check_*` trong `irgen/fmt.py`.
* **v0.41.0**: Nâng cấp `core/ringbuf.g` với `RingBuf<T>` generic; bổ sung `core/collections.g` (`BitSet`, `FixedMap<K, V>`); thay `popcount` sang SWAR 32-bit O(1) không phụ thuộc `libgcc` (`__popcountdi2`) và tích hợp `BitSet` PMM (128 khung trang 4 KiB) vào `MiniOS-G/kernel/kmem.g`.
* **v0.42.0**: Nâng cấp `gfmt.py` (lời gọi generic `<T>(...)`/`<T>::` và thụt lề chuỗi `.method(...)` nhiều dòng) cùng `glsp` LSP 3.17 (`textDocument/inlayHint` và `workspace/symbol`).
