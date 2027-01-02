// G Core Memory Primitives — 100% freestanding (không libc, không heap).
// Cung cấp tiện ích căn lề, Trait Allocator tĩnh, BumpAllocator và FixedVec<T>.

import "core/result"

// ---------- Tiện ích căn lề địa chỉ ----------

pub fn mem_is_power_of_two(n: usize) -> bool {
    return n > 0 && (n & (n - 1)) == 0;
}

pub fn mem_align_up(addr: usize, align: usize) -> usize {
    if !mem_is_power_of_two(align) {
        return addr;
    }
    let mask = align - 1;
    return (addr + mask) & (~mask);
}

pub fn mem_align_down(addr: usize, align: usize) -> usize {
    if !mem_is_power_of_two(align) {
        return addr;
    }
    let mask = align - 1;
    return addr & (~mask);
}

pub fn mem_is_aligned(addr: usize, align: usize) -> bool {
    if !mem_is_power_of_two(align) {
        return false;
    }
    return (addr & (align - 1)) == 0;
}

// ---------- Trait Allocator tĩnh (zero-overhead static dispatch) ----------

pub trait MemAllocator {
    fn alloc_bytes(mut self, size: usize, align: usize) -> Result<*u8, CoreError>
    fn dealloc_bytes(mut self, ptr: *u8, size: usize, align: usize)
    fn remaining(self) -> usize
}

// ---------- BumpAllocator (cấp phát tuyến tính trên vùng nhớ cố định) ----------

pub struct BumpAllocator {
    base: *u8,
    cap: usize,
    offset: usize,
    allocs: usize,
}

impl BumpAllocator {
    fn from_raw(base: *u8, cap: usize) -> BumpAllocator {
        return BumpAllocator {
            base: base,
            cap: cap,
            offset: 0,
            allocs: 0,
        };
    }

    fn from_slice(buf: slice<u8>) -> BumpAllocator {
        let n = len(buf);
        if n == 0 {
            return BumpAllocator {
                base: null as *u8,
                cap: 0,
                offset: 0,
                allocs: 0,
            };
        }
        return BumpAllocator {
            base: &buf[0],
            cap: n,
            offset: 0,
            allocs: 0,
        };
    }

    fn capacity(self) -> usize {
        return self.cap;
    }

    fn used(self) -> usize {
        return self.offset;
    }

    fn alloc_count(self) -> usize {
        return self.allocs;
    }

    fn reset(mut self) {
        self.offset = 0;
        self.allocs = 0;
    }

    fn alloc_zeroed(mut self, size: usize, align: usize) -> Result<*u8, CoreError> {
        let mut p = self.alloc_bytes(size, align) try;
        let mut i: usize = 0;
        while i < size {
            p[i] = 0 as u8;
            i += 1;
        }
        return Result<*u8, CoreError>::Ok(p);
    }
}

impl MemAllocator for BumpAllocator {
    fn alloc_bytes(mut self, size: usize, align: usize) -> Result<*u8, CoreError> {
        if !mem_is_power_of_two(align) {
            return Result<*u8, CoreError>::Err(CoreError::InvalidAlign);
        }
        if size == 0 {
            return Result<*u8, CoreError>::Ok(self.base);
        }
        if self.base == (null as *u8) {
            return Result<*u8, CoreError>::Err(CoreError::OutOfMemory);
        }
        let base_addr = self.base as usize;
        let cur_addr = base_addr + self.offset;
        let aligned = mem_align_up(cur_addr, align);
        if aligned < cur_addr {
            return Result<*u8, CoreError>::Err(CoreError::Overflow);
        }
        let new_offset = (aligned - base_addr) + size;
        if new_offset < (aligned - base_addr) || new_offset > self.cap {
            return Result<*u8, CoreError>::Err(CoreError::OutOfMemory);
        }
        self.offset = new_offset;
        self.allocs += 1;
        return Result<*u8, CoreError>::Ok(aligned as *u8);
    }

    fn dealloc_bytes(mut self, ptr: *u8, size: usize, align: usize) {
        // BumpAllocator chỉ thu hồi nhanh nếu khối giải phóng nằm đúng đỉnh stack (LIFO)
        let _ = align;
        if self.base == (null as *u8) || ptr == (null as *u8) || size == 0 {
            return;
        }
        let base_addr = self.base as usize;
        let ptr_addr = ptr as usize;
        if ptr_addr >= base_addr && (ptr_addr - base_addr) + size == self.offset {
            self.offset = ptr_addr - base_addr;
            if self.allocs > 0 {
                self.allocs -= 1;
            }
        }
    }

