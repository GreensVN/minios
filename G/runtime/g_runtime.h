/* === G Language Runtime ===
 * Header nền tảng tự động include vào mọi chương trình G.
 * Cầu nối tới thư viện chuẩn C + các tiện ích lấy cảm hứng từ Rust/Zig.
 *
 * Hai chế độ:
 *   - HOSTED (mặc định): liên kết libc đầy đủ (stdio/stdlib/string/math/...).
 *   - FREESTANDING (-DG_FREESTANDING, bật bởi 'gc --freestanding'): KHÔNG libc —
 *     dùng để viết hệ điều hành/kernel/firmware. Chỉ các header tuân thủ
 *     freestanding (stdint/stddef/stdbool) được nạp; runtime tự cài memcpy/
 *     memset/memmove/memcmp (trình biên dịch C có thể sinh lời gọi tới chúng) và
 *     g_panic/halt. Không có heap (g_alloc), in ấn (print), hay đọc stdin.
 */
#ifndef G_RUNTIME_H
#define G_RUNTIME_H

/* ---- G_INL: 'static inline' bình thường, NHƯNG dịch được thành định nghĩa
 * ngoài-dòng khi cần. Backend LLVM sinh object không thấy hàm 'static inline'
 * của header, nên nó biên dịch một shim với '-DG_RUNTIME_OUTLINE=1' để cùng
 * header này phát ra ký hiệu thật. Một nguồn, hai cách dùng — không phải chép
 * tay danh sách hàm (danh sách chép tay chắc chắn sẽ trôi lệch). */
#if defined(G_RUNTIME_OUTLINE)
#define G_INL
#else
#define G_INL static inline
#endif

/* Header tuân thủ freestanding (C11 §4) — an toàn ở mọi chế độ. */
#include <stdint.h>
#include <stddef.h>
#include <stdbool.h>

/* ===================================================================== */
/*  INTRINSICS phần cứng/CPU — luôn sẵn có (kể cả freestanding).          */
/*  Nền tảng để viết hệ điều hành: cổng I/O, điều khiển CPU, thao tác bit.*/
/* ===================================================================== */

/* ---- Đọc/ghi BỘ NHỚ qua 'volatile' (MMIO) ----
 * Trình biên dịch không được tối ưu bỏ các truy cập này (thanh ghi phần cứng
 * ánh xạ vào bộ nhớ có thể đổi giá trị ngoài tầm kiểm soát của CPU). Cài đặt
 * cụ thể do codegen sinh: '*(volatile T*)p'. (Xem builtin vol_read/vol_write.) */

/* ---- Thao tác bit an toàn (bao bọc __builtin_*; UB-trên-0 được xử lý) ---- */
G_INL int g_popcount32(uint32_t x) {
    x = x - ((x >> 1) & 0x55555555u);
    x = (x & 0x33333333u) + ((x >> 2) & 0x33333333u);
    x = (x + (x >> 4)) & 0x0F0F0F0Fu;
    return (int)((x * 0x01010101u) >> 24);
}
G_INL int g_popcount(uint64_t x) {
    return g_popcount32((uint32_t)x) + g_popcount32((uint32_t)(x >> 32));
}
G_INL int g_clz(uint64_t x) { return x ? __builtin_clzll(x) : 64; }
G_INL int g_ctz(uint64_t x) { return x ? __builtin_ctzll(x) : 64; }
G_INL uint16_t g_bswap16(uint16_t x) { return __builtin_bswap16(x); }
G_INL uint32_t g_bswap32(uint32_t x) { return __builtin_bswap32(x); }
G_INL uint64_t g_bswap64(uint64_t x) { return __builtin_bswap64(x); }
G_INL uint64_t g_rotl64(uint64_t x, unsigned n) {
    n &= 63u; return n ? ((x << n) | (x >> (64 - n))) : x;
}
G_INL uint64_t g_rotr64(uint64_t x, unsigned n) {
    n &= 63u; return n ? ((x >> n) | (x << (64 - n))) : x;
}

/* ---- Điều khiển CPU & cổng I/O (x86) ----
 * Các lệnh ĐẶC QUYỀN (hlt/cli/sti/in/out) chỉ chạy ở ring 0 (kernel) — gọi từ
 * không gian người dùng sẽ #GP (SIGSEGV). 'pause'/'nop'/'rdtsc' thì luôn dùng
 * được. Trên kiến trúc khác x86, các hàm đặc quyền là no-op an toàn để mã vẫn
 * biên dịch (cổng I/O không tồn tại ngoài x86). */
#if defined(__x86_64__) || defined(__i386__)
G_INL void g_hlt(void)   { __asm__ __volatile__("hlt"); }
G_INL void g_cli(void)   { __asm__ __volatile__("cli"); }
G_INL void g_sti(void)   { __asm__ __volatile__("sti"); }
G_INL void g_pause(void) { __asm__ __volatile__("pause"); }
G_INL void g_nop(void)   { __asm__ __volatile__("nop"); }
G_INL void g_breakpoint(void) { __asm__ __volatile__("int3"); }
G_INL uint64_t g_rdtsc(void) {
    uint32_t lo, hi;
    __asm__ __volatile__("rdtsc" : "=a"(lo), "=d"(hi));
    return ((uint64_t)hi << 32) | lo;
}
G_INL void g_outb(uint16_t port, uint8_t val) {
    __asm__ __volatile__("outb %0, %1" : : "a"(val), "Nd"(port));
}
G_INL void g_outw(uint16_t port, uint16_t val) {
    __asm__ __volatile__("outw %0, %1" : : "a"(val), "Nd"(port));
}
G_INL void g_outl(uint16_t port, uint32_t val) {
    __asm__ __volatile__("outl %0, %1" : : "a"(val), "Nd"(port));
}
G_INL uint8_t g_inb(uint16_t port) {
    uint8_t r; __asm__ __volatile__("inb %1, %0" : "=a"(r) : "Nd"(port)); return r;
}
G_INL uint16_t g_inw(uint16_t port) {
    uint16_t r; __asm__ __volatile__("inw %1, %0" : "=a"(r) : "Nd"(port)); return r;
}
G_INL uint32_t g_inl(uint16_t port) {
    uint32_t r; __asm__ __volatile__("inl %1, %0" : "=a"(r) : "Nd"(port)); return r;
}
G_INL void g_io_wait(void) {  /* trễ ~1us bằng ghi vào cổng không dùng */
    __asm__ __volatile__("outb %%al, $0x80" : : "a"((uint8_t)0));
}
/* ---- Thanh ghi điều khiển / TLB / cache / MSR (đặc quyền, ring 0) ----
 * Nền tảng để bật phân trang (CR3), chế độ bảo vệ/long mode (CR0/CR4), và đọc
 * /ghi MSR (vd EFER, APIC base). Dùng 'unsigned long' (đúng độ rộng word: 32-bit
 * trên i386, 64-bit trên x86_64) rồi mở rộng về uint64_t cho giao diện G đồng
 * nhất. CR2 chỉ-đọc (địa chỉ lỗi trang) nên không có g_write_cr2. */
