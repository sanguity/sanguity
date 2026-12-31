"""re_patterns: every pattern the server compiles that its source gives whole, one a line, tabs between, each a JSON
string: the file, the flags as letters of "imsxa", the pattern; sorted, none twice. The source is read with ast and
never imported: what a pattern is made of is worked out from the file's constants (and its sibling modules'), and a
call whose pattern can't be worked out that way is in unreadable() and in no row."""
import ast, json, os, re

CRATE = "pycompat"
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SERVER = os.path.join(ROOT, "server")

# the functions of re that take a pattern first, and where each takes its flags
FUNCTIONS = {"compile": 1, "search": 2, "match": 2, "fullmatch": 2, "findall": 2, "finditer": 2, "split": 3,
             "sub": 4, "subn": 4}
FLAGS = (("i", re.I), ("m", re.M), ("s", re.S), ("x", re.X), ("a", re.A))
METHODS = {str: {"join", "format", "lower", "upper", "replace", "split", "strip"},
           dict: {"keys", "values", "items"}}
BUILTINS = {f.__name__: f for f in (sorted, set, frozenset, tuple, list, dict, len, str, reversed, zip, enumerate,
                                    map, chr, ord, range)}
MOST = 5000   # a comprehension or loop longer than this is not followed


class Unknown(Exception):
    """Something the source alone doesn't say"""


class Module:
    def __init__(self, path, cache):
        with open(path, encoding="utf-8") as f:
            self.tree = ast.parse(f.read())
        self.path, self.cache, self.values = path, cache, {}
        self.assigned, self.imported = {}, {}
        for node in self.tree.body:
            self._note(node)

    def _note(self, node):
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                for name, path in _targets(target):
                    self.assigned.setdefault(name, []).append((node.value, path))
        elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name):
            self.assigned.setdefault(node.target.id, []).append(None)   # built up: not one value
        elif isinstance(node, ast.ImportFrom) and node.level:
            base = os.path.dirname(self.path)
            for _ in range(node.level - 1):
                base = os.path.dirname(base)
            if node.module:
                base = os.path.join(base, *node.module.split("."))
            for alias in node.names:
                self.imported[alias.asname or alias.name] = (base, alias.name)
        elif isinstance(node, (ast.If, ast.Try)):
            for child in ast.iter_child_nodes(node):
                self._note(child)

    def module(self, path):
        if path not in self.cache:
            self.cache[path] = Module(path, self.cache)
        return self.cache[path]

    def value(self, name):
        """A module-level name's value, when it is assigned once"""
        if name not in self.values:
            self.values[name] = Unknown
            if name in self.imported:
                base, original = self.imported[name]
                if os.path.isfile(os.path.join(base, original + ".py")):
                    self.values[name] = self.module(os.path.join(base, original + ".py"))
                else:
                    source = base + ".py" if os.path.isfile(base + ".py") else os.path.join(base, "__init__.py")
                    self.values[name] = self.module(source).value(original)
            elif len(self.assigned.get(name, ())) == 1 and self.assigned[name][0] is not None:
                node, path = self.assigned[name][0]
                value = evaluate(self, node, {})
                for index in path:
                    value = value[index]
                self.values[name] = value
        if self.values[name] is Unknown:
            raise Unknown(name)
        return self.values[name]


def _targets(target, path=()):
    if isinstance(target, ast.Name):
        yield target.id, path
    elif isinstance(target, (ast.Tuple, ast.List)):
        for index, element in enumerate(target.elts):
            yield from _targets(element, path + (index,))


