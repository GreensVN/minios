# MiniOS-G v0.1.0

Nhân hệ điều hành x86 32-bit viết bằng ngôn ngữ **G** (`gc v0.42.0`), kế thừa tầng khởi động Assembly và bố cục liên kết 1 MiB từ `TreeOS/`.

## Cấu trúc thư mục

- `boot/Bootloader.asm` — Bootloader 2 tầng (MBR + stage 2, 4096 byte) nạp nhân từ LBA 8 vào `0x00100000`.
- `boot/entry.asm` — Điểm vào `_start`, header `0xDEADBEEF` (`v0.1.0`) và Multiboot 1 (`0x1BADB002`), xoá `.bss`, thiết lập ngăn xếp 32 KiB và gọi `kernel_main(magic, info)`.
- `boot/interrupts.asm` — Stubs ISR 0..31, IRQ 0..15, `INT 0x80` (`syscall_int`) và hàm trợ giúp CPU (`load_gdt`, `load_idt`, `switch_context`, atomics).
- `kernel/asm_bindings.g` — Khai báo `extern fn` tự động sinh từ `boot/interrupts.asm` bằng `gbind.py`.
- `kernel/serial.g` — Trình điều khiển UART COM1 (`0x3F8`, 38400 8N1).
- `kernel/vga.g` — Màn hình văn bản VGA 80×25 (`0xB8000`) kèm con trỏ phần cứng.
- `kernel/gdt.g` — Bảng GDT 5 mục (Null, Kernel Code/Data, User Code/Data).
- `kernel/pic_pit.g` — 8259A PIC remap (`IRQ 0..15 -> INT 32..47`) và bộ đếm thời gian PIT 100 Hz.
- `kernel/idt.g` — Bảng IDT 256 mục và các hàm `@export` `isr_handler`, `irq_handler`, `syscall_handler`.
- `kernel/kmem.g` — Trình quản lý bộ nhớ nhân 100% freestanding dùng thư viện lõi G (`core/mem`, `core/result`, `core/sync`, `core/fmt`, `core/collections`): 16 KiB `BumpAllocator`, 4 KiB `PoolAllocator` (64×64B), 128 khung trang vật lý 4 KiB qua `BitSet` PMM (`512 KiB` từ `0x00200000`), bảo vệ đồng bộ bằng `SpinLock`/`AtomicU32` và xuất các ký hiệu `kmem_init`, `kmem_alloc`, `kmem_alloc_count`, `kmem_is_locked`, `kmem_alloc_frame`, `kmem_free_frame`.
- `kernel/main.g` — Điểm vào `@export @noreturn fn kernel_main(magic: u32, info: u32)`.
- `linker.ld` — Liên kết nhân tại `0x00100000` (`.text.boot` đứng đầu, tối đa 448 KiB cho bootloader).

## Xây dựng & kiểm thử

```bash
cd MiniOS-G
make              # biên dịch bootloader + 7 module .g -> output/minios-g.img
make test         # chạy 16 kiểm tra: chữ ký boot, header kernel, Multiboot 1, giới hạn 448 KiB và ký hiệu ELF
make run-serial   # chạy trên QEMU (chế độ serial -nographic)
```
