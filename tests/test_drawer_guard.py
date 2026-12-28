#!/usr/bin/env python3
"""The drawer's one way out (#771, #794, #1354): words typed in it are never dropped unasked.

The same class failed two review rounds, one path patched at a time (Back, another tab, an Add form drawn over it,
another record opened). So the rule is one choke point in www/js/drawer.js, and this reads the scripts to keep it so:
  - closeDrawer() asks first itself (its first line hands it to drawerGuard unless {force: true});
  - every function that draws the drawer anew (drawerHead, or a helper that is only a call to it, such as journal.js's
    jDrawer) begins with `if (drawerHeld(<itself>, arguments)) return;`, so a record, an Add form or a list opened
    over words typed asks first, and runs only on Discard; a one-line function too;
  - nothing else draws it: no arrow (an arrow has no `arguments` to be asked again with, and one inside a function runs
    later, past the question), nothing at a script's top level;
  - nothing outside drawer.js empties or writes the drawer's body (#dbody) by hand, by any selector or a name given it;
  - each opt-out outside drawer.js (closeDrawer({force: true}), drawerForget(x)) says why on its line, in a // comment,
    and drawerForget names the form it forgets (review round 3: forgetting every form dropped a title typed in another);
  - closeDrawer() and a tab picked (pickTab, switchTab) in one block, on one line or several, happen inside the guard
    (drawerGuard, or a function that begins with drawerHeld), not after a question it would leave behind.
Plain Python, no browser: tests/browser_check.py (part views) walks the paths themselves. Each rule is shown to bite:
the patterns in INJECTED, each put in a script of its own, must each be reported.
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JS = os.path.join(ROOT, "www", "js")
# drawerForget's argument when it's the drawer itself or the page (every form in it), as written in the source
WHOLE_DRAWER = re.compile(r"""\s*(drawer|document|document\.body|\$\(\s*(["'`])#drawer\2\s*\)|document\.getElementById\(\s*(["'`])drawer\3\s*\))\s*""")
FUNC = re.compile(r"^(?:async )?function (\w+)\(")
OPEN_BODY = re.compile(r"\)\s*\{")   # a function's parameters' end and its body's brace
WRITES = r"(replaceChildren|innerHTML|outerHTML|textContent|innerText|append|prepend|appendChild|insertBefore|insertAdjacent\w*|replaceWith)\b"
# the drawer's body by a selector (#dbody, last in it: "#drawer #dbody" too) or by its id
DBODY = r"""(?:\$|\bquerySelector|\bgetElementById)\(\s*(?P<q>["'`])(?:[^"'`]*[\s>]|)#?dbody\s*(?P=q)\s*\)"""
DBODY_WRITE = re.compile(DBODY + r"\s*\??\.\s*" + WRITES)
DBODY_NAMED = re.compile(r"\b(?:const|let|var)\s+(\w+)\s*=\s*" + DBODY + r"\s*(?:[;,)]|$)")


def code(line):
    """the line without its // comment (a URL's // inside a string is rare enough here to ignore)"""
    return re.sub(r"(?<![:\"'])//.*", "", line)


def blank(src):
    """the script with its comments, strings and regular expressions blanked (newlines kept, so offsets and lines stay):
    what's left is code, its brackets and calls"""
    out, i, n, prev = list(src), 0, len(src), "("

    def wipe(a, b):
        for k in range(a, b):
            if out[k] != "\n":
                out[k] = " "
    while i < n:
        c, nx = src[i], src[i + 1:i + 2]
        if c == "/" and nx == "/":
            j = src.find("\n", i)
            j = n if j < 0 else j
            wipe(i, j)
            i = j
        elif c == "/" and nx == "*":
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            wipe(i, j)
            i = j
        elif c in "\"'":
            j = i + 1
            while j < n and src[j] != c and src[j] != "\n":
                j += 2 if src[j] == "\\" else 1
            wipe(i + 1, min(j, n))
            i, prev = j + 1, "a"
        elif c == "`":
            j, depth = i + 1, 0
            while j < n and not (src[j] == "`" and depth == 0):
                if src[j] == "\\":
                    j += 1
                elif src.startswith("${", j):
                    depth += 1
                elif src[j] == "}" and depth:
                    depth -= 1
                j += 1
            wipe(i + 1, min(j, n))
            i, prev = j + 1, "a"
        elif c == "/" and prev in "(,=:[!&|?{};+-*%<>~^\n":   # a regular expression, not a division
            j, cls = i + 1, False
            while j < n and src[j] != "\n" and (cls or src[j] != "/"):
                if src[j] == "\\":
                    j += 1
                elif src[j] == "[":
                    cls = True
                elif src[j] == "]":
                    cls = False
                j += 1
            wipe(i + 1, min(j, n))
            i, prev = j + 1, "a"
        else:
            if not c.isspace():
                prev = c if c in "(,=:[!&|?{};+-*%<>~^)]}" else "a"
            i += 1
    return "".join(out)


def match(text, i):
    """the offset just past the bracket that closes the one at text[i]"""
    pairs, depth = {"(": ")", "[": "]", "{": "}"}, []
    for j in range(i, len(text)):
        if text[j] in pairs:
            depth.append(pairs[text[j]])
        elif depth and text[j] == depth[-1]:
            depth.pop()
            if not depth:
                return j + 1
    return len(text)


def arrows(text):
    """the spans of every arrow function's body: a block's braces, or an expression up to the , ; or bracket that ends it"""
    spans = []
    for m in re.finditer(r"=>\s*", text):
        a = m.end()
        if text[a:a + 1] == "{":
            spans.append((a, match(text, a)))
            continue
        j, depth = a, 0
        while j < len(text):
            ch = text[j]
            if ch in "([{":
                depth += 1
            elif ch in ")]}":
                if depth == 0:
                    break
                depth -= 1
            elif ch in ",;" and depth == 0:
                break
            j += 1
        spans.append((a, j))
    return spans


def block_of(text, p):
    """the span of the innermost { } block around offset p (None at a script's top level)"""
    depth, a = 0, 0
    for j in range(p - 1, -1, -1):
        if text[j] == "}":
            depth += 1
        elif text[j] == "{":
            if depth == 0:
                a = j
                break
            depth -= 1
    else:
        return None
    return a, match(text, a)


def calls(text, name):
    """the spans of each call of name(…) in text"""
    return [(m.start(), match(text, m.end() - 1)) for m in re.finditer(rf"\b{name}\(", text)]


class Script:
    def __init__(self, name, src):
        self.name, self.src, self.lines = name, src, src.split("\n")
        self.text = blank(src)
        self.starts = [0]
        for ln in self.lines:
            self.starts.append(self.starts[-1] + len(ln) + 1)

    def line_of(self, p):
        lo, hi = 0, len(self.lines) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.starts[mid] <= p:
                lo = mid
            else:
                hi = mid - 1
        return lo

    def functions(self):
        """(name, first line, end line, body offset, end offset) of each top-level function: from its line to its closing
        brace at the start of a line; a function on one line: that line, its body after its parameters' brace"""
        for i, ln in enumerate(self.lines):
            m = FUNC.match(ln)
            if not m:
                continue
            b = OPEN_BODY.search(self.text, self.starts[i] + m.end() - 1)
            if self.text[self.starts[i]:self.starts[i + 1]].rstrip().endswith("}"):
                yield m.group(1), i, i + 1, b.end() if b else self.starts[i + 1], self.starts[i + 1]
                continue
            end = next((j + 1 for j in range(i + 1, len(self.lines)) if self.lines[j].startswith("}")), len(self.lines))
            yield m.group(1), i, end, b.end() if b else self.starts[i + 1], self.starts[min(end, len(self.lines))]


def check(files):
    """files: {name: source}. -> (problems, how many functions draw the drawer)"""
    problems = []
    scripts = {n: Script(n, s) for n, s in files.items()}
    drawer = scripts.get("drawer.js")
    if not drawer:
        return ["www/js/drawer.js not found"], 0

    # closeDrawer asks first, itself
    defs = [f for f in drawer.functions() if f[0] == "closeDrawer"]
    if not defs:
        problems.append("drawer.js: no function closeDrawer")
    else:
        _, _, _, b, e = defs[0]
        if not re.match(r"\s*if \(!o\.force\) return drawerGuard\(", drawer.text[b:e]):
            problems.append("drawer.js closeDrawer: its first line isn't `if (!o.force) return drawerGuard(...)`: it closes unasked")

    # the drawing functions: drawerHead, and the helpers whose whole body is a call to one (const jDrawer = (…) => drawerHead(…);)
    drawers, helper_lines = {"drawerHead"}, set()
    while True:
        more = False
        for s in scripts.values():
            for i, ln in enumerate(s.lines):
                t = s.text[s.starts[i]:s.starts[i + 1]]
                m = re.match(r"(?:const|let) (\w+) = (?:async )?(?:\([^)]*\)|\w+) => (\w+)\(", t)
                if not m or m.group(2) not in drawers:
                    continue
                end = match(t, m.end() - 1)
                if not re.fullmatch(r"\s*;?\s*", t[end:]):
                    continue   # (more than the call: not a helper, so read below as an arrow that draws)
                helper_lines.add((s.name, i))
                if m.group(1) not in drawers:
                    drawers.add(m.group(1))
                    more = True
        if not more:
            break
    call = re.compile(r"\b(" + "|".join(sorted(drawers)) + r")\(")

    found = 0
    for s in scripts.values():
        inside, held = set(), set()
        spans = arrows(s.text)
        for name, i, e, b, end in s.functions():
            inside.update(range(i, e))
            body = s.text[b:end]
            if re.match(r"\s*if \(drawerHeld\(", body):
                held.update(range(i, e))
            if name in drawers or not call.search(body):
                continue
            found += 1
            if not re.match(rf"\s*if \(drawerHeld\({name}, arguments\)\) return;", body):
                problems.append(f"{s.name}:{i + 1} {name} draws the drawer anew ({'/'.join(sorted(drawers))}) without "
                                f"`if (drawerHeld({name}, arguments)) return;` as its first line: words typed would be drawn over unasked")
            for m in call.finditer(body):
                p = b + m.start()
                if any(a <= p < z for a, z in spans):
                    problems.append(f"{s.name}:{s.line_of(p) + 1} an arrow in {name} draws the drawer ({m.group(1)}): it runs "
                                    f"later, past {name}'s question; call a function that begins with drawerHeld")
        for m in call.finditer(s.text):
            k = s.line_of(m.start())
            if k not in inside and (s.name, k) not in helper_lines:
                problems.append(f"{s.name}:{k + 1} draws the drawer ({m.group(1)}) outside a function that asks first "
                                f"(an arrow, or a script's top level): make it a function beginning with drawerHeld")

        if s.name != "drawer.js":
            named = {}
            for k, ln in enumerate(s.lines):
                c = code(ln)
                if DBODY_WRITE.search(c):
                    problems.append(f"{s.name}:{k + 1} writes the drawer's body by hand: draw it through drawerHead (asked first)")
                for m in DBODY_NAMED.finditer(c):
                    named[m.group(1)] = k
            for v, at in named.items():
                for k in range(at, len(s.lines)):
                    if re.search(rf"\b{v}\s*\??\.\s*" + WRITES, code(s.lines[k])):
                        problems.append(f"{s.name}:{k + 1} writes the drawer's body by hand (as {v}, line {at + 1}): draw it through drawerHead (asked first)")
        # each call read whole, over as many lines as it takes (Gemini review 12a: closeDrawer({\n force: true\n}) got by);
        # its reason on one of its lines
        def why(a, z):
            return any("//" in s.lines[j] for j in range(s.line_of(a), s.line_of(max(a, z - 1)) + 1))
        if s.name != "drawer.js":
            for a, z in calls(s.text, "closeDrawer"):
                if re.fullmatch(r"closeDrawer\(\s*\{\s*force\s*:\s*true\s*\}\s*\)", s.text[a:z]) and not why(a, z):
                    problems.append(f"{s.name}:{s.line_of(a) + 1} closeDrawer({{force: true}}) with no // reason on its line")
        for a, z in calls(s.text, "drawerForget"):
            arg, k = s.text[a:z][len("drawerForget("):-1].strip(), s.line_of(a)
            if not arg:
                problems.append(f"{s.name}:{k + 1} drawerForget() forgets every form in the drawer: name the form saved or cancelled")
            elif WHOLE_DRAWER.fullmatch(s.src[a + len("drawerForget("):z - 1]):
                # (Gemini review 12a) the drawer itself, or the page: every form in it forgotten, as drawerForget() would
                problems.append(f"{s.name}:{k + 1} drawerForget({arg}) forgets every form in the drawer: name the form saved or cancelled")
            elif s.name != "drawer.js" and not why(a, z):
                problems.append(f"{s.name}:{k + 1} drawerForget(…) with no // reason on its line (saved? Cancel pressed?)")

        # closeDrawer() and another tab in one block, outside the guard
        guards = calls(s.text, "drawerGuard")
        for m in re.finditer(r"\bcloseDrawer\(\s*\)", s.text):
            p, k = m.start(), s.line_of(m.start())
            # (Gemini review 12a) a held function's own lines only: an arrow in it runs later, past its question
            if (k in held and not any(a <= p < z for a, z in spans)) or any(a <= p < z for a, z in guards):
                continue
            # where it is: its block, or the arrow it's the body of, the innermost; at the top level, its line
            around = [x for x in [block_of(s.text, p)] + [(a, z) for a, z in spans if a <= p < z] if x]
            a, z = min(around, key=lambda x: x[1] - x[0]) if around else (s.starts[k], s.starts[k + 1])
            if re.search(r"\b(pickTab|switchTab)\(", s.text[a:z]):
                problems.append(f"{s.name}:{k + 1} closes the drawer and goes to another tab outside the guard: the tab changes while the question is up")
    return problems, found


# each a script of its own, each to be reported: what round 3 found the reader let through, and what it caught before
INJECTED = {
    "a one-line function that draws": 'function zzOne(x) { drawerHead("visit", "t", "l"); }',
    "a one-line function that draws by jDrawer": 'function zzOneJ() { const b = jDrawer("t", "s"); b.append("x"); }',
    "a function that draws without drawerHeld": 'function zzMany(x) {\n  const b = drawerHead("visit", "t", "l");\n  b.append(x);\n}',
    "a top-level arrow that draws": 'const zzArrow = x => {\n  const b = drawerHead("visit", "t", "l");\n  b.append(x);\n};',
    "a top-level arrow that draws by jDrawer, more than the call": 'const zzArrowJ = (a, b) => jDrawer(a, b).append("x");',
    "an arrow inside a held function that draws": 'function zzLater(x) {\n  if (drawerHeld(zzLater, arguments)) return;\n  btn.onclick = () => drawerHead("visit", "t", "l");\n}',
    "a top-level handler that draws": '$("#zz").onclick = () => {\n  jDrawer("t", "s");\n};',
    "#dbody emptied by $()": 'function zzA() { $("#dbody").replaceChildren(); }',
    "#dbody written by document.querySelector": "function zzB() { document.querySelector('#dbody').innerHTML = ''; }",
    "#dbody by a longer selector": 'function zzC() { drawer.querySelector("#drawer #dbody").append("x"); }',
    "#dbody by getElementById, append": 'function zzD() { document.getElementById("dbody").append("x"); }',
    "#dbody given a name, then emptied": 'function zzE() {\n  const body = $("#dbody");\n  body.replaceChildren();\n}',
    "closeDrawer() then pickTab() on two lines": 'function zzF() {\n  btn.onclick = () => {\n    closeDrawer();\n    pickTab("labs");\n  };\n}',
    "closeDrawer() and switchTab() on one line": 'const zzG = () => { closeDrawer(); switchTab("labs"); };',
    "closeDrawer({force: true}) with no reason": 'function zzH() { closeDrawer({force: true}); }',
    "drawerForget() of every form": 'function zzI() { drawerForget(); }   // saved',
    "drawerForget(form) with no reason": 'function zzJ(form) { drawerForget(form); }',
    # (Gemini review 12a, each shown missed by a verifier) an arrow inside a held function runs later, past its question
    "closeDrawer() then pickTab() in an arrow inside a held function":
        'function zzK(x) {\n  if (drawerHeld(zzK, arguments)) return;\n  btn.onclick = () => {\n    closeDrawer();\n    pickTab("labs");\n  };\n}',
    "closeDrawer({force: true}) over several lines, no reason": 'function zzL() {\n  closeDrawer({\n    force: true\n  });\n}',
    "drawerForget(drawer): every form in it": 'function zzM() { drawerForget(drawer); }   // saved',
    # (#1668, visit-prep 5 review) visit prep's host's, prep.js's PREP_AT.drawerForget, read as drawerForget is
    "a host's drawerForget(form) with no reason": 'function zzN(form) { PREP_AT.drawerForget(form); }',
}


def main():
    files = {}
    for n in sorted(os.listdir(JS)):
        if n.endswith(".js"):
            with open(os.path.join(JS, n), encoding="utf-8") as f:
                files[n] = f.read()
    problems, found = check(files)
    if found < 20:
        problems.append(f"only {found} functions that draw the drawer found: the reader is broken")
    missed = []
    for what, src in INJECTED.items():
        got, _ = check({**files, "zz_injected.js": src})
        if not any(p.startswith("zz_injected.js:") for p in got):
            missed.append(what)
    problems.extend(f"the reader misses {w}" for w in missed)
    if problems:
        print("\n".join(problems))
        sys.exit(f"{len(problems)} problem(s)")
    print(f"ok: closeDrawer asks first; {found} functions draw the drawer, each held first; {len(INJECTED)} injected patterns each caught")


if __name__ == "__main__":
    main()