def evaluate(module, node, local):
    """The value an expression has whatever runs before it, or Unknown. local: name -> value, for what a
    comprehension or loop around it binds"""
    def ev(n, inner=local):
        return evaluate(module, n, inner)

    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in local:
            if local[node.id] is Unknown:
                raise Unknown(node.id)
            return local[node.id]
        if node.id in module.assigned or node.id in module.imported:
            return module.value(node.id)
        if node.id in BUILTINS:
            return BUILTINS[node.id]
        raise Unknown(node.id)
    if isinstance(node, ast.JoinedStr):
        parts = []
        for part in node.values:
            if isinstance(part, ast.FormattedValue):
                value = ev(part.value)
                value = {-1: lambda v: v, 115: str, 114: repr, 97: ascii}[part.conversion](value)
                parts.append(format(value, ev(part.format_spec) if part.format_spec else ""))
            else:
                parts.append(part.value)
        return "".join(parts)
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        found = []
        for element in node.elts:
            if isinstance(element, ast.Starred):
                found.extend(ev(element.value))
            else:
                found.append(ev(element))
        return {ast.Tuple: tuple, ast.List: list, ast.Set: _ordered}[type(node)](found)
    if isinstance(node, ast.Dict):
        found = {}
        for key, value in zip(node.keys, node.values):
            found.update(ev(value) if key is None else {ev(key): ev(value)})
        return found
    if isinstance(node, ast.BinOp):
        left, right = ev(node.left), ev(node.right)
        operators = {ast.Add: lambda: left + right, ast.Mod: lambda: left % right, ast.Mult: lambda: left * right,
                     ast.BitOr: lambda: left | right, ast.Sub: lambda: left - right}
        return operators[type(node.op)]()
    if isinstance(node, ast.Subscript):
        value = ev(node.value)
        if isinstance(node.slice, ast.Slice):
            return value[slice(*(None if n is None else ev(n)
                                 for n in (node.slice.lower, node.slice.upper, node.slice.step)))]
        return value[ev(node.slice)]
    if isinstance(node, (ast.GeneratorExp, ast.ListComp, ast.SetComp)):
        found = [ev(node.elt, bound) for bound in _bindings(module, node.generators, local)]
        return _ordered(found) if isinstance(node, ast.SetComp) else found
    if isinstance(node, ast.DictComp):
        return {ev(node.key, b): ev(node.value, b) for b in _bindings(module, node.generators, local)}
    if isinstance(node, ast.Compare) and len(node.ops) == 1:
        left, right = ev(node.left), ev(node.comparators[0])
        operators = {ast.Eq: lambda: left == right, ast.NotEq: lambda: left != right,
                     ast.In: lambda: left in right, ast.NotIn: lambda: left not in right}
        return operators[type(node.ops[0])]()
    if isinstance(node, ast.Attribute):
        if isinstance(node.value, ast.Name) and node.value.id in ("re", "_re"):
            flag = getattr(re, node.attr, None)
            if isinstance(flag, re.RegexFlag):
                return flag
            raise Unknown(node.attr)
        owner = ev(node.value)
        if isinstance(owner, Module):
            return owner.value(node.attr)
        raise Unknown(node.attr)
    if isinstance(node, ast.Call):
        keywords = {k.arg: ev(k.value) for k in node.keywords}
        arguments = []
        for argument in node.args:
            if isinstance(argument, ast.Starred):
                arguments.extend(ev(argument.value))
            else:
                arguments.append(ev(argument))
        function = node.func
        if isinstance(function, ast.Attribute):
            if isinstance(function.value, ast.Name) and function.value.id == "re" and function.attr == "escape":
                return re.escape(*arguments)
            owner = ev(function.value)
            if function.attr in METHODS.get(type(owner), ()):
                return getattr(owner, function.attr)(*arguments, **keywords)
            raise Unknown(function.attr)
        if isinstance(function, ast.Name) and function.id in BUILTINS and function.id not in module.assigned:
            return BUILTINS[function.id](*arguments, **keywords)
        raise Unknown("a call")
    raise Unknown(type(node).__name__)


def _ordered(values):
    """A set's members in an order that no run of Python changes, as a tuple"""
    return tuple(sorted(set(values), key=repr))


