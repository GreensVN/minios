// G Core Library - Bộ đệm vòng freestanding (không heap, không libc).
// Giữ nguyên RingBuf64 (64 byte cố định) và bổ sung RingBuf<T> generic trên buffer do người gọi cấp phát.

import "core/result"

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

pub struct RingBuf<T> {
    data: *T,
    cap: usize,
    head: usize,
    tail: usize,
    count: usize,
}

impl<T> RingBuf<T> {
    fn from_raw(ptr: *T, cap: usize) -> RingBuf<T> {
        return RingBuf<T> {
            data: ptr,
            cap: cap,
            head: 0 as usize,
            tail: 0 as usize,
            count: 0 as usize,
        };
    }

    fn from_slice(buf: slice<T>) -> RingBuf<T> {
        let n = len(buf);
        if n == (0 as usize) {
            return RingBuf<T>::from_raw(null as *T, 0 as usize);
        }
        return RingBuf<T>::from_raw(&buf[0], n);
    }

    fn len(self) -> usize {
        return self.count;
    }

    fn capacity(self) -> usize {
        return self.cap;
    }

    fn remaining(self) -> usize {
        if self.count >= self.cap {
            return 0 as usize;
        }
        return self.cap - self.count;
    }

    fn is_empty(self) -> bool {
        return self.count == (0 as usize);
    }

    fn is_full(self) -> bool {
        return self.cap == (0 as usize) || self.count >= self.cap;
    }

    fn clear(mut self) {
        self.head = 0 as usize;
        self.tail = 0 as usize;
        self.count = 0 as usize;
    }

    fn push(mut self, val: T) -> Result<usize, CoreError> {
        if self.data == (null as *T) || self.cap == (0 as usize) || self.count >= self.cap {
            return Result<usize, CoreError>::Err(CoreError::CapacityExceeded);
        }
        self.data[self.tail] = val;
        self.tail = (self.tail + (1 as usize)) % self.cap;
        self.count += 1;
        return Result<usize, CoreError>::Ok(self.count);
    }

    fn push_overwrite(mut self, val: T) -> Option<T> {
        if self.data == (null as *T) || self.cap == (0 as usize) {
            return Option<T>::None;
        }
        if self.count >= self.cap {
            let evicted = self.data[self.head];
            self.data[self.tail] = val;
            self.head = (self.head + (1 as usize)) % self.cap;
            self.tail = (self.tail + (1 as usize)) % self.cap;
            return Option<T>::Some(evicted);
        }
        self.data[self.tail] = val;
        self.tail = (self.tail + (1 as usize)) % self.cap;
        self.count += 1;
        return Option<T>::None;
    }

    fn pop(mut self) -> Option<T> {
        if self.data == (null as *T) || self.count == (0 as usize) {
            return Option<T>::None;
        }
        let v = self.data[self.head];
        self.head = (self.head + (1 as usize)) % self.cap;
        self.count -= 1;
        return Option<T>::Some(v);
    }

    fn peek(self) -> Option<T> {
        if self.data == (null as *T) || self.count == (0 as usize) {
            return Option<T>::None;
        }
        return Option<T>::Some(self.data[self.head]);
    }

    fn peek_back(self) -> Option<T> {
        if self.data == (null as *T) || self.count == (0 as usize) {
            return Option<T>::None;
        }
        let idx = if self.tail == (0 as usize) { self.cap - (1 as usize) } else { self.tail - (1 as usize) };
        return Option<T>::Some(self.data[idx]);
    }

    fn get(self, idx: usize) -> Option<T> {
        if self.data == (null as *T) || idx >= self.count {
            return Option<T>::None;
        }
        let phys = (self.head + idx) % self.cap;
        return Option<T>::Some(self.data[phys]);
    }
}
