"""Phase 4 tests.   Run from the Phase4 folder:   python -m unittest discover -s tests -v"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import type_system as ts                                   # noqa: E402
from compiler import compile_source, save_outputs          # noqa: E402
from parser import NovaParser                              # noqa: E402

SAMPLES = ROOT / "samples"
PARSER = NovaParser()


def check(source):
    result = compile_source(source, PARSER)
    assert result.semantic is not None, [str(e) for e in result.parse.errors]
    return result.semantic


def errors(source):
    return [d.message for d in check(source).errors]


def in_main(body, declarations=""):
    return errors(declarations + "\nfunc main() {\n" + body + "\n}\n")


class Base(unittest.TestCase):
    def assertOneError(self, found, *words):
        self.assertEqual(len(found), 1, found)
        for word in words:
            self.assertIn(word, found[0])


class Samples(Base):
    def test_valid_samples_have_no_semantic_error(self):
        for name in ("basic", "functions", "control_flow", "loops_arrays", "literals_operators",
                     "full_program", "type_conversions"):
            with self.subTest(sample=name):
                self.assertEqual(errors((SAMPLES / f"{name}.ns").read_text(encoding="utf-8")), [])

    def test_error_samples_report_the_expected_number_of_errors(self):
        expected = {"scope": 6, "types": 8, "arrays": 9, "functions": 12}
        for name, count in expected.items():
            with self.subTest(sample=name):
                found = errors((SAMPLES / f"semantic_error_{name}.ns").read_text(encoding="utf-8"))
                self.assertEqual(len(found), count, found)

    def test_no_semantic_analysis_after_a_syntax_error(self):
        self.assertIsNone(compile_source("func main( {", PARSER).semantic)


class Scopes(Base):
    def test_undeclared_and_use_before_declaration(self):
        self.assertOneError(in_main("x = 1;"), "'x' is not declared")
        self.assertOneError(in_main("x = 1; int x;"), "'x' is not declared")
        self.assertOneError(errors("func main() { f(); }\nfunc f() { }"), "'f' is not declared", "line 2")

    def test_global_must_come_before_the_function_that_uses_it(self):
        self.assertOneError(errors("func main() { g = 1; }\nint g;"), "declared later")

    def test_recursion_is_allowed(self):
        self.assertEqual(errors("func int f(int n) { if (n < 1) { return 0; } return f(n - 1); }"), [])

    def test_a_variable_cannot_initialize_itself(self):
        self.assertOneError(in_main("int x = x;"), "not declared")

    def test_locals_of_one_function_are_invisible_in_another(self):
        self.assertOneError(errors("func f() { int a; }\nfunc main() { a = 1; }"), "'a' is not declared")

    def test_block_scope_and_shadowing(self):
        self.assertEqual(in_main('int x; { string x; x = "a"; } x = 1;'), [])
        self.assertOneError(in_main("if (true) { int y; } y = 1;"), "'y' is not declared")

    def test_duplicates(self):
        self.assertOneError(in_main("int a; float a;"), "already declared")
        self.assertOneError(errors("func f(int a, int a) { }"), "already declared")
        self.assertOneError(errors("func f(int a) { int a; }"), "already declared")
        self.assertOneError(errors("int f;\nfunc f() { }"), "already declared")
        self.assertOneError(errors("func f() { }\nfunc f() { }"), "already declared")

    def test_there_is_one_table_per_scope(self):
        table = check("int g;\nfunc f(int p) { int l; while (true) { int w; } }").table
        scopes = table.all_scopes()
        self.assertEqual([s.name.split(" (")[0] for s in scopes], ["global", "function f", "while"])
        self.assertEqual([list(s.symbols) for s in scopes], [["g", "f"], ["p", "l"], ["w"]])
        self.assertEqual([s.level for s in scopes], [0, 1, 2])


class Assignments(Base):
    def test_int_to_float_is_allowed_with_a_warning(self):
        result = check("func main() { float f; f = 1; float g = 2; }")
        self.assertEqual(result.errors, [])
        self.assertEqual(sum("int to float" in w.message for w in result.warnings), 2)

    def test_float_to_int_is_an_error(self):
        self.assertOneError(in_main("int i; i = 1.0;"), "expected int, found float")
        self.assertOneError(in_main("int i = 1.0;"), "expected int, found float")

    def test_all_other_pairs_must_be_identical(self):
        values = {ts.INT: "1", ts.FLOAT: "1.0", ts.BOOL: "true", ts.CHAR: "'a'", ts.STRING: '"a"'}
        for target in values:
            for source, text in values.items():
                with self.subTest(target=target, source=source):
                    allowed = target == source or (target, source) == (ts.FLOAT, ts.INT)
                    self.assertEqual(not in_main(f"{target} v; v = {text};"), allowed)


class Operators(Base):
    def test_logical_operators_need_bool(self):
        for expression in ("1 && true", "true || 0", "!1", '!"a"', "1 && 2"):
            with self.subTest(expression=expression):
                self.assertOneError(in_main(f"bool b; b = {expression};"), "bool")
        self.assertEqual(in_main("bool b; b = !true && false || 1 < 2;"), [])

    def test_arithmetic(self):
        self.assertOneError(in_main("int i; i = 1 + 2.0;"), "expected int, found float")
        self.assertOneError(in_main("int i; i = true + 1;"), "operator '+'")
        self.assertOneError(in_main("int i; i = 5 % 2.0;"), "operator '%'")
        self.assertOneError(in_main("int i; i = -true;"), "operator '-'")

    def test_comparisons(self):
        self.assertEqual(in_main("bool b; b = 1 == 1.0; b = 'a' < 'b'; b = \"a\" != \"b\";"), [])
        self.assertOneError(in_main("bool b; b = 1 == true;"), "operator '=='")
        self.assertOneError(in_main('bool b; b = "a" < "b";'), "operator '<'")

    def test_conditions_must_be_bool(self):
        for code in ("if (1) { }", "if (true) { } elif (1) { }", "while (1) { }",
                     "int i; for (i = 0; i + 1; i = i + 1) { }"):
            with self.subTest(code=code):
                self.assertOneError(in_main(code), "must be bool")

    def test_one_mistake_gives_one_message(self):
        self.assertOneError(in_main("int i; i = (nothing + 1) * 2 - 3;"), "not declared")


class Arrays(Base):
    def test_index_must_be_int(self):
        for index in ("1.0", "true", "'a'", '"0"'):
            with self.subTest(index=index):
                self.assertOneError(in_main(f"a[{index}] = 1;", "int a[3];"), "index must be int")

    def test_bounds(self):
        for index in ("0", "2", "1 + 1", "0x2"):
            self.assertEqual(in_main(f"a[{index}] = 1;", "int a[3];"), [], index)
        for index in ("3", "-1", "1 + 2", "10 / 3", "0xA"):
            with self.subTest(index=index):
                self.assertOneError(in_main(f"print(a[{index}]);", "int a[3];"), "out of bounds")

    def test_unknown_index_is_marked_for_run_time(self):
        result = check("int a[3];\nfunc main() { int i; i = 9; a[i] = 1; }")
        self.assertEqual(result.errors, [])
        self.assertIn("RUNTIME", [c.status for c in result.checks])

    def test_size_must_be_a_positive_constant_int(self):
        for declaration in ("int a[0];", "int a[-2];", "int a[2.0];", "int n; int a[n];"):
            with self.subTest(declaration=declaration):
                self.assertOneError(errors(declaration), "size of array 'a'")

    def test_wrong_use(self):
        self.assertOneError(in_main("int x; x[0] = 1;"), "not an array")
        self.assertOneError(in_main("a = 1;", "int a[3];"), "without an index")
        self.assertOneError(in_main("print(a);", "int a[3];"), "without an index")
        self.assertOneError(in_main("input(a);", "int a[3];"), "without an index")

    def test_foreach(self):
        self.assertEqual(in_main("foreach (float v in a) { print(v); }", "int a[3];"), [])
        self.assertOneError(in_main("foreach (int v in a) { }", "float a[3];"), "expected int, found float")
        self.assertOneError(in_main("int x; foreach (int v in x) { }"), "needs an array")


class Functions(Base):
    F = "func int f(int a, float b) { return a; }"

    def test_argument_count_and_types(self):
        self.assertEqual(in_main("print(f(1, 2.0));", self.F), [])
        self.assertOneError(in_main("print(f(1));", self.F), "takes 2")
        self.assertOneError(in_main("print(f(1, 2.0, 3));", self.F), "takes 2")
        self.assertOneError(in_main("print(f(1.0, 2.0));", self.F), "must be int, found float")
        self.assertOneError(in_main("print(f(1, 2));", self.F), "must be float, found int")

    def test_return_type(self):
        self.assertEqual(errors("func float f() { return 1; }"), [])
        self.assertOneError(errors("func int f() { return 1.0; }"), "expected int, found float")
        self.assertOneError(errors("func int f() { return; }"), "must return")
        self.assertOneError(errors("func f() { return 1; }"), "cannot return a value")
        self.assertEqual(errors("func f() { return; }"), [])

    def test_every_path_must_return(self):
        good = ("if (true) { return 1; } else { return 2; }",
                "if (true) { return 1; } elif (false) { return 2; } else { return 3; }",
                "while (true) { return 1; }",
                "{ return 1; }")
        bad = ("", "if (true) { return 1; }", "while (true) { break; }",
               "if (true) { return 1; } elif (false) { } else { return 3; }")
        for body in good:
            with self.subTest(body=body):
                self.assertEqual(errors("func int f() { " + body + " }"), [])
        for body in bad:
            with self.subTest(body=body):
                self.assertOneError(errors("func int f() { " + body + " }"), "on every path")

    def test_void_result_cannot_be_used(self):
        self.assertOneError(in_main("int x; x = g();", "func g() { }"), "returns void")
        self.assertEqual(in_main("g();", "func g() { }"), [])

    def test_calling_a_variable_and_reading_a_function(self):
        self.assertOneError(in_main("int x; x();"), "not a function")
        self.assertOneError(in_main("int x; x = f;", self.F), "is a function")


class Flow(Base):
    def test_break_and_continue_need_a_loop(self):
        self.assertOneError(in_main("break;"), "inside a loop")
        self.assertOneError(in_main("if (true) { continue; }"), "inside a loop")
        self.assertEqual(in_main("while (true) { if (true) { break; } continue; }"), [])

    def test_warnings(self):
        messages = [w.message for w in check("func f() { return; print(1); print(2 / 0); }").warnings]
        self.assertTrue(any("unreachable" in m for m in messages))
        self.assertTrue(any("division by zero" in m for m in messages))
        self.assertTrue(any("main" in m for m in messages))


class Robustness(Base):
    def test_a_long_expression_does_not_crash(self):
        self.assertEqual(in_main("int x = " + " + ".join(["1"] * 600) + ";"), [])


class Lexer(Base):
    def test_unterminated_comment_is_a_lexical_error(self):
        result = compile_source("func main() { }\n/* never closed", PARSER).parse
        self.assertEqual([str(e) for e in result.errors],
                         ["Lexical error at line 2, column 1: unterminated block comment"])

    def test_string_cannot_span_lines(self):
        result = compile_source('func main() { print("a\nb"); }', PARSER).parse
        self.assertTrue(result.lex_errors)


class Outputs(Base):
    def test_json_files_and_removal_of_old_ones(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            paths = save_outputs(compile_source("func main() { float x = 1 + 2; }", PARSER), folder, "p")
            ast, symbols, report = (json.loads(p.read_text(encoding="utf-8")) for p in paths)
            value = ast["declarations"][0]["body"]["statements"][0]["initializer"]
            self.assertEqual(value["inferred_type"], "int")
            self.assertEqual(symbols["scope"], "global")
            self.assertTrue(report["ok"])
            self.assertEqual(save_outputs(compile_source("func (", PARSER), folder, "p"), [])
            self.assertEqual(list(folder.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
