// G Core Collections — 100% freestanding (không libc, không heap).
// Cung cấp BitSet (quản lý bitmap trang nhớ / tài nguyên) và FixedMap<K, V> (bảng ánh xạ dung lượng cố định).

import "core/result"
import "core/bits"

pub struct BitSet {
    words: *u64,
    word_count: usize,
}

impl BitSet {
    fn from_raw(words: *u64, word_count: usize) -> BitSet {
        return BitSet {
            words: words,
            word_count: word_count,
        };
    }

    fn from_slice(words: slice<u64>) -> BitSet {
        let n = len(words);
        if n == (0 as usize) {
            return BitSet::from_raw(null as *u64, 0 as usize);
        }
        return BitSet::from_raw(&words[0], n);
    }

    fn bit_capacity(self) -> usize {
        return self.word_count * (64 as usize);
    }

    fn test(self, idx: usize) -> bool {
        if self.words == (null as *u64) || idx >= self.bit_capacity() {
            return false;
        }
        let w = idx / (64 as usize);
        let b = (idx % (64 as usize)) as u64;
        return ((self.words[w] >> b) & (1 as u64)) != (0 as u64);
    }

    fn set(mut self, idx: usize) -> bool {
        if self.words == (null as *u64) || idx >= self.bit_capacity() {
            return false;
        }
        let w = idx / (64 as usize);
        let b = (idx % (64 as usize)) as u64;
        self.words[w] = self.words[w] | ((1 as u64) << b);
        return true;
    }

    fn clear(mut self, idx: usize) -> bool {
        if self.words == (null as *u64) || idx >= self.bit_capacity() {
            return false;
        }
        let w = idx / (64 as usize);
        let b = (idx % (64 as usize)) as u64;
        self.words[w] = self.words[w] & ~((1 as u64) << b);
        return true;
    }

    fn toggle(mut self, idx: usize) -> bool {
        if self.words == (null as *u64) || idx >= self.bit_capacity() {
            return false;
        }
        let w = idx / (64 as usize);
        let b = (idx % (64 as usize)) as u64;
        self.words[w] = self.words[w] ^ ((1 as u64) << b);
        return true;
    }

    fn clear_all(mut self) {
        if self.words == (null as *u64) {
            return;
        }
        let mut i: usize = 0;
        while i < self.word_count {
            self.words[i] = 0 as u64;
            i += 1;
        }
    }

    fn set_all(mut self) {
        if self.words == (null as *u64) {
            return;
        }
        let mut i: usize = 0;
        while i < self.word_count {
            self.words[i] = 0xFFFFFFFFFFFFFFFF as u64;
            i += 1;
        }
    }

    fn count_ones(self) -> usize {
        if self.words == (null as *u64) {
            return 0 as usize;
        }
        let mut total: usize = 0;
        let mut i: usize = 0;
        while i < self.word_count {
            total += popcount(self.words[i]) as usize;
            i += 1;
        }
        return total;
    }

    fn count_zeros(self) -> usize {
        return self.bit_capacity() - self.count_ones();
    }

    fn first_one(self) -> Option<usize> {
        if self.words == (null as *u64) {
            return Option<usize>::None;
        }
        let mut w: usize = 0;
        while w < self.word_count {
            let v = self.words[w];
            if v != (0 as u64) {
                let tz = trailing_zeros(v) as usize;
                return Option<usize>::Some(w * (64 as usize) + tz);
            }
            w += 1;
        }
        return Option<usize>::None;
    }

    fn first_zero(self) -> Option<usize> {
        if self.words == (null as *u64) {
            return Option<usize>::None;
        }
        let all_ones: u64 = 0xFFFFFFFFFFFFFFFF as u64;
        let mut w: usize = 0;
        while w < self.word_count {
            let v = self.words[w];
            if v != all_ones {
                let inv = ~v;
                let tz = trailing_zeros(inv) as usize;
                return Option<usize>::Some(w * (64 as usize) + tz);
            }
            w += 1;
        }
        return Option<usize>::None;
    }

    fn alloc_bit(mut self) -> Option<usize> {
        let found = self.first_zero();
        match found {
            Some(idx) => {
                let _ = self.set(idx);
                return Option<usize>::Some(idx);
            }
            None => {
                return Option<usize>::None;
            }
        }
    }
}

pub struct FixedMap<K, V> {
    keys: *K,
    vals: *V,
    used: *u8,
    cap: usize,
    count: usize,
}

