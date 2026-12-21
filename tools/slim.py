#!/usr/bin/env python3
"""The released image's scripts and stylesheets without their comments (#1321, cold load 3).

  python3 -I tools/slim.py FOLDER     # FOLDER/js/*.js and FOLDER/css/*.css rewritten in place (docker/app.Dockerfile)

Every comment's characters become spaces, its line breaks kept, and the spaces left at a line's end go, unless the
line ends inside a string or a template. Nothing else changes: each piece of code keeps its line and its column, so a
console's file:line:column on an install is the source's (no source maps). A file it can't read to its end (a
comment, string, template or regular expression that doesn't end, or a / after ) without whitespace after it), or a stylesheet comment with code right against
it on both sides (a space there would change a selector), stops it with the file and line, and the image isn't built.
Only the standard library: it runs in the image's build."""
import os, re, sys

KEYWORDS = {"return", "typeof", "case", "do", "else", "in", "of", "new", "delete", "void", "throw", "instanceof",
            "yield", "await"}


class SlimError(ValueError):
    pass


def _line(src, i):
    return src.count("\n", 0, i) + 1


def _regex_may_start(code):
    """whether a / after this code starts a regular expression: after an operator, an opening bracket, a statement's
    end or start, or a keyword such as return (tests/test_firm_rules.py reads scripts the same way)"""
    tail = code[-40:].rstrip()
    if not tail or tail[-1] in "(,=:[!&|?{};+-*%<>~^}":
        return True
    word = re.search(r"[\w$]+$", tail)
    return bool(word) and word.group() in KEYWORDS


