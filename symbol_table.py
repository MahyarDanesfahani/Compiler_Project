"""Symbol tables of NovaScript+ (Phase 4).

Every scope has its **own** table (a ``Scope`` object):

    global
     |-- function add          (parameters + local variables)
     |-- function main
     |     |-- while           (variables declared inside the braces)
     |     `-- if
     ...

A name is searched in the current table first and then in the parent tables, up
to the global one. ``SymbolTable`` keeps the tree and the "current scope".
Closed scopes are not thrown away, so the UI can show them and Phase 5 can use
them again.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterator, List, Optional

from type_system import is_array

VARIABLE, ARRAY, PARAMETER, FUNCTION = "variable", "array", "parameter", "function"


@dataclass
class Symbol:
    name: str
    kind: str                          # variable | array | parameter | function
    type: str                          # element type for arrays, return type for functions
    line: int
    column: int
    size: Optional[int] = None         # arrays only
    parameters: List[tuple] = field(default_factory=list)   # functions only: (type, name)
    scope: str = ""                    # name of the table that holds it (set by declare)
    uses: int = 0                      # how many times the name was used

    @property
    def value_type(self) -> str:
        """Type of the name when it is written alone (``int[]`` for an array)."""
        return self.type + "[]" if self.kind == ARRAY and not is_array(self.type) else self.type

    @property
    def signature(self) -> str:
        args = ", ".join(f"{t} {n}" for t, n in self.parameters)
        return f"{self.type} {self.name}({args})"

    @property
    def details(self) -> str:
        if self.kind == ARRAY:
            return "size unknown" if self.size is None else f"size {self.size}"
        if self.kind == FUNCTION:
            return self.signature
        return ""

    def to_dict(self) -> dict:
        data = {"name": self.name, "kind": self.kind, "type": self.type,
                "line": self.line, "column": self.column, "uses": self.uses}
        if self.kind == ARRAY:
            data["size"] = self.size
        if self.kind == FUNCTION:
            data["parameters"] = [{"type": t, "name": n} for t, n in self.parameters]
        return data


@dataclass
class Scope:
    name: str                          # "global", "function main", "while (line 7)" ...
    kind: str                          # global | function | block
    level: int
    line: int = 1
    parent: Optional["Scope"] = field(default=None, repr=False)
    symbols: Dict[str, Symbol] = field(default_factory=dict)
    children: List["Scope"] = field(default_factory=list)

    @property
    def path(self) -> str:
        """Full name, e.g.  global > function main > while (line 7)"""
        return self.name if self.parent is None else f"{self.parent.path} > {self.name}"

    def walk(self) -> Iterator["Scope"]:
        yield self
        for child in self.children:
            yield from child.walk()

    def has_symbols(self) -> bool:
        return any(scope.symbols for scope in self.walk())

    def to_dict(self) -> dict:
        return {"scope": self.name, "kind": self.kind, "level": self.level, "line": self.line,
                "symbols": [s.to_dict() for s in self.symbols.values()],
                "children": [c.to_dict() for c in self.children]}


class SymbolTable:
    def __init__(self):
        self.global_scope = Scope("global", "global", 0)
        self.current = self.global_scope

    def enter(self, name: str, kind: str, line: int) -> Scope:
        scope = Scope(name, kind, self.current.level + 1, line, parent=self.current)
        self.current.children.append(scope)
        self.current = scope
        return scope

    def exit(self) -> None:
        if self.current.parent is None:
            raise RuntimeError("cannot leave the global scope")
        self.current = self.current.parent

    def declare(self, symbol: Symbol) -> Optional[Symbol]:
        """Add to the current table. If the name is already in *this* table,
        nothing is added and the older symbol is returned."""
        old = self.current.symbols.get(symbol.name)
        if old is not None:
            return old
        symbol.scope = self.current.path
        self.current.symbols[symbol.name] = symbol
        return None

    def lookup(self, name: str) -> Optional[Symbol]:
        """Search from the current table up to the global table."""
        scope = self.current
        while scope is not None:
            if name in scope.symbols:
                return scope.symbols[name]
            scope = scope.parent
        return None

    def all_scopes(self) -> List[Scope]:
        return list(self.global_scope.walk())

    def to_dict(self) -> dict:
        return self.global_scope.to_dict()