G_INL uint64_t g_read_cr0(void) { unsigned long v; __asm__ __volatile__("mov %%cr0, %0" : "=r"(v)); return (uint64_t)v; }
G_INL uint64_t g_read_cr2(void) { unsigned long v; __asm__ __volatile__("mov %%cr2, %0" : "=r"(v)); return (uint64_t)v; }
G_INL uint64_t g_read_cr3(void) { unsigned long v; __asm__ __volatile__("mov %%cr3, %0" : "=r"(v)); return (uint64_t)v; }
G_INL uint64_t g_read_cr4(void) { unsigned long v; __asm__ __volatile__("mov %%cr4, %0" : "=r"(v)); return (uint64_t)v; }
G_INL void g_write_cr0(uint64_t v) { __asm__ __volatile__("mov %0, %%cr0" : : "r"((unsigned long)v) : "memory"); }
G_INL void g_write_cr3(uint64_t v) { __asm__ __volatile__("mov %0, %%cr3" : : "r"((unsigned long)v) : "memory"); }
G_INL void g_write_cr4(uint64_t v) { __asm__ __volatile__("mov %0, %%cr4" : : "r"((unsigned long)v) : "memory"); }
G_INL void g_invlpg(void* addr) { __asm__ __volatile__("invlpg (%0)" : : "r"(addr) : "memory"); }
G_INL void g_wbinvd(void) { __asm__ __volatile__("wbinvd" : : : "memory"); }
G_INL uint64_t g_rdmsr(uint32_t msr) {
    uint32_t lo, hi;
    __asm__ __volatile__("rdmsr" : "=a"(lo), "=d"(hi) : "c"(msr));
    return ((uint64_t)hi << 32) | lo;
}
G_INL void g_wrmsr(uint32_t msr, uint64_t val) {
    uint32_t lo = (uint32_t)val, hi = (uint32_t)(val >> 32);
    __asm__ __volatile__("wrmsr" : : "a"(lo), "d"(hi), "c"(msr));
}
#else
/* ---- NGOÀI x86 ----
 * Trước đây khối này định nghĩa MỌI intrinsic x86 thành no-op im lặng, nên
 * 'outb(0x3F8, c)' trên aarch64 biên dịch sạch rồi KHÔNG LÀM GÌ — một driver
 * chết lặng, không cảnh báo. Nay:
 *   - thứ CÓ tương đương thật (spin hint, hlt-như-wfi) thì cài đúng;
 *   - thứ KHÔNG tồn tại (cổng I/O, CR, MSR) thì KHÔNG định nghĩa nữa.
 * Checker của G chặn chúng theo NĂNG LỰC TARGET (compiler/target.py) trước khi
 * tới đây; nếu vì lý do nào đó vẫn lọt xuống, lỗi liên kết C còn tốt hơn nhiều
 * so với một no-op âm thầm. */
#if defined(__aarch64__)
G_INL void g_hlt(void)   { __asm__ __volatile__("wfi"); }
G_INL void g_pause(void) { __asm__ __volatile__("yield"); }
G_INL void g_breakpoint(void) { __asm__ __volatile__("brk #0"); }
G_INL uint64_t g_rdtsc(void) {
    uint64_t v; __asm__ __volatile__("mrs %0, cntvct_el0" : "=r"(v)); return v;
}
G_INL void g_cli(void) { __asm__ __volatile__("msr daifset, #2"); }
G_INL void g_sti(void) { __asm__ __volatile__("msr daifclr, #2"); }
#elif defined(__riscv) && __riscv_xlen == 64
G_INL void g_hlt(void)   { __asm__ __volatile__("wfi"); }
G_INL void g_pause(void) { __asm__ __volatile__("" ::: "memory"); }
G_INL void g_breakpoint(void) { __asm__ __volatile__("ebreak"); }
G_INL uint64_t g_rdtsc(void) {
    uint64_t v; __asm__ __volatile__("rdcycle %0" : "=r"(v)); return v;
}
G_INL void g_cli(void) { __asm__ __volatile__("csrci sstatus, 2"); }
G_INL void g_sti(void) { __asm__ __volatile__("csrsi sstatus, 2"); }
#else
/* Kiến trúc không rõ: chỉ giữ những gì diễn đạt được bằng C thuần. */
G_INL void g_hlt(void)   { for (;;) {} }
G_INL void g_pause(void) { __asm__ __volatile__("" ::: "memory"); }
G_INL void g_breakpoint(void) {}
G_INL uint64_t g_rdtsc(void) { return 0; }
G_INL void g_cli(void) {}
G_INL void g_sti(void) {}
#endif
G_INL void g_nop(void) { __asm__ __volatile__("" ::: "memory"); }
/* CỐ Ý không định nghĩa: g_inb/g_outb/... (cổng I/O), g_read_crN/g_write_crN,
 * g_rdmsr/g_wrmsr, g_invlpg/g_wbinvd — chúng KHÔNG tồn tại ngoài x86. */
