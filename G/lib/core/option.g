// G Core Option<T> & Result<T, E> — 100% freestanding (không libc, không heap).

pub enum Option<T> {
    Some(T),
    None,
}

impl<T> Option<T> {
    fn is_some(self) -> bool {
        return match self {
            Some(_) => true,
            None => false,
        };
    }

    fn is_none(self) -> bool {
        return match self {
            Some(_) => false,
            None => true,
        };
    }

    fn unwrap(self) -> T {
        match self {
            Some(v) => {
                return v;
            }
            None => {
                panic("Option::unwrap() trên None");
            }
        }
    }

    fn expect(self, msg: str) -> T {
        match self {
            Some(v) => {
                return v;
            }
            None => {
                panic(msg);
            }
        }
    }

    fn unwrap_or(self, default_val: T) -> T {
        return match self {
            Some(v) => v,
            None => default_val,
        };
    }

    fn unwrap_or_else(self, f: Fn() -> T) -> T {
        return match self {
            Some(v) => v,
            None => f(),
        };
    }

    fn map<U>(self, f: Fn(T) -> U) -> Option<U> {
        return match self {
            Some(v) => Option<U>::Some(f(v)),
            None => Option<U>::None,
        };
    }

    fn and_then<U>(self, f: Fn(T) -> Option<U>) -> Option<U> {
        return match self {
            Some(v) => f(v),
            None => Option<U>::None,
        };
    }

    fn filter(self, pred: Fn(T) -> bool) -> Option<T> {
        return match self {
            Some(v) => if pred(v) {
                Option<T>::Some(v)
            } else {
                Option<T>::None
            },
            None => Option<T>::None,
        };
    }

    fn ok_or<E>(self, err: E) -> Result<T, E> {
        return match self {
            Some(v) => Result<T, E>::Ok(v),
            None => Result<T, E>::Err(err),
        };
    }

    fn ok_or_else<E>(self, f: Fn() -> E) -> Result<T, E> {
        return match self {
            Some(v) => Result<T, E>::Ok(v),
            None => Result<T, E>::Err(f()),
        };
    }

    fn or(self, fallback: Option<T>) -> Option<T> {
        return match self {
            Some(v) => Option<T>::Some(v),
            None => fallback,
        };
    }

    fn or_else(self, f: Fn() -> Option<T>) -> Option<T> {
        return match self {
            Some(v) => Option<T>::Some(v),
            None => f(),
        };
    }

    fn and<U>(self, other: Option<U>) -> Option<U> {
        return match self {
            Some(_) => other,
            None => Option<U>::None,
        };
    }

    fn xor(self, other: Option<T>) -> Option<T> {
        return match self {
            Some(a) => match other {
                Some(_) => Option<T>::None,
                None => Option<T>::Some(a),
            },
            None => other,
        };
    }

    fn map_or<U>(self, default_val: U, f: Fn(T) -> U) -> U {
        return match self {
            Some(v) => f(v),
            None => default_val,
        };
    }

    fn map_or_else<U>(self, default_fn: Fn() -> U, f: Fn(T) -> U) -> U {
        return match self {
            Some(v) => f(v),
            None => default_fn(),
        };
    }

    fn is_some_and(self, pred: Fn(T) -> bool) -> bool {
        return match self {
            Some(v) => pred(v),
            None => false,
        };
    }

    fn inspect(self, f: Fn(T) -> void) -> Option<T> {
        match self {
            Some(v) => {
                f(v);
                return Option<T>::Some(v);
            }
            None => {
                return Option<T>::None;
            }
        }
    }
}

pub fn option_some<T>(v: T) -> Option<T> {
    return Option<T>::Some(v);
}

pub fn option_none<T>() -> Option<T> {
    return Option<T>::None;
}

pub fn option_flatten<T>(opt: Option<Option<T> >) -> Option<T> {
    return match opt {
        Some(inner) => inner,
        None => Option<T>::None,
    };
}

pub fn option_zip_with<A, B, C>(a: Option<A>, b: Option<B>, f: Fn(A, B) -> C) -> Option<C> {
    return match a {
        Some(va) => match b {
            Some(vb) => Option<C>::Some(f(va, vb)),
            None => Option<C>::None,
        },
        None => Option<C>::None,
    };
}

