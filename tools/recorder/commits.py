#!/usr/bin/env python3
"""Every place the server opens a transaction, read from its source: commits.tsv, which the Rust parts take their
commit points from.

  python3 -I -B tools/recorder/commits.py --code ROOT [--out FILE]

One line for each place, in the order of the files and lines:

  place     server/<file>.py:<line>
  function  the function it is in (Class.method, outer.inner)
  opens     "transaction" (db.transaction), "step" (db.step), "BEGIN" (written out), or the name of a function that
            returns one of the first two
  tables    the tables written inside it, in the block's own statements and in the server functions it calls, by
            name, with those a delete takes along by the schema's foreign keys; "?" where a statement names its table
            from a variable
  files       the calls inside it that write, move or remove a file
  files_after those after it, in the same function
  after       the server functions and after_commit hooks that run once it has committed, in the same function

"call:<name>" is a call of a parameter or a local value, which isn't followed: in tables where it is inside, in after
where it comes after. Nor is a function reached through a method, a value's attribute or a table of functions."""
import argparse, ast, os, re, sqlite3, sys

WRITTEN = re.compile(r"\b(?:INSERT(?:\s+OR\s+\w+)?\s+INTO|REPLACE\s+INTO|UPDATE(?:\s+OR\s+\w+)?|DELETE\s+FROM)\s+"
                     r'(?:main\.)?"?(\w+|\{)', re.I)
DELETED = re.compile(r'\bDELETE\s+FROM\s+(?:main\.)?"?(\w+)', re.I)
MADE = re.compile(r"\bCREATE TABLE (?:IF NOT EXISTS )?(\w+)", re.I)
# calls that write, move or remove a file, by the name called
FILES = {"write_file", "replace_synced", "StreamWriter", "rmtree", "remove", "unlink", "rmdir", "replace", "rename",
         "renames", "move", "makedirs", "mkdir", "copyfile", "copytree", "copy2", "link"}
MODULES = ("os", "shutil", "crypto")   # ...of these, so that a list's remove or a string's replace isn't taken
COLUMNS = ("place", "function", "opens", "tables", "files", "files_after", "after")


class _Module:
    def __init__(self, name, path, tree):
        self.name, self.path, self.tree = name, path, tree
        self.functions, self.imports = {}, {}
        package = path.endswith("__init__.py")
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.level or (node.module or "").startswith("server")):
                base = name.split(".")[:len(name.split(".")) - node.level + package] if node.level else []
                base += (node.module or "").split(".") if node.module else []
                for alias in node.names:
                    self.imports[alias.asname or alias.name] = (".".join(base), alias.name)
        self._collect(tree, "")

    def _collect(self, node, prefix):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = prefix + child.name
                if not isinstance(child, ast.ClassDef):
                    self.functions[name] = child
                self._collect(child, name + ".")
            else:
                self._collect(child, prefix)


def _load(code):
    modules = {}
    top = os.path.join(code, "server")
    for folder, folders, names in os.walk(top):
        folders[:] = sorted(f for f in folders if f != "__pycache__")
        for name in sorted(names):
            if name.endswith(".py"):
                path = os.path.join(folder, name)
                rel = os.path.relpath(path, code).replace(os.sep, "/")
                module = rel[:-3].replace("/", ".").removesuffix(".__init__")
                with open(path, encoding="utf-8") as f:
                    modules[module] = _Module(module, rel, ast.parse(f.read(), path))
    return modules


def _text(node):
    """A string constant or f-string as written, a value's place as {."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(_text(part) if isinstance(part, ast.Constant) else "{" for part in node.values)
    return None


def _name(call):
    """(base or None, name) of a call."""
    f = call.func
    if isinstance(f, ast.Name):
        return None, f.id
    if isinstance(f, ast.Attribute):
        return (f.value.id if isinstance(f.value, ast.Name) else ""), f.attr
    return "", ""


def _statements(source):
    """The statements of db.py's strings that make, change or drop a table, in the order written."""
    texts = sorted((n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Constant) and isinstance(n.value, str)),
                   key=lambda n: (n.lineno, n.col_offset))
    for node in texts:
        held = ""
        for part in re.sub(r"--[^\n]*", "", node.value).split(";"):
            held += part + ";"
            if sqlite3.complete_statement(held):
                if re.match(r"\s*(CREATE TABLE|ALTER TABLE|DROP TABLE)\b", held):
                    yield held
                held = ""


