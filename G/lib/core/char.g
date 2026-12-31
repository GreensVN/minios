// G Core Library - Phân loại và chuyển đổi ký tự ASCII thuần.
// 100% freestanding: không phụ thuộc ctype.h hay libc.

fn is_digit(c: char) -> bool { return c >= '0' && c <= '9' }

fn is_upper(c: char) -> bool { return c >= 'A' && c <= 'Z' }

fn is_lower(c: char) -> bool { return c >= 'a' && c <= 'z' }

fn is_alpha(c: char) -> bool { return is_upper(c) || is_lower(c) }

fn is_alnum(c: char) -> bool { return is_alpha(c) || is_digit(c) }

fn is_space(c: char) -> bool {
    return c == ' ' || c == '\t' || c == '\n' || c == '\r'
}

fn to_upper_char(c: char) -> char { if is_lower(c) { return (c - 32) as char } return c }

fn to_lower_char(c: char) -> char { if is_upper(c) { return (c + 32) as char } return c }

// Chữ số '0'..'9' -> 0..9 (ký tự khác -> -1)
fn digit_to_int(c: char) -> int {
    if is_digit(c) { return (c - '0') as int }
    return -1
}

// Giá trị của một chữ số hex ('0'..'9','a'..'f','A'..'F') -> 0..15; khác -> -1
fn hex_val(c: char) -> int {
    if c >= '0' && c <= '9' { return (c - '0') as int }
    if c >= 'a' && c <= 'f' { return (c - 'a' + 10) as int }
    if c >= 'A' && c <= 'F' { return (c - 'A' + 10) as int }
    return -1
}

// Ký tự có phải nguyên âm (ASCII) không?
fn is_vowel(c: char) -> bool {
    let l: char = to_lower_char(c)
    return l == 'a' || l == 'e' || l == 'i' || l == 'o' || l == 'u'
}