pub enum Result<T, E> {
    Ok(T),
    Err(E),
}

impl<T, E> Result<T, E> {
    fn is_ok(self) -> bool {
        return match self {
            Ok(_) => true,
            Err(_) => false,
        };
    }

    fn is_err(self) -> bool {
        return match self {
            Ok(_) => false,
            Err(_) => true,
        };
    }

    fn unwrap(self) -> T {
        match self {
            Ok(v) => {
                return v;
            }
            Err(_) => {
                panic("Result::unwrap() trên Err");
            }
        }
    }

    fn expect(self, msg: str) -> T {
        match self {
            Ok(v) => {
                return v;
            }
            Err(_) => {
                panic(msg);
            }
        }
    }

    fn unwrap_err(self) -> E {
        match self {
            Ok(_) => {
                panic("Result::unwrap_err() trên Ok");
            }
            Err(e) => {
                return e;
            }
        }
    }

    fn expect_err(self, msg: str) -> E {
        match self {
            Ok(_) => {
                panic(msg);
            }
            Err(e) => {
                return e;
            }
        }
    }

    fn unwrap_or(self, default_val: T) -> T {
        return match self {
            Ok(v) => v,
            Err(_) => default_val,
        };
    }

    fn unwrap_or_else(self, f: Fn(E) -> T) -> T {
        return match self {
            Ok(v) => v,
            Err(e) => f(e),
        };
    }

    fn map<U>(self, f: Fn(T) -> U) -> Result<U, E> {
        return match self {
            Ok(v) => Result<U, E>::Ok(f(v)),
            Err(e) => Result<U, E>::Err(e),
        };
    }

    fn map_err<F>(self, f: Fn(E) -> F) -> Result<T, F> {
        return match self {
            Ok(v) => Result<T, F>::Ok(v),
            Err(e) => Result<T, F>::Err(f(e)),
        };
    }

    fn and_then<U>(self, f: Fn(T) -> Result<U, E>) -> Result<U, E> {
        return match self {
            Ok(v) => f(v),
            Err(e) => Result<U, E>::Err(e),
        };
    }

    fn ok(self) -> Option<T> {
        return match self {
            Ok(v) => Option<T>::Some(v),
            Err(_) => Option<T>::None,
        };
    }

    fn err(self) -> Option<E> {
        return match self {
            Ok(_) => Option<E>::None,
            Err(e) => Option<E>::Some(e),
        };
    }

    fn or(self, fallback: Result<T, E>) -> Result<T, E> {
        return match self {
            Ok(v) => Result<T, E>::Ok(v),
            Err(_) => fallback,
        };
    }

    fn or_else<F>(self, f: Fn(E) -> Result<T, F>) -> Result<T, F> {
        return match self {
            Ok(v) => Result<T, F>::Ok(v),
            Err(e) => f(e),
        };
    }

    fn and<U>(self, other: Result<U, E>) -> Result<U, E> {
        return match self {
            Ok(_) => other,
            Err(e) => Result<U, E>::Err(e),
        };
    }

    fn map_or<U>(self, default_val: U, f: Fn(T) -> U) -> U {
        return match self {
            Ok(v) => f(v),
            Err(_) => default_val,
        };
    }

    fn map_or_else<U>(self, default_fn: Fn(E) -> U, f: Fn(T) -> U) -> U {
        return match self {
            Ok(v) => f(v),
            Err(e) => default_fn(e),
        };
    }

    fn is_ok_and(self, pred: Fn(T) -> bool) -> bool {
        return match self {
            Ok(v) => pred(v),
            Err(_) => false,
        };
    }

    fn is_err_and(self, pred: Fn(E) -> bool) -> bool {
        return match self {
            Ok(_) => false,
            Err(e) => pred(e),
        };
    }

    fn inspect(self, f: Fn(T) -> void) -> Result<T, E> {
        match self {
            Ok(v) => {
                f(v);
                return Result<T, E>::Ok(v);
            }
            Err(e) => {
                return Result<T, E>::Err(e);
            }
        }
    }

    fn inspect_err(self, f: Fn(E) -> void) -> Result<T, E> {
        match self {
            Ok(v) => {
                return Result<T, E>::Ok(v);
            }
            Err(e) => {
                f(e);
                return Result<T, E>::Err(e);
            }
        }
    }
}