    fn remaining(self) -> usize {
        if self.offset >= self.cap {
            return 0;
        }
        return self.cap - self.offset;
    }
}

// ---------- FixedVec<T> (mảng động dung lượng cố định không dùng heap) ----------

pub struct FixedVec<T> {
    data: *T,
    len: usize,
    cap: usize,
}

impl<T> FixedVec<T> {
    fn from_raw(data: *T, cap: usize) -> FixedVec<T> {
        return FixedVec<T> {
            data: data,
            len: 0,
            cap: cap,
        };
    }

    fn from_slice(buf: slice<T>) -> FixedVec<T> {
        let n = len(buf);
        if n == 0 {
            return FixedVec<T> {
                data: null as *T,
                len: 0,
                cap: 0,
            };
        }
        return FixedVec<T> {
            data: &buf[0],
            len: 0,
            cap: n,
        };
    }

    fn len(self) -> usize {
        return self.len;
    }

    fn capacity(self) -> usize {
        return self.cap;
    }

    fn is_empty(self) -> bool {
        return self.len == 0;
    }

    fn is_full(self) -> bool {
        return self.len >= self.cap;
    }

    fn remaining(self) -> usize {
        if self.len >= self.cap {
            return 0;
        }
        return self.cap - self.len;
    }

    fn clear(mut self) {
        self.len = 0;
    }

    fn push(mut self, val: T) -> Result<usize, CoreError> {
        if self.len >= self.cap || self.data == (null as *T) {
            return Result<usize, CoreError>::Err(CoreError::CapacityExceeded);
        }
        self.data[self.len] = val;
        self.len += 1;
        return Result<usize, CoreError>::Ok(self.len);
    }

    fn pop(mut self) -> Option<T> {
        if self.len == 0 {
            return Option<T>::None;
        }
        self.len -= 1;
        return Option<T>::Some(self.data[self.len]);
    }

    fn get(self, idx: usize) -> Option<T> {
        if idx >= self.len {
            return Option<T>::None;
        }
        return Option<T>::Some(self.data[idx]);
    }

    fn set(mut self, idx: usize, val: T) -> Result<bool, CoreError> {
        if idx >= self.len {
            return Result<bool, CoreError>::Err(CoreError::OutOfBounds);
        }
        self.data[idx] = val;
        return Result<bool, CoreError>::Ok(true);
    }

    fn first(self) -> Option<T> {
        return self.get(0);
    }

    fn last(self) -> Option<T> {
        if self.len == 0 {
            return Option<T>::None;
        }
        return Option<T>::Some(self.data[self.len - 1]);
    }

    fn swap_remove(mut self, idx: usize) -> Option<T> {
        if idx >= self.len {
            return Option<T>::None;
        }
        let removed = self.data[idx];
        self.len -= 1;
        if idx < self.len {
            self.data[idx] = self.data[self.len];
        }
        return Option<T>::Some(removed);
    }

    fn as_slice(self) -> slice<T> {
        return self.data[0..self.len];
    }

    fn as_mut_slice(mut self) -> mut slice<T> {
        return self.data[0..self.len];
    }
}

// ---------- PoolAllocator (cấp phát khối cố định O(1) bằng intrusive free-list) ----------

pub struct PoolAllocator {
    base: *u8,
    cap: usize,
    blk_size: usize,
    total: usize,
    free_count: usize,
    free_head: *u8,
}

