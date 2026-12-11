"""Visitor design pattern for the NovaScript+ AST (Phase 3).

* ``Visitor``        - abstract base: one ``visit_<NodeClass>`` method per node.
                       Phase 4 (semantic analysis) and Phase 5 (IR generation)
                       will simply subclass it.
* ``ASTJSONVisitor`` - walks the tree and converts it to JSON-ready data.
"""
from __future__ import annotations

import json
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from ast_nodes import Node


class Visitor(ABC):
    """Abstract visitor. A subclass must implement every ``visit_*`` method."""

    def visit(self, node: Node):
        """Dispatch to the node's own accept() (double dispatch)."""
        return node.accept(self)

    @abstractmethod
    def visit_Program(self, node): ...
    @abstractmethod
    def visit_VariableDeclaration(self, node): ...
    @abstractmethod
    def visit_Parameter(self, node): ...
    @abstractmethod
    def visit_FunctionDeclaration(self, node): ...
    @abstractmethod
    def visit_Block(self, node): ...
    @abstractmethod
    def visit_Assignment(self, node): ...
    @abstractmethod
    def visit_ElifBranch(self, node): ...
    @abstractmethod
    def visit_IfStatement(self, node): ...
    @abstractmethod
    def visit_WhileStatement(self, node): ...
    @abstractmethod
    def visit_ForStatement(self, node): ...
    @abstractmethod
    def visit_ForeachStatement(self, node): ...
    @abstractmethod
    def visit_PrintStatement(self, node): ...
    @abstractmethod
    def visit_InputStatement(self, node): ...
    @abstractmethod
    def visit_ReturnStatement(self, node): ...
    @abstractmethod
    def visit_BreakStatement(self, node): ...
    @abstractmethod
    def visit_ContinueStatement(self, node): ...
    @abstractmethod
    def visit_ExpressionStatement(self, node): ...
    @abstractmethod
    def visit_BinaryExpression(self, node): ...
    @abstractmethod
    def visit_UnaryExpression(self, node): ...
    @abstractmethod
    def visit_Literal(self, node): ...
    @abstractmethod
    def visit_Identifier(self, node): ...
    @abstractmethod
    def visit_ArrayAccess(self, node): ...
    @abstractmethod
    def visit_FunctionCall(self, node): ...


class ASTJSONVisitor(Visitor):
    """Converts an AST into nested dicts/lists and then into a JSON string/file.

    Every node becomes ``{"type": "<NodeName>", ...fields...}``.
    With ``include_positions=True`` each node also gets ``line`` and ``column``.
    """

    def __init__(self, include_positions: bool = False):
        self.include_positions = include_positions

    # ---- public helpers -------------------------------------------------
    def to_dict(self, root: Node) -> Dict[str, Any]:
        return self.visit(root)

    def to_json(self, root: Node, indent: int = 2) -> str:
        return json.dumps(self.to_dict(root), ensure_ascii=False, indent=indent, allow_nan=False)

    def write(self, root: Node, path) -> None:
        Path(path).write_text(self.to_json(root) + "\n", encoding="utf-8")

    # ---- internal helpers -----------------------------------------------
    def _make(self, node: Node, **fields) -> Dict[str, Any]:
        data: Dict[str, Any] = {"type": type(node).__name__}
        if self.include_positions:
            data["line"] = node.line
            data["column"] = node.column
        data.update(fields)
        return data

    def _list(self, nodes: Iterable[Node]) -> List[Dict[str, Any]]:
        return [self.visit(n) for n in nodes]

    def _opt(self, node: Optional[Node]) -> Optional[Dict[str, Any]]:
        return None if node is None else self.visit(node)

    # ---- one method per node --------------------------------------------
    def visit_Program(self, n):
        return self._make(n, declarations=self._list(n.declarations))

    def visit_VariableDeclaration(self, n):
        return self._make(n, var_type=n.var_type, name=n.name,
                          array_size=self._opt(n.array_size), initializer=self._opt(n.initializer))

    def visit_Parameter(self, n):
        return self._make(n, param_type=n.param_type, name=n.name)

    def visit_FunctionDeclaration(self, n):
        return self._make(n, name=n.name, return_type=n.return_type,
                          parameters=self._list(n.parameters), body=self.visit(n.body))

    def visit_Block(self, n):
        return self._make(n, statements=self._list(n.statements))

    def visit_Assignment(self, n):
        return self._make(n, target=self.visit(n.target), value=self.visit(n.value))

    def visit_ElifBranch(self, n):
        return self._make(n, condition=self.visit(n.condition), body=self.visit(n.body))

    def visit_IfStatement(self, n):
        return self._make(n, condition=self.visit(n.condition), then_block=self.visit(n.then_block),
                          elif_branches=self._list(n.elif_branches), else_block=self._opt(n.else_block))

    def visit_WhileStatement(self, n):
        return self._make(n, condition=self.visit(n.condition), body=self.visit(n.body))

    def visit_ForStatement(self, n):
        return self._make(n, initializer=self.visit(n.initializer), condition=self.visit(n.condition),
                          update=self.visit(n.update), body=self.visit(n.body))

    def visit_ForeachStatement(self, n):
        return self._make(n, item_type=n.item_type, variable=n.variable,
                          collection=self.visit(n.collection), body=self.visit(n.body))

    def visit_PrintStatement(self, n):
        return self._make(n, expression=self.visit(n.expression))

    def visit_InputStatement(self, n):
        return self._make(n, target=self.visit(n.target))

    def visit_ReturnStatement(self, n):
        return self._make(n, value=self._opt(n.value))

    def visit_BreakStatement(self, n):
        return self._make(n)

    def visit_ContinueStatement(self, n):
        return self._make(n)

    def visit_ExpressionStatement(self, n):
        return self._make(n, expression=self.visit(n.expression))

    def visit_BinaryExpression(self, n):
        return self._make(n, operator=n.operator, left=self.visit(n.left), right=self.visit(n.right))

    def visit_UnaryExpression(self, n):
        return self._make(n, operator=n.operator, operand=self.visit(n.operand))

    def visit_Literal(self, n):
        return self._make(n, literal_type=n.literal_type, value=n.value, raw=n.raw)

    def visit_Identifier(self, n):
        return self._make(n, name=n.name)

    def visit_ArrayAccess(self, n):
        return self._make(n, name=n.name, index=self.visit(n.index))

    def visit_FunctionCall(self, n):
        return self._make(n, name=n.name, arguments=self._list(n.arguments))
