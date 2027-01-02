// G Core Formatting Helpers — 100% freestanding (không libc, không heap).
// Định dạng số nguyên có dấu/không dấu, thập lục phân, boolean và căn lề vào FixedString.

import "core/result"
import "core/mem"

fn _hex_digit(nibble: u8) -> u8 {
    let n = nibble & (0x0F as u8);
    if n < (10 as u8) {
        return (48 as u8) + n;
    }
    return (65 as u8) + (n - (10 as u8));
}

pub fn fmt_bool(out: *FixedString, v: bool) -> Result<usize, CoreError> {
    if out == (null as *FixedString) {
        return Result<usize, CoreError>::Err(CoreError::InvalidInput);
    }
    if v {
        return out.push_cstr("true");
    }
    return out.push_cstr("false");
}

pub fn fmt_u64(out: *FixedString, val: u64) -> Result<usize, CoreError> {
    if out == (null as *FixedString) {
        return Result<usize, CoreError>::Err(CoreError::InvalidInput);
    }
    if val == (0 as u64) {
        return out.push_byte(48 as u8);
    }
    let mut digits: [20]u8 = [0 as u8; 20];
    let mut count: usize = 0;
    let mut v = val;
    while v > (0 as u64) {
        let d = (v % (10 as u64)) as u8;
        digits[count] = (48 as u8) + d;
        count += 1;
        v = v / (10 as u64);
    }
    if count > out.remaining() {
        return Result<usize, CoreError>::Err(CoreError::CapacityExceeded);
    }
    let mut i = count;
    while i > (0 as usize) {
        i -= 1;
        let _ = out.push_byte(digits[i]) try;
    }
    return Result<usize, CoreError>::Ok(out.len());
}

pub fn fmt_i64(out: *FixedString, val: i64) -> Result<usize, CoreError> {
    if out == (null as *FixedString) {
        return Result<usize, CoreError>::Err(CoreError::InvalidInput);
    }
    if val < (0 as i64) {
        // Tránh tràn số với INT64_MIN bằng cách xử lý chữ số cuối riêng
        let _ = out.push_byte(45 as u8) try;
        let q = (-(val / (10 as i64))) as u64;
        let r = (-(val % (10 as i64))) as u64;
        if q > (0 as u64) {
            let _ = fmt_u64(out, q) try;
        }
        return out.push_byte(((48 as u64) + r) as u8);
    }
    return fmt_u64(out, val as u64);
}

pub fn fmt_hex32(out: *FixedString, val: u32, prefix: bool) -> Result<usize, CoreError> {
    if out == (null as *FixedString) {
        return Result<usize, CoreError>::Err(CoreError::InvalidInput);
    }
    let need: usize = if prefix { 10 as usize } else { 8 as usize };
    if need > out.remaining() {
        return Result<usize, CoreError>::Err(CoreError::CapacityExceeded);
    }
    if prefix {
        let _ = out.push_cstr("0x") try;
    }
    let mut shift: u32 = 28 as u32;
    let mut i: usize = 0;
    while i < (8 as usize) {
        let nib = ((val >> shift) & (0x0F as u32)) as u8;
        let _ = out.push_byte(_hex_digit(nib)) try;
        if shift >= (4 as u32) {
            shift -= 4 as u32;
        }
        i += 1;
    }
    return Result<usize, CoreError>::Ok(out.len());
}

pub fn fmt_hex64(out: *FixedString, val: u64, prefix: bool) -> Result<usize, CoreError> {
    if out == (null as *FixedString) {
        return Result<usize, CoreError>::Err(CoreError::InvalidInput);
    }
    let need: usize = if prefix { 18 as usize } else { 16 as usize };
    if need > out.remaining() {
        return Result<usize, CoreError>::Err(CoreError::CapacityExceeded);
    }
    if prefix {
        let _ = out.push_cstr("0x") try;
    }
    let mut shift: u64 = 60 as u64;
    let mut i: usize = 0;
    while i < (16 as usize) {
        let nib = ((val >> shift) & (0x0F as u64)) as u8;
        let _ = out.push_byte(_hex_digit(nib)) try;
        if shift >= (4 as u64) {
            shift -= 4 as u64;
        }
        i += 1;
    }
    return Result<usize, CoreError>::Ok(out.len());
}

pub fn fmt_pad_left(out: *FixedString, s: *char, width: usize, fill: u8) -> Result<usize, CoreError> {
    if out == (null as *FixedString) {
        return Result<usize, CoreError>::Err(CoreError::InvalidInput);
    }
    let mut slen: usize = 0;
    if s != (null as *char) {
        while (s[slen] as u8) != (0 as u8) {
            slen += 1;
        }
    }
    let total = if width > slen { width } else { slen };
    if total > out.remaining() {
        return Result<usize, CoreError>::Err(CoreError::CapacityExceeded);
    }
    let mut pad = total - slen;
    while pad > (0 as usize) {
        let _ = out.push_byte(fill) try;
        pad -= 1;
    }
    if s != (null as *char) {
        return out.push_cstr(s);
    }
    return Result<usize, CoreError>::Ok(out.len());
}
