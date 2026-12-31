// Kiểm thử tagged enum có payload và pattern matching trong match (G v0.34.0)

struct Vec2 {
    x: i32,
    y: i32,
}

enum Color {
    Red,
    Green,
    Blue,
}

enum Shape {
    Origin,
    Circle(f64),
    Rect(f64, f64),
    Translated(Vec2, Color),
}

enum Node {
    Empty,
    Leaf(Shape),
    Pair(i32, i32),
}

impl Shape {
    fn kind_id(self) -> i32 {
        return match self {
            Origin => 0,
            Circle(_) => 1,
            Rect(_, _) => 2,
            Translated(_, _) => 3,
        };
    }
}

static_assert(sizeof(Shape) == 24);

fn score_shape(s: Shape) -> i32 {
    let mut res = 0;
    match s {
        Shape::Circle(r) if r > 10.0 => {
            res = 100;
        }
        Circle(r) => {
            res = r as i32;
        }
        Rect(w, h) => {
            res = (w * h) as i32;
        }
        Translated(v, c) => {
            let bonus = match c {
                Red => 1,
                Green => 2,
                Blue => 3,
            };
            res = v.x + v.y + bonus;
        }
        Origin => {
            res = -1;
        }
    }
    return res;
}

fn is_simple(s: Shape) -> bool {
    return match s {
        Origin | Circle(_) => true,
        Rect(_, _) | Translated(_, _) => false,
    };
}

fn eval_node(n: Node) -> i32 {
    return match n {
        Empty => 0,
        Leaf(sh) => score_shape(sh),
        Pair(a, b) if a > b => a - b,
        Pair(a, b) => a + b,
    };
}

fn main() -> int {
    let s0 = Shape::Origin;
    let s1 = Shape::Circle(4.0);
    let s2 = Circle(15.0);
    let s3 = Shape::Rect(3.0, 7.0);
    let s4 = Translated(Vec2 { x: 10, y: 20 }, Green);

    assert_eq(score_shape(s0), -1);
    assert_eq(score_shape(s1), 4);
    assert_eq(score_shape(s2), 100);
    assert_eq(score_shape(s3), 21);
    assert_eq(score_shape(s4), 32);

    assert_eq(s0.kind_id(), 0);
    assert_eq(s1.kind_id(), 1);
    assert_eq(s3.kind_id(), 2);
    assert_eq(s4.kind_id(), 3);

    assert(is_simple(s0));
    assert(is_simple(s1));
    assert(!is_simple(s3));
    assert(!is_simple(s4));

    // So sánh bằng / khác trên tagged enum (kể cả payload lồng struct & enum)
    assert_eq(s0, Origin);
    assert_eq(s1, Circle(4.0));
    assert_ne(s1, s2);
    assert_eq(s4, Shape::Translated(Vec2 { x: 10, y: 20 }, Green));
    assert_ne(s4, Shape::Translated(Vec2 { x: 10, y: 20 }, Blue));

    // Tagged enum lồng tagged enum
    let n0 = Node::Empty;
    let n1 = Node::Leaf(s3);
    let n2 = Pair(9, 4);
    let n3 = Pair(2, 5);
    assert_eq(eval_node(n0), 0);
    assert_eq(eval_node(n1), 21);
    assert_eq(eval_node(n2), 5);
    assert_eq(eval_node(n3), 7);
    assert_eq(n1, Leaf(Rect(3.0, 7.0)));
    assert_ne(n2, n3);

    println("{} {} {}", s0, s1, s4);
    return 0;
}