#endif

/* ===================================================================== */
/* Bí danh cho intrinsic 'halt()' của G (backend phát g_halt). */
G_INL void g_halt(void) { g_hlt(); }

#ifdef G_FREESTANDING
/* --------------------- CHẾ ĐỘ FREESTANDING (không libc) --------------- */
/* Trình biên dịch C (kể cả -ffreestanding) vẫn có thể sinh lời gọi tới
 * memcpy/memset/memmove/memcmp (sao chép struct, khởi tạo mảng). Phải tự cài.
 * Tắt 'tree-loop-distribute-patterns' để GCC không biến vòng lặp dưới đây
 * THÀNH chính memcpy/memset (đệ quy vô hạn). */
#if defined(__GNUC__) && !defined(__clang__)
#define G_NOBUILTIN __attribute__((weak, optimize("no-tree-loop-distribute-patterns")))
#elif defined(__clang__)
#define G_NOBUILTIN __attribute__((weak))
#else
#define G_NOBUILTIN
#endif

G_NOBUILTIN void* memcpy(void* d, const void* s, size_t n) {
    unsigned char* dp = (unsigned char*)d;
    const unsigned char* sp = (const unsigned char*)s;
    if (n >= 16 && (((uintptr_t)dp & 7u) == ((uintptr_t)sp & 7u))) {
        while (((uintptr_t)dp & 7u) && n) { *dp++ = *sp++; n--; }
        uint64_t* dw = (uint64_t*)dp;
        const uint64_t* sw = (const uint64_t*)sp;
        while (n >= 8) { *dw++ = *sw++; n -= 8; }
        dp = (unsigned char*)dw;
        sp = (const unsigned char*)sw;
    }
    while (n--) *dp++ = *sp++;
    return d;
}
G_NOBUILTIN void* memmove(void* d, const void* s, size_t n) {
    unsigned char* dp = (unsigned char*)d; const unsigned char* sp = (const unsigned char*)s;
    if (dp < sp) { for (size_t i = 0; i < n; i++) dp[i] = sp[i]; }
    else { for (size_t i = n; i > 0; i--) dp[i - 1] = sp[i - 1]; }
    return d;
}
G_NOBUILTIN void* memset(void* d, int c, size_t n) {
    unsigned char* dp = (unsigned char*)d;
    unsigned char b = (unsigned char)c;
    if (n >= 16) {
        while (((uintptr_t)dp & 7u) && n) { *dp++ = b; n--; }
        uint64_t w = (uint64_t)b;
        w |= w << 8; w |= w << 16; w |= w << 32;
        uint64_t* dw = (uint64_t*)dp;
        while (n >= 8) { *dw++ = w; n -= 8; }
        dp = (unsigned char*)dw;
    }
    while (n--) *dp++ = b;
    return d;
}
G_NOBUILTIN int memcmp(const void* a, const void* b, size_t n) {
    const unsigned char* pa = (const unsigned char*)a; const unsigned char* pb = (const unsigned char*)b;
    for (size_t i = 0; i < n; i++) if (pa[i] != pb[i]) return (int)pa[i] - (int)pb[i];
    return 0;
}
G_NOBUILTIN size_t strlen(const char* s) { size_t n = 0; while (s[n]) n++; return n; }

/* panic/unreachable/todo: không có stderr/exit -> dừng CPU vĩnh viễn. */
_Noreturn static inline void g_panic(const char* msg) { (void)msg; g_cli(); for (;;) g_hlt(); }
_Noreturn static inline void g_unreachable(const char* w) { (void)w; g_cli(); for (;;) g_hlt(); }
_Noreturn static inline void g_todo(const char* w) { (void)w; g_cli(); for (;;) g_hlt(); }

#define g_min(a, b)      ({ __auto_type _ga = (a); __auto_type _gb = (b); _ga < _gb ? _ga : _gb; })
#define g_max(a, b)      ({ __auto_type _ga = (a); __auto_type _gb = (b); _ga > _gb ? _ga : _gb; })
#define g_abs(x)         ({ __auto_type _gx = (x); _gx < 0 ? -_gx : _gx; })
#define g_clamp(x, lo, hi) ({ __auto_type _gc = (x); __auto_type _gl = (lo); __auto_type _gh = (hi); \
                              _gc < _gl ? _gl : (_gc > _gh ? _gh : _gc); })
#define g_swap(T, a, b)  do { T _gt = (a); (a) = (b); (b) = _gt; } while (0)

#else
/* --------------------- CHẾ ĐỘ HOSTED (libc đầy đủ) -------------------- */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#include <time.h>
#include <unistd.h>
#include <stdarg.h>
#ifdef G_THREAD_SAFE
#include <stdatomic.h>
#endif

/* Mã màu ANSI — chỉ bật khi stderr là terminal (đường ống/redirect -> chuỗi
 * rỗng, giữ output sạch để so khớp test). Kiểm tra isatty một lần rồi nhớ. */
G_INL const char* g_tcolor(const char* code) {
#ifdef STDERR_FILENO
    int fd = STDERR_FILENO;
#else
    int fd = 2;
#endif
#ifdef G_THREAD_SAFE
    static _Atomic int tty = -1;
    int v = atomic_load(&tty);
    if (v < 0) {
        v = isatty(fd);
        atomic_store(&tty, v);
    }
    return v ? code : "";
#else
    static int tty = -1;
    if (tty < 0) tty = isatty(fd);
    return tty ? code : "";
#endif
}

/* ---- Cấp phát bộ nhớ (Zig/Rust style) ---- */
#define g_alloc(T, n)        ((T*)calloc((size_t)(n), sizeof(T)))
#define g_realloc(p, T, n)   ((T*)realloc((p), sizeof(T) * (size_t)(n)))
#define g_free(p)            free((void*)(p))