impl PoolAllocator {
    fn from_raw(base: *u8, cap: usize, block_size: usize) -> Result<PoolAllocator, CoreError> {
        // Mỗi khối trống lưu con trỏ tới khối trống kế tiếp (cần >= 8 byte để an toàn cả 32/64-bit)
        if block_size < (8 as usize) {
            return Result<PoolAllocator, CoreError>::Err(CoreError::InvalidAlign);
        }
        if base == (null as *u8) {
            return Result<PoolAllocator, CoreError>::Err(CoreError::OutOfMemory);
        }
        let stride = mem_align_up(block_size, 8 as usize);
        if stride < block_size {
            return Result<PoolAllocator, CoreError>::Err(CoreError::Overflow);
        }
        let base_addr = base as usize;
        let aligned_base = mem_align_up(base_addr, 8 as usize);
        if aligned_base < base_addr || (aligned_base - base_addr) >= cap {
            return Result<PoolAllocator, CoreError>::Err(CoreError::OutOfMemory);
        }
        let usable = cap - (aligned_base - base_addr);
        let nblocks = usable / stride;
        if nblocks == (0 as usize) {
            return Result<PoolAllocator, CoreError>::Err(CoreError::OutOfMemory);
        }
        let mut p = PoolAllocator {
            base: aligned_base as *u8,
            cap: nblocks * stride,
            blk_size: stride,
            total: nblocks,
            free_count: 0,
            free_head: null as *u8,
        };
        p.reset();
        return Result<PoolAllocator, CoreError>::Ok(p);
    }

    fn from_slice(buf: slice<u8>, block_size: usize) -> Result<PoolAllocator, CoreError> {
        let n = len(buf);
        if n == (0 as usize) {
            return Result<PoolAllocator, CoreError>::Err(CoreError::OutOfMemory);
        }
        return PoolAllocator::from_raw(&buf[0], n, block_size);
    }

    fn reset(mut self) {
        self.free_head = null as *u8;
        self.free_count = 0;
        if self.base == (null as *u8) || self.total == (0 as usize) {
            return;
        }
        // Xây dựng intrusive free-list ngược từ khối cuối về khối 0 để lần alloc đầu lấy khối 0
        let base_addr = self.base as usize;
        let mut i = self.total;
        while i > (0 as usize) {
            i -= 1;
            let node_addr = base_addr + i * self.blk_size;
            let next_slot = node_addr as **u8;
            *next_slot = self.free_head;
            self.free_head = node_addr as *u8;
            self.free_count += 1;
        }
    }

    fn block_size(self) -> usize {
        return self.blk_size;
    }

    fn total_blocks(self) -> usize {
        return self.total;
    }

    fn free_blocks(self) -> usize {
        return self.free_count;
    }

    fn used_blocks(self) -> usize {
        return self.total - self.free_count;
    }

    fn alloc_block(mut self) -> Result<*u8, CoreError> {
        if self.free_head == (null as *u8) || self.free_count == (0 as usize) {
            return Result<*u8, CoreError>::Err(CoreError::OutOfMemory);
        }
        let blk = self.free_head;
        let next_slot = (blk as usize) as **u8;
        self.free_head = *next_slot;
        self.free_count -= 1;
        return Result<*u8, CoreError>::Ok(blk);
    }

    fn free_block(mut self, ptr: *u8) -> Result<bool, CoreError> {
        if ptr == (null as *u8) || self.base == (null as *u8) {
            return Result<bool, CoreError>::Err(CoreError::InvalidInput);
        }
        let base_addr = self.base as usize;
        let ptr_addr = ptr as usize;
        if ptr_addr < base_addr {
            return Result<bool, CoreError>::Err(CoreError::OutOfBounds);
        }
        let off = ptr_addr - base_addr;
        if off >= self.cap || (off % self.blk_size) != (0 as usize) {
            return Result<bool, CoreError>::Err(CoreError::OutOfBounds);
        }
        if self.free_count >= self.total {
            return Result<bool, CoreError>::Err(CoreError::Overflow);
        }
        let next_slot = ptr_addr as **u8;
        *next_slot = self.free_head;
        self.free_head = ptr;
        self.free_count += 1;
        return Result<bool, CoreError>::Ok(true);
    }
}

impl MemAllocator for PoolAllocator {
    fn alloc_bytes(mut self, size: usize, align: usize) -> Result<*u8, CoreError> {
        if !mem_is_power_of_two(align) || align > (8 as usize) {
            return Result<*u8, CoreError>::Err(CoreError::InvalidAlign);
        }
        if size > self.blk_size {
            return Result<*u8, CoreError>::Err(CoreError::OutOfMemory);
        }
        return self.alloc_block();
    }

    fn dealloc_bytes(mut self, ptr: *u8, size: usize, align: usize) {
        let _ = size;
        let _ = align;
        let _ = self.free_block(ptr);
    }