def taken_along(source):
    """{(parent, child, action)} of every foreign key that writes the child when the parent's row is deleted, from the
    schema db.py's source makes."""
    db = sqlite3.connect(":memory:", isolation_level=None)
    try:
        for statement in _statements(source):
            db.execute(statement)
        return {(r[2], child, r[6]) for (child,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
                .fetchall() for r in db.execute(f'PRAGMA foreign_key_list("{child}")')
                if r[6] in ("CASCADE", "SET NULL", "SET DEFAULT")}
    finally:
        db.close()


class _Reader:
    def __init__(self, modules, code):
        self.modules = modules
        self.tables = set()
        for node in ast.walk(modules["server.db"].tree):
            if text := _text(node):
                self.tables.update(MADE.findall(text))
        with open(os.path.join(code, "server", "db.py"), encoding="utf-8") as f:
            self.keys = taken_along(f.read())
        self._own, self._reached = {}, {}

    def called(self, module, function, call):
        """(module, function's name) of the server function a call names, or None."""
        base, name = _name(call)
        if base is None:
            parts = function.split(".")
            for i in range(len(parts), -1, -1):
                if (inner := ".".join([*parts[:i], name])) in module.functions:
                    return module.name, inner
            found = module.imports.get(name)
            return self._function(*found) if found else None
        if base == "self" and "." in function:
            inner = f"{function.rsplit('.', 1)[0]}.{name}"
            return (module.name, inner) if inner in module.functions else None
        if found := module.imports.get(base):
            return self._function(".".join(x for x in found if x), name)
        return None

    def _function(self, module, name):
        found = self.modules.get(module)
        return (module, name) if found and name in found.functions else None

    def values(self, module, function):
        """The names that are parameters or local values in function or one it is inside."""
        out, parts = set(), function.split(".")
        for i in range(1, len(parts) + 1):
            if not (node := module.functions.get(".".join(parts[:i]))):
                continue
            todo = [node]
            while todo:
                n = todo.pop()
                if isinstance(n, ast.arguments):
                    out.update(a.arg for a in [*n.posonlyargs, *n.args, *n.kwonlyargs, n.vararg, n.kwarg] if a)
                elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                    out.add(n.id)
                todo += [c for c in ast.iter_child_nodes(n)
                         if not isinstance(c, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
        return out

    def through(self, module, function, call):
        """"call:<name>" where call is of a parameter or a local value, else None."""
        base, name = _name(call)
        if base is None and name in self.values(module, function) and not self.called(module, function, call):
            return f"call:{name}"
        return None

    def own(self, module, function, nodes):
        """(tables written, files touched, server functions called) by nodes themselves."""
        tables, files, calls = set(), set(), []
        for node in nodes:
            for n in ast.walk(node):
                if text := _text(n):
                    tables |= {"?" if t == "{" else t for t in WRITTEN.findall(text) if t == "{" or t in self.tables}
                    tables |= self.along({t for t in DELETED.findall(text) if t in self.tables})
                if isinstance(n, ast.Call):
                    base, name = _name(n)
                    if name in FILES and (base in MODULES or base is None and name in ("rmtree", "StreamWriter")):
                        files.add(f"{base}.{name}" if base else name)
                    if (found := self.called(module, function, n)) and name not in ("transaction", "step"):
                        calls.append(found)
        return tables, files, calls

    def along(self, deleted):
        """The tables the schema's foreign keys write when rows of deleted go."""
        seen, todo = set(), list(deleted)
        while todo:
            parent = todo.pop()
            for was, child, action in self.keys:
                if was == parent and (child, action) not in seen:
                    seen.add((child, action))
                    if action == "CASCADE":   # its rows go too; another action only writes them
                        todo.append(child)
        return {child for child, _ in seen}

    def writes(self, module, function, nodes):
        """(tables written, files touched) by nodes and the server functions they call."""
        tables, files, calls = self.own(module, function, nodes)
        for found in calls:
            more = self.reached(found)
            tables |= more[0]
            files |= more[1]
        return tables, files

    def reached(self, start):
        """(tables, files) of a function and every one it leads to, however they call each other."""
        if start not in self._reached:
            tables, files, seen, todo = set(), set(), {start}, [start]
            while todo:
                at = todo.pop()
                if at not in self._own:
                    module = self.modules[at[0]]
                    self._own[at] = self.own(module, at[1], module.functions[at[1]].body)
                more = self._own[at]
                tables |= more[0]
                files |= more[1]
                todo += [c for c in more[2] if c not in seen]
                seen.update(more[2])
            self._reached[start] = (tables, files)
        return self._reached[start]


def _opens(node):
    """"transaction" or "step" where node is a call that opens one, else None."""
    if isinstance(node, ast.Call):
        base, name = _name(node)
        if name == "transaction" and base in (None, "db", "dbm") or name == "step" and base in ("db", "dbm"):
            return name
    return None


def _wrappers(modules, reader):
    """(module, function) of every function that returns a transaction for its caller's with."""
    out = set()
    for module in modules.values():
        for name, node in module.functions.items():
            if module.name != "server.db" and any(
                    isinstance(n, ast.Return) and n.value and any(_opens(x) for x in ast.walk(n.value))
                    for n in ast.walk(node)):
                out.add((module.name, name))
    return out


def _sites(module, reader, wrappers):
    """(line, function, what opens, the statements inside, those that run after) of each place in module."""
    out = []

    def visit(body, function, following):
        for i, node in enumerate(body):
            after = [*body[i + 1:], *following]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                visit(node.body, f"{function}.{node.name}" if function else node.name, [])
                continue
            if isinstance(node, (ast.With, ast.AsyncWith)):
                for item in node.items:
                    expr = item.context_expr   # (or one of two, where a caller's own is kept)
                    opens = next(filter(None, map(_opens, ast.walk(expr))), None)
                    if not opens and isinstance(expr, ast.Call) \
                            and (found := reader.called(module, function, expr)) in wrappers:
                        opens = found[1]
                    if opens:
                        out.append((node.lineno, function, opens, node.body, after))
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and node.value.args \
                    and (_text(node.value.args[0]) or "").startswith("BEGIN") \
                    and not (module.name == "server.db" and function in ("transaction", "upgrade")):
                out.append((node.lineno, function, "BEGIN", after, []))
            for field in ("body", "orelse", "finalbody"):
                if inner := getattr(node, field, None):
                    visit(inner, function, after)
            for handler in getattr(node, "handlers", ()):
                visit(handler.body, function, after)
    visit(module.tree.body, "", [])
    return out


def rows(code):
    """The lines of commits.tsv, as tuples in COLUMNS' order."""
    modules = _load(code)
    reader = _Reader(modules, code)
    wrappers = _wrappers(modules, reader)
    out = []
    for name in sorted(modules):
        module = modules[name]
        for line, function, opens, inside, after in sorted(_sites(module, reader, wrappers), key=lambda s: s[0]):
            tables, files = reader.writes(module, function, inside)
            later = reader.writes(module, function, after)[1] if opens != "BEGIN" else set()
            runs = []
            for node in after:
                for n in ast.walk(node):
                    if isinstance(n, ast.Call):
                        base, called = _name(n)
                        if called == "after_commit":
                            runs.append("after_commit")
                        elif (found := reader.called(module, function, n)) and called not in ("transaction", "step"):
                            runs.append(f"{found[0].removeprefix('server.')}.{found[1]}")
                        elif value := reader.through(module, function, n):
                            runs.append(value)
            for node in inside:
                for n in ast.walk(node):
                    if isinstance(n, ast.Call):
                        if opens != "BEGIN" and _name(n)[1] == "after_commit":
                            runs.append("after_commit")
                        if value := reader.through(module, function, n):
                            tables.add(value)
            out.append((f"{module.path}:{line}", function or "<module>", opens, " ".join(sorted(tables)),
                        " ".join(sorted(files)), " ".join(sorted(later)), " ".join(dict.fromkeys(runs))))
    return out


def written(code):
    return "".join("\t".join(row) + "\n" for row in (COLUMNS, *rows(code)))


def main(argv=None):
    parser = argparse.ArgumentParser(description="List every place the server opens a transaction.")
    parser.add_argument("--code", required=True)
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    text = written(os.path.abspath(args.code))
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
