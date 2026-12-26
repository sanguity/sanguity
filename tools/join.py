#!/usr/bin/env python3
"""The released image's pages with their scripts joined into a few files each (#1321).

  python3 -I tools/join.py FOLDER     # FOLDER's pages and sw.js rewritten in place, FOLDER/js/joined-*.js added
                                      # (docker/app.Dockerfile, after tools/slim.py)

A browser asks for six files at a time over HTTP/1.1, so a page of fifty scripts waits on a slow connection for one
round trip after another. Each app page's deferred scripts (a run of LEAST or more in its markup) become a few files,
whole scripts in the page's own order, so the code runs as before. A script that can leave the page as it loads (LEAVES)
ends its file: the browser then runs no file after it, but would run the rest of the same one. share.html keeps its own
scripts: the sharing port serves an exact list of files (server/route_policy.py SHARING_PAGES).

A joined file's name has a digest of what's in it (js/joined-index-1.0a1b2c3d4e5f.js): other contents are another
address, so nginx.conf lets a browser keep it. Its first line says at which line each script starts, to find a
console's file:line in the source. The scripts themselves stay in the folder: some are loaded later by name (a tab's,
an upload's). The service worker's list (sw.js FILES) gets the joined files, and loses the scripts nothing asks for by
name any more; its kept copy's name gets a digest of them, so an update's worker deletes the copy before it.

Anything it doesn't recognise stops it with what and where, and the image isn't built. Only the standard library."""
import hashlib, os, re, sys

PARTS = 3   # after the last of LEAVES
LEAST = 9
NOT = {"share.html"}
LEAVES = {"moved.js", "pwa.js"}   # an old address, to its new one; signed out, to the sign-in page (the page emptied)
_TAG = re.compile(r'<script src="js/([\w-]+\.js)" defer></script>[ \t]*(?:\r?\n)?')
_ANY = re.compile(r'<script\b[^>]*\bsrc="(?:\.\./)*js/([\w-]+\.js)"')


class JoinError(ValueError):
    pass


