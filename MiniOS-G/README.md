# MiniOS-G v0.1.0

Nhân hệ điều hành x86 32-bit viết bằng ngôn ngữ **G** (`gc v0.31.0`), kế thừa tầng khởi động Assembly và bố cục liên kết 1 MiB từ `TreeOS/`.

## Cấu trúc thư mục

- `boot/Bootloader.asm` — Bootloader 2 tầng (MBR + stage 2, 4096 byte) nạp nhân từ LBA 8 vào `0x00100000`.
- `boot/entry.asm` — Điểm vào `_start`, header `0xDEADBEEF` (`v0.1.0`) và Multiboot 1 (`0x1BADB002`), xoá `.bss`, thiết lập ngăn xếp 32 KiB và gọi `kernel_main(magic, info)`.
- `boot/interrupts.asm` — Stubs ISR 0..31, IRQ 0..15, `INT 0x80` (`syscall_int`) và hàm trợ giúp CPU (`load_gdt`, `load_idt`, `switch_context`, atomics).
- `kernel/serial.g` — Trình điều khiển UART COM1 (`0x3F8`, 38400 8N1).
- `kernel/vga.g` — Màn hình văn bản VGA 80×25 (`0xB8000`) kèm con trỏ phần cứng.
- `kernel/gdt.g` — Bảng GDT 5 mục (Null, Kernel Code/Data, User Code/Data).
- `kernel/pic_pit.g` — 8259A PIC remap (`IRQ 0..15 -> INT 32..47`) và bộ đếm thời gian PIT 100 Hz.
- `kernel/idt.g` — Bảng IDT 256 mục và các hàm `@export` `isr_handler`, `irq_handler`, `syscall_handler`.
- `kernel/main.g` — Điểm vào `@export @noreturn fn kernel_main(magic: u32, info: u32)`.
- `linker.ld` — Liên kết nhân tại `0x00100000` (`.text.boot` đứng đầu, tối đa 448 KiB cho bootloader).

## Xây dựng & kiểm thử

```bash
cd MiniOS-G
make          # biên dịch bootloader + 6 module .g -> output/minios-g.img
make test     # kiểm tra chữ ký boot, header kernel, Multiboot 1 và ký hiệu ELF
make run-serial   # chạy trên QEMU (chế độ serial -nographic)
```
