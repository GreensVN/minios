// MiniOS-G Kernel Memory Manager — tích hợp core/mem, core/result, core/sync, core/fmt & core/collections (G v0.41.0).
// 100% freestanding x86-32: 16 KiB BumpAllocator + 4 KiB PoolAllocator (64x64B) + 128-frame BitSet PMM (512 KiB)
// được bảo vệ bởi SpinLock/AtomicU32 và định dạng trạng thái boot bằng core/fmt.

import "core/result"
import "core/mem"
import "core/sync"
import "core/fmt"
import "core/collections"

const KMEM_BUMP_SIZE: usize = 16384
const KMEM_POOL_SIZE: usize = 4096
const KMEM_POOL_BLOCK: usize = 64
const KMEM_FRAME_BASE: u32 = 0x00200000 as u32
const KMEM_FRAME_SIZE: u32 = 4096 as u32

let mut KMEM_BUMP_BUF: [16384]u8 = [0 as u8; 16384]
let mut KMEM_POOL_BUF: [4096]u8 = [0 as u8; 4096]
let mut KMEM_FRAME_WORDS: [2]u64 = [0 as u64; 2]
let mut KMEM_LOG_BUF: [128]u8 = [0 as u8; 128]

let mut KMEM_BUMP: BumpAllocator = BumpAllocator {
    base: null as *u8,
    cap: 0,
    offset: 0,
    allocs: 0,
}

let mut KMEM_POOL: PoolAllocator = PoolAllocator {
    base: null as *u8,
    cap: 0,
    blk_size: 0,
    total: 0,
    free_count: 0,
    free_head: null as *u8,
}

let mut KMEM_FRAMES: BitSet = BitSet {
    words: null as *u64,
    word_count: 0,
}

let mut KMEM_LOCK: SpinLock = SpinLock {
    locked: AtomicU32 { val: 0 as u32 },
}

let mut KMEM_ALLOC_COUNT: AtomicU32 = AtomicU32 { val: 0 as u32 }

let mut KMEM_READY: bool = false

fn kmem_self_test() -> Result<bool, CoreError> {
    // Kiểm thử nhanh SpinLock + AtomicU32 + BumpAllocator + PoolAllocator + BitSet PMM + core/fmt khi boot
    KMEM_LOCK.lock();
    let lock_ok = KMEM_LOCK.is_locked();
    let p_bump = KMEM_BUMP.alloc_zeroed(32 as usize, 16 as usize);
    let p_blk = KMEM_POOL.alloc_block();
    let f_idx = KMEM_FRAMES.alloc_bit();
    KMEM_LOCK.unlock();

    let pb = p_bump try;
    let pk = p_blk try;
    pb[0] = 0x5A as u8;
    pk[0] = 0xA5 as u8;
    let _ = KMEM_ALLOC_COUNT.fetch_add(2 as u32);

    KMEM_LOCK.lock();
    let fr = KMEM_POOL.free_block(pk);
    match f_idx {
        Some(idx) => {
            let _ = KMEM_FRAMES.clear(idx);
        }
        None => {}
    }
    KMEM_LOCK.unlock();
    let _ = fr try;

    let mut msg = FixedString::from_raw(&KMEM_LOG_BUF[0], 128 as usize);
    let _ = msg.push_cstr("[ok]   kmem: bump=") try;
    let _ = fmt_u64(&msg, KMEM_BUMP.capacity() as u64) try;
    let _ = msg.push_cstr("B, pool=") try;
    let _ = fmt_u64(&msg, KMEM_POOL.free_blocks() as u64) try;
    let _ = msg.push_cstr("x64B, frames=") try;
    let _ = fmt_u64(&msg, KMEM_FRAMES.count_zeros() as u64) try;
    let _ = msg.push_cstr(", lock=") try;
    let _ = fmt_bool(&msg, lock_ok) try;
    return Result<bool, CoreError>::Ok(true);
}