def _digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _parts(names, sizes):
    """names in runs, in their order: one to each of LEAVES, then the rest in PARTS about as large as each other"""
    ends, first = [i + 1 for i, n in enumerate(names) if n in LEAVES], []
    for a, b in zip([0, *ends], ends):
        first.append(names[a:b])
    rest = names[ends[-1] if ends else 0:]
    total, at, out = sum(sizes[n] for n in rest) or 1, 0, [[] for _ in range(PARTS)]
    for n in rest:
        out[min(PARTS - 1, at * PARTS // total)].append(n)
        at += sizes[n]
    return [x for x in [*first, *out] if x]


def _one(names, files):
    """the scripts as one: a first line saying where each starts, then each whole, a ; on a line of its own after it"""
    for n in names:
        code = re.sub(r"/\*.*?\*/", "", files["js/" + n], flags=re.S).lstrip()
        if not re.match(r"""["']use strict["'];""", code):   # (one file is strict or not as a whole)
            raise JoinError(f'js/{n}: a joined script starts with "use strict";')
    line, starts, body = 2, [], []
    for n in names:
        src = files["js/" + n]
        starts.append(f"{n} {line}")
        text = src + ("" if src.endswith("\n") else "\n") + ";\n"
        body.append(text)
        line += text.count("\n")
    return f"/* {', '.join(starts)} */\n" + "".join(body)


def _asked_by_name(files, pages):
    """the scripts something still asks for by their own name: a page's markup, a script's "js/name.js", a tab's
    (app.js TAB_FILES)"""
    out = {n for p in pages for n in _ANY.findall(files[p])}
    for path, src in files.items():
        if path.startswith("js/") and path.endswith(".js"):
            out |= set(re.findall(r"""["'`]js/([\w-]+\.js)["'`]""", src))
    tabs = re.search(r"^const TAB_FILES = (\{.*?\});", files["js/app.js"], re.M)
    if not tabs:
        raise JoinError("js/app.js: no TAB_FILES, the scripts a tab loads when it's opened")
    return out | {n + ".js" for group in re.findall(r"\[(.*?)\]", tabs[1]) for n in re.findall(r'"([\w-]+)"', group)}


def join(files):
    """files: {"index.html": text, "js/app.js": text, ..., "sw.js": text} -> those that change or are new"""
    pages, new, joined = sorted(p for p in files if re.fullmatch(r"[\w-]+\.html", p)), {}, set()
    for page in pages:
        html = files[page]
        tags = list(_TAG.finditer(html))
        if page in NOT:
            continue
        if len(re.findall(r"<script\b[^>]*\sdefer\b", html)) != len(tags):
            raise JoinError(f"{page}: a deferred script not written <script src=\"js/name.js\" defer></script>")
        if len(tags) < LEAST:
            continue
        if any(html[a.end():b.start()].strip() for a, b in zip(tags, tags[1:])):
            raise JoinError(f"{page}: its deferred scripts aren't one run")
        names = [t[1] for t in tags]
        if len(set(names)) != len(names) or [n for n in names if "js/" + n not in files]:
            raise JoinError(f"{page}: a script twice, or one that isn't there")
        out = []
        for i, part in enumerate(_parts(names, {n: len(files["js/" + n]) for n in names}), 1):
            text = _one(part, files)
            path = f"js/joined-{page[:-5]}-{i}.{_digest(text)}.js"
            new[path] = text
            out.append(f'<script src="{path}" defer></script>\n')
        new[page] = html[:tags[0].start()] + "".join(out) + html[tags[-1].end():]
        joined |= set(names)
    if not joined:
        raise JoinError("no page has scripts to join")
    made = sorted(p for p in new if p.startswith("js/"))
    gone = joined - _asked_by_name({**files, **{p: new[p] for p in pages if p in new}}, pages)
    sw = files["sw.js"]
    block = re.search(r"^const FILES = \[\n(.*?)^\];$", sw, re.M | re.S)
    shell = re.search(r'^const SHELL = "(sanguity-shell-v\d+)";$', sw, re.M)
    if not block or not shell:
        raise JoinError("sw.js: no FILES or SHELL as this reads them")
    kept = [f for f in re.findall(r'"([^"]*)"', block[1]) if f[3:] not in gone or not f.startswith("js/")]
    sw = sw[:block.start()] + "const FILES = [\n" + "".join(f'  "{f}",\n' for f in dict.fromkeys([*kept, *made])) + "];" + sw[block.end():]
    new["sw.js"] = sw.replace(shell[0], f'const SHELL = "{shell[1]}-{_digest(" ".join(made))}";')
    return new


def read(folder):
    """join()'s files of a www/ folder"""
    out = {}
    for sub in ("", "js"):
        for name in sorted(os.listdir(os.path.join(folder, sub))):
            if name.endswith(".js") or not sub and name.endswith(".html"):
                with open(os.path.join(folder, sub, name), encoding="utf-8", newline="") as f:
                    out[f"{sub}/{name}" if sub else name] = f.read()
    return out


def published(www):
    """what the published image serves of a checkout's www/ where it isn't the checkout's file: {path: text}, the
    scripts and stylesheets without their comments (slim.py) and the pages with their scripts joined"""
    from tools import slim
    files = {p: slim.slim_js(s) if p.startswith("js/") else s for p, s in read(www).items()}
    css = {}
    for name in sorted(os.listdir(os.path.join(www, "css"))):
        if name.endswith(".css"):
            with open(os.path.join(www, "css", name), encoding="utf-8", newline="") as f:
                css["css/" + name] = slim.slim_css(f.read())
    return {**{p: s for p, s in files.items() if p.startswith("js/")}, **css, **join(files)}


if __name__ == "__main__":
    if len(sys.argv) != 2 or not os.path.isdir(os.path.join(sys.argv[1], "js")):
        sys.exit(__doc__)
    try:
        got = join(read(sys.argv[1]))
    except JoinError as e:
        sys.exit(f"tools/join.py: {e}")
    for path, text in got.items():
        with open(os.path.join(sys.argv[1], path), "w", encoding="utf-8", newline="") as f:
            f.write(text)
    print(f"{sum(p.startswith('js/') for p in got)} joined scripts for {sum(p.endswith('.html') for p in got)} pages")