/* ---- Tùy chọn an toàn đa luồng (-DG_THREAD_SAFE) dùng C11 <stdatomic.h> ---- */
#ifdef G_THREAD_SAFE
static _Atomic int g_panic_lock = 0;
typedef void (*g_panic_hook_t)(const char*);
static _Atomic(g_panic_hook_t) g_panic_hook = (g_panic_hook_t)0;
G_INL void g_set_panic_hook(g_panic_hook_t fn) { atomic_store(&g_panic_hook, fn); }
#endif

/* ---- panic: dừng chương trình (giống Rust) ---- */
_Noreturn static inline void g_panic(const char* msg) {
#ifdef G_THREAD_SAFE
    while (atomic_exchange(&g_panic_lock, 1)) {}
    g_panic_hook_t hook = atomic_load(&g_panic_hook);
    if (hook) hook(msg);
#endif
    fprintf(stderr, "\033[1;31mG panic:\033[0m %s\n", msg);
    exit(101);
}

/* ---- unreachable/todo (Rust/Zig): đánh dấu nhánh không thể tới / chưa làm ---- */
_Noreturn static inline void g_unreachable(const char* where) {
    fprintf(stderr, "\033[1;31mG unreachable:\033[0m %s\n", where);
    exit(101);
}
_Noreturn static inline void g_todo(const char* where) {
    fprintf(stderr, "\033[1;33mG todo:\033[0m chưa cài đặt: %s\n", where);
    exit(101);
}

/* ---- Khung kiểm thử (test framework): đếm pass/fail toàn cục ----
 * 'check_eq'/'check_ne' ghi nhận kết quả rồi tiếp tục (không dừng); 'test_summary'
 * in tổng kết và trả về SỐ ca trượt (dùng làm mã thoát của 'main' rất tiện). */
#ifdef G_THREAD_SAFE
static _Atomic int g_test_pass = 0;
static _Atomic int g_test_fail = 0;
G_INL void g_test_record(bool ok) {
    if (ok) atomic_fetch_add(&g_test_pass, 1);
    else    atomic_fetch_add(&g_test_fail, 1);
}
#else
static int g_test_pass = 0;
static int g_test_fail = 0;
G_INL void g_test_record(bool ok) { if (ok) g_test_pass++; else g_test_fail++; }
#endif
G_INL int g_test_summary(void) {
    int total = g_test_pass + g_test_fail;
    if (g_test_fail == 0)
        fprintf(stderr, "\n%s✓ %d/%d ca test đều đạt%s\n",
                g_tcolor("\033[1;32m"), g_test_pass, total, g_tcolor("\033[0m"));
    else
        fprintf(stderr, "\n%s✗ %d/%d ca test TRƯỢT%s (%d đạt)\n",
                g_tcolor("\033[1;31m"), g_test_fail, total, g_tcolor("\033[0m"),
                g_test_pass);
    return g_test_fail;
}

/* ---- min/max/abs/clamp: statement-expression, đánh giá đối số đúng MỘT lần.
 *      (Trình sinh mã G nội tuyến phiên bản riêng; các macro này tiện cho asm/C.) */
#define g_min(a, b)      ({ __auto_type _ga = (a); __auto_type _gb = (b); _ga < _gb ? _ga : _gb; })
#define g_max(a, b)      ({ __auto_type _ga = (a); __auto_type _gb = (b); _ga > _gb ? _ga : _gb; })
#define g_abs(x)         ({ __auto_type _gx = (x); _gx < 0 ? -_gx : _gx; })
#define g_clamp(x, lo, hi) ({ __auto_type _gc = (x); __auto_type _gl = (lo); __auto_type _gh = (hi); \
                              _gc < _gl ? _gl : (_gc > _gh ? _gh : _gc); })
#define g_swap(T, a, b)  do { T _gt = (a); (a) = (b); (b) = _gt; } while (0)

/* ---- Tiện ích chuỗi (cấp phát trên heap; nhớ g_free khi xong) ----
 * G coi 'str' là 'const char*'. Các hàm dưới đây trả về chuỗi mới trên heap
 * (trừ hàm chỉ đọc). Thiết kế an toàn null: chuỗi NULL coi như rỗng. */
G_INL const char* g_str_dup(const char* s) {
    if (!s) s = "";
    size_t n = strlen(s);
    char* p = (char*)malloc(n + 1);
    if (p) memcpy(p, s, n + 1);
    return p;
}

G_INL const char* g_str_concat(const char* a, const char* b) {
    if (!a) a = "";
    if (!b) b = "";
    size_t na = strlen(a), nb = strlen(b);
    char* p = (char*)malloc(na + nb + 1);
    if (!p) return NULL;
    memcpy(p, a, na);
    memcpy(p + na, b, nb + 1);
    return p;
}

/* Cắt chuỗi con [start, start+len) — chỉ số/độ dài được kẹp vào biên hợp lệ. */
G_INL const char* g_substr(const char* s, ptrdiff_t start, ptrdiff_t len) {
    if (!s) s = "";
    ptrdiff_t n = (ptrdiff_t)strlen(s);
    if (start < 0) start = 0;
    if (start > n) start = n;
    if (len < 0) len = 0;
    if (start + len > n) len = n - start;
    char* p = (char*)malloc((size_t)len + 1);
    if (!p) return NULL;
    memcpy(p, s + start, (size_t)len);
    p[len] = '\0';
    return p;
}

G_INL bool g_str_eq(const char* a, const char* b) {
    if (a == b) return true;
    if (!a || !b) return false;
    return strcmp(a, b) == 0;
}

/* Vị trí xuất hiện đầu tiên của 'needle' trong 'hay', hoặc -1. */
G_INL ptrdiff_t g_str_index(const char* hay, const char* needle) {
    if (!hay || !needle) return -1;
    const char* p = strstr(hay, needle);
    return p ? (ptrdiff_t)(p - hay) : -1;
}