@export
fn kmem_init() -> bool {
    KMEM_LOCK = SpinLock::new();
    KMEM_ALLOC_COUNT = AtomicU32::new(0 as u32);
    KMEM_FRAMES = BitSet::from_raw(&KMEM_FRAME_WORDS[0], 2 as usize);
    KMEM_FRAMES.clear_all();
    KMEM_BUMP = BumpAllocator::from_raw(&KMEM_BUMP_BUF[0], KMEM_BUMP_SIZE);
    let pool_res = PoolAllocator::from_raw(&KMEM_POOL_BUF[0], KMEM_POOL_SIZE, KMEM_POOL_BLOCK);
    if pool_res.is_err() {
        KMEM_READY = false;
        return false;
    }
    KMEM_POOL = pool_res.unwrap();
    let ok = kmem_self_test();
    KMEM_READY = ok.is_ok();
    return KMEM_READY;
}

@export
fn kmem_alloc(size: usize, align: usize) -> *u8 {
    if !KMEM_READY {
        return null as *u8;
    }
    KMEM_LOCK.lock();
    let r = KMEM_BUMP.alloc_bytes(size, align);
    KMEM_LOCK.unlock();
    if r.is_err() {
        return null as *u8;
    }
    let _ = KMEM_ALLOC_COUNT.fetch_add(1 as u32);
    return r.unwrap();
}

@export
fn kmem_pool_alloc() -> *u8 {
    if !KMEM_READY {
        return null as *u8;
    }
    KMEM_LOCK.lock();
    let r = KMEM_POOL.alloc_block();
    KMEM_LOCK.unlock();
    if r.is_err() {
        return null as *u8;
    }
    let _ = KMEM_ALLOC_COUNT.fetch_add(1 as u32);
    return r.unwrap();
}

@export
fn kmem_pool_free(ptr: *u8) -> bool {
    if !KMEM_READY {
        return false;
    }
    KMEM_LOCK.lock();
    let ok = KMEM_POOL.free_block(ptr).is_ok();
    KMEM_LOCK.unlock();
    return ok;
}

@export
fn kmem_alloc_frame() -> u32 {
    if !KMEM_READY {
        return 0 as u32;
    }
    KMEM_LOCK.lock();
    let f = KMEM_FRAMES.alloc_bit();
    KMEM_LOCK.unlock();
    match f {
        Some(idx) => {
            let _ = KMEM_ALLOC_COUNT.fetch_add(1 as u32);
            return KMEM_FRAME_BASE + (idx as u32) * KMEM_FRAME_SIZE;
        }
        None => {
            return 0 as u32;
        }
    }
}

@export
fn kmem_free_frame(addr: u32) -> bool {
    if !KMEM_READY || addr < KMEM_FRAME_BASE {
        return false;
    }
    let off = addr - KMEM_FRAME_BASE;
    if (off % KMEM_FRAME_SIZE) != (0 as u32) {
        return false;
    }
    let idx = (off / KMEM_FRAME_SIZE) as usize;
    KMEM_LOCK.lock();
    let ok = KMEM_FRAMES.clear(idx);
    KMEM_LOCK.unlock();
    return ok;
}

@export
fn kmem_free_frames() -> usize {
    return KMEM_FRAMES.count_zeros();
}

@export
fn kmem_bump_used() -> usize {
    return KMEM_BUMP.used();
}

@export
fn kmem_bump_remaining() -> usize {
    return KMEM_BUMP.remaining();
}

@export
fn kmem_pool_free_blocks() -> usize {
    return KMEM_POOL.free_blocks();
}

@export
fn kmem_alloc_count() -> u32 {
    return KMEM_ALLOC_COUNT.load();
}

@export
fn kmem_is_locked() -> bool {
    return KMEM_LOCK.is_locked();
}

@export
fn kmem_status_cstr() -> str {
    return (&KMEM_LOG_BUF[0]) as str;
}
