"""NovaScript+ - Phase 3: syntax analysis (PLY Yacc) and AST construction.

Pipeline:   source text --scanner.py--> tokens --parser.py (Yacc)--> AST in memory
                                                                      |
                                    visitor.py (ASTJSONVisitor) <-----+--> JSON file

* The grammar below is the reference NovaScript+ grammar from the project
  specification, plus four small, clearly marked extensions (see README).
* Syntax errors are reported with line, column, the unexpected token and the
  tokens that were expected. After an error the parser recovers (panic mode on
  ';') so that further errors can still be found.
* On success the result holds a real AST (``ast_nodes.py``), not just "OK".
"""
from __future__ import annotations

import argparse
import math
import re
import sys
from bisect import bisect_right
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

import ply.yacc as yacc
from ply.lex import LexToken

from ast_nodes import (
    ArrayAccess, Assignment, BinaryExpression, Block, BreakStatement, ContinueStatement,
    ElifBranch, ExpressionStatement, ForeachStatement, ForStatement, FunctionCall,
    FunctionDeclaration, Identifier, IfStatement, InputStatement, Literal, Parameter,
    PrintStatement, Program, ReturnStatement, UnaryExpression, VariableDeclaration,
    WhileStatement,
)
from scanner import LexError, Scanner, Token, tokens as SCANNER_TOKENS
from visitor import ASTJSONVisitor

# ======================================================================
#  Pretty names used in error messages
# ======================================================================
_PUNCTUATION = {
    "PLUS": "+", "MINUS": "-", "STAR": "*", "SLASH": "/", "PERCENT": "%", "EQUAL": "=",
    "EQUAL_EQUAL": "==", "NOT_EQUAL": "!=", "LESS": "<", "LESS_EQUAL": "<=", "GREATER": ">",
    "GREATER_EQUAL": ">=", "AND": "&&", "OR": "||", "NOT": "!", "SEMICOLON": ";", "COMMA": ",",
    "LPAREN": "(", "RPAREN": ")", "LBRACE": "{", "RBRACE": "}", "LBRACKET": "[", "RBRACKET": "]",
}
_TOKEN_CLASSES = {
    "ID": "identifier", "INTEGER_LITERAL": "integer literal", "FLOAT_LITERAL": "float literal",
    "HEX_LITERAL": "hex literal", "STRING_LITERAL": "string literal", "CHAR_LITERAL": "char literal",
}
_EXPRESSION_START = {
    "ID", "INTEGER_LITERAL", "FLOAT_LITERAL", "HEX_LITERAL", "STRING_LITERAL", "CHAR_LITERAL",
    "KEYWORD_TRUE", "KEYWORD_FALSE", "LPAREN", "MINUS", "NOT",
}
_BINARY_OPERATORS = {
    "PLUS", "MINUS", "STAR", "SLASH", "PERCENT", "LESS", "LESS_EQUAL", "GREATER", "GREATER_EQUAL",
    "EQUAL_EQUAL", "NOT_EQUAL", "AND", "OR",
}
_TYPE_KEYWORDS = {"KEYWORD_INT", "KEYWORD_FLOAT", "KEYWORD_BOOL", "KEYWORD_CHAR", "KEYWORD_STRING"}
_STATEMENT_START = _TYPE_KEYWORDS | {
    "ID", "LBRACE", "KEYWORD_IF", "KEYWORD_WHILE", "KEYWORD_FOR", "KEYWORD_FOREACH",
    "KEYWORD_PRINT", "KEYWORD_INPUT", "KEYWORD_RETURN", "KEYWORD_BREAK", "KEYWORD_CONTINUE",
}
_DECLARATION_START = _TYPE_KEYWORDS | {"KEYWORD_FUNC"}