def _spans_js(src):
    """[(start, end, kind)] of src's comments ("comment") and the strings, templates and regular expressions that end
    a line inside them ("text"); raises SlimError at one that doesn't end"""
    spans, n, i, code = [], len(src), 0, []
    braces = []   # [count, opening line] per template ${ } open

    def scan_template(i):   # from inside a template's text to its end (`) or a ${; -> (index after it, opened ${)
        while i < n:
            if src[i] == "\\":
                i += 2
            elif src[i] == "`":
                return i + 1, False
            elif src.startswith("${", i):
                return i + 2, True
            else:
                i += 1
        raise SlimError("a template doesn't end")

    while i < n:
        c = src[i]
        if src.startswith("//", i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            spans.append((i, j, "comment"))
            i = j
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            if j < 0:
                raise SlimError(f"line {_line(src, i)}: a comment doesn't end")
            spans.append((i, j + 2, "comment"))
            i = j + 2
            code.append(" ")
        elif c in "'\"":
            j = i + 1
            while j < n and src[j] != c:
                if src[j] == "\n" and src[j - 1] != "\\":
                    raise SlimError(f"line {_line(src, i)}: a string doesn't end on its line")
                j += 2 if src[j] == "\\" else 1
            if j >= n:
                raise SlimError(f"line {_line(src, i)}: a string doesn't end")
            spans.append((i, j + 1, "text"))
            code.append("x")
            i = j + 1
        elif c == "`" or (c == "}" and braces and braces[-1][0] == 0):
            if c == "}":
                braces.pop()
            start = i
            try:
                i, opened = scan_template(i + 1)
            except SlimError:
                raise SlimError(f"line {_line(src, start)}: a template doesn't end") from None
            spans.append((start, i, "text"))
            code.append("{" if opened else "x")
            if opened:
                braces.append([0, _line(src, i - 2)])
        elif c == "/" and _regex_may_start("".join(code[-40:])):
            j, in_class = i + 1, False
            while True:
                if j >= n or src[j] == "\n":
                    raise SlimError(f"line {_line(src, i)}: a regular expression doesn't end on its line")
                if src[j] == "\\":
                    j += 2
                    continue
                if src[j] == "[":
                    in_class = True
                elif src[j] == "]":
                    in_class = False
                elif src[j] == "/" and not in_class:
                    break
                j += 1
            j += 1
            while j < n and (src[j].isalnum() or src[j] in "_$"):
                j += 1
            spans.append((i, j, "text"))
            code.append("x")
            i = j
        else:
            if c == "/" and next((ch for ch in reversed(code) if ch != " "), "") == ")" and (i + 1 >= n or not src[i + 1].isspace()):
                raise SlimError(f"line {_line(src, i)}: a / after ) needs whitespace after it (it may start a regular expression)")
            if braces and c == "{":
                braces[-1][0] += 1
            elif braces and c == "}":
                braces[-1][0] -= 1
            if not c.isspace():
                code.append(c)
            elif code and code[-1] != " ":
                code.append(" ")
            i += 1
    if braces:
        raise SlimError(f"line {braces[-1][1]}: a template's ${{ doesn't end")
    return spans


def _spans_css(src):
    spans, n, i = [], len(src), 0
    while i < n:
        if src.startswith("/*", i):
            j = src.find("*/", i + 2)
            if j < 0:
                raise SlimError(f"line {_line(src, i)}: a comment doesn't end")
            before, after = src[i - 1] if i else "\n", src[j + 2] if j + 2 < n else "\n"
            if not before.isspace() and not after.isspace():
                raise SlimError(f"line {_line(src, i)}: a comment with code right against it on both sides: put a "
                                "line break or a space on one side, where it changes nothing")
            spans.append((i, j + 2, "comment"))
            i = j + 2
        elif src[i] in "'\"":
            j = i + 1
            while j < n and src[j] != src[i]:
                j += 2 if src[j] == "\\" else 1
            if j >= n:
                raise SlimError(f"line {_line(src, i)}: a string doesn't end")
            spans.append((i, j + 1, "text"))
            i = j + 1
        elif re.match(r"url\(\s*[^\s'\")]", src[i:i + 40], re.I) and (i == 0 or not (src[i - 1].isalnum() or src[i - 1] in "-_")):
            j = src.find(")", i)   # an unquoted url(...): a /* in it isn't a comment
            if j < 0:
                raise SlimError(f"line {_line(src, i)}: a url( doesn't end")
            spans.append((i, j + 1, "text"))
            i = j + 1
        else:
            i += 1
    return spans


def _blank(src, spans):
    out, at, inside = [], 0, set()   # inside: the line ends inside a string or template, kept as they are
    for a, b, kind in spans:
        out.append(src[at:a])
        piece = src[a:b]
        out.append(re.sub(r"[^\r\n]", " ", piece) if kind == "comment" else piece)
        if kind == "text" and "\n" in piece:
            first = src.count("\n", 0, a)
            inside.update(range(first, first + piece.count("\n")))
        at = b
    out.append(src[at:])
    lines = "".join(out).split("\n")
    return "\n".join(
        l if k in inside else (l[:-1].rstrip(" \t") + "\r" if l.endswith("\r") else l.rstrip(" \t"))
        for k, l in enumerate(lines)
    )


def slim_js(src):
    return _blank(src, _spans_js(src))


def slim_css(src):
    return _blank(src, _spans_css(src))


def slim_tree(folder):
    """FOLDER/js/*.js and FOLDER/css/*.css rewritten in place -> {"js/app.js": (bytes before, bytes after), ...}"""
    done = {}
    for sub, ext, fn in (("js", ".js", slim_js), ("css", ".css", slim_css)):
        d = os.path.join(folder, sub)
        for name in sorted(os.listdir(d)):
            if not name.endswith(ext):
                continue
            path = os.path.join(d, name)
            with open(path, encoding="utf-8", newline="") as f:
                src = f.read()
            try:
                out = fn(src)
            except SlimError as e:
                raise SlimError(f"{sub}/{name}: {e}") from None
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(out)
            done[f"{sub}/{name}"] = (len(src.encode()), len(out.encode()))
    return done


if __name__ == "__main__":
    if len(sys.argv) != 2 or not os.path.isdir(os.path.join(sys.argv[1], "js")):
        sys.exit(__doc__)
    try:
        got = slim_tree(sys.argv[1])
    except SlimError as e:
        sys.exit(f"tools/slim.py: {e}")
    print(f"{len(got)} files: {sum(a for a, _ in got.values()):,} -> {sum(b for _, b in got.values()):,} bytes")