def _bindings(module, generators, local):
    if not generators:
        yield local
        return
    first, rest = generators[0], generators[1:]
    items = evaluate(module, first.iter, local)
    if isinstance(items, (set, frozenset)):
        items = _ordered(items)
    items = list(items)
    if len(items) > MOST:
        raise Unknown("too long")
    for item in items:
        bound = dict(local)
        for name, path in _targets(first.target):
            value = item
            for index in path:
                value = value[index]
            bound[name] = value
        if all(evaluate(module, test, bound) for test in first.ifs):
            yield from _bindings(module, rest, bound)


class _Calls(ast.NodeVisitor):
    """Each call of re with a pattern, with the loops, comprehensions and function parameters around it"""

    def __init__(self):
        self.around, self.found = [], []

    def visit_Call(self, node):
        function = node.func
        if (isinstance(function, ast.Attribute) and isinstance(function.value, ast.Name)
                and function.value.id in ("re", "_re") and function.attr in FUNCTIONS):
            self.found.append((node, list(self.around)))
        self.generic_visit(node)

    def _inside(self, entry, nodes):
        self.around.append(entry)
        for node in nodes:
            self.visit(node)
        self.around.pop()

    def visit_For(self, node):
        self.visit(node.iter)
        self._inside(("for", [ast.comprehension(node.target, node.iter, [], 0)]), node.body + node.orelse)

    def _comprehension(self, node):
        elements = [node.key, node.value] if isinstance(node, ast.DictComp) else [node.elt]
        for generator in node.generators:
            self.visit(generator.iter)
        self._inside(("for", node.generators), elements + [t for g in node.generators for t in g.ifs])

    visit_ListComp = visit_SetComp = visit_GeneratorExp = visit_DictComp = _comprehension

    def _function(self, node):
        arguments = node.args
        names = [a.arg for a in arguments.posonlyargs + arguments.args + arguments.kwonlyargs
                 + [a for a in (arguments.vararg, arguments.kwarg) if a]]
        body = node.body if isinstance(node.body, list) else [node.body]
        # a name the function assigns is its own, whatever the module calls so
        names += [n.id for part in body for n in ast.walk(part)
                  if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)]
        self._inside(("def", names), body)

    visit_FunctionDef = visit_AsyncFunctionDef = visit_Lambda = _function


def _bound(module, around):
    """Every way the names around a call are bound"""
    ways = [{}]
    for kind, what in around:
        if kind == "def":
            ways = [{**way, **dict.fromkeys(what, Unknown)} for way in ways]
            continue
        found = []
        for way in ways:
            try:
                found.extend(_bindings(module, what, way))
            except Exception:   # not a loop over what the source says: its names are unknown
                unknown = {name: Unknown for g in what for name, _ in _targets(g.target)}
                found.append({**way, **unknown})
        ways = found[:MOST]
    return ways


def scan():
    """(rows, unreadable): the (file, flags, pattern) of every pattern, and (file, line) of every call without one"""
    cache, rows, unreadable = {}, set(), set()
    paths = sorted(os.path.join(folder, name) for folder, _, names in os.walk(SERVER) for name in names
                   if name.endswith(".py"))
    for path in paths:
        module = cache.get(path) or cache.setdefault(path, Module(path, cache))
        calls = _Calls()
        calls.visit(module.tree)
        name = os.path.relpath(path, ROOT).replace(os.sep, "/")
        for node, around in calls.found:
            position = FUNCTIONS[node.func.attr]
            flags = node.args[position] if len(node.args) > position else next(
                (k.value for k in node.keywords if k.arg == "flags"), None)
            for local in _bound(module, around):
                try:
                    pattern = evaluate(module, node.args[0], local)
                    value = 0 if flags is None else int(evaluate(module, flags, local))
                    if not isinstance(pattern, str):
                        raise Unknown("not text")
                except Exception:   # whatever stops it, the call is listed
                    unreadable.add((name, node.lineno))
                    continue
                rows.add((name, "".join(letter for letter, flag in FLAGS if value & flag), pattern))
    return sorted(rows), sorted(unreadable)


def lines():
    return ["\t".join(json.dumps(part) for part in row) for row in scan()[0]]
