// G Core Library - Bộ đệm vòng byte dung lượng cố định (64 byte).
// 100% freestanding: không dùng heap, phù hợp cho hàng đợi UART/PS2/ngắt nhân OS.

const RINGBUF64_CAP: usize = 64

struct RingBuf64 {
    data: [64]u8,
    head: usize,
    tail: usize,
    count: usize,
}

impl RingBuf64 {
    fn new() -> RingBuf64 {
        return RingBuf64 {
            data: [0 as u8; 64],
            head: 0,
            tail: 0,
            count: 0,
        }
    }

    fn len(self) -> usize {
        return self.count
    }

    fn is_empty(self) -> bool {
        return self.count == 0
    }

    fn is_full(self) -> bool {
        return self.count >= RINGBUF64_CAP
    }

    fn clear(mut self) {
        self.head = 0
        self.tail = 0
        self.count = 0
    }

    fn push(mut self, b: u8) -> bool {
        if self.count >= RINGBUF64_CAP {
            return false
        }
        self.data[self.tail] = b
        self.tail = (self.tail + 1) % RINGBUF64_CAP
        self.count += 1
        return true
    }

    fn pop(mut self, out: *u8) -> bool {
        if self.count == 0 {
            return false
        }
        *out = self.data[self.head]
        self.head = (self.head + 1) % RINGBUF64_CAP
        self.count -= 1
        return true
    }
}
