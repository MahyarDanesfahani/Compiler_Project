"""Phase 3 tests.   Run from the project folder:   python -m unittest discover -s tests -v"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ast_nodes import NODE_CLASSES, Block, FunctionDeclaration, Literal  # noqa: E402
from parser import NovaParser                                              # noqa: E402
from visitor import ASTJSONVisitor, Visitor                                # noqa: E402

SAMPLES = ROOT / "samples"
PARSER = NovaParser()          # building the LALR tables takes a moment, so build it once


def parse(source):
    return PARSER.parse(source)


def in_main(body):
    return parse("func main() {\n" + body + "\n}\n")


class Printer(Visitor):
    """A second Visitor: prints an expression fully parenthesised (shows the tree shape)."""
    def visit_BinaryExpression(self, n): return f"({self.visit(n.left)} {n.operator} {self.visit(n.right)})"
    def visit_UnaryExpression(self, n): return f"({n.operator}{self.visit(n.operand)})"
    def visit_Literal(self, n): return n.raw
    def visit_Identifier(self, n): return n.name
    def visit_ArrayAccess(self, n): return f"{n.name}[{self.visit(n.index)}]"
    def visit_FunctionCall(self, n): return f"{n.name}({', '.join(self.visit(a) for a in n.arguments)})"
    def visit_Assignment(self, n): return f"{self.visit(n.target)} = {self.visit(n.value)}"
    def visit_ExpressionStatement(self, n): return self.visit(n.expression)
    def visit_Block(self, n): return [self.visit(s) for s in n.statements]
    def visit_FunctionDeclaration(self, n): return self.visit(n.body)
    def visit_Program(self, n): return [self.visit(d) for d in n.declarations]
    # the statements below are not needed by these tests
    visit_VariableDeclaration = visit_Parameter = visit_ElifBranch = visit_IfStatement = \
        visit_WhileStatement = visit_ForStatement = visit_ForeachStatement = visit_PrintStatement = \
        visit_InputStatement = visit_ReturnStatement = visit_BreakStatement = visit_ContinueStatement = \
        lambda self, n: None


def shape(expression):
    """Parse `x = <expression>;` and return the parenthesised form of the right side."""
    result = in_main("x = " + expression + ";")
    assert result.ok, [str(e) for e in result.errors]
    assignment = result.ast.declarations[0].body.statements[0]
    return Printer().visit(assignment.value)


class SampleFiles(unittest.TestCase):
    def test_valid_samples_build_an_ast_and_json(self):
        names = ["basic", "functions", "control_flow", "loops_arrays", "literals_operators", "full_program"]
        for name in names:
            with self.subTest(sample=name):
                result = parse((SAMPLES / f"{name}.ns").read_text(encoding="utf-8"))
                self.assertTrue(result.ok, [str(e) for e in result.errors])
                data = json.loads(ASTJSONVisitor().to_json(result.ast))   # must be valid JSON
                self.assertEqual(data["type"], "Program")

    def test_every_error_sample_is_rejected(self):
        for path in sorted(SAMPLES.glob("error_*.ns")):
            with self.subTest(sample=path.name):
                result = parse(path.read_text(encoding="utf-8"))
                self.assertFalse(result.ok)
                self.assertIsNone(result.ast)
                self.assertTrue(result.errors)


class Precedence(unittest.TestCase):
    def test_multiplication_before_addition(self):
        self.assertEqual(shape("1 + 2 * 3"), "(1 + (2 * 3))")

    def test_left_associativity(self):
        self.assertEqual(shape("10 - 4 - 3"), "((10 - 4) - 3)")
        self.assertEqual(shape("8 / 4 / 2"), "((8 / 4) / 2)")

    def test_parentheses_override(self):
        self.assertEqual(shape("(1 + 2) * 3"), "((1 + 2) * 3)")

    def test_logical_and_relational_levels(self):
        self.assertEqual(shape("a || b && c"), "(a || (b && c))")
        self.assertEqual(shape("a == b && c < d"), "((a == b) && (c < d))")
        self.assertEqual(shape("a + 1 < b * 2"), "((a + 1) < (b * 2))")

    def test_unary_binds_tighter_than_binary(self):
        self.assertEqual(shape("-a * b"), "((-a) * b)")
        self.assertEqual(shape("!a && b"), "((!a) && b)")
        self.assertEqual(shape("- -a"), "(-(-a))")

    def test_calls_and_arrays_inside_expressions(self):
        self.assertEqual(shape("f(1, g(2)) + v[i + 1]"), "(f(1, g(2)) + v[(i + 1)])")


class Structure(unittest.TestCase):
    def test_function_signature_and_default_void(self):
        result = parse("func f(int a, float b) { }\nfunc int g() { return 1; }\n")
        f, g = result.ast.declarations
        self.assertEqual((f.name, f.return_type, [p.param_type for p in f.parameters]), ("f", "void", ["int", "float"]))
        self.assertEqual((g.name, g.return_type, g.parameters), ("g", "int", []))

    def test_if_elif_else(self):
        result = in_main("if (a) { } elif (b) { } elif (c) { } else { }")
        node = result.ast.declarations[0].body.statements[0]
        self.assertEqual(len(node.elif_branches), 2)
        self.assertIsInstance(node.else_block, Block)
        result = in_main("if (a) { }")
        self.assertEqual(result.ast.declarations[0].body.statements[0].elif_branches, [])
        self.assertIsNone(result.ast.declarations[0].body.statements[0].else_block)

    def test_loops(self):
        stmts = in_main("for (i = 0; i < 3; i = i + 1) { }\nwhile (x) { break; continue; }\n"
                        "foreach (int v in arr) { }").ast.declarations[0].body.statements
        self.assertEqual([type(s).__name__ for s in stmts], ["ForStatement", "WhileStatement", "ForeachStatement"])
        self.assertEqual((stmts[2].item_type, stmts[2].variable, stmts[2].collection.name), ("int", "v", "arr"))

    def test_arrays_declaration_and_access(self):
        result = parse("int a[10];\nfunc main() { a[2] = a[1]; }\n")
        decl, func = result.ast.declarations
        self.assertEqual(decl.array_size.value, 10)
        self.assertEqual(type(func.body.statements[0].target).__name__, "ArrayAccess")

    def test_io_return_and_call_statement(self):
        stmts = in_main("input(n); print(n + 1); return; return n; run();").ast.declarations[0].body.statements
        self.assertEqual([type(s).__name__ for s in stmts],
                         ["InputStatement", "PrintStatement", "ReturnStatement", "ReturnStatement", "ExpressionStatement"])
        self.assertIsNone(stmts[2].value)

    def test_literals_are_converted(self):
        def literal(text):
            return in_main(f"x = {text};").ast.declarations[0].body.statements[0].value
        self.assertEqual((literal("0xFF").value, literal("0xFF").literal_type), (255, "int"))
        self.assertEqual((literal("12").value, literal("12").literal_type), (12, "int"))
        self.assertEqual((literal("2.5e1").value, literal("2.5e1").literal_type), (25.0, "float"))
        self.assertEqual((literal("true").value, literal("false").value), (True, False))
        self.assertEqual(literal("'a'").value, "a")
        self.assertEqual(literal("'\\n'").value, "\n")
        self.assertEqual(literal('"a\\tb"').value, "a\tb")
        self.assertEqual(literal('"x"').raw, '"x"')

    def test_nodes_know_their_position(self):
        result = parse("int a;\n\nfunc main() {\n    a = 1;\n}\n")
        var, func = result.ast.declarations
        self.assertEqual((var.line, var.column), (1, 1))
        self.assertEqual((func.line, func.column), (3, 1))
        assign = func.body.statements[0]
        self.assertEqual((assign.line, assign.column), (4, 5))

    def test_comments_are_ignored(self):
        self.assertTrue(parse("// c\nint /* inline */ a; /* multi\nline */\n").ok)


class Errors(unittest.TestCase):
    def test_missing_semicolon_points_after_previous_token(self):
        result = parse("func main() {\n int x;\n x = 5\n print(x);\n}\n")
        self.assertEqual([(e.line, e.column, e.message) for e in result.syntax_errors], [(3, 7, "missing ';'")])

    def test_unexpected_token_lists_expected(self):
        e = in_main("x = ;").syntax_errors[0]
        self.assertEqual((e.line, e.column), (2, 5))     # the ';' in  "x = ;"
        self.assertIn("unexpected ';'", e.message)
        self.assertIn("expected expression", e.message)

    def test_missing_closing_brace_at_end_of_file(self):
        e = parse("func main() {\n x = 1;\n").syntax_errors[0]
        self.assertIn("end of file", e.message)
        self.assertIn("'}'", e.message)

    def test_recovery_finds_more_than_one_error(self):
        result = in_main("x = ;\nprint(x);\ny = 3 +;")
        self.assertEqual(len(result.syntax_errors), 2)
        self.assertEqual([e.line for e in result.syntax_errors], [2, 4])

    def test_top_level_statement_is_rejected(self):
        self.assertFalse(parse("int x;\nx = 5;\n").ok)

    def test_empty_program_is_rejected(self):
        self.assertFalse(parse("").ok)
        self.assertFalse(parse("// only a comment\n").ok)

    def test_lexical_errors_are_reported_and_block_the_ast(self):
        result = in_main("x = 5 @;")
        self.assertEqual(len(result.lex_errors), 1)
        self.assertEqual((result.lex_errors[0].line, result.lex_errors[0].char), (2, "@"))
        self.assertIsNone(result.ast)

    def test_parser_can_be_reused(self):
        self.assertFalse(parse("func main( {").ok)
        self.assertTrue(parse("func main() { }").ok)
        self.assertEqual(len(parse("int ;").syntax_errors), 1)


class VisitorPattern(unittest.TestCase):
    def test_visitor_is_abstract(self):
        with self.assertRaises(TypeError):
            Visitor()

    def test_visitor_has_a_method_for_every_node_class(self):
        for cls in NODE_CLASSES:
            with self.subTest(node=cls.__name__):
                self.assertTrue(hasattr(Visitor, "visit_" + cls.__name__))
                self.assertTrue(hasattr(ASTJSONVisitor, "visit_" + cls.__name__))

    def test_json_visitor_covers_every_node_in_the_big_sample(self):
        result = parse((SAMPLES / "full_program.ns").read_text(encoding="utf-8"))
        seen = set()

        def walk(value):
            if isinstance(value, dict):
                seen.add(value.get("type"))
                for v in value.values():
                    walk(v)
            elif isinstance(value, list):
                for v in value:
                    walk(v)
        walk(ASTJSONVisitor().to_dict(result.ast))
        self.assertGreaterEqual(len(seen), 15)

    def test_positions_are_optional_in_json(self):
        ast = parse("int a;").ast
        self.assertNotIn("line", ASTJSONVisitor().to_dict(ast))
        with_pos = ASTJSONVisitor(include_positions=True).to_dict(ast)
        self.assertEqual((with_pos["line"], with_pos["column"]), (1, 1))

    def test_json_file_is_written_as_utf8(self):
        import tempfile
        ast = parse('func main() { print("سلام"); }').ast
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "ast.json"
            ASTJSONVisitor().write(ast, out)
            text = out.read_text(encoding="utf-8")
            self.assertIn("سلام", json.loads(text)["declarations"][0]["body"]["statements"][0]["expression"]["value"])


if __name__ == "__main__":
    unittest.main()
