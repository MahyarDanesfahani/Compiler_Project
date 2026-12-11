"""The window of the NovaScript+ compiler (phases 2, 3 and 4).  Run it with:  python ui.py

The output of every phase has its own tab:
  * Tokens        - lexer: token table (and colours in the editor)
  * AST Tree      - parser: the syntax tree; after phase 4 every expression shows its type
  * AST JSON      - parser: the same tree written as JSON by the Visitor
  * Symbol Table  - semantic analysis: one table for every scope
  * Type Checker  - semantic analysis: every rule that was checked and its result
  * Problems      - all errors and warnings of all phases
Clicking a row of a table shows that place in the source program.

"Run all" runs the whole pipeline; "Next phase" runs it one phase at a time.
The window only calls the compiler modules; the real work is not in this file.
"""

import json
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

from compiler import CompileResult, save_outputs
from parser import NovaParser
from semantic import CONVERT, FAIL, OK, RUNTIME, SemanticAnalyzer, TypedASTVisitor
from visitor import ASTJSONVisitor

BASE = Path(__file__).parent

# ---- colors and fonts ----
# background colors
BG, PANEL, EDITOR, BORDER = "#0e1117", "#161b22", "#0b0f14", "#2a3140"
# text and other colors
FG, MUTED, ACCENT, GOOD, BAD = "#e6edf3", "#8b949e", "#58a6ff", "#3fb950", "#ff7b72"
WARN = "#e3b341"
UI_FONT, CODE_FONT = ("Segoe UI", 10), ("Consolas", 12)
STATUS_COLORS = {OK: GOOD, CONVERT: WARN, RUNTIME: ACCENT, FAIL: BAD}

# how deep the AST tree is opened automatically
TREE_OPEN_DEPTH = 4


def token_color(kind):
    """Color of a token kind (used in the editor and in the token table)."""
    if kind in ("KEYWORD_TRUE", "KEYWORD_FALSE", "ID"):
        return "#79c0ff"
    if kind.startswith("KEYWORD_"):
        return "#d2a8ff"
    if kind in ("STRING_LITERAL", "CHAR_LITERAL"):
        return "#a5d6ff"
    if kind.endswith("_LITERAL"):
        return "#ffa657"
    if kind in ("SEMICOLON", "COMMA", "LPAREN", "RPAREN", "LBRACE", "RBRACE", "LBRACKET", "RBRACKET"):
        return "#e3b341"
    return "#7ee787"                     # operators


def column_ids(count):
    """Names for the table columns: c0, c1, c2 ... (plain strings)"""
    return [f"c{i}" for i in range(count)]


