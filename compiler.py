"""NovaScript+ compiler, phases 2 -> 4, from the command line.

    python compiler.py samples/functions.ns              # check + write JSON files
    python compiler.py samples/functions.ns --symbols    # also print the symbol tables
    python compiler.py samples/functions.ns --types      # also print every type check

``compile_source`` and ``save_outputs`` are also used by the UI, so the window
and the terminal always give the same answer.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from parser import NovaParser, ParseResult
from semantic import SemanticAnalyzer, SemanticResult, TypedASTVisitor
from symbol_table import SymbolTable

# the visitors are recursive: a very long expression such as 1 + 1 + ... + 1
# makes a deep tree, deeper than Python's default limit of 1000 calls
sys.setrecursionlimit(10_000)


@dataclass
class CompileResult:
    parse: ParseResult
    semantic: Optional[SemanticResult]     # None when lexing / parsing failed

    @property
    def ok(self) -> bool:
        return self.semantic is not None and self.semantic.ok


def compile_source(source: str, parser: Optional[NovaParser] = None) -> CompileResult:
    parsed = (parser or NovaParser()).parse(source)
    semantic = SemanticAnalyzer().analyze(parsed.ast) if parsed.ok else None
    return CompileResult(parsed, semantic)


def save_outputs(result: CompileResult, folder: Path, name: str) -> List[Path]:
    """Write <name>.ast.json (types included), .symbols.json and .semantic.json.

    Old files of the same name are removed first, so the folder never shows the
    result of an earlier version of the program.
    """
    folder.mkdir(parents=True, exist_ok=True)
    paths = [folder / f"{name}.{kind}.json" for kind in ("ast", "symbols", "semantic")]
    for path in paths:
        path.unlink(missing_ok=True)
    if result.semantic is None:
        return []
    data = [TypedASTVisitor(result.semantic).to_dict(result.parse.ast),
            result.semantic.table.to_dict(),
            result.semantic.report_dict()]
    for path, content in zip(paths, data):
        path.write_text(json.dumps(content, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return paths


# ---------------------------------------------------------------- printing
def _print_table(headings, rows):
    widths = [max(len(str(x)) for x in column) for column in zip(headings, *rows)]
    line = "+".join("-" * (w + 2) for w in widths)
    for number, row in enumerate([headings, *rows]):
        print("|".join(f" {str(cell):<{w}} " for cell, w in zip(row, widths)))
        if number == 0:
            print(line)


def print_symbols(table: SymbolTable):
    for scope in table.all_scopes():
        if not scope.symbols:
            continue
        print(f"\n[{scope.path}]  level {scope.level}")
        _print_table(("name", "kind", "type", "details", "line", "uses"),
                     [(s.name, s.kind, s.type, s.details, s.line, s.uses) for s in scope.symbols.values()])


def print_checks(result: SemanticResult):
    print()
    _print_table(("line", "col", "rule", "code", "expected", "found", "status"),
                 [(c.line, c.column, c.rule, c.code, c.expected, c.found, c.status) for c in result.checks])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Lexical, syntax and semantic analysis of a NovaScript+ file")
    ap.add_argument("source", help="NovaScript+ source file (.ns)")
    ap.add_argument("--symbols", action="store_true", help="print the symbol tables")
    ap.add_argument("--types", action="store_true", help="print the type-check report")
    ap.add_argument("-d", "--out-dir", help="folder for the JSON files (default: output/)")
    args = ap.parse_args(argv)

    path = Path(args.source)
    try:
        source = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        print(f"Cannot read {path}: {error}", file=sys.stderr)
        return 2

    result = compile_source(source)
    out_dir = Path(args.out_dir) if args.out_dir else Path(__file__).resolve().parent / "output"
    written = save_outputs(result, out_dir, path.stem)

    if result.semantic is None:
        for error in result.parse.errors:
            print(error)
        print(f"\nFAILED before semantic analysis: {len(result.parse.lex_errors)} lexical and "
              f"{len(result.parse.syntax_errors)} syntax error(s).")
        return 1

    semantic = result.semantic
    for diagnostic in semantic.diagnostics:
        print(diagnostic)
    if args.symbols:
        print_symbols(semantic.table)
    if args.types:
        print_checks(semantic)
    verdict = "PASSED" if semantic.ok else "FAILED"
    print(f"\nSemantic analysis {verdict}: {len(semantic.errors)} error(s), "
          f"{len(semantic.warnings)} warning(s), {len(semantic.checks)} check(s).")
    print("Written: " + ", ".join(p.name for p in written))
    return 0 if semantic.ok else 1


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):          # Persian text on a Windows console
        sys.stdout.reconfigure(errors="replace")
    sys.exit(main())
