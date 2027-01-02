// G Core Synchronization Primitives — 100% freestanding (không libc, không heap).
// Cung cấp AtomicU32, AtomicBool và SpinLock sử dụng truy cập volatile (vol_read/vol_write).

import "core/result"

pub struct AtomicU32 {
    val: u32,
}

impl AtomicU32 {
    fn new(v: u32) -> AtomicU32 {
        return AtomicU32 { val: v };
    }

    fn load(self) -> u32 {
        return vol_read(&self.val);
    }

    fn store(mut self, v: u32) {
        vol_write(&self.val, v);
    }

    fn swap(mut self, v: u32) -> u32 {
        let old = vol_read(&self.val);
        vol_write(&self.val, v);
        return old;
    }

    fn compare_exchange(mut self, expected: u32, desired: u32) -> Result<u32, u32> {
        let cur = vol_read(&self.val);
        if cur == expected {
            vol_write(&self.val, desired);
            return Result<u32, u32>::Ok(cur);
        }
        return Result<u32, u32>::Err(cur);
    }

    fn fetch_add(mut self, delta: u32) -> u32 {
        let old = vol_read(&self.val);
        vol_write(&self.val, old + delta);
        return old;
    }

    fn fetch_sub(mut self, delta: u32) -> u32 {
        let old = vol_read(&self.val);
        vol_write(&self.val, old - delta);
        return old;
    }
}

pub struct AtomicBool {
    inner: AtomicU32,
}

impl AtomicBool {
    fn new(v: bool) -> AtomicBool {
        let n: u32 = if v { 1 as u32 } else { 0 as u32 };
        return AtomicBool { inner: AtomicU32::new(n) };
    }

    fn load(self) -> bool {
        return self.inner.load() != (0 as u32);
    }

    fn store(mut self, v: bool) {
        let n: u32 = if v { 1 as u32 } else { 0 as u32 };
        self.inner.store(n);
    }

    fn swap(mut self, v: bool) -> bool {
        let n: u32 = if v { 1 as u32 } else { 0 as u32 };
        return self.inner.swap(n) != (0 as u32);
    }
}

pub struct SpinLock {
    locked: AtomicU32,
}

impl SpinLock {
    fn new() -> SpinLock {
        return SpinLock { locked: AtomicU32::new(0 as u32) };
    }

    fn is_locked(self) -> bool {
        return self.locked.load() != (0 as u32);
    }

    fn try_lock(mut self) -> bool {
        let r = self.locked.compare_exchange(0 as u32, 1 as u32);
        return r.is_ok();
    }

    fn lock(mut self) {
        while !self.try_lock() {
            // Chờ chủ động cho tới khi khóa được giải phóng
        }
    }

    fn unlock(mut self) {
        self.locked.store(0 as u32);
    }
}