class CompilerUI(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("NovaScript+  ·  Compiler  ·  Phase 4 Semantic Analysis")
        self.geometry("1500x860")
        self.minsize(1100, 680)
        self.configure(bg=BG)
        self.parser = NovaParser()    # builds the Yacc tables once
        self.parsed = None            # ParseResult of the last run
        self.semantic = None          # SemanticResult of the last run
        self.stage = 0                # 0 nothing, 1 lexer, 2 parser, 3 semantic
        self.current_name = "program"
        self.used_tags = set()        # tags the last run added to the editor
        self.jump_lines = {}          # table row -> (line, column) in the source
        self._apply_style()
        self._build_header()
        self._build_console()         # packed first (at the bottom) so the editor cannot hide it
        self._build_main()
        self._load_file(BASE / "samples" / "full_program.ns")

    # ---- style (colors of the widgets) ----
    def _apply_style(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure(".", background=BG, foreground=FG, fieldbackground=PANEL, bordercolor=BORDER,
                    lightcolor=BG, darkcolor=BG, troughcolor=BG, font=UI_FONT)
        s.configure("TButton", background=PANEL, foreground=FG, padding=(16, 8), borderwidth=0,
                    focusthickness=0, focuscolor=PANEL)
        s.map("TButton", background=[("active", "#232b3a")])
        s.configure("Accent.TButton", background=ACCENT, foreground="#0b0f14", font=("Segoe UI", 10, "bold"))
        s.map("Accent.TButton", background=[("active", "#79b8ff")])
        s.configure("TNotebook", background=BG, borderwidth=0)
        s.configure("TNotebook.Tab", background=BG, foreground=MUTED, padding=(18, 9), borderwidth=0)
        s.map("TNotebook.Tab", background=[("selected", PANEL)], foreground=[("selected", FG)])
        s.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=FG, rowheight=26, borderwidth=0)
        s.map("Treeview", background=[("selected", "#264f78")], foreground=[("selected", "#ffffff")])
        s.configure("Treeview.Heading", background="#1f2633", foreground=FG, relief="flat",
                    padding=7, font=("Segoe UI", 10, "bold"))
        s.map("Treeview.Heading", background=[("active", "#2a3345")])
        s.configure("TScrollbar", background="#2a3140", troughcolor=PANEL, arrowcolor=MUTED, borderwidth=0)
        s.configure("TPanedwindow", background=BG)
        s.configure("TCombobox", fieldbackground=PANEL, background=PANEL, foreground=FG, arrowcolor=FG, padding=6)
        s.map("TCombobox", fieldbackground=[("readonly", PANEL)], foreground=[("readonly", FG)],
              selectbackground=[("readonly", PANEL)], selectforeground=[("readonly", FG)])
        s.configure("TRadiobutton", background=PANEL, foreground=FG, padding=(8, 6))
        s.map("TRadiobutton", background=[("active", "#232b3a")], indicatorcolor=[("selected", ACCENT)])
        self.option_add("*TCombobox*Listbox.background", PANEL)
        self.option_add("*TCombobox*Listbox.foreground", FG)

    # ---- building the window ----
    def _build_header(self):
        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x", padx=20, pady=(14, 4))
        tk.Label(bar, text="NovaScript+", bg=BG, fg=FG, font=("Segoe UI", 20, "bold")).pack(side="left")
        tk.Label(bar, text="Lexer  →  Parser  →  Semantic analysis", bg=BG, fg=MUTED,
                 font=UI_FONT).pack(side="left", padx=14, pady=(10, 0))
        self.status = tk.Label(bar, bg=PANEL, fg=MUTED, font=("Segoe UI", 10, "bold"), padx=14, pady=6)
        self.status.pack(side="right")

        tools = tk.Frame(self, bg=BG)
        tools.pack(fill="x", padx=20, pady=(8, 6))
        ttk.Button(tools, text="Open file", command=self._open).pack(side="left", padx=(0, 8))
        self.samples = ttk.Combobox(tools, state="readonly", width=28, font=UI_FONT,
                                    values=sorted(p.name for p in (BASE / "samples").glob("*.ns")))
        self.samples.set("Test programs...")
        self.samples.bind("<<ComboboxSelected>>",
                          lambda event: self._load_file(BASE / "samples" / self.samples.get()))
        self.samples.pack(side="left", padx=(0, 8))
        ttk.Button(tools, text="Run all  (F5)", style="Accent.TButton", command=self._run_all).pack(side="left", padx=(0, 8))
        ttk.Button(tools, text="Next phase  (F6)", command=self._next_phase).pack(side="left", padx=(0, 8))
        ttk.Button(tools, text="Clear", command=self._clear).pack(side="left")
        ttk.Button(tools, text="Export JSON", command=self._export).pack(side="right")
        ttk.Button(tools, text="Type Checker  (F8)", command=lambda: self._show_view("types")).pack(side="right", padx=8)
        ttk.Button(tools, text="Symbol Table  (F7)", command=lambda: self._show_view("symbols")).pack(side="right")
        self.file_label = tk.Label(self, bg=BG, fg=MUTED, font=UI_FONT, anchor="w")
        self.file_label.pack(fill="x", padx=22)
        self.bind("<F5>", lambda event: self._run_all())
        self.bind("<F6>", lambda event: self._next_phase())
        self.bind("<F7>", lambda event: self._show_view("symbols"))
        self.bind("<F8>", lambda event: self._show_view("types"))

    def _build_console(self):
        box = tk.Frame(self, bg=PANEL)
        box.pack(side="bottom", fill="x", padx=20, pady=(6, 18))
        tk.Label(box, text="CONSOLE", bg=PANEL, fg=MUTED, font=("Segoe UI", 9, "bold"),
                 anchor="w").pack(fill="x", padx=14, pady=(10, 2))
        self.console = tk.Text(box, height=6, bg=PANEL, fg=FG, font=("Consolas", 11), bd=0,
                               highlightthickness=0, padx=14, pady=4, state="disabled")
        bar = ttk.Scrollbar(box, command=self.console.yview)
        self.console.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y", pady=(0, 8))
        self.console.pack(fill="x", pady=(0, 8))
        self.console.tag_configure("ok", foreground=GOOD)
        self.console.tag_configure("bad", foreground=BAD)
        self.console.tag_configure("warn", foreground=WARN)

    def _build_main(self):
        panes = ttk.PanedWindow(self, orient="horizontal")
        panes.pack(fill="both", expand=True, padx=20, pady=6)
        panes.add(self._build_editor(panes), weight=2)
        panes.add(self._build_tabs(panes), weight=3)
        self.after(100, lambda: panes.sashpos(0, int(panes.winfo_width() * 0.36)))

    def _build_editor(self, parent):
        card = tk.Frame(parent, bg=PANEL)
        tk.Label(card, text="SOURCE PROGRAM", bg=PANEL, fg=MUTED, font=("Segoe UI", 9, "bold"),
                 anchor="w").pack(fill="x", padx=14, pady=(10, 6))
        body = tk.Frame(card, bg=EDITOR)
        body.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.numbers = tk.Text(body, width=4, bg=EDITOR, fg=MUTED, font=CODE_FONT, bd=0, padx=8, pady=10,
                               highlightthickness=0, state="disabled", takefocus=0, cursor="arrow")
        self.numbers.pack(side="left", fill="y")
        self.scrollbar = ttk.Scrollbar(body, command=self._scroll_both)
        self.scrollbar.pack(side="right", fill="y")
        self.editor = tk.Text(body, width=20, bg=EDITOR, fg=FG, insertbackground=FG, selectbackground="#264f78",
                              font=CODE_FONT, bd=0, padx=10, pady=10, highlightthickness=0, wrap="none",
                              undo=True, yscrollcommand=self._on_editor_scroll)
        self.editor.pack(side="left", fill="both", expand=True)
        self.editor.tag_configure("error", background="#5c1f24", foreground="#ffa198", underline=True)
        self.editor.tag_configure("jump", background="#264f78")
        self.editor.bind("<<Modified>>", self._on_modified)
        return card

    def _build_tabs(self, parent):
        tabs = self.tabs = ttk.Notebook(parent)
        self.views = {}
        self.token_table = self._table_tab(tabs, "tokens", "2 · Tokens",
                                           (("#", 50), ("Lexeme", 160), ("Kind", 190), ("Line", 60), ("Column", 70)))
        self.ast_tree = self._tree_tab(tabs, "3 · AST Tree")
        self.views["ast"] = tabs.tabs()[-1]
        self.json_view = self._text_tab(tabs, "3 · AST JSON")
        self.views["json"] = tabs.tabs()[-1]
        self._build_symbol_tab(tabs)
        self._build_type_tab(tabs)
        self.problem_table = self._table_tab(tabs, "problems", "Problems",
                                             (("Severity", 80), ("Phase", 90), ("Line", 50), ("Col", 50),
                                              ("Message", 620)), left=("c4",))
        for tag, color in (("error", BAD), ("warning", WARN)):
            self.problem_table.tag_configure(tag, foreground=color)
        return tabs

    def _make_table(self, parent, headings, left=(), tree_heading=None):
        """A Treeview with columns and both scrollbars, inside ``parent``."""
        frame = tk.Frame(parent, bg=PANEL)
        frame.pack(fill="both", expand=True)
        ids = column_ids(len(headings))
        table = ttk.Treeview(frame, columns=ids, show="headings" if tree_heading is None else "tree headings")
        if tree_heading is not None:
            table.heading("#0", text=tree_heading[0], anchor="w")
            table.column("#0", width=tree_heading[1], minwidth=tree_heading[1], stretch=False)
        for column, (name, width) in zip(ids, headings):
            anchor = "w" if column in left else "center"
            table.heading(column, text=name, anchor=anchor)
            table.column(column, width=width, minwidth=width, anchor=anchor, stretch=column in left)
        ybar = ttk.Scrollbar(frame, command=table.yview)
        xbar = ttk.Scrollbar(frame, orient="horizontal", command=table.xview)
        table.configure(yscrollcommand=ybar.set, xscrollcommand=xbar.set)
        ybar.pack(side="right", fill="y")
        xbar.pack(side="bottom", fill="x")
        table.pack(fill="both", expand=True)
        table.bind("<<TreeviewSelect>>", self._jump_to_source)
        return table

    def _new_tab(self, tabs, key, title):
        frame = tk.Frame(tabs, bg=PANEL)
        tabs.add(frame, text=title)
        self.views[key] = frame
        return frame

    def _table_tab(self, tabs, key, title, headings, left=()):
        return self._make_table(self._new_tab(tabs, key, title), headings, left)

    def _build_symbol_tab(self, tabs):
        frame = self._new_tab(tabs, "symbols", "4 · Symbol Table")
        self.symbol_info = tk.Label(frame, bg=PANEL, fg=MUTED, font=UI_FONT, anchor="w", padx=10, pady=8)
        self.symbol_info.pack(fill="x")
        self.symbol_tree = self._make_table(
            frame, (("Kind", 90), ("Type", 70), ("Details", 250), ("Line", 50), ("Col", 50), ("Uses", 50)),
            left=("c2",), tree_heading=("Scope / Name", 250))
        self.symbol_tree.tag_configure("scope", foreground=ACCENT, font=("Segoe UI", 10, "bold"))
        self.symbol_tree.tag_configure("function", foreground="#d2a8ff")

    def _build_type_tab(self, tabs):
        frame = self._new_tab(tabs, "types", "4 · Type Checker")
        bar = tk.Frame(frame, bg=PANEL)
        bar.pack(fill="x")
        self.check_filter = tk.StringVar(value="ALL")
        for text, value in (("All", "ALL"), ("Errors", FAIL), ("Conversions int→float", CONVERT),
                            ("Run-time bounds", RUNTIME)):
            ttk.Radiobutton(bar, text=text, value=value, variable=self.check_filter,
                            command=self._fill_checks).pack(side="left", padx=2)
        self.check_info = tk.Label(frame, bg=PANEL, fg=MUTED, font=UI_FONT, anchor="w", padx=10, pady=4)
        self.check_info.pack(fill="x")
        self.check_table = self._make_table(
            frame, (("Line", 45), ("Col", 40), ("Status", 105), ("Rule", 150), ("Code", 210),
                    ("Expected", 210), ("Found", 120), ("Scope", 260)), left=("c3", "c4", "c5", "c6", "c7"))
        for status, color in STATUS_COLORS.items():
            self.check_table.tag_configure(status, foreground=color)

    def _tree_tab(self, tabs, title):
        frame = tk.Frame(tabs, bg=PANEL)
        tabs.add(frame, text=title)
        tree = ttk.Treeview(frame, show="tree")                # one column: the tree itself
        tree.column("#0", width=600, minwidth=1400, stretch=False)
        ybar = ttk.Scrollbar(frame, command=tree.yview)
        xbar = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=ybar.set, xscrollcommand=xbar.set)
        ybar.pack(side="right", fill="y")
        xbar.pack(side="bottom", fill="x")
        tree.pack(fill="both", expand=True)
        return tree

    def _text_tab(self, tabs, title):
        frame = tk.Frame(tabs, bg=EDITOR)
        tabs.add(frame, text=title)
        text = tk.Text(frame, bg=EDITOR, fg=FG, font=("Consolas", 10), bd=0, padx=12, pady=10,
                       highlightthickness=0, wrap="none", state="disabled")
        ybar = ttk.Scrollbar(frame, command=text.yview)
        xbar = ttk.Scrollbar(frame, orient="horizontal", command=text.xview)
        text.configure(yscrollcommand=ybar.set, xscrollcommand=xbar.set)
        ybar.pack(side="right", fill="y")
        xbar.pack(side="bottom", fill="x")
        text.pack(fill="both", expand=True)
        return text

    # ---- line numbers (they scroll together with the editor) ----
    def _scroll_both(self, *args):
        self.editor.yview(*args)
        self.numbers.yview(*args)

    def _on_editor_scroll(self, first, last):
        # move the scrollbar and the line numbers together
        self.scrollbar.set(first, last)
        self.numbers.yview_moveto(first)

    def _update_numbers(self):
        count = int(self.editor.index("end-1c").split(".")[0])
        self.numbers.configure(state="normal")
        self.numbers.delete("1.0", "end")
        self.numbers.insert("1.0", "\n".join(str(i) for i in range(1, count + 1)))
        self.numbers.configure(state="disabled")

    # ---- buttons ----
    def _open(self):
        path = filedialog.askopenfilename(title="Open NovaScript+ source", initialdir=str(BASE / "samples"),
                                          filetypes=[("NovaScript+", "*.ns"), ("All files", "*.*")])
        if path:
            self._load_file(Path(path))

    def _load_file(self, path):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            self._write_console([(f"✗ Cannot open {path.name}: {error}", "bad")])
            return
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", text)
        self.editor.edit_modified(False)
        self.file_label.configure(text=f"File: {path.name}")
        self.current_name = path.stem
        self._update_numbers()
        self._run_all()

    def _clear(self):
        self.editor.delete("1.0", "end")
        self.editor.edit_modified(False)
        self._update_numbers()
        self._reset_results()
        self.file_label.configure(text="")
        self.current_name = "program"
        self.status.configure(text="● Ready", fg=MUTED)
        self._write_console([])

    def _on_modified(self, event=None):
        if not self.editor.edit_modified():
            return
        self.editor.edit_modified(False)
        self._update_numbers()
        if self.stage:                 # the old results no longer describe the text
            self.stage = 0
            self.status.configure(text="● Changed · press F5", fg=WARN)

    def _run_all(self):
        self.editor.edit_modified(False)
        self._reset_results()
        self._run_lexer()
        self._run_parser()
        if self.parsed.ok:
            self._run_semantic()
        self._finish()
        if self.parsed.errors or (self.semantic and not self.semantic.ok):
            self._show_view("problems")

    def _next_phase(self):
        """Run only the next phase and open its tab."""
        self.editor.edit_modified(False)
        if self.stage in (0, 3) or (self.stage == 2 and not self.parsed.ok):
            self._reset_results()
            self._run_lexer()
            view = "tokens"
        elif self.stage == 1:
            self._run_parser()
            view = "ast" if self.parsed.ok else "problems"
        else:
            self._run_semantic()
            view = "symbols"
        self._finish()
        self._show_view(view)

    def _export(self):
        if self.semantic is None or self.stage != 3:
            self._write_console([("✗ Nothing to export: run all phases (F5) on a program without "
                                  "lexical or syntax errors first.", "bad")])
            return
        folder = filedialog.askdirectory(title="Folder for the JSON files", initialdir=str(BASE))
        if folder:
            self._write_console([self._save(Path(folder))])

    def _show_view(self, key):
        self.tabs.select(self.views[key])

    # ---- the three phases ----
    def _run_lexer(self):
        # the parser scans and parses in one call; at this step we show only the tokens
        self.parsed = self.parser.parse(self.editor.get("1.0", "end-1c"))
        self.stage = 1
        self._show_tokens(self.parsed.tokens)
        self._color_editor()
        for e in self.parsed.lex_errors:
            self._tag("error", e.line, e.column, len(e.char))
            self._add_problem("error", "Lexer", e.line, e.column,
                              str(e).split(": ", 1)[1])
        self.editor.tag_raise("error")

    def _run_parser(self):
        self.stage = 2
        for e in self.parsed.syntax_errors:
            self._tag("error", e.line, e.column, e.length)
            self._add_problem("error", "Parser", e.line, e.column, e.message)
        self.editor.tag_raise("error")
        if not self.parsed.ok:
            self._set_text(self.json_view, "No AST was built because the program has lexical or syntax errors.\n"
                                           "Fix the errors in the Problems tab, then press F5.")
            return
        self._show_ast(ASTJSONVisitor())

    def _run_semantic(self):
        self.stage = 3
        self.semantic = SemanticAnalyzer().analyze(self.parsed.ast)
        self._show_ast(TypedASTVisitor(self.semantic))       # the tree again, now with types
        self._fill_symbols()
        self._fill_checks()
        for d in self.semantic.diagnostics:
            if d.severity == "error":
                self._tag("error", d.line, d.column, d.length)
            self._add_problem(d.severity, "Semantic", d.line, d.column, d.message)
        self.editor.tag_raise("error")

    # ---- showing the results ----
    def _reset_results(self):
        self.parsed = self.semantic = None
        self.stage = 0
        self.jump_lines = {}
        for table in (self.token_table, self.ast_tree, self.symbol_tree, self.check_table, self.problem_table):
            table.delete(*table.get_children())
        waiting = "Semantic analysis has not run yet."
        self.symbol_info.configure(text=waiting)
        self.check_info.configure(text=waiting)
        self._set_text(self.json_view, "")
        self._clear_tags()

    def _add_row(self, table, line, column, parent="", **options):
        item = table.insert(parent, "end", **options)
        self.jump_lines[(str(table), item)] = (line, column)
        return item

    def _jump_to_source(self, event):
        table = event.widget
        selected = table.selection()
        position = self.jump_lines.get((str(table), selected[0])) if selected else None
        if position is None:
            return
        line, column = position
        self.editor.tag_remove("jump", "1.0", "end")
        self.editor.tag_add("jump", f"{line}.0", f"{line}.end+1c")
        self.editor.tag_raise("jump")
        self.editor.tag_raise("error")
        self.editor.mark_set("insert", f"{line}.{column - 1}")
        self.editor.see(f"{line}.{column - 1}")

    def _show_tokens(self, tokens):
        for number, t in enumerate(tokens, start=1):
            self.token_table.tag_configure(t.kind, foreground=token_color(t.kind))
            self._add_row(self.token_table, t.line, t.column,
                          values=(number, t.lexeme, t.kind, t.line, t.column), tags=(t.kind,))

    def _add_problem(self, severity, phase, line, column, message):
        self._add_row(self.problem_table, line, column,
                      values=(severity, phase, line, column, message), tags=(severity,))

    def _show_ast(self, visitor):
        self.ast_tree.delete(*self.ast_tree.get_children())
        self._set_text(self.json_view, visitor.to_json(self.parsed.ast))
        self._fill_tree("", None, visitor.to_dict(self.parsed.ast), 0)

    def _fill_tree(self, parent, label, value, depth):
        """Add one JSON value (dict = AST node, list, or plain value) to the AST tree."""
        if isinstance(value, dict):
            text = value["type"] if label is None else f"{label}: {value['type']}"
            if "inferred_type" in value:
                text += f"   ⟨{value['inferred_type']}⟩"
            item = self.ast_tree.insert(parent, "end", text=text, open=depth < TREE_OPEN_DEPTH)
            for key, child in value.items():
                if key not in ("type", "inferred_type"):
                    self._fill_tree(item, key, child, depth + 1)
        elif isinstance(value, list):
            item = self.ast_tree.insert(parent, "end", text=f"{label} [{len(value)}]", open=depth < TREE_OPEN_DEPTH)
            for child in value:
                self._fill_tree(item, None, child, depth + 1)
        else:
            self.ast_tree.insert(parent, "end", text=f"{label}: {json.dumps(value, ensure_ascii=False)}")

    def _fill_symbols(self):
        scopes = self.semantic.table.all_scopes()
        total = sum(len(s.symbols) for s in scopes)
        self.symbol_info.configure(
            text=f"{total} symbols. Every scope has its own table; inner blocks without "
                 f"declarations are hidden. Click a name to see where it is declared.")
        self._fill_scope("", self.semantic.table.global_scope)

    def _fill_scope(self, parent, scope):
        title = f"{scope.name}  ({len(scope.symbols)})"
        node = self._add_row(self.symbol_tree, scope.line, 1, parent=parent, text=title,
                             open=True, tags=("scope",))
        for s in scope.symbols.values():
            tags = ("function",) if s.kind == "function" else ()
            self._add_row(self.symbol_tree, s.line, s.column, parent=node, text=s.name,
                          values=(s.kind, s.type, s.details, s.line, s.column, s.uses), tags=tags)
        for child in scope.children:
            if child.kind != "block" or child.has_symbols():
                self._fill_scope(node, child)

    def _fill_checks(self):
        self.check_table.delete(*self.check_table.get_children())
        if self.semantic is None:
            return
        checks = self.semantic.checks
        count = {status: sum(c.status == status for c in checks) for status in STATUS_COLORS}
        self.check_info.configure(
            text=f"{len(checks)} checks:  {count[OK]} OK  ·  {count[FAIL]} error  ·  "
                 f"{count[CONVERT]} conversion  ·  {count[RUNTIME]} checked at run time.   "
                 f"Name errors (undeclared, duplicate) are in the Problems tab.")
        wanted = self.check_filter.get()
        marks = {OK: "✓ OK", FAIL: "✗ ERROR", CONVERT: "↑ CONVERT", RUNTIME: "◷ RUNTIME"}
        for c in sorted(checks, key=lambda c: (c.line, c.column)):
            if wanted in ("ALL", c.status):
                self._add_row(self.check_table, c.line, c.column, tags=(c.status,),
                              values=(c.line, c.column, marks[c.status], c.rule, c.code,
                                      c.expected, c.found, c.scope))

    # ---- editor colours ----
    def _clear_tags(self):
        for tag in self.used_tags | {"error", "jump"}:
            self.editor.tag_remove(tag, "1.0", "end")
        self.used_tags = set()

    def _color_editor(self):
        for t in self.parsed.tokens:
            self.editor.tag_configure(t.kind, foreground=token_color(t.kind))
            self._tag(t.kind, t.line, t.column, len(t.lexeme))
            self.used_tags.add(t.kind)

    def _tag(self, name, line, column, length):
        # our columns start at 1 but tkinter starts at 0, so we use column - 1
        start = f"{line}.{column - 1}"
        self.editor.tag_add(name, start, f"{start}+{length}c")

    # ---- console and files ----
    def _finish(self):
        """Write the summary of the phases that have run into the console and the status."""
        lines = []
        lex, syntax = self.parsed.lex_errors, self.parsed.syntax_errors
        lines.append((f"✗ Lexer (phase 2): {len(lex)} error(s)", "bad") if lex else
                     (f"✓ Lexer (phase 2): {len(self.parsed.tokens)} tokens", "ok"))
        lines += [(f"    {e}", "bad") for e in lex]
        status = ("● Lexer done", ACCENT)
        if self.stage >= 2:
            if self.parsed.ok:
                lines.append(("✓ Parser (phase 3): syntax is valid, AST built", "ok"))
                status = ("● Parser done", ACCENT)
            else:
                lines.append((f"✗ Parser (phase 3): {len(syntax)} syntax error(s), no AST; "
                              f"semantic analysis was not run", "bad"))
                lines += [(f"    {e}", "bad") for e in syntax]
                status = (f"● {len(self.parsed.errors)} error(s)", BAD)
        if self.stage == 3:
            errors, warnings = self.semantic.errors, self.semantic.warnings
            if errors:
                lines.append((f"✗ Semantic (phase 4): {len(errors)} error(s), {len(warnings)} warning(s)", "bad"))
                status = (f"● {len(errors)} semantic error(s)", BAD)
            else:
                lines.append((f"✓ Semantic (phase 4): passed, {len(self.semantic.checks)} checks, "
                              f"{len(warnings)} warning(s)", "ok"))
                status = ("● All phases passed", GOOD)
            lines += [(f"    {d}", "bad" if d.severity == "error" else "warn")
                      for d in self.semantic.diagnostics]
            lines.append(self._save(BASE / "output"))
        self.status.configure(text=status[0], fg=status[1])
        self._write_console(lines)

    def _save(self, folder):
        """Write the JSON files of the last analysis. Returns one console line."""
        try:
            paths = save_outputs(CompileResult(self.parsed, self.semantic), folder, self.current_name)
        except OSError as error:
            return (f"✗ Could not save the JSON files: {error}", "bad")
        return (f"✓ Saved in {folder.name}/: " + ", ".join(p.name for p in paths), "ok")

    def _set_text(self, widget, text):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        widget.configure(state="disabled")

    def _write_console(self, lines):
        self.console.configure(state="normal")
        self.console.delete("1.0", "end")
        for text, tag in lines:
            self.console.insert("end", text + "\n", tag)
        self.console.configure(state="disabled")


if __name__ == "__main__":
    try:
        CompilerUI().mainloop()
    except (tk.TclError, OSError) as error:
        print(f"UI could not start: {error}")
