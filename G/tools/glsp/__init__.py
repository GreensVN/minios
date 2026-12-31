"""
glsp — Language Server (LSP 3.17) cho ngôn ngữ G.

Chạy qua JSON-RPC 2.0 trên stdio, không phụ thuộc thư viện ngoài (chỉ dùng
Python stdlib + frontend/checker/memcheck của `compiler.driver`).

CÁCH DÙNG
=========
    python3 -m tools.glsp
    python3 tools/glsp/__main__.py --freestanding --target x86_64-elf
"""

from .constants import (
    COMP_CONSTANT,
    COMP_ENUM,
    COMP_ENUM_MEMBER,
    COMP_FIELD,
    COMP_FUNCTION,
    COMP_INTERFACE,
    COMP_KEYWORD,
    COMP_METHOD,
    COMP_STRUCT,
    COMP_VARIABLE,
    SEMANTIC_TOKEN_MODIFIERS,
    SEMANTIC_TOKEN_TYPES,
    SYM_CONSTANT,
    SYM_ENUM,
    SYM_ENUM_MEMBER,
    SYM_FIELD,
    SYM_FUNCTION,
    SYM_INTERFACE,
    SYM_METHOD,
    SYM_NAMESPACE,
    SYM_STRUCT,
    SYM_VARIABLE,
    _G_KEYWORDS,
    _PRIMITIVE_TYPES,
    _SEM_MOD_BIT,
    _SEM_TYPE_IDX,
)
from .index import DocumentIndex, DocumentIndexBase
from .models import (
    FunctionScope,
    SignatureRecord,
    SymbolInfo,
    _BUILTIN_SIGS,
    _fmt_fn_sig,
    _fmt_type_node,
    _strip_type_name,
)
from .protocol import (
    _extract_receiver_chain,
    _is_ident_char,
    _line_range,
    _pos_lt,
    _ranges_overlap,
    _remap_diag,
    _remap_path,
    _remap_span,
    _union_range,
    _word_at,
    path_to_uri,
    read_message,
    uri_to_path,
    write_message,
)
from .server import GLSPServer, main

__all__ = [
    "COMP_CONSTANT",
    "COMP_ENUM",
    "COMP_ENUM_MEMBER",
    "COMP_FIELD",
    "COMP_FUNCTION",
    "COMP_INTERFACE",
    "COMP_KEYWORD",
    "COMP_METHOD",
    "COMP_STRUCT",
    "COMP_VARIABLE",
    "DocumentIndex",
    "DocumentIndexBase",
    "FunctionScope",
    "GLSPServer",
    "SEMANTIC_TOKEN_MODIFIERS",
    "SEMANTIC_TOKEN_TYPES",
    "SYM_CONSTANT",
    "SYM_ENUM",
    "SYM_ENUM_MEMBER",
    "SYM_FIELD",
    "SYM_FUNCTION",
    "SYM_INTERFACE",
    "SYM_METHOD",
    "SYM_NAMESPACE",
    "SYM_STRUCT",
    "SYM_VARIABLE",
    "SignatureRecord",
    "SymbolInfo",
    "main",
    "path_to_uri",
    "read_message",
    "uri_to_path",
    "write_message",
]