def token_display(token_type: str) -> str:
    """Human readable name of a token type, e.g. SEMICOLON -> ';'."""
    if token_type == "$end":
        return "end of file"
    if token_type in _PUNCTUATION:
        return f"'{_PUNCTUATION[token_type]}'"
    if token_type in _TOKEN_CLASSES:
        return _TOKEN_CLASSES[token_type]
    if token_type.startswith("KEYWORD_"):
        return f"'{token_type[len('KEYWORD_'):].lower()}'"
    return token_type


def describe_found(token_type: str, lexeme: str) -> str:
    if token_type in _TOKEN_CLASSES:
        shown = lexeme if len(lexeme) <= 24 else lexeme[:21] + "..."
        return f"{_TOKEN_CLASSES[token_type]} '{shown}'"
    return token_display(token_type)


def describe_expected(expected: set) -> List[str]:
    """Turn the set of acceptable token types into a short readable list.

    Big groups are collapsed ("expression", "operator", "type"); if the result is
    still too long an empty list is returned and the message simply omits it.
    """
    left = set(expected) - {"error"}
    names: List[str] = []
    if len(left & _EXPRESSION_START) >= 8:
        left -= _EXPRESSION_START
        names.append("expression")
    if len(left & _STATEMENT_START) >= 10:
        left -= _STATEMENT_START
        names.append("statement")
    elif _DECLARATION_START <= left:
        left -= _DECLARATION_START
        names.append("declaration")
    if len(left & _BINARY_OPERATORS) >= 5:
        left -= _BINARY_OPERATORS
        names.append("operator")
    if _TYPE_KEYWORDS <= left:
        left -= _TYPE_KEYWORDS
        names.append("type")
    names += sorted(token_display(t) for t in left)
    return names if len(names) <= 8 else []


