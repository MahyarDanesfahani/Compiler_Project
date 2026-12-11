"""NovaScript+ - Phase 4: semantic analysis.

``SemanticAnalyzer`` is a Visitor (see ``visitor.py``) that walks the AST built
by the parser ONCE, from top to bottom, and

  1. builds the symbol tables (global, one per function, one per inner block);
     a variable or function must be declared before it is used;
  2. checks the types of assignments, operators, conditions and array indexes,
     and checks array bounds;
  3. checks function calls (number and types of arguments) and ``return``.

It never stops at the first problem: every error is collected. Because the walk
is one pass in source order, "declared before use" comes for free.

The result (``SemanticResult``) holds the symbol tables, the list of every check
that was made (the "type checker" view of the UI) and the errors / warnings.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional

import type_system as ts
from ast_nodes import (ArrayAccess, BinaryExpression, Block, BreakStatement, ContinueStatement,
                       ForStatement, FunctionCall, FunctionDeclaration, IfStatement, Literal,
                       Node, Program, ReturnStatement, UnaryExpression, VariableDeclaration,
                       WhileStatement)
from symbol_table import (ARRAY, FUNCTION, PARAMETER, VARIABLE, Symbol, SymbolTable)
from visitor import ASTJSONVisitor, Visitor

# status of one line of the type-check report
OK, CONVERT, RUNTIME, FAIL = "OK", "CONVERT", "RUNTIME", "ERROR"


# ======================================================================
#  Results
# ======================================================================
@dataclass
class Diagnostic:
    line: int
    column: int
    message: str
    category: str                      # scope | type | array | function | flow
    severity: str = "error"            # error | warning
    length: int = 1                    # how many characters to mark in the editor

    def __str__(self) -> str:
        kind = "Semantic error" if self.severity == "error" else "Warning"
        return f"{kind} at line {self.line}, column {self.column}: {self.message}"


@dataclass
class TypeCheck:
    """One rule that was applied to one piece of the program."""
    line: int
    column: int
    rule: str                          # "assignment", "operator &&", "array index" ...
    code: str                          # the checked source text
    expected: str
    found: str
    status: str                        # OK | CONVERT | RUNTIME | ERROR
    scope: str = ""


@dataclass
class SemanticResult:
    table: SymbolTable
    checks: List[TypeCheck] = field(default_factory=list)
    diagnostics: List[Diagnostic] = field(default_factory=list)
    node_types: Dict[int, str] = field(default_factory=dict)        # id(node) -> type
    node_symbols: Dict[int, Symbol] = field(default_factory=dict)   # id(node) -> symbol

    @property
    def errors(self) -> List[Diagnostic]:
        return [d for d in self.diagnostics if d.severity == "error"]

    @property
    def warnings(self) -> List[Diagnostic]:
        return [d for d in self.diagnostics if d.severity == "warning"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def report_dict(self) -> dict:
        return {"ok": self.ok,
                "errors": [asdict(d) for d in self.errors],
                "warnings": [asdict(d) for d in self.warnings],
                "type_checks": [asdict(c) for c in self.checks]}


# ======================================================================
#  AST -> source text (used in messages and in the type-check report)
# ======================================================================
_PRECEDENCE = {"||": 1, "&&": 2, "==": 3, "!=": 3, "<": 4, "<=": 4, ">": 4, ">=": 4,
               "+": 5, "-": 5, "*": 6, "/": 6, "%": 6}


def source_of(node: Node, parent_level: int = 0) -> str:
    if isinstance(node, Literal):
        return node.raw
    if isinstance(node, ArrayAccess):
        return f"{node.name}[{source_of(node.index)}]"
    if isinstance(node, FunctionCall):
        return f"{node.name}({', '.join(source_of(a) for a in node.arguments)})"
    if isinstance(node, UnaryExpression):
        return node.operator + source_of(node.operand, 7)
    if isinstance(node, BinaryExpression):
        level = _PRECEDENCE[node.operator]
        text = (f"{source_of(node.left, level)} {node.operator} "
                f"{source_of(node.right, level + 1)}")
        return f"({text})" if level < parent_level else text
    return getattr(node, "name", type(node).__name__)


# ======================================================================
#  Compile-time constants (for array sizes and array bounds)
# ======================================================================
def constant_value(node: Node) -> Optional[int]:
    """The value of an int expression made only of literals, else None."""
    if isinstance(node, Literal):
        return node.value if node.literal_type == ts.INT else None
    if isinstance(node, UnaryExpression) and node.operator == "-":
        value = constant_value(node.operand)
        return None if value is None else -value
    if isinstance(node, BinaryExpression) and node.operator in ts.ARITHMETIC_OPERATORS:
        a, b = constant_value(node.left), constant_value(node.right)
        if a is None or b is None:
            return None
        if node.operator == "+":
            return a + b
        if node.operator == "-":
            return a - b
        if node.operator == "*":
            return a * b
        if b == 0:
            return None
        quotient = abs(a) // abs(b)            # division rounds toward zero, like C
        if (a < 0) != (b < 0):
            quotient = -quotient
        return quotient if node.operator == "/" else a - b * quotient
    return None


# ======================================================================
#  "Does every path of this code end with return?"
# ======================================================================
def _has_break(node: Node) -> bool:
    """Is there a ``break`` that leaves the loop whose body is ``node``?"""
    if isinstance(node, BreakStatement):
        return True
    if isinstance(node, Block):
        return any(_has_break(s) for s in node.statements)
    if isinstance(node, IfStatement):
        blocks = [node.then_block, *(b.body for b in node.elif_branches), node.else_block]
        return any(b is not None and _has_break(b) for b in blocks)
    return False                       # a break inside an inner loop belongs to that loop


def always_returns(node: Node) -> bool:
    if isinstance(node, ReturnStatement):
        return True
    if isinstance(node, Block):
        return any(always_returns(s) for s in node.statements)
    if isinstance(node, IfStatement):
        return (node.else_block is not None and always_returns(node.then_block)
                and all(always_returns(b.body) for b in node.elif_branches)
                and always_returns(node.else_block))
    if isinstance(node, (WhileStatement, ForStatement)):      # while (true) without break
        condition = node.condition
        return (isinstance(condition, Literal) and condition.value is True
                and not _has_break(node.body))
    return False


# ======================================================================
#  The analyzer
# ======================================================================
class SemanticAnalyzer(Visitor):
    """Use:  result = SemanticAnalyzer().analyze(ast)

    Every visit_* of an expression returns its type; statements return None.
    """

    def analyze(self, program: Program) -> SemanticResult:
        self.table = SymbolTable()
        self.result = SemanticResult(self.table)
        self.function: Optional[Symbol] = None     # the function we are inside
        self.loop_depth = 0
        # only used to give a better message ("it is declared later")
        self.global_lines: Dict[str, int] = {}
        for declaration in program.declarations:
            self.global_lines.setdefault(declaration.name, declaration.line)
        self.visit(program)
        self.result.diagnostics.sort(key=lambda d: (d.line, d.column))
        return self.result

    # ------------------------------------------------------------- helpers
    def _error(self, node: Node, message: str, category: str, length: int = 1):
        self.result.diagnostics.append(
            Diagnostic(node.line, node.column, message, category, "error", length))

    def _warn(self, node: Node, message: str, category: str):
        self.result.diagnostics.append(
            Diagnostic(node.line, node.column, message, category, "warning"))

    def _check(self, node: Node, rule: str, code: str, expected: str, found: str, status: str):
        self.result.checks.append(TypeCheck(node.line, node.column, rule, code, expected,
                                            found, status, self.table.current.path))

    def _type_of(self, node: Node) -> str:
        type_name = self.visit(node)
        self.result.node_types[id(node)] = type_name
        return type_name

    def _value(self, node: Node) -> str:
        """Type of an expression that must be a single value (not array, not void)."""
        type_name = self._type_of(node)
        if ts.is_array(type_name):
            self._error(node, f"array '{source_of(node)}' cannot be used without an index",
                        "array", len(node.name))
            self._check(node, "value", source_of(node), "single value", type_name, FAIL)
            return ts.ERROR
        if type_name == ts.VOID:
            self._error(node, f"'{source_of(node)}' returns void and has no value",
                        "function", len(node.name))
            self._check(node, "value", source_of(node), "single value", ts.VOID, FAIL)
            return ts.ERROR
        return type_name

    def _store(self, node: Node, rule: str, code: str, target: str, source: str, what: str):
        """Rule of assignment: same type, or int -> float."""
        if ts.ERROR in (target, source):
            return
        if not ts.assignable(target, source):
            self._error(node, f"cannot {what}: expected {target}, found {source}", "type")
            self._check(node, rule, code, target, source, FAIL)
        elif ts.needs_conversion(target, source):
            self._warn(node, f"implicit conversion from int to float in '{code}'", "type")
            self._check(node, rule, code, target, source, CONVERT)
        else:
            self._check(node, rule, code, target, source, OK)

    def _condition(self, expression: Node, keyword: str):
        found = self._value(expression)
        if found == ts.ERROR:
            return
        status = OK if found == ts.BOOL else FAIL
        if status == FAIL:
            self._error(expression, f"condition of '{keyword}' must be bool, found {found}", "type")
        self._check(expression, f"{keyword} condition", source_of(expression), ts.BOOL, found, status)

    def _declare(self, symbol: Symbol, node: Node) -> bool:
        old = self.table.declare(symbol)
        if old is None:
            return True
        self._error(node, f"'{symbol.name}' is already declared in this scope "
                          f"(first declared at line {old.line})", "scope")
        return False

    def _resolve(self, node: Node, name: str, what: str) -> Optional[Symbol]:
        """Find a name; report it when it was not declared before this point."""
        symbol = self.table.lookup(name)
        if symbol is None:
            later = self.global_lines.get(name, 0)
            hint = (f" (it is declared later, at line {later}; declare it before use)"
                    if later > node.line else "")
            self._error(node, f"{what} '{name}' is not declared{hint}", "scope", len(name))
            return None
        symbol.uses += 1
        self.result.node_symbols[id(node)] = symbol
        return symbol

    def _statements(self, statements: List[Node]):
        finished = False
        for statement in statements:
            if finished:
                self._warn(statement, "unreachable code", "flow")
                finished = False                   # one warning is enough
            self.visit(statement)
            if isinstance(statement, (ReturnStatement, BreakStatement, ContinueStatement)):
                finished = True

    def _scoped_block(self, block: Block, label: str):
        """A block of if / while / for ... gets its own symbol table."""
        self.table.enter(f"{label} (line {block.line})", "block", block.line)
        self._statements(block.statements)
        self.table.exit()

    def _loop_body(self, block: Block, label: str):
        self.loop_depth += 1
        self._scoped_block(block, label)
        self.loop_depth -= 1

    # ======================================================= declarations
    def visit_Program(self, node):
        for declaration in node.declarations:
            self.visit(declaration)
        main = self.table.global_scope.symbols.get("main")
        if main is None or main.kind != FUNCTION:
            self._warn(node, "the program has no 'main' function", "function")

    def visit_VariableDeclaration(self, node: VariableDeclaration):
        symbol = Symbol(node.name, VARIABLE, node.var_type, node.line, node.column)
        if node.array_size is not None:
            symbol.kind = ARRAY
            symbol.size = self._array_size(node)
        # the initializer is checked BEFORE the name exists:  int x = x;  is wrong
        initial = None if node.initializer is None else self._value(node.initializer)
        if not self._declare(symbol, node):
            return
        if initial is not None:
            code = f"{node.var_type} {node.name} = {source_of(node.initializer)}"
            self._store(node, "initialization", code, node.var_type, initial,
                        f"initialize '{node.name}'")

    def _array_size(self, node: VariableDeclaration) -> Optional[int]:
        expression = node.array_size
        code = f"{node.var_type} {node.name}[{source_of(expression)}]"
        found = self._value(expression)
        if found == ts.ERROR:
            return None
        if found != ts.INT:
            self._error(expression, f"size of array '{node.name}' must be int, found {found}", "array")
            self._check(expression, "array size", code, ts.INT, found, FAIL)
            return None
        size = constant_value(expression)
        if size is None or size <= 0:
            problem = "a constant expression" if size is None else f"positive, found {size}"
            self._error(expression, f"size of array '{node.name}' must be {problem}", "array")
            self._check(expression, "array size", code, "constant int > 0",
                        "not constant" if size is None else str(size), FAIL)
            return None
        self._check(expression, "array size", code, "constant int > 0", str(size), OK)
        return size

    def visit_Parameter(self, node):
        self._declare(Symbol(node.name, PARAMETER, node.param_type, node.line, node.column), node)

    def visit_FunctionDeclaration(self, node: FunctionDeclaration):
        symbol = Symbol(node.name, FUNCTION, node.return_type, node.line, node.column,
                        parameters=[(p.param_type, p.name) for p in node.parameters])
        # declared before the body is checked, so a function may call itself
        self._declare(symbol, node)
        self.function = symbol
        # parameters and the local variables of the body share one table
        self.table.enter(f"function {node.name}", "function", node.line)
        for parameter in node.parameters:
            self.visit(parameter)
        self._statements(node.body.statements)
        self.table.exit()
        self.function = None
        if node.return_type != ts.VOID:
            complete = always_returns(node.body)
            self._check(node, "all paths return", symbol.signature, "return on every path",
                        "yes" if complete else "no", OK if complete else FAIL)
            if not complete:
                self._error(node, f"function '{node.name}' must return {node.return_type} "
                                  f"on every path", "function")

    # ========================================================= statements
    def visit_Block(self, node):
        self._scoped_block(node, "block")

    def visit_Assignment(self, node):
        target = self._value(node.target)
        value = self._value(node.value)
        code = f"{source_of(node.target)} = {source_of(node.value)}"
        self._store(node, "assignment", code, target, value,
                    f"assign to '{source_of(node.target)}'")

    def visit_IfStatement(self, node):
        self._condition(node.condition, "if")
        self._scoped_block(node.then_block, "if")
        for branch in node.elif_branches:
            self.visit(branch)
        if node.else_block is not None:
            self._scoped_block(node.else_block, "else")

    def visit_ElifBranch(self, node):
        self._condition(node.condition, "elif")
        self._scoped_block(node.body, "elif")

    def visit_WhileStatement(self, node):
        self._condition(node.condition, "while")
        self._loop_body(node.body, "while")

    def visit_ForStatement(self, node):
        self.visit(node.initializer)
        self._condition(node.condition, "for")
        self.visit(node.update)
        self._loop_body(node.body, "for")

    def visit_ForeachStatement(self, node):
        collection = self._resolve(node.collection, node.collection.name, "array")
        element = ts.ERROR
        code = f"foreach ({node.item_type} {node.variable} in {node.collection.name})"
        if collection is not None:
            self.result.node_types[id(node.collection)] = collection.value_type
            if collection.kind == ARRAY:
                element = collection.type
            else:
                self._error(node.collection, f"foreach needs an array, '{collection.name}' is a "
                                             f"{collection.kind}", "array", len(collection.name))
                self._check(node.collection, "foreach", code, "array", collection.kind, FAIL)
        self.table.enter(f"foreach (line {node.line})", "block", node.line)
        self._declare(Symbol(node.variable, VARIABLE, node.item_type, node.line, node.column), node)
        self._store(node, "foreach", code, node.item_type, element,
                    f"put the elements into '{node.variable}'")
        self.loop_depth += 1
        self._statements(node.body.statements)
        self.loop_depth -= 1
        self.table.exit()

    def visit_PrintStatement(self, node):
        found = self._value(node.expression)
        if found != ts.ERROR:
            self._check(node, "print", f"print({source_of(node.expression)})",
                        "any single value", found, OK)

    def visit_InputStatement(self, node):
        found = self._value(node.target)
        if found != ts.ERROR:
            self._check(node, "input", f"input({node.target.name})", "variable", found, OK)

    def visit_ReturnStatement(self, node):
        found = ts.VOID if node.value is None else self._value(node.value)
        expected = self.function.type                  # grammar: return is always in a function
        code = "return" if node.value is None else f"return {source_of(node.value)}"
        if found == ts.ERROR:
            return
        if expected == ts.VOID and node.value is not None:
            self._error(node, f"void function '{self.function.name}' cannot return a value", "function")
            self._check(node, "return", code, ts.VOID, found, FAIL)
        elif expected != ts.VOID and node.value is None:
            self._error(node, f"function '{self.function.name}' must return a {expected} value", "function")
            self._check(node, "return", code, expected, ts.VOID, FAIL)
        else:
            self._store(node, "return", code, expected, found,
                        f"return from '{self.function.name}'")

    def visit_BreakStatement(self, node):
        if self.loop_depth == 0:
            self._error(node, "'break' is only allowed inside a loop", "flow", 5)

    def visit_ContinueStatement(self, node):
        if self.loop_depth == 0:
            self._error(node, "'continue' is only allowed inside a loop", "flow", 8)

    def visit_ExpressionStatement(self, node):
        self._type_of(node.expression)             # a call; its result may be ignored

    # ======================================================== expressions
    def visit_Literal(self, node):
        return node.literal_type

    def visit_Identifier(self, node):
        symbol = self._resolve(node, node.name, "variable")
        if symbol is None:
            return ts.ERROR
        if symbol.kind == FUNCTION:
            self._error(node, f"'{node.name}' is a function; call it with ()", "function", len(node.name))
            return ts.ERROR
        return symbol.value_type

    def visit_ArrayAccess(self, node):
        symbol = self._resolve(node, node.name, "array")
        index = self._value(node.index)
        code = source_of(node)
        if index not in (ts.INT, ts.ERROR):
            self._error(node.index, f"array index must be int, found {index}", "array")
            self._check(node.index, "array index", code, ts.INT, index, FAIL)
        if symbol is None:
            return ts.ERROR
        if symbol.kind != ARRAY:
            self._error(node, f"'{node.name}' is not an array and cannot be indexed", "array", len(node.name))
            self._check(node, "array access", code, "array", symbol.kind, FAIL)
            return ts.ERROR
        if index == ts.INT:
            self._check(node.index, "array index", code, ts.INT, index, OK)
            self._bounds(node, symbol, code)
        return symbol.type

    def _bounds(self, node: ArrayAccess, symbol: Symbol, code: str):
        if symbol.size is None:
            return
        valid = f"0..{symbol.size - 1}"
        value = constant_value(node.index)
        if value is None:                          # known only when the program runs
            self._check(node.index, "array bounds", code, valid, "run-time value", RUNTIME)
        elif 0 <= value < symbol.size:
            self._check(node.index, "array bounds", code, valid, str(value), OK)
        else:
            self._error(node.index, f"index {value} is out of bounds for array '{symbol.name}' "
                                    f"(valid: {valid})", "array")
            self._check(node.index, "array bounds", code, valid, str(value), FAIL)

    def visit_FunctionCall(self, node):
        symbol = self._resolve(node, node.name, "function")
        arguments = [self._value(a) for a in node.arguments]
        if symbol is None:
            return ts.ERROR
        if symbol.kind != FUNCTION:
            self._error(node, f"'{node.name}' is a {symbol.kind}, not a function", "function", len(node.name))
            return ts.ERROR
        code = source_of(node)
        wanted, given = len(symbol.parameters), len(arguments)
        self._check(node, "argument count", code, str(wanted), str(given),
                    OK if wanted == given else FAIL)
        if wanted != given:
            self._error(node, f"function '{node.name}' takes {wanted} argument(s), {given} given",
                        "function", len(node.name))
        pairs = zip(symbol.parameters, node.arguments, arguments)
        for number, ((expected, name), argument, found) in enumerate(pairs, start=1):
            if found == ts.ERROR:
                continue
            good = ts.argument_matches(expected, found)
            status = (CONVERT if ts.needs_conversion(expected, found) else OK) if good else FAIL
            self._check(argument, f"argument {number} of {node.name}", source_of(argument),
                        expected, found, status)
            if not good:
                self._error(argument, f"argument {number} of '{node.name}' (parameter '{name}') "
                                      f"must be {expected}, found {found}", "function")
        return symbol.type

    def visit_UnaryExpression(self, node):
        operand = self._value(node.operand)
        result = ts.unary_result(node.operator, operand)
        if operand != ts.ERROR:
            needed = ts.BOOL if node.operator == "!" else "int or float"
            self._check(node, f"operator {node.operator}", source_of(node), needed, operand,
                        FAIL if result is None else OK)
        if result is None:
            needed = "a bool" if node.operator == "!" else "an int or float"
            self._error(node, f"operator '{node.operator}' needs {needed} operand, found {operand}", "type")
            return ts.ERROR
        return result

    def visit_BinaryExpression(self, node):
        left = self._value(node.left)
        right = self._value(node.right)
        operator = node.operator
        result = ts.binary_result(operator, left, right)
        if ts.ERROR not in (left, right):
            found = f"{left} {operator} {right}"
            if result is None:
                status = FAIL
            else:
                mixed = {left, right} == {ts.INT, ts.FLOAT}
                status = CONVERT if mixed else OK
            self._check(node, f"operator {operator}", source_of(node),
                        ts.operand_requirement(operator), found, status)
        if result is None:
            self._error(node, f"operator '{operator}' needs {ts.operand_requirement(operator)}, "
                              f"found {left} and {right}", "type")
            return ts.ERROR
        if operator in ("/", "%") and constant_value(node.right) == 0:
            self._warn(node, f"division by zero in '{source_of(node)}'", "type")
        return result


# ======================================================================
#  The AST with the types written on it
# ======================================================================
class TypedASTVisitor(ASTJSONVisitor):
    """Same JSON as Phase 3, plus ``"inferred_type"`` on every expression."""

    def __init__(self, result: SemanticResult, include_positions: bool = False):
        super().__init__(include_positions)
        self.result = result

    def _make(self, node, **fields):
        data = super()._make(node, **fields)
        type_name = self.result.node_types.get(id(node))
        if type_name is not None:
            data["inferred_type"] = "error" if type_name == ts.ERROR else type_name
        return data


def analyze(program: Program) -> SemanticResult:
    """Convenience wrapper."""
    return SemanticAnalyzer().analyze(program)