G_INL bool g_str_contains(const char* hay, const char* needle) {
    return g_str_index(hay, needle) >= 0;
}

G_INL bool g_str_starts_with(const char* s, const char* pre) {
    if (!s || !pre) return false;
    size_t np = strlen(pre);
    return strncmp(s, pre, np) == 0;
}

G_INL bool g_str_ends_with(const char* s, const char* suf) {
    if (!s || !suf) return false;
    size_t ns = strlen(s), nf = strlen(suf);
    return nf <= ns && memcmp(s + ns - nf, suf, nf) == 0;
}

G_INL int64_t g_parse_int(const char* s) {
    if (!s) return 0;
    return (int64_t)strtoll(s, NULL, 10);
}

G_INL double g_parse_float(const char* s) {
    if (!s) return 0.0;
    return strtod(s, NULL);
}

/* Chuyển số nguyên thành chuỗi mới trên heap (cơ số 10). */
G_INL const char* g_int_to_str(int64_t v) {
    char buf[32];
    snprintf(buf, sizeof(buf), "%lld", (long long)v);
    return g_str_dup(buf);
}

/* Biểu diễn NHỊ PHÂN của một số nguyên (cho placeholder '{b}' trên số, kiểu
 * Rust '{:b}'). Trả về con trỏ vào bộ đệm xoay vòng tĩnh (đủ cho một lời gọi
 * printf có tới 8 placeholder nhị phân) — không cần g_free. 'bits' = bề rộng
 * kiểu để số âm in dạng bù hai đúng bề rộng (như Rust), 0 = tối giản. */
G_INL const char* g_bin_str(uint64_t v, int bits) {
    static char bufs[8][72];
    static unsigned idx = 0;
    char* buf = bufs[idx++ & 7];
    int n = bits > 0 ? bits : 64;
    if (bits > 0 && bits < 64) v &= (((uint64_t)1 << bits) - 1);
    int i = 0;
    if (bits <= 0) {                     /* bỏ số 0 dẫn đầu (không âm) */
        if (v == 0) { buf[0] = '0'; buf[1] = 0; return buf; }
        while (n > 1 && !((v >> (n - 1)) & 1)) n--;
    }
    for (int b = n - 1; b >= 0; b--) buf[i++] = ((v >> b) & 1) ? '1' : '0';
    buf[i] = 0;
    return buf;
}

/* Định dạng MỘT giá trị theo 'fmt' vào bộ đệm xoay vòng tĩnh (không cần g_free).
 * Dùng cho cờ căn giữa '{:^N}': printf không căn giữa được, nên G kết xuất giá
 * trị ra chuỗi trước rồi đệm hai bên bằng g_center(). */
#ifndef G_FREESTANDING
G_INL const char* g_fmt1(const char* fmt, ...) {
    static char bufs[8][256];
    static unsigned idx = 0;
    char* buf = bufs[idx++ & 7];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof(bufs[0]), fmt, ap);
    va_end(ap);
    return buf;
}
#endif

/* Căn GIỮA một chuỗi trong bề rộng 'w' (cho cờ định dạng '{:^N}' kiểu Rust —
 * printf không có căn giữa). Phần dư lẻ được thêm vào bên PHẢI, giống Rust.
 * Trả về con trỏ vào bộ đệm xoay vòng tĩnh (không cần g_free); chuỗi dài hơn
 * 'w' được trả nguyên vẹn (không cắt), như printf với width tối thiểu. */
G_INL const char* g_center(const char* s, int w) {
    static char bufs[8][256];
    static unsigned idx = 0;
    if (!s) s = "";
    int n = 0;
    while (s[n]) n++;
    if (w <= n || w >= 256) return s;
    char* buf = bufs[idx++ & 7];
    int left = (w - n) / 2, i = 0;
    for (int k = 0; k < left; k++) buf[i++] = ' ';
    for (int k = 0; k < n; k++) buf[i++] = s[k];
    while (i < w) buf[i++] = ' ';
    buf[i] = 0;
    return buf;
}

/* Đảo ngược chuỗi -> chuỗi mới (heap). */
G_INL const char* g_str_rev(const char* s) {
    if (!s) s = "";
    size_t n = strlen(s);
    char* p = (char*)malloc(n + 1);
    if (!p) return NULL;
    for (size_t i = 0; i < n; i++) p[i] = s[n - 1 - i];
    p[n] = '\0';
    return p;
}

/* Chuyển sang CHỮ HOA / chữ thường (ASCII) -> chuỗi mới (heap). */
G_INL const char* g_str_upper(const char* s) {
    if (!s) s = "";
    size_t n = strlen(s);
    char* p = (char*)malloc(n + 1);
    if (!p) return NULL;
    for (size_t i = 0; i < n; i++) {
        char c = s[i];
        p[i] = (c >= 'a' && c <= 'z') ? (char)(c - 32) : c;
    }
    p[n] = '\0';
    return p;
}
G_INL const char* g_str_lower(const char* s) {
    if (!s) s = "";
    size_t n = strlen(s);
    char* p = (char*)malloc(n + 1);
    if (!p) return NULL;
    for (size_t i = 0; i < n; i++) {
        char c = s[i];
        p[i] = (c >= 'A' && c <= 'Z') ? (char)(c + 32) : c;
    }
    p[n] = '\0';
    return p;
}

/* Lặp chuỗi 's' đúng 'k' lần -> chuỗi mới (heap). k<=0 -> chuỗi rỗng. */
G_INL const char* g_str_repeat(const char* s, ptrdiff_t k) {
    if (!s) s = "";
    if (k < 0) k = 0;
    size_t n = strlen(s);
    char* p = (char*)malloc(n * (size_t)k + 1);
    if (!p) return NULL;
    for (ptrdiff_t i = 0; i < k; i++) memcpy(p + (size_t)i * n, s, n);
    p[n * (size_t)k] = '\0';
    return p;
}