    fn remaining(self) -> usize {
        return self.free_count * self.blk_size;
    }
}

// ---------- FixedString (chuỗi dung lượng cố định, luôn kết thúc NUL, 0-heap) ----------

pub struct FixedString {
    buf: *u8,
    len: usize,
    cap: usize,
}

impl FixedString {
    fn from_raw(buf: *u8, cap: usize) -> FixedString {
        if buf == (null as *u8) || cap == (0 as usize) {
            return FixedString {
                buf: null as *u8,
                len: 0,
                cap: 0,
            };
        }
        buf[0] = 0 as u8;
        return FixedString {
            buf: buf,
            len: 0,
            cap: cap,
        };
    }

    fn from_slice(buf: slice<u8>) -> FixedString {
        let n = len(buf);
        if n == (0 as usize) {
            return FixedString {
                buf: null as *u8,
                len: 0,
                cap: 0,
            };
        }
        return FixedString::from_raw(&buf[0], n);
    }

    fn len(self) -> usize {
        return self.len;
    }

    fn capacity(self) -> usize {
        if self.cap == (0 as usize) {
            return 0;
        }
        return self.cap - 1;
    }

    fn is_empty(self) -> bool {
        return self.len == (0 as usize);
    }

    fn remaining(self) -> usize {
        let max_len = self.capacity();
        if self.len >= max_len {
            return 0;
        }
        return max_len - self.len;
    }

    fn clear(mut self) {
        self.len = 0;
        if self.buf != (null as *u8) && self.cap > (0 as usize) {
            self.buf[0] = 0 as u8;
        }
    }

    fn push_byte(mut self, b: u8) -> Result<usize, CoreError> {
        if self.buf == (null as *u8) || self.len >= self.capacity() {
            return Result<usize, CoreError>::Err(CoreError::CapacityExceeded);
        }
        self.buf[self.len] = b;
        self.len += 1;
        self.buf[self.len] = 0 as u8;
        return Result<usize, CoreError>::Ok(self.len);
    }

    fn push_bytes(mut self, bs: slice<u8>) -> Result<usize, CoreError> {
        let n = len(bs);
        if n > self.remaining() {
            return Result<usize, CoreError>::Err(CoreError::CapacityExceeded);
        }
        let mut i: usize = 0;
        while i < n {
            self.buf[self.len + i] = bs[i];
            i += 1;
        }
        self.len += n;
        if self.buf != (null as *u8) && self.cap > (0 as usize) {
            self.buf[self.len] = 0 as u8;
        }
        return Result<usize, CoreError>::Ok(self.len);
    }

    fn push_cstr(mut self, s: *char) -> Result<usize, CoreError> {
        if s == (null as *char) {
            return Result<usize, CoreError>::Ok(self.len);
        }
        let mut n: usize = 0;
        while (s[n] as u8) != (0 as u8) {
            n += 1;
        }
        if n > self.remaining() {
            return Result<usize, CoreError>::Err(CoreError::CapacityExceeded);
        }
        let mut i: usize = 0;
        while i < n {
            self.buf[self.len + i] = s[i] as u8;
            i += 1;
        }
        self.len += n;
        self.buf[self.len] = 0 as u8;
        return Result<usize, CoreError>::Ok(self.len);
    }

    fn push_u32(mut self, val: u32) -> Result<usize, CoreError> {
        let mut digits: [10]u8 = [0 as u8; 10];
        let mut count: usize = 0;
        let mut v = val;
        if v == (0 as u32) {
            return self.push_byte(48 as u8);
        }
        while v > (0 as u32) {
            let d = (v % (10 as u32)) as u8;
            digits[count] = (48 as u8) + d;
            count += 1;
            v = v / (10 as u32);
        }
        if count > self.remaining() {
            return Result<usize, CoreError>::Err(CoreError::CapacityExceeded);
        }
        let mut i = count;
        while i > (0 as usize) {
            i -= 1;
            self.buf[self.len] = digits[i];
            self.len += 1;
        }
        self.buf[self.len] = 0 as u8;
        return Result<usize, CoreError>::Ok(self.len);
    }

    fn as_bytes(self) -> slice<u8> {
        return self.buf[0..self.len];
    }

    fn as_cstr(self) -> *char {
        return self.buf as *char;
    }
}