def join_or(items: List[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " or " + items[-1]


_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "\\": "\\", "'": "'", '"': '"'}


def decode_escapes(text: str) -> str:
    out, i = [], 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            out.append(_ESCAPES.get(text[i + 1], ch + text[i + 1]))
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


# ======================================================================
#  Results and errors
# ======================================================================
@dataclass
class ParseError:
    line: int
    column: int
    message: str
    found: str = ""          # the offending lexeme ("" at end of file)
    length: int = 1          # how many characters to highlight in the editor

    def __str__(self) -> str:
        return f"Syntax error at line {self.line}, column {self.column}: {self.message}"


@dataclass
class ParseResult:
    ast: Optional[Program]
    tokens: List[Token] = field(default_factory=list)
    lex_errors: List[LexError] = field(default_factory=list)
    syntax_errors: List[ParseError] = field(default_factory=list)

    @property
    def errors(self) -> list:
        return [*self.lex_errors, *self.syntax_errors]

    @property
    def ok(self) -> bool:
        return self.ast is not None and not self.lex_errors and not self.syntax_errors


class TokenStream:
    """Gives the tokens of the scanner to PLY one by one (PLY wants .token())."""

    def __init__(self, tokens: List[Token], locate):
        self.tokens = tokens
        self.locate = locate
        self.index = 0
        # PLY reads these two when it builds positions for empty productions
        self.lineno = 1
        self.lexpos = 0

    def token(self):
        if self.index >= len(self.tokens):
            return None
        item = self.tokens[self.index]
        tok = LexToken()
        tok.type, tok.value, tok.lexpos = item.kind, item.lexeme, item.lexpos
        tok.lineno = self.locate(item.lexpos)[0]
        tok.index = self.index                     # position in the token list (used by p_error)
        self.lineno, self.lexpos = tok.lineno, tok.lexpos
        self.index += 1
        return tok


# ======================================================================
#  The parser (grammar = PLY Yacc rules, one p_* function per rule)
# ======================================================================
class NovaParser:
    tokens = SCANNER_TOKENS
    start = "program"
    precedence = (                       # lowest ... highest
        ("left", "OR"),
        ("left", "AND"),
        ("left", "EQUAL_EQUAL", "NOT_EQUAL"),
        ("left", "LESS", "LESS_EQUAL", "GREATER", "GREATER_EQUAL"),
        ("left", "PLUS", "MINUS"),
        ("left", "STAR", "SLASH", "PERCENT"),
        ("right", "UMINUS", "NOT"),
    )

    def __init__(self, debug: bool = False):
        """debug=True also writes the LALR tables and conflicts to ``parser.out``."""
        self._scanner = Scanner()
        self._source = ""
        self._line_starts = [0]
        self._stream: Optional[TokenStream] = None
        self.syntax_errors: List[ParseError] = []
        self._yacc = yacc.yacc(module=self, start=self.start, debug=debug, write_tables=False,
                               outputdir=str(Path(__file__).resolve().parent))

    # ---------------------------------------------------------- public API
    def parse(self, source: str) -> ParseResult:
        """Scan + parse ``source``. The AST is only returned when there are no errors."""
        self._source = source
        self._line_starts = [0] + [m.end() for m in re.finditer(r"\n", source)]
        self.syntax_errors = []
        tokens, lex_errors = self._scanner.scan(source)
        self._stream = TokenStream(tokens, self._locate)
        tree = self._yacc.parse(lexer=self._stream, tracking=True)
        has_errors = bool(lex_errors or self.syntax_errors)
        return ParseResult(None if has_errors else tree, tokens, lex_errors, list(self.syntax_errors))

    # ------------------------------------------------------------- helpers
    def _locate(self, pos: int):
        """(line, column) - both 1-based - of an absolute offset in the source."""
        i = bisect_right(self._line_starts, pos) - 1
        return i + 1, pos - self._line_starts[i] + 1

    def _at(self, p, n: int = 1) -> dict:
        """Position (keyword arguments for a node) of the n-th symbol of a rule."""
        line, column = self._locate(p.lexpos(n))
        return {"line": line, "column": column}

    # ================================================================ rules
    # ---- program and declarations
    def p_program(self, p):
        "program : declaration_list"
        p[0] = Program(p[1], **self._at(p, 1))

    def p_declaration_list_many(self, p):
        "declaration_list : declaration_list declaration"
        p[0] = p[1] + ([p[2]] if p[2] is not None else [])

    def p_declaration_list_one(self, p):
        "declaration_list : declaration"
        p[0] = [p[1]] if p[1] is not None else []

    def p_declaration(self, p):
        """declaration : var_decl
                       | func_decl"""
        p[0] = p[1]

    def p_declaration_error(self, p):
        "declaration : error SEMICOLON"      # panic mode: skip to the next ';'
        p[0] = None

    # ---- variables and arrays
    def p_type(self, p):
        """type : KEYWORD_INT
                | KEYWORD_FLOAT
                | KEYWORD_BOOL
                | KEYWORD_CHAR
                | KEYWORD_STRING"""
        p[0] = p[1]

    def p_var_decl(self, p):
        "var_decl : type ID SEMICOLON"
        p[0] = VariableDeclaration(p[1], p[2], **self._at(p, 1))

    def p_var_decl_array(self, p):
        "var_decl : type ID LBRACKET expr RBRACKET SEMICOLON"
        p[0] = VariableDeclaration(p[1], p[2], array_size=p[4], **self._at(p, 1))

    def p_var_decl_init(self, p):            # EXTENSION 1: int x = 5;
        "var_decl : type ID EQUAL expr SEMICOLON"
        p[0] = VariableDeclaration(p[1], p[2], initializer=p[4], **self._at(p, 1))

    # ---- functions
    def p_func_decl(self, p):
        "func_decl : KEYWORD_FUNC ID LPAREN param_list_opt RPAREN block"
        p[0] = FunctionDeclaration("void", p[2], p[4], p[6], **self._at(p, 1))

    def p_func_decl_typed(self, p):          # EXTENSION 2: func int add(...) { }
        "func_decl : KEYWORD_FUNC type ID LPAREN param_list_opt RPAREN block"
        p[0] = FunctionDeclaration(p[2], p[3], p[5], p[7], **self._at(p, 1))

    def p_param_list_opt(self, p):
        "param_list_opt : param_list"
        p[0] = p[1]

    def p_param_list_opt_empty(self, p):
        "param_list_opt :"
        p[0] = []

    def p_param_list_many(self, p):
        "param_list : param_list COMMA param"
        p[0] = p[1] + [p[3]]

    def p_param_list_one(self, p):
        "param_list : param"
        p[0] = [p[1]]

    def p_param(self, p):
        "param : type ID"
        p[0] = Parameter(p[1], p[2], **self._at(p, 1))

    # ---- blocks and statements
    def p_block(self, p):
        "block : LBRACE statement_list RBRACE"
        p[0] = Block(p[2], **self._at(p, 1))

    def p_statement_list_many(self, p):
        "statement_list : statement_list statement"
        p[0] = p[1] + ([p[2]] if p[2] is not None else [])

    def p_statement_list_empty(self, p):
        "statement_list :"
        p[0] = []

    def p_statement_simple(self, p):
        """statement : assignment SEMICOLON
                     | io_stmt SEMICOLON
                     | return_stmt SEMICOLON
                     | break_stmt SEMICOLON
                     | continue_stmt SEMICOLON"""
        p[0] = p[1]

    def p_statement_compound(self, p):
        """statement : if_stmt
                     | while_stmt
                     | for_stmt
                     | foreach_stmt
                     | block
                     | var_decl"""             # var_decl: EXTENSION 3 (local variables)
        p[0] = p[1]

    def p_statement_call(self, p):             # EXTENSION 4: greet();
        "statement : func_call SEMICOLON"
        p[0] = ExpressionStatement(p[1], **self._at(p, 1))

    def p_statement_error(self, p):
        "statement : error SEMICOLON"        # panic mode: skip to the next ';'
        p[0] = None

    def p_assignment(self, p):
        "assignment : location EQUAL expr"
        p[0] = Assignment(p[1], p[3], **self._at(p, 1))

    def p_location_id(self, p):
        "location : ID"
        p[0] = Identifier(p[1], **self._at(p, 1))

    def p_location_index(self, p):
        "location : ID LBRACKET expr RBRACKET"
        p[0] = ArrayAccess(p[1], p[3], **self._at(p, 1))

    # ---- control flow
    def p_if_stmt(self, p):
        "if_stmt : KEYWORD_IF LPAREN expr RPAREN block elif_part else_part_opt"
        p[0] = IfStatement(p[3], p[5], p[6], p[7], **self._at(p, 1))

    def p_elif_part(self, p):
        "elif_part : KEYWORD_ELIF LPAREN expr RPAREN block elif_part"
        p[0] = [ElifBranch(p[3], p[5], **self._at(p, 1))] + p[6]

    def p_elif_part_empty(self, p):
        "elif_part :"
        p[0] = []

    def p_else_part(self, p):
        "else_part_opt : KEYWORD_ELSE block"
        p[0] = p[2]

    def p_else_part_empty(self, p):
        "else_part_opt :"
        p[0] = None

    def p_while_stmt(self, p):
        "while_stmt : KEYWORD_WHILE LPAREN expr RPAREN block"
        p[0] = WhileStatement(p[3], p[5], **self._at(p, 1))

    def p_for_stmt(self, p):
        "for_stmt : KEYWORD_FOR LPAREN assignment SEMICOLON expr SEMICOLON assignment RPAREN block"
        p[0] = ForStatement(p[3], p[5], p[7], p[9], **self._at(p, 1))

    def p_foreach_stmt(self, p):
        "foreach_stmt : KEYWORD_FOREACH LPAREN type ID KEYWORD_IN ID RPAREN block"
        collection = Identifier(p[6], **self._at(p, 6))
        p[0] = ForeachStatement(p[3], p[4], collection, p[8], **self._at(p, 1))

    # ---- input / output, return, break, continue
    def p_io_print(self, p):
        "io_stmt : KEYWORD_PRINT LPAREN expr RPAREN"
        p[0] = PrintStatement(p[3], **self._at(p, 1))

    def p_io_input(self, p):
        "io_stmt : KEYWORD_INPUT LPAREN ID RPAREN"
        p[0] = InputStatement(Identifier(p[3], **self._at(p, 3)), **self._at(p, 1))

    def p_return_value(self, p):
        "return_stmt : KEYWORD_RETURN expr"
        p[0] = ReturnStatement(p[2], **self._at(p, 1))

    def p_return_empty(self, p):
        "return_stmt : KEYWORD_RETURN"
        p[0] = ReturnStatement(None, **self._at(p, 1))

    def p_break_stmt(self, p):
        "break_stmt : KEYWORD_BREAK"
        p[0] = BreakStatement(**self._at(p, 1))

    def p_continue_stmt(self, p):
        "continue_stmt : KEYWORD_CONTINUE"
        p[0] = ContinueStatement(**self._at(p, 1))

    # ---- expressions (operator precedence comes from the table above)
    def p_expr_binary(self, p):
        """expr : expr PLUS expr
                | expr MINUS expr
                | expr STAR expr
                | expr SLASH expr
                | expr PERCENT expr
                | expr LESS expr
                | expr LESS_EQUAL expr
                | expr GREATER expr
                | expr GREATER_EQUAL expr
                | expr EQUAL_EQUAL expr
                | expr NOT_EQUAL expr
                | expr AND expr
                | expr OR expr"""
        p[0] = BinaryExpression(p[2], p[1], p[3], **self._at(p, 1))

    def p_expr_unary_minus(self, p):
        "expr : MINUS expr %prec UMINUS"
        p[0] = UnaryExpression(p[1], p[2], **self._at(p, 1))

    def p_expr_not(self, p):
        "expr : NOT expr"
        p[0] = UnaryExpression(p[1], p[2], **self._at(p, 1))

    def p_expr_group(self, p):
        "expr : LPAREN expr RPAREN"
        p[0] = p[2]                          # parentheses only shape the tree, no node needed

    def p_expr_literal(self, p):
        """expr : INTEGER_LITERAL
                | HEX_LITERAL
                | FLOAT_LITERAL
                | STRING_LITERAL
                | CHAR_LITERAL
                | KEYWORD_TRUE
                | KEYWORD_FALSE"""
        kind, raw = p.slice[1].type, p[1]
        if kind == "INTEGER_LITERAL":
            value, literal_type = int(raw), "int"
        elif kind == "HEX_LITERAL":
            value, literal_type = int(raw, 16), "int"
        elif kind == "FLOAT_LITERAL":
            value, literal_type = float(raw), "float"
            if not math.isfinite(value):     # 1e999 - keep it valid JSON
                value = raw
        elif kind == "STRING_LITERAL":
            value, literal_type = decode_escapes(raw[1:-1]), "string"
        elif kind == "CHAR_LITERAL":
            value, literal_type = decode_escapes(raw[1:-1]), "char"
        else:
            value, literal_type = (kind == "KEYWORD_TRUE"), "bool"
        p[0] = Literal(value, literal_type, raw, **self._at(p, 1))

    def p_expr_location(self, p):
        "expr : location"
        p[0] = p[1]

    def p_expr_call(self, p):
        "expr : func_call"
        p[0] = p[1]

    def p_func_call(self, p):
        "func_call : ID LPAREN arg_list_opt RPAREN"
        p[0] = FunctionCall(p[1], p[3], **self._at(p, 1))

    def p_arg_list_opt(self, p):
        "arg_list_opt : arg_list"
        p[0] = p[1]

    def p_arg_list_opt_empty(self, p):
        "arg_list_opt :"
        p[0] = []

    def p_arg_list_many(self, p):
        "arg_list : arg_list COMMA expr"
        p[0] = p[1] + [p[3]]

    def p_arg_list_one(self, p):
        "arg_list : expr"
        p[0] = [p[1]]

    # ============================================================= errors
    def _accepts(self, state_stack: list, token_type: str) -> bool:
        """Would the parser accept ``token_type`` next? (simulates reductions on a copy)

        The LALR table may list lookaheads that only fail after some reductions
        (lookahead sets of merged states). Simulating them gives the exact set.
        """
        action, goto, productions = self._yacc.action, self._yacc.goto, self._yacc.productions
        stack = list(state_stack)
        for _ in range(10_000):
            act = action[stack[-1]].get(token_type)
            if act is None:
                return False
            if act >= 0:                      # shift (> 0) or accept (== 0)
                return True
            production = productions[-act]    # reduce
            if production.len:
                del stack[-production.len:]
            stack.append(goto[stack[-1]][production.name])
        return False

    def p_error(self, tok):
        """Called by PLY on a syntax error. Records a message, then PLY recovers."""
        stream = self._stream
        index = tok.index if tok is not None else len(stream.tokens)
        previous = stream.tokens[index - 1] if 0 < index <= len(stream.tokens) else None

        stack = self._yacc.statestack
        candidates = self._yacc.action.get(stack[-1], {})
        expected_types = {t for t in candidates if t != "error" and self._accepts(stack, t)}
        expected = describe_expected(expected_types)

        if tok is None:                                  # end of file
            end = previous.lexpos + len(previous.lexeme) if previous is not None else 0
            line, column = self._locate(end)
            found, length, found_text = "", 1, "end of file"
        else:
            line, column = self._locate(tok.lexpos)
            found, length = tok.value, max(1, len(tok.value))
            found_text = describe_found(tok.type, tok.value)

        on_new_line = previous is not None and (tok is None or line != self._locate(previous.lexpos)[0])
        if "SEMICOLON" in expected_types and previous is not None and on_new_line:
            # typical "forgot the ;" - point at the end of the previous token, like gcc does
            line, column = self._locate(previous.lexpos + len(previous.lexeme))
            message, found, length = "missing ';'", previous.lexeme, 1
        elif expected:
            message = f"unexpected {found_text}; expected {join_or(expected)}"
        else:
            message = f"unexpected {found_text}"

        if not any(e.line == line and e.column == column for e in self.syntax_errors):
            self.syntax_errors.append(ParseError(line, column, message, found, length))


def parse_source(source: str) -> ParseResult:
    """Convenience wrapper: scan + parse a source string."""
    return NovaParser().parse(source)


# ======================================================================
#  Command line:  python parser.py program.ns [-o out.json]
# ======================================================================
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Parse a NovaScript+ file and export its AST as JSON")
    ap.add_argument("source", help="NovaScript+ source file (.ns)")
    ap.add_argument("-o", "--output", help="JSON output path (default: <source>.ast.json)")
    ap.add_argument("--positions", action="store_true", help="add line/column to every AST node")
    ap.add_argument("--stdout", action="store_true", help="print the JSON instead of writing a file")
    args = ap.parse_args(argv)

    try:
        text = Path(args.source).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        print(f"Cannot read {args.source}: {error}", file=sys.stderr)
        return 2

    result = NovaParser().parse(text)
    for error in result.errors:
        print(error)
    if not result.ok:
        print(f"\nFAILED: {len(result.lex_errors)} lexical and {len(result.syntax_errors)} "
              f"syntax error(s). No AST was built.")
        return 1

    visitor = ASTJSONVisitor(include_positions=args.positions)
    if args.stdout:
        print(visitor.to_json(result.ast))
    else:
        out = Path(args.output) if args.output else Path(args.source).with_suffix(".ast.json")
        out.parent.mkdir(parents=True, exist_ok=True)
        visitor.write(result.ast, out)
        print(f"Syntax is valid. AST written to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
