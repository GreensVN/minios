// G Core Iterators — 100% freestanding (không libc, không heap).
// Cung cấp RangeIter và SliceIter<T> cùng các bộ kết hợp chuẩn:
// next, peek, remaining, is_empty, reset, count, nth, position, find, any, all, fold, for_each, sum.

import "core/option"

pub struct RangeIter {
    cur: int,
    end: int,
    step: int,
}

impl RangeIter {
    fn new(start: int, end: int) -> RangeIter {
        return RangeIter {
            cur: start,
            end: end,
            step: 1,
        };
    }

    fn with_step(start: int, end: int, step: int) -> RangeIter {
        return RangeIter {
            cur: start,
            end: end,
            step: step,
        };
    }

    fn is_empty(self) -> bool {
        if self.step == 0 {
            return true;
        }
        if self.step > 0 {
            return self.cur >= self.end;
        }
        return self.cur <= self.end;
    }

    fn remaining(self) -> usize {
        if self.is_empty() {
            return 0 as usize;
        }
        if self.step > 0 {
            let diff = self.end - self.cur;
            return ((diff + self.step - 1) / self.step) as usize;
        }
        let neg_step = -self.step;
        let diff = self.cur - self.end;
        return ((diff + neg_step - 1) / neg_step) as usize;
    }

    fn next(mut self) -> Option<int> {
        if self.is_empty() {
            return Option<int>::None;
        }
        let v = self.cur;
        self.cur = self.cur + self.step;
        return Option<int>::Some(v);
    }

    fn count(mut self) -> usize {
        let mut n: usize = 0;
        while true {
            let item = self.next();
            if item.is_none() {
                break;
            }
            n += 1;
        }
        return n;
    }

    fn nth(mut self, idx: usize) -> Option<int> {
        let mut i: usize = 0;
        while true {
            let item = self.next();
            if item.is_none() {
                return Option<int>::None;
            }
            if i == idx {
                return item;
            }
            i += 1;
        }
        return Option<int>::None;
    }

    fn find(mut self, pred: Fn(int) -> bool) -> Option<int> {
        while true {
            let item = self.next();
            match item {
                Some(v) => {
                    if pred(v) {
                        return Option<int>::Some(v);
                    }
                }
                None => {
                    return Option<int>::None;
                }
            }
        }
        return Option<int>::None;
    }

    fn any(mut self, pred: Fn(int) -> bool) -> bool {
        while true {
            let item = self.next();
            match item {
                Some(v) => {
                    if pred(v) {
                        return true;
                    }
                }
                None => {
                    return false;
                }
            }
        }
        return false;
    }

    fn all(mut self, pred: Fn(int) -> bool) -> bool {
        while true {
            let item = self.next();
            match item {
                Some(v) => {
                    if !pred(v) {
                        return false;
                    }
                }
                None => {
                    return true;
                }
            }
        }
        return true;
    }

    fn fold<B>(mut self, init: B, f: Fn(B, int) -> B) -> B {
        let mut acc = init;
        while true {
            let item = self.next();
            match item {
                Some(v) => {
                    acc = f(acc, v);
                }
                None => {
                    return acc;
                }
            }
        }
        return acc;
    }

    fn for_each(mut self, f: Fn(int) -> void) {
        while true {
            let item = self.next();
            match item {
                Some(v) => {
                    f(v);
                }
                None => {
                    return;
                }
            }
        }
    }

    fn sum(mut self) -> int {
        let mut total = 0;
        while true {
            let item = self.next();
            match item {
                Some(v) => {
                    total += v;
                }
                None => {
                    return total;
                }
            }
        }
        return total;
    }
}

pub struct SliceIter<T> {
    ptr: *T,
    len: usize,
    pos: usize,
}

impl<T> SliceIter<T> {
    fn from_raw(ptr: *T, len: usize) -> SliceIter<T> {
        return SliceIter<T> {
            ptr: ptr,
            len: len,
            pos: 0 as usize,
        };
    }

    fn from_slice(s: slice<T>) -> SliceIter<T> {
        let n = len(s);
        if n == (0 as usize) {
            return SliceIter<T> {
                ptr: null as *T,
                len: 0 as usize,
                pos: 0 as usize,
            };
        }
        return SliceIter<T> {
            ptr: &s[0],
            len: n,
            pos: 0 as usize,
        };
    }

    fn remaining(self) -> usize {
        if self.pos >= self.len {
            return 0 as usize;
        }
        return self.len - self.pos;
    }

    fn is_empty(self) -> bool {
        return self.pos >= self.len || self.ptr == (null as *T);
    }

    fn reset(mut self) {
        self.pos = 0 as usize;
    }

    fn peek(self) -> Option<T> {
        if self.is_empty() {
            return Option<T>::None;
        }
        return Option<T>::Some(self.ptr[self.pos]);
    }

    fn next(mut self) -> Option<T> {
        if self.is_empty() {
            return Option<T>::None;
        }
        let v = self.ptr[self.pos];
        self.pos += 1;
        return Option<T>::Some(v);
    }

    fn count(mut self) -> usize {
        let rem = self.remaining();
        self.pos = self.len;
        return rem;
    }

    fn nth(mut self, idx: usize) -> Option<T> {
        let rem = self.remaining();
        if idx >= rem || self.ptr == (null as *T) {
            self.pos = self.len;
            return Option<T>::None;
        }
        let target = self.pos + idx;
        self.pos = target + (1 as usize);
        return Option<T>::Some(self.ptr[target]);
    }

    fn position(mut self, pred: Fn(T) -> bool) -> Option<usize> {
        let mut rel: usize = 0;
        while true {
            let item = self.next();
            match item {
                Some(v) => {
                    if pred(v) {
                        return Option<usize>::Some(rel);
                    }
                    rel += 1;
                }
                None => {
                    return Option<usize>::None;
                }
            }
        }
        return Option<usize>::None;
    }

    fn find(mut self, pred: Fn(T) -> bool) -> Option<T> {
        while true {
            let item = self.next();
            match item {
                Some(v) => {
                    if pred(v) {
                        return Option<T>::Some(v);
                    }
                }
                None => {
                    return Option<T>::None;
                }
            }
        }
        return Option<T>::None;
    }

    fn any(mut self, pred: Fn(T) -> bool) -> bool {
        while true {
            let item = self.next();
            match item {
                Some(v) => {
                    if pred(v) {
                        return true;
                    }
                }
                None => {
                    return false;
                }
            }
        }
        return false;
    }

    fn all(mut self, pred: Fn(T) -> bool) -> bool {
        while true {
            let item = self.next();
            match item {
                Some(v) => {
                    if !pred(v) {
                        return false;
                    }
                }
                None => {
                    return true;
                }
            }
        }
        return true;
    }

    fn fold<B>(mut self, init: B, f: Fn(B, T) -> B) -> B {
        let mut acc = init;
        while true {
            let item = self.next();
            match item {
                Some(v) => {
                    acc = f(acc, v);
                }
                None => {
                    return acc;
                }
            }
        }
        return acc;
    }

    fn for_each(mut self, f: Fn(T) -> void) {
        while true {
            let item = self.next();
            match item {
                Some(v) => {
                    f(v);
                }
                None => {
                    return;
                }
            }
        }
    }
}