/* Đếm số lần ký tự 'c' xuất hiện trong chuỗi. */
G_INL ptrdiff_t g_str_count(const char* s, char c) {
    if (!s) return 0;
    ptrdiff_t cnt = 0;
    for (; *s; s++) if (*s == c) cnt++;
    return cnt;
}

/* Cắt khoảng trắng ASCII đầu/cuối -> chuỗi mới (heap). */
G_INL const char* g_str_trim(const char* s) {
    if (!s) s = "";
    const char* a = s;
    while (*a == ' ' || *a == '\t' || *a == '\n' || *a == '\r'
           || *a == '\f' || *a == '\v') a++;
    const char* b = a + strlen(a);
    while (b > a && (b[-1] == ' ' || b[-1] == '\t' || b[-1] == '\n'
                     || b[-1] == '\r' || b[-1] == '\f' || b[-1] == '\v')) b--;
    size_t n = (size_t)(b - a);
    char* p = (char*)malloc(n + 1);
    if (!p) return NULL;
    memcpy(p, a, n);
    p[n] = '\0';
    return p;
}

/* ---- Bọc kiểu cho method dựng sẵn của 'str' ('s.len()', 's.sub(a,b)'...) ----
 * Kiểu trả về khớp đúng kiểu G khai báo trong _STR_METHODS (usize/int/char),
 * để printf và phép gán không cần ép kiểu thủ công. */
G_INL size_t g_str_len_i(const char* s) { return s ? strlen(s) : 0; }
G_INL bool   g_str_is_empty(const char* s) { return !s || !s[0]; }
G_INL int    g_str_index_i(const char* h, const char* n) {
    return (int)g_str_index(h, n);
}
G_INL int    g_str_count_i(const char* s, char c) {
    return (int)g_str_count(s, c);
}
G_INL const char* g_str_repeat_i(const char* s, int k) {
    return g_str_repeat(s, (ptrdiff_t)k);
}
G_INL const char* g_substr_i(const char* s, int start, int len) {
    return g_substr(s, (ptrdiff_t)start, (ptrdiff_t)len);
}
/* Lát cắt chuỗi s[lo..hi) -> chuỗi mới (heap). Cận được kẹp vào [0, len] và
 * hi < lo cho ra chuỗi rỗng, nên không bao giờ đọc ngoài vùng nhớ. */
G_INL const char* g_str_slice(const char* s, long long lo, long long hi) {
    if (!s) s = "";
    long long n = (long long)strlen(s);
    if (lo < 0) lo = 0;
    if (hi > n) hi = n;
    if (hi < lo) hi = lo;
    size_t len = (size_t)(hi - lo);
    char* p = (char*)malloc(len + 1);
    if (!p) return NULL;
    memcpy(p, s + lo, len);
    p[len] = '\0';
    return p;
}

/* Ký tự tại vị trí i, có KIỂM biên (i ngoài [0, len] -> '\0' thay vì đọc rác). */
G_INL char g_str_at(const char* s, int i) {
    if (!s || i < 0) return '\0';
    size_t n = strlen(s);
    return ((size_t)i > n) ? '\0' : s[i];
}

/* Thay mọi ký tự 'from' bằng 'to' -> chuỗi mới (heap). */
G_INL const char* g_str_replace_char(const char* s, char from, char to) {
    if (!s) s = "";
    size_t n = strlen(s);
    char* p = (char*)malloc(n + 1);
    if (!p) return NULL;
    for (size_t i = 0; i < n; i++) p[i] = (s[i] == from) ? to : s[i];
    p[n] = '\0';
    return p;
}

/* ---- Đọc đầu vào từ stdin (cấp phát heap -> nhớ g_free với g_read_line) ----
 * Trước đây G không có cách đọc đầu vào nào — các hàm này mở khoá chương trình
 * tương tác (đọc dòng/số). Thiết kế an toàn: EOF -> NULL/0. */
G_INL const char* g_read_line(void) {
    size_t cap = 64, len = 0;
    char* buf = (char*)malloc(cap);
    if (!buf) return NULL;
    int c;
    while ((c = getchar()) != EOF && c != '\n') {
        if (len + 1 >= cap) {
            cap *= 2;
            char* nb = (char*)realloc(buf, cap);
            if (!nb) { free(buf); return NULL; }
            buf = nb;
        }
        buf[len++] = (char)c;
    }
    if (c == EOF && len == 0) { free(buf); return NULL; }   /* EOF, không có dữ liệu */
    buf[len] = '\0';
    return buf;
}

/* Đọc một số nguyên (bỏ qua khoảng trắng dẫn đầu). Thất bại/EOF -> 0. */
G_INL int64_t g_read_int(void) {
    long long v = 0;
    if (scanf("%lld", &v) != 1) return 0;
    return (int64_t)v;
}

/* Đọc một số thực. Thất bại/EOF -> 0.0. */
G_INL double g_read_float(void) {
    double v = 0.0;
    if (scanf("%lf", &v) != 1) return 0.0;
    return v;
}

/* Đã hết đầu vào (EOF) chưa? */
G_INL bool g_eof(void) { return feof(stdin) != 0; }

/* ---- Sinh số giả ngẫu nhiên & thời gian (tiện cho ví dụ/thuật toán) ---- */
/* Hạt giống phụ thuộc thời gian (kết hợp time + clock để khác nhau mỗi lần chạy). */
G_INL uint64_t g_time_seed(void) {
    uint64_t t = (uint64_t)time(NULL);
    uint64_t c = (uint64_t)clock();
    return (t * 0x9E3779B97F4A7C15ULL) ^ (c << 21) ^ (c >> 7) ^ 0xD1B54A32D192ED03ULL;
}

/* Thời gian CPU đã dùng (giây) — đo hiệu năng. */
G_INL double g_clock_secs(void) {
    return (double)clock() / (double)CLOCKS_PER_SEC;
}

