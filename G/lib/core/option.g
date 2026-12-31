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
}
