"""AST node classes for NovaScript+ (Phase 3).

Every node implements ``accept(visitor)`` and calls the visitor method that
belongs to its own class (double dispatch). This is the *Element* side of the
Visitor design pattern; the *Visitor* side lives in ``visitor.py``.

Every node also remembers where it starts in the source (``line`` / ``column``,
both 1-based) so that Phase 4 (semantic analysis) can report precise errors.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, List, Optional


@dataclass
class Node:
    """Base class of all AST nodes."""
    line: int = field(default=0, kw_only=True, repr=False)
    column: int = field(default=0, kw_only=True, repr=False)

    def accept(self, visitor):
        raise NotImplementedError(f"{type(self).__name__} must implement accept()")


# ---------------------------------------------------------------- program
@dataclass
class Program(Node):
    declarations: List[Node]

    def accept(self, visitor): return visitor.visit_Program(self)


# ----------------------------------------------------------- declarations
@dataclass
class VariableDeclaration(Node):
    var_type: str                           # int | float | bool | char | string
    name: str
    array_size: Optional[Node] = None       # expression, only for  int a[10];
    initializer: Optional[Node] = None      # expression, only for  int a = 5;

    def accept(self, visitor): return visitor.visit_VariableDeclaration(self)


@dataclass
class Parameter(Node):
    param_type: str
    name: str

    def accept(self, visitor): return visitor.visit_Parameter(self)


@dataclass
class FunctionDeclaration(Node):
    return_type: str                        # "void" when no type is written
    name: str
    parameters: List[Parameter]
    body: "Block"

    def accept(self, visitor): return visitor.visit_FunctionDeclaration(self)


# ------------------------------------------------------------- statements
@dataclass
class Block(Node):
    statements: List[Node]

    def accept(self, visitor): return visitor.visit_Block(self)


@dataclass
class Assignment(Node):
    target: Node                            # Identifier | ArrayAccess
    value: Node

    def accept(self, visitor): return visitor.visit_Assignment(self)


@dataclass
class ElifBranch(Node):
    condition: Node
    body: Block

    def accept(self, visitor): return visitor.visit_ElifBranch(self)


@dataclass
class IfStatement(Node):
    condition: Node
    then_block: Block
    elif_branches: List[ElifBranch]
    else_block: Optional[Block]

    def accept(self, visitor): return visitor.visit_IfStatement(self)


@dataclass
class WhileStatement(Node):
    condition: Node
    body: Block

    def accept(self, visitor): return visitor.visit_WhileStatement(self)


@dataclass
class ForStatement(Node):
    initializer: Assignment
    condition: Node
    update: Assignment
    body: Block

    def accept(self, visitor): return visitor.visit_ForStatement(self)


@dataclass
class ForeachStatement(Node):
    item_type: str
    variable: str
    collection: "Identifier"
    body: Block

    def accept(self, visitor): return visitor.visit_ForeachStatement(self)


@dataclass
class PrintStatement(Node):
    expression: Node

    def accept(self, visitor): return visitor.visit_PrintStatement(self)


@dataclass
class InputStatement(Node):
    target: "Identifier"

    def accept(self, visitor): return visitor.visit_InputStatement(self)


@dataclass
class ReturnStatement(Node):
    value: Optional[Node]                   # None for a bare  return;

    def accept(self, visitor): return visitor.visit_ReturnStatement(self)


@dataclass
class BreakStatement(Node):
    def accept(self, visitor): return visitor.visit_BreakStatement(self)


@dataclass
class ContinueStatement(Node):
    def accept(self, visitor): return visitor.visit_ContinueStatement(self)


@dataclass
class ExpressionStatement(Node):
    """A function call used as a statement:  greet();"""
    expression: "FunctionCall"

    def accept(self, visitor): return visitor.visit_ExpressionStatement(self)


# ------------------------------------------------------------ expressions
@dataclass
class BinaryExpression(Node):
    operator: str
    left: Node
    right: Node

    def accept(self, visitor): return visitor.visit_BinaryExpression(self)


@dataclass
class UnaryExpression(Node):
    operator: str
    operand: Node

    def accept(self, visitor): return visitor.visit_UnaryExpression(self)


@dataclass
class Literal(Node):
    value: Any                              # already converted to a Python value
    literal_type: str                       # int | float | bool | char | string
    raw: str                                # the lexeme exactly as written

    def accept(self, visitor): return visitor.visit_Literal(self)


@dataclass
class Identifier(Node):
    name: str

    def accept(self, visitor): return visitor.visit_Identifier(self)


@dataclass
class ArrayAccess(Node):
    name: str
    index: Node

    def accept(self, visitor): return visitor.visit_ArrayAccess(self)


@dataclass
class FunctionCall(Node):
    name: str
    arguments: List[Node]

    def accept(self, visitor): return visitor.visit_FunctionCall(self)


# Every concrete node class, in a single place (handy for tests and for
# checking that a Visitor handles all of them).
NODE_CLASSES = (
    Program, VariableDeclaration, Parameter, FunctionDeclaration, Block,
    Assignment, ElifBranch, IfStatement, WhileStatement, ForStatement,
    ForeachStatement, PrintStatement, InputStatement, ReturnStatement,
    BreakStatement, ContinueStatement, ExpressionStatement, BinaryExpression,
    UnaryExpression, Literal, Identifier, ArrayAccess, FunctionCall,
)