/* ---- giá trị nhỏ nhất/lớn nhất theo kiểu (tiện cho comptime) ---- */
#define G_I8_MAX   127
#define G_I8_MIN   (-128)
#define G_I16_MAX  32767
#define G_I16_MIN  (-32768)
#define G_I32_MAX  2147483647
#define G_I32_MIN  (-2147483647 - 1)
#define G_I64_MAX  9223372036854775807LL
#define G_I64_MIN  (-9223372036854775807LL - 1)
#define G_U8_MAX   255u
#define G_U16_MAX  65535u
#define G_U32_MAX  4294967295u
#define G_U64_MAX  18446744073709551615ULL

#endif /* G_FREESTANDING */

/* ================= FFI ĐỘNG (nạp thư viện lúc CHẠY) ================
 * 'extern fn' là FFI TĨNH: ký hiệu phải có lúc liên kết. Đôi khi không đủ —
 * plugin, thư viện tuỳ chọn, hay ABI chỉ biết lúc chạy. Bộ này bọc dlopen/dlsym.
 *
 * CỐ Ý tối giản và KHÔNG an toàn kiểu: G không thể kiểm chữ ký của một ký hiệu
 * nạp lúc chạy, nên người dùng phải tự ép con trỏ hàm cho đúng. Đây là ranh
 * giới 'unsafe' — được ghi rõ trong docs/FFI.md thay vì giả vờ an toàn.
 *
 * Chỉ có ở chế độ HOSTED: freestanding không có bộ nạp động. */
#ifndef G_FREESTANDING
G_INL void* g_dl_open(const char* path) {
#ifdef _WIN32
    (void)path; return NULL;      /* Windows: cần LoadLibraryA, chưa hỗ trợ */
#else
    extern void* dlopen(const char*, int);
    /* 2 = RTLD_NOW, 256 = RTLD_GLOBAL trên glibc/musl/macOS */
    return dlopen(path, 2);
#endif
}
G_INL void* g_dl_sym(void* h, const char* name) {
#ifdef _WIN32
    (void)h; (void)name; return NULL;
#else
    extern void* dlsym(void*, const char*);
    return dlsym(h, name);
#endif
}
G_INL int g_dl_close(void* h) {
#ifdef _WIN32
    (void)h; return 0;
#else
    extern int dlclose(void*);
    return h ? dlclose(h) : 0;
#endif
}
G_INL const char* g_dl_error(void) {
#ifdef _WIN32
    return "FFI động chưa hỗ trợ trên Windows";
#else
    extern char* dlerror(void);
    const char* e = dlerror();
    return e ? e : "";
#endif
}
#endif /* !G_FREESTANDING */

/* ================= ALLOCATOR — bảng hàm thay thế được ==============
 * 'alloc/free/realloc' của G đi qua struct này thay vì gọi thẳng malloc, nên
 * cùng một đoạn mã chạy được ở hosted (libc), kernel (arena tự cấp), và
 * embedded (vùng nhớ cố định).
 *
 * Vì sao struct-vtable chứ không phải trait: G chưa có trait. Struct cho đúng
 * khả năng cần ngay, hoạt động ở freestanding, và bọc lại bằng trait sau này
 * mà không đổi bố cục. */
typedef struct GAllocator {
    void* ctx;
    void* (*alloc_fn)(void* ctx, size_t n, size_t sz);
    void  (*free_fn)(void* ctx, void* p);
    void* (*realloc_fn)(void* ctx, void* p, size_t n, size_t sz);
} GAllocator;

G_INL void* g_a_alloc(GAllocator a, size_t n, size_t sz) {
    return a.alloc_fn ? a.alloc_fn(a.ctx, n, sz) : NULL;
}
G_INL void g_a_free(GAllocator a, void* p) {
    if (a.free_fn) a.free_fn(a.ctx, p);
}
G_INL void* g_a_realloc(GAllocator a, void* p, size_t n, size_t sz) {
    return a.realloc_fn ? a.realloc_fn(a.ctx, p, n, sz) : NULL;
}

/* ---- Arena: cấp phát dồn, giải phóng MỘT LƯỢT ----
 * 'free' của arena là no-op có chủ ý: arena chết cùng bộ đệm nền. Đây là mô
 * hình cấp phát chuẩn cho kernel/trình biên dịch — không cần theo dõi từng ô. */
typedef struct GArena {
    unsigned char* buf;
    size_t cap;
    size_t off;
} GArena;

G_INL void* g_arena_alloc(void* ctx, size_t n, size_t sz) {
    GArena* a = (GArena*)ctx;
    if (!a || !a->buf) return NULL;
    /* Tràn khi nhân: n*sz có thể wrap -> kiểm trước, đừng cấp phát thiếu. */
    if (sz && n > (size_t)-1 / sz) return NULL;
    size_t need = n * sz;
    size_t al = sizeof(void*);
    size_t start = (a->off + al - 1) & ~(al - 1);
    if (start > a->cap || need > a->cap - start) return NULL;
    a->off = start + need;
    unsigned char* p = a->buf + start;
    for (size_t i = 0; i < need; i++) p[i] = 0;   /* zero như calloc */
    return p;
}
G_INL void g_arena_free(void* ctx, void* p) { (void)ctx; (void)p; }
G_INL void* g_arena_realloc(void* ctx, void* p, size_t n, size_t sz) {
    /* Arena không thu hồi: cấp mới rồi chép. Người gọi biết đây là arena. */
    void* q = g_arena_alloc(ctx, n, sz);
    if (q && p) {
        size_t need = n * sz;
        memcpy(q, p, need);
    }
    return q;
}
G_INL GAllocator g_arena_allocator(GArena* a) {
    GAllocator r;
    r.ctx = (void*)a;
    r.alloc_fn = g_arena_alloc;
    r.free_fn = g_arena_free;
    r.realloc_fn = g_arena_realloc;
    return r;
}

