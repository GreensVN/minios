// G Core Slice Higher-Order Combinators — 100% freestanding (không libc, không heap).

import "core/option"

pub fn slice_find<T>(s: slice<T>, pred: Fn(T) -> bool) -> Option<T> {
    let n = len(s);
    let mut i: usize = 0;
    while i < n {
        let v = s[i];
        if pred(v) {
            return Option<T>::Some(v);
        }
        i += 1;
    }
    return Option<T>::None;
}

pub fn slice_position<T>(s: slice<T>, pred: Fn(T) -> bool) -> Option<usize> {
    let n = len(s);
    let mut i: usize = 0;
    while i < n {
        if pred(s[i]) {
            return Option<usize>::Some(i);
        }
        i += 1;
    }
    return Option<usize>::None;
}

pub fn slice_any<T>(s: slice<T>, pred: Fn(T) -> bool) -> bool {
    let n = len(s);
    let mut i: usize = 0;
    while i < n {
        if pred(s[i]) {
            return true;
        }
        i += 1;
    }
    return false;
}

pub fn slice_all<T>(s: slice<T>, pred: Fn(T) -> bool) -> bool {
    let n = len(s);
    let mut i: usize = 0;
    while i < n {
        if !pred(s[i]) {
            return false;
        }
        i += 1;
    }
    return true;
}

pub fn slice_count<T>(s: slice<T>, pred: Fn(T) -> bool) -> usize {
    let n = len(s);
    let mut i: usize = 0;
    let mut c: usize = 0;
    while i < n {
        if pred(s[i]) {
            c += 1;
        }
        i += 1;
    }
    return c;
}

pub fn slice_fold<T, A>(s: slice<T>, init: A, f: Fn(A, T) -> A) -> A {
    let n = len(s);
    let mut acc = init;
    let mut i: usize = 0;
    while i < n {
        acc = f(acc, s[i]);
        i += 1;
    }
    return acc;
}