impl<K, V> FixedMap<K, V> {
    fn from_raw(keys: *K, vals: *V, used: *u8, cap: usize) -> FixedMap<K, V> {
        let mut i: usize = 0;
        if used != (null as *u8) {
            while i < cap {
                used[i] = 0 as u8;
                i += 1;
            }
        }
        return FixedMap<K, V> {
            keys: keys,
            vals: vals,
            used: used,
            cap: cap,
            count: 0 as usize,
        };
    }

    fn from_slices(keys: slice<K>, vals: slice<V>, used: slice<u8>) -> FixedMap<K, V> {
        let nk = len(keys);
        let nv = len(vals);
        let nu = len(used);
        let mut cap = nk;
        if nv < cap {
            cap = nv;
        }
        if nu < cap {
            cap = nu;
        }
        if cap == (0 as usize) {
            return FixedMap<K, V>::from_raw(null as *K, null as *V, null as *u8, 0 as usize);
        }
        return FixedMap<K, V>::from_raw(&keys[0], &vals[0], &used[0], cap);
    }

    fn len(self) -> usize {
        return self.count;
    }

    fn capacity(self) -> usize {
        return self.cap;
    }

    fn is_empty(self) -> bool {
        return self.count == (0 as usize);
    }

    fn is_full(self) -> bool {
        return self.cap == (0 as usize) || self.count >= self.cap;
    }

    fn clear(mut self) {
        if self.used != (null as *u8) {
            let mut i: usize = 0;
            while i < self.cap {
                self.used[i] = 0 as u8;
                i += 1;
            }
        }
        self.count = 0 as usize;
    }

    fn contains_key(self, k: K) -> bool {
        if self.keys == (null as *K) || self.used == (null as *u8) {
            return false;
        }
        let mut i: usize = 0;
        while i < self.cap {
            if self.used[i] != (0 as u8) && self.keys[i] == k {
                return true;
            }
            i += 1;
        }
        return false;
    }

    fn get(self, k: K) -> Option<V> {
        if self.keys == (null as *K) || self.vals == (null as *V) || self.used == (null as *u8) {
            return Option<V>::None;
        }
        let mut i: usize = 0;
        while i < self.cap {
            if self.used[i] != (0 as u8) && self.keys[i] == k {
                return Option<V>::Some(self.vals[i]);
            }
            i += 1;
        }
        return Option<V>::None;
    }

    fn insert(mut self, k: K, v: V) -> Result<Option<V>, CoreError> {
        if self.keys == (null as *K) || self.vals == (null as *V) || self.used == (null as *u8) {
            return Result<Option<V>, CoreError>::Err(CoreError::InvalidInput);
        }
        let mut free_slot: usize = self.cap;
        let mut i: usize = 0;
        while i < self.cap {
            if self.used[i] != (0 as u8) {
                if self.keys[i] == k {
                    let prev = self.vals[i];
                    self.vals[i] = v;
                    return Result<Option<V>, CoreError>::Ok(Option<V>::Some(prev));
                }
            } else if free_slot == self.cap {
                free_slot = i;
            }
            i += 1;
        }
        if free_slot == self.cap {
            return Result<Option<V>, CoreError>::Err(CoreError::CapacityExceeded);
        }
        self.keys[free_slot] = k;
        self.vals[free_slot] = v;
        self.used[free_slot] = 1 as u8;
        self.count += 1;
        return Result<Option<V>, CoreError>::Ok(Option<V>::None);
    }

    fn remove(mut self, k: K) -> Option<V> {
        if self.keys == (null as *K) || self.vals == (null as *V) || self.used == (null as *u8) {
            return Option<V>::None;
        }
        let mut i: usize = 0;
        while i < self.cap {
            if self.used[i] != (0 as u8) && self.keys[i] == k {
                let prev = self.vals[i];
                self.used[i] = 0 as u8;
                self.count -= 1;
                return Option<V>::Some(prev);
            }
            i += 1;
        }
        return Option<V>::None;
    }

    fn for_each(self, f: Fn(K, V) -> void) {
        if self.keys == (null as *K) || self.vals == (null as *V) || self.used == (null as *u8) {
            return;
        }
        let mut i: usize = 0;
        while i < self.cap {
            if self.used[i] != (0 as u8) {
                f(self.keys[i], self.vals[i]);
            }
            i += 1;
        }
    }
}