#ifndef G_FREESTANDING
G_INL void* g_heap_alloc(void* ctx, size_t n, size_t sz) {
    (void)ctx; return calloc(n, sz);
}
G_INL void g_heap_free(void* ctx, void* p) { (void)ctx; free(p); }
G_INL void* g_heap_realloc(void* ctx, void* p, size_t n, size_t sz) {
    (void)ctx;
    if (sz && n > (size_t)-1 / sz) return NULL;
    return realloc(p, n * sz);
}
G_INL GAllocator g_heap_allocator(void) {
    GAllocator r;
    r.ctx = NULL;
    r.alloc_fn = g_heap_alloc;
    r.free_fn = g_heap_free;
    r.realloc_fn = g_heap_realloc;
    return r;
}
#endif /* !G_FREESTANDING */

/* ================= SLICE — con trỏ béo (ptr + len) ==================
 * 'slice<T>' của G hạ thành một struct nhỏ { T* ptr; size_t len; } truyền theo
 * GIÁ TRỊ. Khác '[]T' (con trỏ trần, mất độ dài) và khác '[N]T' (mảng tĩnh).
 *
 * Vì sao là struct chứ không phải hai tham số rời: để độ dài KHÔNG THỂ bị tách
 * khỏi con trỏ. Đó chính là lỗi mà slice sinh ra để loại bỏ.
 *
 * Typedef cho từng kiểu phần tử do codegen phát (G_SLICE_DEF), vì C không có
 * generic. Kiểm biên dùng chung g_bounds_fail với mảng tĩnh.
 * Hoạt động cả ở chế độ freestanding (không cần libc). */
#define G_SLICE_DEF(T, NAME) \
    typedef struct NAME { T* ptr; size_t len; } NAME

/* ---- Kiểm tra biên & chia 0 lúc chạy (kiểu Rust) ----
 * Codegen bọc 'a[i]' trên MẢNG TĨNH (cỡ biết lúc biên dịch) và '/', '%' số
 * nguyên bằng các macro này; -DG_NO_CHECKS (gc --no-checks) tắt hoàn toàn.
 * Freestanding: g_panic = dừng CPU (định nghĩa bên trên). */
_Noreturn static inline void g_bounds_fail(long long i, long long n, const char* where) {
#ifndef G_FREESTANDING
    fprintf(stderr, "\033[1;31mG panic:\033[0m chỉ số %lld vượt biên mảng cỡ %lld tại %s\n",
            i, n, where);
    exit(101);
#else
    (void)i; (void)n; (void)where; g_cli(); for (;;) g_hlt();
#endif
}
_Noreturn static inline void g_div_zero_fail(const char* where) {
#ifndef G_FREESTANDING
    fprintf(stderr, "\033[1;31mG panic:\033[0m chia cho 0 tại %s\n", where);
    exit(101);
#else
    (void)where; g_cli(); for (;;) g_hlt();
#endif
}
_Noreturn static inline void g_str_at_fail(long long i, long long n, const char* where) {
#ifndef G_FREESTANDING
    fprintf(stderr, "\033[1;31mG panic:\033[0m chỉ số %lld vượt biên chuỗi dài %lld tại %s\n",
            i, n, where);
    exit(101);
#else
    (void)i; (void)n; (void)where; g_cli(); for (;;) g_hlt();
#endif
}
/* 's.at(i)' CÓ kiểm biên: chỉ số ngoài [0, len) là panic, giống 'a[i]' trên mảng
 * tĩnh. Trước đây trả '\0' âm thầm nên lỗi off-by-one lọt qua không dấu vết. */
G_INL char g_str_at_chk(const char* s, int i, const char* where) {
    long long n = s ? (long long)strlen(s) : 0;
    if (i < 0 || (long long)i >= n) g_str_at_fail((long long)i, n, where);
    return s[i];
}

#ifdef G_NO_CHECKS
#define g_idx(i, n, where)      (i)
#define g_str_at_c(s, i, where) g_str_at((s), (i))
#define g_chk_div(a, op, b, where) ((a) op (b))
#else
#define g_idx(i, n, where) \
    ({ __auto_type _gi = (i); \
       if (__builtin_expect((unsigned long long)_gi >= (unsigned long long)(n), 0)) \
           g_bounds_fail((long long)_gi, (long long)(n), where); \
       _gi; })
#define g_chk_div(a, op, b, where) \
    ({ __auto_type _gb = (b); \
       if (__builtin_expect(_gb == 0, 0)) g_div_zero_fail(where); \
       (a) op _gb; })
#define g_str_at_c(s, i, where) g_str_at_chk((s), (i), (where))
#endif

/* Chỉ số slice có kiểm biên: dùng ĐỘ DÀI MANG THEO trong chính slice, nên
 * không thể "quên" truyền len như khi dùng con trỏ trần. */
#ifdef G_NO_CHECKS
#define g_sidx(s, i, where)      (i)
#else
#define g_sidx(s, i, where) \
    ({ __auto_type _gsi = (i); \
       if (__builtin_expect((unsigned long long)_gsi >= \
                            (unsigned long long)((s).len), 0)) \
           g_bounds_fail((long long)_gsi, (long long)((s).len), where); \
       _gsi; })
#endif

/* Cắt lát một slice: s[lo..hi). Kẹp biên rồi báo lỗi nếu vượt — không bao giờ
 * tạo ra slice trỏ ra ngoài vùng nhớ gốc. */
#define g_sslice(SLICE_T, s, lo, hi, where) \
    ({ __auto_type _gs = (s); \
       long long _glo = (long long)(lo), _ghi = (long long)(hi); \
       if (_glo < 0) _glo = 0; \
       if (_ghi > (long long)_gs.len) _ghi = (long long)_gs.len; \
       if (_ghi < _glo) _ghi = _glo; \
       (SLICE_T){ _gs.ptr + _glo, (size_t)(_ghi - _glo) }; })


#endif /* G_RUNTIME_H */
