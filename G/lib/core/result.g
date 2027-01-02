// G Core Result & Error Helpers — 100% freestanding (không libc, không heap).
// Tái xuất và mở rộng trên Result<T, E> + Option<T> từ "core/option".

import "core/option"

// Mã lỗi lõi chuẩn dùng chung cho các mô-đun core (mem, slice, ringbuf, kernel).
pub enum CoreError {
    OutOfMemory,
    InvalidAlign,
    CapacityExceeded,
    OutOfBounds,
    InvalidInput,
    NotFound,
    Overflow,
}

impl Eq for CoreError {
    fn eq(self, other: CoreError) -> bool {
        return ((*self) as int) == (other as int);
    }
}

pub fn result_ok<T, E>(v: T) -> Result<T, E> {
    return Result<T, E>::Ok(v);
}

pub fn result_err<T, E>(e: E) -> Result<T, E> {
    return Result<T, E>::Err(e);
}

pub fn result_or<T, E>(r: Result<T, E>, fallback: Result<T, E>) -> Result<T, E> {
    return match r {
        Ok(v) => Result<T, E>::Ok(v),
        Err(_) => fallback,
    };
}

pub fn result_or_else<T, E, F>(r: Result<T, E>, f: Fn(E) -> Result<T, F>) -> Result<T, F> {
    return match r {
        Ok(v) => Result<T, F>::Ok(v),
        Err(e) => f(e),
    };
}

pub fn result_and<T, U, E>(r: Result<T, E>, other: Result<U, E>) -> Result<U, E> {
    return match r {
        Ok(_) => other,
        Err(e) => Result<U, E>::Err(e),
    };
}

pub fn result_flatten<T, E>(r: Result<Result<T, E>, E>) -> Result<T, E> {
    return match r {
        Ok(inner) => inner,
        Err(e) => Result<T, E>::Err(e),
    };
}

pub fn result_transpose_opt<T, E>(opt: Option<Result<T, E> >) -> Result<Option<T>, E> {
    return match opt {
        Some(res) => match res {
            Ok(v) => Result<Option<T>, E>::Ok(Option<T>::Some(v)),
            Err(e) => Result<Option<T>, E>::Err(e),
        },
        None => Result<Option<T>, E>::Ok(Option<T>::None),
    };
}

pub fn result_inspect<T, E>(r: Result<T, E>, f: Fn(T) -> void) -> Result<T, E> {
    match r {
        Ok(v) => {
            f(v);
            return Result<T, E>::Ok(v);
        }
        Err(e) => {
            return Result<T, E>::Err(e);
        }
    }
}

pub fn result_inspect_err<T, E>(r: Result<T, E>, f: Fn(E) -> void) -> Result<T, E> {
    match r {
        Ok(v) => {
            return Result<T, E>::Ok(v);
        }
        Err(e) => {
            f(e);
            return Result<T, E>::Err(e);
        }
    }
}

pub fn result_transpose<T, E>(r: Result<Option<T>, E>) -> Option<Result<T, E> > {
    return match r {
        Ok(opt) => match opt {
            Some(v) => Option<Result<T, E> >::Some(Result<T, E>::Ok(v)),
            None => Option<Result<T, E> >::None,
        },
        Err(e) => Option<Result<T, E> >::Some(Result<T, E>::Err(e)),
    };
}
