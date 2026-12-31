"""Các hằng số chuẩn LSP 3.17 (CompletionItemKind, SymbolKind, SemanticTokens)."""

from compiler.lexer import KEYWORDS as _LEX_KEYWORDS

COMP_METHOD = 2
COMP_FUNCTION = 3
COMP_FIELD = 5
COMP_VARIABLE = 6
COMP_INTERFACE = 8
COMP_ENUM = 13
COMP_KEYWORD = 14
COMP_ENUM_MEMBER = 20
COMP_CONSTANT = 21
COMP_STRUCT = 22

# LSP 3.17 SymbolKind
SYM_NAMESPACE = 3
SYM_METHOD = 6
SYM_FIELD = 8
SYM_ENUM = 10
SYM_INTERFACE = 11
SYM_FUNCTION = 12
SYM_VARIABLE = 13
SYM_CONSTANT = 14
SYM_ENUM_MEMBER = 22
SYM_STRUCT = 23

_G_KEYWORDS = (
    "fn", "let", "mut", "const", "struct", "enum", "impl", "trait",
    "if", "else", "while", "for", "in", "loop", "match", "return",
    "defer", "import", "extern", "comptime", "true", "false", "null",
    "alloc", "free", "realloc", "sizeof",
)

# LSP 3.17 Semantic Tokens Legend
SEMANTIC_TOKEN_TYPES = (
    "namespace",
    "type",
    "struct",
    "enum",
    "interface",
    "enumMember",
    "parameter",
    "variable",
    "property",
    "function",
    "method",
    "keyword",
    "number",
    "string",
    "operator",
    "comment",
)
SEMANTIC_TOKEN_MODIFIERS = (
    "declaration",
    "readonly",
    "mutable",
    "defaultLibrary",
)
_SEM_TYPE_IDX = {name: i for i, name in enumerate(SEMANTIC_TOKEN_TYPES)}
_SEM_MOD_BIT = {name: (1 << i) for i, name in enumerate(SEMANTIC_TOKEN_MODIFIERS)}

_PRIMITIVE_TYPES = frozenset({
    "int", "i8", "i16", "i32", "i64",
    "u8", "u16", "u32", "u64", "usize", "isize",
    "f32", "f64", "bool", "str", "char", "void", "slice",
})
