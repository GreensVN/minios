// Bảng mô tả đoạn toàn cục GDT (x86 32-bit flat memory model, 5 mục).
// Gọi 'load_gdt' từ boot/interrupts.asm để nạp GDTR và làm mới CS/DS/ES/FS/GS/SS.

@packed
struct GdtEntry {
    limit_low: u16,
    base_low: u16,
    base_mid: u8,
    access: u8,
    gran: u8,
    base_high: u8,
}

@packed
struct GdtPtr {
    limit: u16,
    base: u32,
}

extern fn load_gdt(ptr: *GdtPtr)

let mut gdt_entries: [5]GdtEntry = [
    GdtEntry { limit_low: 0, base_low: 0, base_mid: 0, access: 0, gran: 0, base_high: 0 },
    GdtEntry { limit_low: 0, base_low: 0, base_mid: 0, access: 0, gran: 0, base_high: 0 },
    GdtEntry { limit_low: 0, base_low: 0, base_mid: 0, access: 0, gran: 0, base_high: 0 },
    GdtEntry { limit_low: 0, base_low: 0, base_mid: 0, access: 0, gran: 0, base_high: 0 },
    GdtEntry { limit_low: 0, base_low: 0, base_mid: 0, access: 0, gran: 0, base_high: 0 },
]
let mut gdt_ptr: GdtPtr = GdtPtr { limit: 0, base: 0 }

fn gdt_set_gate(idx: int, base: u32, limit: u32, access: u8, gran: u8) {
    gdt_entries[idx] = GdtEntry {
        limit_low: (limit & 0xFFFF) as u16,
        base_low: (base & 0xFFFF) as u16,
        base_mid: ((base >> 16) & 0xFF) as u8,
        access: access,
        gran: (((limit >> 16) & 0x0F) as u8) | (gran & 0xF0),
        base_high: ((base >> 24) & 0xFF) as u8,
    }
}

@export
fn gdt_init() {
    static_assert(sizeof(GdtEntry) == 8, "GdtEntry phải đúng 8 byte")
    static_assert(sizeof(GdtPtr) == 6, "GdtPtr phải đúng 6 byte")
    gdt_set_gate(0, 0, 0, 0x00 as u8, 0x00 as u8) // 0x00: Null descriptor
    gdt_set_gate(1, 0, 0xFFFFFFFF, 0x9A as u8, 0xCF as u8) // 0x08: Kernel Code (ring 0)
    gdt_set_gate(2, 0, 0xFFFFFFFF, 0x92 as u8, 0xCF as u8) // 0x10: Kernel Data (ring 0)
    gdt_set_gate(3, 0, 0xFFFFFFFF, 0xFA as u8, 0xCF as u8) // 0x18: User Code (ring 3)
    gdt_set_gate(4, 0, 0xFFFFFFFF, 0xF2 as u8, 0xCF as u8) // 0x20: User Data (ring 3)

    gdt_ptr = GdtPtr {
        limit: ((5 * 8) - 1) as u16,
        base: (&gdt_entries[0] as usize) as u32,
    }
    load_gdt(&gdt_ptr)
}
