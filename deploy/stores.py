#!/usr/bin/env python3
"""The words, links and pictures every app store shows for Sanguity, from one file, deploy/store.yaml (#1757).

  python3 deploy/stores.py            write them into each store's files
  python3 deploy/stores.py --check    change nothing; fail, naming the file and the field, where one isn't what
                                      store.yaml says (check.yml's templates job runs this)
  python3 deploy/stores.py bundle --version X.Y.Z --digest sha256:... --out DIR
                                      (#1757) the stores' files for release X.Y.Z, ready to copy, in
                                      DIR/store-files-X.Y.Z/: the TrueNAS app with its image pinned to that digest,
                                      the Unraid template with Community Applications' ca_profile.xml and LICENSE,
                                      the CasaOS app with its pictures; that folder as DIR/store-files-X.Y.Z.tar.gz,
                                      and DIR/image-digest.txt (release.yml's stores job attaches both to the
                                      release; check.yml's templates job runs it with a made-up digest)
  python3 deploy/stores.py unraid-run [--template FILE] [--image IMAGE] [--name NAME] [--set TARGET=VALUE]...
                                      (#1757) print the arguments of the docker command Unraid makes of the template,
                                      each ended by a NUL, for the tests that run it (check.yml's release-image job,
                                      deploy-test.yml); --set fills a field in, named by its Target

The stores' files: the TrueNAS app (deploy/truenas/sanguity/: app.yaml, item.yaml, README.md, questions.yaml's
descriptions and the template's note), the Unraid template (deploy/unraid/sanguity.xml) and the CasaOS app
(deploy/casaos/Sanguity/docker-compose.yml: x-casaos, and each service's own). Only the fields store.yaml gives are
written; every other byte of a file stays as it was (questions.yaml, the template, the CasaOS file and the Unraid
template are set in place, comments and layout kept). The services themselves (images, ports, folders, users,
commands) stay written by hand in each template, and deploy/check.py compares them with compose.release.yaml.

Reads and writes files only: this repository's, and the store files in DIR. Nothing is sent anywhere, and no store is contacted. Needs PyYAML.
"""
import argparse, collections, os, re, shutil, string, sys, tarfile, textwrap
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape, quoteattr

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
STORE = "deploy/store.yaml"

KEYS = ("name", "tagline", "description", "not_advice", "keywords", "developer", "links", "first_run", "key_note", "icon",
        "screenshots", "thumbnail", "folders", "ports", "variables", "stores")
LINKS = ("home", "docs", "changelog", "support", "files")
STORES = ("truenas", "unraid", "casaos")
STORE_KEYS, STORE_OPTIONAL = ("category", "log", "data", "key"), ("descriptions", "support", "media", "icon", "optional_ports")
PORTS = ("web", "receiver", "https", "sharing")
WORDS = ("folders", "ports", "variables")   # the shared words, a store's own descriptions name one of their keys
PLACEHOLDERS = {"first_run": {"log", "data"}, "key_note": {"key"}}
PLAIN = re.compile(r"[ -~]+")   # printable ASCII
NOT_PLAIN = re.compile(r"[<>\[\]$]")   # < > Unraid's policy; [ ] Unraid's markup (stores.py adds its own); $ compose's
PICTURE = re.compile(r"[A-Za-z0-9_-]+(?:/[A-Za-z0-9_.-]+)*")


def load(root=ROOT):
    """deploy/store.yaml, read."""
    with open(os.path.join(root, STORE), encoding="utf-8") as f:
        return yaml.safe_load(f)


def _texts(value, path):
    """(path, value) of every leaf in value: a mapping's by key, a list's by index."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _texts(v, f"{path}.{k}" if path else str(k))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _texts(v, f"{path}[{i}]")
    else:
        yield path, value


def _keys(out, value, path, want, optional=(), any_key=False, skip=None):
    """Whether value is a mapping with exactly the keys want (and any of optional, or any key at all), saying what's
    wrong in out; a key that isn't one of them goes in skip, so what's under it isn't named again."""
    if not isinstance(value, dict):
        out.append(f"{STORE}: {path or 'it'} isn't a mapping")
        if skip is not None and path:
            skip.add(path)
        return False
    ok = True
    for k in want:
        if k not in value:
            out.append(f"{STORE}: {path + '.' if path else ''}{k} is missing")
            ok = False
    for k in value:
        if not any_key and k not in want and k not in optional:
            out.append(f"{STORE}: {path + '.' if path else ''}{k} isn't one of its keys")
            if skip is not None:
                skip.add(f"{path + '.' if path else ''}{k}")
            ok = False
    return ok


def _fields_of(text):
    """The placeholders text uses ({log}), or None if its braces don't read as placeholders."""
    try:
        parsed = list(string.Formatter().parse(text))
    except ValueError:
        return None
    if any(conv or spec for _, name, spec, conv in parsed if name is not None):
        return None
    return {name for _, name, _, _ in parsed if name is not None}


def problems(store, root=ROOT):
    """What's wrong with store.yaml itself, each as "deploy/store.yaml: <key> ...": every key it has and none more,
    every text one line of plain printable ASCII, the placeholders, https links, pictures that exist, and a store's
    own words only for a folder, port or variable that has shared ones."""
    out, skip = [], set()
    _keys(out, store, "", KEYS, skip=skip)
    if not isinstance(store, dict):
        return out
    for k in ("name", "tagline", "not_advice", "developer", "first_run", "key_note", "icon", "thumbnail"):
        if k in store and not isinstance(store[k], str):
            out.append(f"{STORE}: {k} isn't one text")
            skip.add(k)
    for k in ("description", "keywords", "screenshots"):
        if k in store and (not isinstance(store[k], list) or not store[k]):
            out.append(f"{STORE}: {k} isn't a list")
            skip.add(k)
    for k, want in (("links", LINKS), ("stores", STORES), ("ports", PORTS), ("folders", None), ("variables", None)):
        if k in store:   # None: any key (a folder's mount path, a variable's name)
            _keys(out, store[k], k, want or (), any_key=want is None, skip=skip)
    stores = store["stores"] if isinstance(store.get("stores"), dict) else {}
    for s in STORES:
        if s in stores:
            _keys(out, stores[s], f"stores.{s}", STORE_KEYS, STORE_OPTIONAL, skip=skip)
            if isinstance(stores[s], dict) and "descriptions" in stores[s]:
                _keys(out, stores[s]["descriptions"], f"stores.{s}.descriptions", (), any_key=True, skip=skip)
    for path, value in _texts(store, ""):
        if any(path == p or path.startswith(p + ".") or path.startswith(p + "[") for p in skip):
            continue
        if not isinstance(value, str):
            out.append(f"{STORE}: {path} isn't text")
        elif value == "":
            out.append(f"{STORE}: {path} is empty")
        elif "\n" in value:
            out.append(f"{STORE}: {path} isn't one line")
        elif not PLAIN.fullmatch(value) or NOT_PLAIN.search(value):
            out.append(f"{STORE}: {path} isn't plain text (printable ASCII, none of < > [ ] $)")
    links = store.get("links") if isinstance(store.get("links"), dict) else {}
    for k, v in [*((f"links.{k}", links.get(k)) for k in LINKS),
                 *((f"stores.{s}.support", stores[s].get("support")) for s in STORES if isinstance(stores.get(s), dict)),
                 *((f"stores.{s}.media", stores[s].get("media")) for s in STORES if isinstance(stores.get(s), dict))]:
        if isinstance(v, str) and v and not re.fullmatch(r"https://[!-~]+", v):
            out.append(f"{STORE}: {k} isn't an https:// link")
    if isinstance(links.get("files"), str) and links["files"].startswith("https://") and not links["files"].endswith("/"):
        out.append(f"{STORE}: links.files isn't a folder's address: the pictures' paths follow it, so it ends with /")
    for s in STORES:   # (#1758) TrueNAS's picture host
        own = stores[s] if isinstance(stores.get(s), dict) else {}
        if "media" in own and s != "truenas":
            out.append(f"{STORE}: stores.{s}.media is TrueNAS's own (its catalog's picture host); no other store has one")
        elif isinstance(own.get("media"), str) and own["media"].startswith("https://") and not own["media"].endswith("/"):
            out.append(f"{STORE}: stores.{s}.media isn't a folder's address: the pictures' paths follow it, so it ends with /")
        if "optional_ports" in own and s != "unraid":
            out.append(f"{STORE}: stores.{s}.optional_ports is Unraid's own (its template has no field for them); no other store shows it")
    for k, want in PLACEHOLDERS.items():
        if isinstance(store.get(k), str) and _fields_of(store[k]) != want:
            out.append(f"{STORE}: {k} uses exactly " + " and ".join("{" + w + "}" for w in sorted(want, reverse=True)))
    pictures = [("icon", store.get("icon")), ("thumbnail", store.get("thumbnail"))]
    if isinstance(store.get("screenshots"), list):
        pictures += [("screenshots", p) for p in store["screenshots"]]
    pictures += [(f"stores.{s}.icon", stores[s]["icon"]) for s in STORES if isinstance(stores.get(s), dict) and "icon" in stores[s]]
    for k, p in pictures:
        if not isinstance(p, str) or not p:
            continue
        if not PICTURE.fullmatch(p) or ".." in p.split("/"):
            out.append(f"{STORE}: {k}: {p} isn't a path in this repository")
        elif not os.path.isfile(os.path.join(root, p)):
            out.append(f"{STORE}: {k}: {p} isn't there")
    shared = {key for k in WORDS if isinstance(store.get(k), dict) for key in store[k]}
    for s in STORES:
        own = stores.get(s)
        if isinstance(own, dict) and isinstance(own.get("descriptions"), dict):
            for key in own["descriptions"]:
                if key not in shared:
                    out.append(f"{STORE}: stores.{s}.descriptions: {key} isn't a folder, port or variable store.yaml "
                               "has words for")
    return out


# ---------------------------------------------------------------- setting a value in place

class _Dumper(yaml.SafeDumper):   # lists indented under their key, as the CasaOS and TrueNAS files have them
    def increase_indent(self, flow=False, indentless=False):
        return super().increase_indent(flow, False)


_Dumper.add_representer(str, lambda d, s: d.represent_scalar("tag:yaml.org,2002:str", s, style="|" if "\n" in s else None))


def _emit(key, value, column):
    """`key: value` as YAML, its lines after the first indented to column, without its last line break."""
    lines = yaml.dump({key: value}, Dumper=_Dumper, sort_keys=False, default_flow_style=False, allow_unicode=True,
                      width=10**9).rstrip("\n").split("\n")
    return "\n".join([lines[0]] + [" " * column + l if l else l for l in lines[1:]])


def _end(text, node):
    """Where node's text ends: a scalar's end (a block scalar's last line, its line break and the blank lines after
    it not), a flow collection's closing bracket, or a block collection's last value's."""
    if isinstance(node, yaml.ScalarNode):
        if node.style in ("|", ">"):
            s = node.start_mark.index
            return s + len(text[s:node.end_mark.index].rstrip())
        return node.end_mark.index
    if node.flow_style or not node.value:
        return node.end_mark.index
    last = node.value[-1]
    return _end(text, last[1] if isinstance(node, yaml.MappingNode) else last)


def _say(step):
    return f"{{variable: {step['variable']}}}" if isinstance(step, dict) else str(step)


def _find(node, step, path):
    """(key node, value node) of step in node: a str step is a mapping's key, {"variable": v} the list item whose
    variable is v (its key node None). A mapping without the key gives (None, None); a list without the item, or a node
    of another kind, raises ValueError."""
    if isinstance(step, dict):
        if isinstance(node, yaml.SequenceNode):
            for item in node.value:
                if isinstance(item, yaml.MappingNode) and any(
                        k.value == "variable" and isinstance(v, yaml.ScalarNode) and v.value == step["variable"]
                        for k, v in item.value):
                    return None, item
        raise ValueError(f"{'.'.join(map(_say, path))} isn't there")
    if not isinstance(node, yaml.MappingNode):
        raise ValueError(f"{'.'.join(map(_say, path))} isn't a mapping")
    for k, v in node.value:
        if isinstance(k, yaml.ScalarNode) and k.value == step:
            return k, v
    return None, None


def yaml_put(text, path, value, after=None):
    """text with the value at path (mapping keys, or {"variable": v} for a list's item) set to value, every other byte
    as it was. A key that isn't there is added: after the key named after if the mapping has it, else after the
    mapping's last; one whose mapping isn't there raises ValueError, naming it."""
    if not isinstance(path[-1], str):
        raise ValueError(f"{'.'.join(map(_say, path))} doesn't end in a key")
    node = yaml.compose(text)
    for i, step in enumerate(path[:-1]):
        _, node = _find(node, step, path[:i + 1])
        if node is None:
            raise ValueError(f"{'.'.join(map(_say, path[:i + 1]))} isn't there")
    k, v = _find(node, path[-1], path)
    if k is not None:
        return text[:k.start_mark.index] + _emit(path[-1], value, k.start_mark.column) + text[_end(text, v):]
    if node.flow_style or not node.value:
        raise ValueError(f"{'.'.join(map(_say, path[:-1]))} is a mapping on one line: {path[-1]} can't be added to it")
    anchor = next((v for k, v in node.value if after is not None and k.value == after), node.value[-1][1])
    at = text.find("\n", _end(text, anchor))
    at = len(text) if at < 0 else at
    column = node.value[0][0].start_mark.column   # the mapping's own keys'
    return text[:at] + "\n" + " " * column + _emit(path[-1], value, column) + text[at:]


def yaml_get(doc, path):
    """The value at path in a loaded document (as yaml_put's path), or None if it isn't there."""
    for step in path:
        if isinstance(step, dict):
            doc = next((x for x in doc if isinstance(x, dict) and x.get("variable") == step["variable"]), None) \
                if isinstance(doc, list) else None
        else:
            doc = doc.get(step) if isinstance(doc, dict) else None
        if doc is None:
            return None
    return doc


def jinja_calls(text, name):
    """(#1758) Each {% do <name>("...") %} in a Jinja template; group 1 is its words, a " or \\ in them escaped."""
    return list(re.finditer(r'\{%-?\s*do\s+' + re.escape(name) + r'\("((?:[^"\\\n]|\\.)*)"\)\s*-?%\}', text))


def jinja_get(text, where):
    """The words of the template's one ("jinja-call", name), read as Jinja reads its string literal (its escapes, \\n
    or \\u00e9, mean what they do there); None unless it's there exactly once and reads."""
    calls = jinja_calls(text, where[1])
    if len(calls) != 1:
        return None
    try:
        return calls[0].group(1).encode("ascii", "backslashreplace").decode("unicode-escape")
    except UnicodeDecodeError:
        return None


def jinja_put(text, where, value):
    """The template with the words of its one ("jinja-call", name) set, a " or \\ in them escaped (Jinja's string
    literal), every other byte as it was. Raises ValueError if the call isn't there, is there twice, or the words
    aren't one line."""
    calls = jinja_calls(text, where[1])
    if not calls:
        raise ValueError(f'there\'s no {{% do {where[1]}("...") %}} to set')
    if len(calls) > 1 or "\n" in str(value):
        raise ValueError(f"{where[1]} is there {len(calls)} times (keep one)" if len(calls) > 1 else "one line only")
    words = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return text[:calls[0].start(1)] + words + text[calls[0].end(1):]


CONFIG_TAG = r"<Config\b(?:[^>\"']|\"[^\"]*\"|'[^']*')*>"   # a Config's start tag (a quoted > doesn't end it)


def xml_put(text, where, value):
    """Unraid's template with one field set in place, every other byte as it was:
    ("xml-text", tag) an element's text; ("xml-list", tag, after) one element per value, each on its own line after
    the after element's; ("xml-attr", target, attr) the attribute of the Config whose Target is target. Raises
    ValueError, naming it, if the element (or the after element, or the Config) isn't there."""
    kind = where[0]
    if kind == "xml-text":
        tag = where[1]
        out, n = re.subn(rf"<{tag}\s*/>|<{tag}\s*>.*?</{tag}\s*>", lambda m: f"<{tag}>{escape(value)}</{tag}>", text,
                         count=1, flags=re.S)
        if not n:
            raise ValueError(f"<{tag}> isn't there")
        return out
    if kind == "xml-list":
        tag, after = where[1], where[2]
        text = re.sub(rf"^[ \t]*(?:<{tag}\s*>.*?</{tag}\s*>|<{tag}\s*/>)[ \t]*\n", "", text, flags=re.M)
        m = re.search(rf"^([ \t]*)<{after}\b.*\n", text, flags=re.M)
        if not m:
            raise ValueError(f"<{after}> isn't there")
        lines = "".join(f"{m.group(1)}<{tag}>{escape(v)}</{tag}>\n" for v in value)
        return text[:m.end()] + lines + text[m.end():]
    if kind == "xml-attr":
        target, attr = where[1], where[2]
        for m in re.finditer(CONFIG_TAG, text):
            start = m.group(0)
            if not re.search(rf"\sTarget=(\"{re.escape(target)}\"|'{re.escape(target)}')", start):
                continue
            new, n = re.subn(rf"(\s{attr}=)(\"[^\"]*\"|'[^']*')", lambda a: a.group(1) + quoteattr(value), start, count=1)
            if not n:   # not there yet: after the Target
                new = re.sub(r"(\sTarget=(?:\"[^\"]*\"|'[^']*'))", lambda a: f"{a.group(1)} {attr}={quoteattr(value)}", start,
                             count=1)
            return text[:m.start()] + new + text[m.end():]
        raise ValueError(f"no Config's Target is {target}")
    raise ValueError(f"not an XML field: {where!r}")


def xml_get(text, where, root=None):
    """The value xml_put sets, read back with ElementTree (None if it isn't there); root: the text already parsed."""
    root = ET.fromstring(text.encode()) if root is None else root
    if where[0] == "xml-text":
        e = root.find(where[1])
        return None if e is None else (e.text or "")
    if where[0] == "xml-list":
        return [e.text or "" for e in root.findall(where[1])]
    c = next((c for c in root.findall("Config") if c.get("Target") == where[1]), None)
    return None if c is None else c.get(where[2])


def xml_copies(root, where):
    """(how it's said, how many times it's there) of an element xml_put sets the text of, or a Config: xml_put and
    xml_get take the first, Unraid's dockerMan reads the first and CA's reading makes a list of them (#1757 review)."""
    if where[0] == "xml-text":
        return where[1], len(root.findall(where[1]))
    return f"Config {where[1]}", sum(c.get("Target") == where[1] for c in root.findall("Config"))


# ---------------------------------------------------------------- what each store's files must say

Field = collections.namedtuple("Field", "file name where value source")
# file: the path from the repo's root; name: how it's found in the file (and said in messages); where: how it's read
# and written ("dump", key) ("yaml", path, after) ("text",) ("xml-text", tag) ("xml-list", tag, after)
# ("xml-attr", target, attr) ("jinja-call", name); value: what store.yaml makes it; source: the store.yaml key it
# comes from
TRUENAS_DIR = "deploy/truenas/sanguity/"
TRUENAS_CATALOG = "https://apps.truenas.com/catalog/sanguity_community/"   # (#1758) generate_metadata.py adds the app's catalog page to sources
TRUENAS_TEMPLATE = TRUENAS_DIR + "templates/docker-compose.yaml"   # Jinja: YAML only once TrueNAS renders it
TRUENAS_NOTE = ("jinja-call", "tpl.notes.add_info")   # (#1758) the app's notes, on its page in TrueNAS
FILES = ("deploy/truenas/sanguity/app.yaml", "deploy/truenas/sanguity/item.yaml", "deploy/truenas/sanguity/README.md",
         "deploy/truenas/sanguity/questions.yaml", TRUENAS_TEMPLATE, "deploy/unraid/sanguity.xml",
         "deploy/casaos/Sanguity/docker-compose.yml")
# the TrueNAS questions store.yaml describes, a fixed list (questions.yaml's variables, then the schema's): each with
# the folder (where it's mounted), port role or variable whose words it takes
TRUENAS_PLACES = ((("TZ",), "TZ"), (("network", "web_port"), "web"), (("network", "receiver_port"), "receiver"),
                  (("network", "https_port"), "https"), (("network", "sharing_port"), "sharing"),
                  (("storage", "data"), "/data"),
                  (("storage", "key"), "/run/secrets/sanguity"), (("storage", "backups"), "/backups"),
                  (("storage", "watch"), "/watch"), (("storage", "records"), "/srv/records"), (("storage", "config"), "/config"))
README = "README.md"   # the repo's: its first bold line is the tagline, checked, never written (a person's file)


def url(store, path):
    """A picture's address: where the repository's files are served, and its path there."""
    return store["links"]["files"] + path


def icon(store, s):
    """(the icon store s shows, as a path here; the key in store.yaml it's from): its own, stores.<s>.icon (#1757:
    CasaOS's, an SVG), else icon."""
    own = store["stores"][s].get("icon")
    return (own, f"stores.{s}.icon") if own else (store["icon"], "icon")


def truenas_pictures(store):
    """((icon, its source), (screenshots, their source)) as TrueNAS shows them (#1758): at its catalog's own host,
    stores.truenas.media, named as its apps name them there (icons/icon.png, screenshots/screenshot1.png...: each
    file's own extension, the screenshots in store.yaml's order); without it, where this repository serves them."""
    media = store["stores"]["truenas"].get("media")
    path, src = icon(store, "truenas")
    if not media:
        return ((url(store, path), "links.files and " + src),
                ([url(store, p) for p in store["screenshots"]], "links.files and screenshots"))
    return ((media + "icons/icon" + os.path.splitext(path)[1], "stores.truenas.media and " + src),
            ([media + f"screenshots/screenshot{n}{os.path.splitext(p)[1]}" for n, p in enumerate(store["screenshots"], 1)],
             "stores.truenas.media and screenshots"))


def _kind(key):
    return "folders" if key.startswith("/") else "ports" if key in PORTS else "variables"


def words(store, s, key):
    """(the words, the store.yaml key they come from) for a folder (its mount path), port (its role) or variable (its
    name) in store s: the store's own if it has them, else the shared ones; (None, its kind) if there are none."""
    own = store["stores"][s].get("descriptions") or {}
    if key in own:
        return own[key], f"stores.{s}.descriptions.{key}"
    for kind in WORDS:
        if key in store[kind]:
            return store[kind][key], f"{kind}.{key}"
    return None, _kind(key)


def no_words(file, name, kind, key):
    return f"{file}: {name} has no words in store.yaml (add {kind}: {key})"


def first_steps(store, s):
    """(the first-run note, the key note) in store s's words."""
    own = store["stores"][s]
    return store["first_run"].format(log=own["log"], data=own["data"]), store["key_note"].format(key=own["key"])


def truenas_readme(store):
    """The TrueNAS app's README.md, whole, as short as its catalog asks (#1758): the name, the tagline, the description,
    not medical advice, and a link to the docs; the first steps are the app's notes (truenas_note)."""
    paragraphs = ["# " + store["name"], store["tagline"] + ".", *store["description"], store["not_advice"],
                  f"[Documentation]({store['links']['docs']})"]
    return "\n\n".join(textwrap.fill(p, 116, break_on_hyphens=False, break_long_words=False) for p in paragraphs) + "\n"


def truenas_note(store):
    """(#1758) The words of the TrueNAS app's note (tpl.notes.add_info): the first steps and the key note."""
    fr, kn = first_steps(store, "truenas")
    return fr + " " + kn


def truenas(store, root):
    """(fields, missing words) of the TrueNAS app: app.yaml's and item.yaml's metadata, its README, and the
    descriptions of the questions in TRUENAS_PLACES."""
    links = store["links"]
    (icon, icon_src), (shots, shots_src) = truenas_pictures(store)
    category = [store["stores"]["truenas"]["category"]]
    app, item = TRUENAS_DIR + "app.yaml", TRUENAS_DIR + "item.yaml"
    out = [Field(app, k, ("dump", k), v, src) for k, v, src in (
        ("title", store["name"], "name"), ("description", store["tagline"], "tagline"),
        ("keywords", list(store["keywords"]), "keywords"), ("categories", category, "stores.truenas.category"),
        ("home", links["home"], "links.home"),
        ("sources", sorted({links["home"], TRUENAS_CATALOG}), "links.home, and the app's catalog page"),
        ("changelog_url", links["changelog"], "links.changelog"), ("icon", icon, icon_src),
        ("screenshots", shots, shots_src))]
    out += [Field(item, k, ("dump", k), v, src) for k, v, src in (
        ("categories", category, "stores.truenas.category"), ("icon_url", icon, icon_src),
        ("screenshots", shots, shots_src), ("tags", list(store["keywords"]), "keywords"))]
    out.append(Field(TRUENAS_DIR + "README.md", "the whole file", ("text",), truenas_readme(store),
                     "name, tagline, description, not_advice and links.docs"))
    missing = []
    for place, key in TRUENAS_PLACES:
        name = ".".join(place) + "'s description"
        text, source = words(store, "truenas", key)
        if text is None:
            missing.append(no_words(TRUENAS_DIR + "questions.yaml", name, source, key))
            continue
        path = ["questions", {"variable": place[0]}]
        for p in place[1:]:
            path += ["schema", "attrs", {"variable": p}]
        out.append(Field(TRUENAS_DIR + "questions.yaml", name, ("yaml", path + ["description"], "label"), text, source))
    out.append(Field(TRUENAS_TEMPLATE, "tpl.notes.add_info", TRUENAS_NOTE, truenas_note(store),
                     "first_run, key_note and stores.truenas"))
    return out, missing


UNRAID = "deploy/unraid/sanguity.xml"
# each Port Config's role, by its container port. None for 8443 and 8444 (#2019): stores.unraid.optional_ports says why
UNRAID_PORTS = {"8080": "web", "8081": "receiver"}
# (#1158) the legacy fields, going away, keep their own words: deploy/check.py's LEGACY
UNRAID_OWN_WORDS = {"PUBLIC_ORIGINS", "COOKIE_SECURE"}


def unraid(store, root):
    """(fields, missing words) of the Unraid template: its name, Overview (Unraid's markup: [br]), category, pictures,
    Requires (the first steps, then the optional ports), links, and the Description of every Config but the legacy ones."""
    fr, kn = first_steps(store, "unraid")
    d, links = store["description"], store["links"]
    own = store["stores"]["unraid"]
    pic, pic_src = icon(store, "unraid")
    overview = "[br][br]".join([f"{store['tagline']}. {d[0]}", *d[1:], store["not_advice"], f"{fr} {kn}"])
    support, support_from = (own["support"], "stores.unraid.support") if own.get("support") else (links["support"], "links.support")
    out = [Field(UNRAID, tag, ("xml-text", tag), v, src) for tag, v, src in (
        ("Name", store["name"], "name"),
        ("Overview", overview, "tagline, description, not_advice, first_run, key_note and stores.unraid"),
        ("Category", own["category"], "stores.unraid.category"), ("Icon", url(store, pic), "links.files and " + pic_src))]
    out.append(Field(UNRAID, "Screenshot", ("xml-list", "Screenshot", "Icon"), [url(store, p) for p in store["screenshots"]],
                     "links.files and screenshots"))
    out += [Field(UNRAID, tag, ("xml-text", tag), v, src) for tag, v, src in (
        ("Requires", " ".join([fr, kn, *([own["optional_ports"]] if own.get("optional_ports") else [])]),
         "first_run, key_note and stores.unraid"), ("Support", support, support_from),
        ("Project", links["home"], "links.home"), ("Changes", "[b]See the changelog:[/b] " + links["changelog"], "links.changelog"))]
    missing = []
    if _unreadable(root, UNRAID):
        return out, missing   # check says why
    seen = set()
    for c in ET.fromstring(_read(root, UNRAID).encode()).findall("Config"):
        t = c.get("Target")
        if t is None or t in UNRAID_OWN_WORDS or t in seen:
            continue   # (a Config there twice: check names it)
        seen.add(t)
        name = f"Config {t}'s Description"
        key = UNRAID_PORTS.get(t) if c.get("Type") == "Port" else t
        if key is None:
            missing.append(f"{UNRAID}: {name} has no words in store.yaml (add ports: a role for port {t}, and the role in "
                           "deploy/stores.py's UNRAID_PORTS)")
            continue
        text, source = words(store, "unraid", key)
        if text is None:
            missing.append(no_words(UNRAID, name, source, key))
            continue
        out.append(Field(UNRAID, name, ("xml-attr", t, "Description"), text, source))
    return out, missing


CASAOS = "deploy/casaos/Sanguity/docker-compose.yml"
# each published port's role, by its service and container port (the web and receiver containers both listen on 8080)
CASAOS_PORTS = {("web", "8080"): "web", ("receiver", "8080"): "receiver", ("app", "8443"): "https", ("app", "8444"): "sharing"}


# what a compose service has, read here rather than from deploy/check.py, so that stores.py runs from a copied tree;
# each once, in its first place, as check.py counts them (a port published on IPv4 and IPv6 is one container port)
def _env_names(svc):
    env = svc.get("environment") or {}
    return list(dict.fromkeys(str(e).split("=", 1)[0] for e in env) if isinstance(env, list) else (str(k) for k in env))


def _container_ports(svc):
    return list(dict.fromkeys(str(p.get("target")) if isinstance(p, dict) else str(p).split(":")[-1].split("/")[0]
                              for p in svc.get("ports") or []))


def _volume_target(v):
    """The target of a volume written "source:target[:ro|rw]", or None: a scan whose time grows with the length alone.
    The source ends at the first ":" outside ${…}, and a "$" in it starts ${…} or $NAME."""
    i = 0
    while i < len(v) and v[i] != ":":
        after = v[i + 1:i + 2]
        if v[i] != "$":
            i += 1
        elif after == "{":
            i = v.find("}", i + 2) + 1
            if not i:
                return None
        elif after.isalnum() or after == "_":
            i += 2
        else:
            return None
    if not i or i == len(v):
        return None
    target, colon, mode = v[i + 1:].partition(":")
    return target if target and (not colon or mode in ("ro", "rw")) else None


def _targets(svc):
    out = []
    for v in svc.get("volumes") or []:
        if isinstance(v, dict):
            out.append(str(v.get("target")))
            continue
        target = _volume_target(str(v))
        out.append(str(v) if target is None else target)
    return out


def casaos(store, root):
    """(fields, missing words) of the CasaOS app: x-casaos's words, links and pictures, and each service's own x-casaos,
    describing every variable, port and folder it has (a service with one that has no words is left as it is)."""
    fr, kn = first_steps(store, "casaos")
    links, own = store["links"], store["stores"]["casaos"]
    pic, pic_src = icon(store, "casaos")
    support, support_from = (own["support"], "stores.casaos.support") if own.get("support") else (links["support"], "links.support")
    out = [Field(CASAOS, name, ("yaml", name.split("."), None), v, src) for name, v, src in (
        ("x-casaos.title.en_US", store["name"], "name"),
        ("x-casaos.tagline.en_US", store["tagline"], "tagline"),
        ("x-casaos.description.en_US", "\n\n".join([*store["description"], store["not_advice"]]) + "\n", "description and not_advice"),
        ("x-casaos.tips.before_install.en_US", fr + "\n\n" + kn + "\n", "first_run, key_note and stores.casaos"),
        ("x-casaos.category", own["category"], "stores.casaos.category"),
        ("x-casaos.author", store["developer"], "developer"), ("x-casaos.developer", store["developer"], "developer"),
        ("x-casaos.website", links["home"], "links.home"), ("x-casaos.repo", links["home"], "links.home"),
        ("x-casaos.support", support, support_from), ("x-casaos.docs", links["docs"], "links.docs"),
        ("x-casaos.icon", url(store, pic), "links.files and " + pic_src),
        ("x-casaos.thumbnail", url(store, store["thumbnail"]), "links.files and thumbnail"),
        ("x-casaos.screenshot_link", [url(store, p) for p in store["screenshots"]], "links.files and screenshots"),
        ("x-casaos.release_notes.en_US", "See " + links["changelog"], "links.changelog"))]
    missing = []
    if _unreadable(root, CASAOS):
        return out, missing   # check says why
    services = (yaml.safe_load(_read(root, CASAOS)) or {}).get("services")
    for name, svc in (services or {}).items() if isinstance(services, dict) else ():
        if not isinstance(svc, dict):
            continue
        field, said, gaps = f"services.{name}.x-casaos", {"envs": [], "ports": [], "volumes": []}, []
        for kind, items in (("envs", _env_names(svc)), ("ports", _container_ports(svc)), ("volumes", _targets(svc))):
            for item in items:
                key = CASAOS_PORTS.get((name, item)) if kind == "ports" else item
                if key is None:
                    gaps.append(f"{CASAOS}: {field} has no words in store.yaml (add ports: a role for {name}'s port {item}, "
                                "and the role in deploy/stores.py's CASAOS_PORTS)")
                    continue
                text, source = words(store, "casaos", key)
                if text is None:
                    gaps.append(no_words(CASAOS, field, source, key))
                    continue
                said[kind].append({"container": item, "description": {"en_US": text}})
        if gaps:
            missing += gaps
            continue
        out.append(Field(CASAOS, field, ("yaml", ["services", name, "x-casaos"], None), {k: v for k, v in said.items() if v},
                         "words for its variables, ports and folders"))
    return out, missing


def collect(store, root=ROOT):
    """(every field store.yaml gives, in FILES' order; what has no words in store.yaml, each as a problem)."""
    out, missing = [], []
    for part in (truenas, unraid, casaos):
        f, m = part(store, root)
        out += f
        missing += m
    return out, missing


def fields(store, root=ROOT):
    """Every field store.yaml gives the stores' files (Field), in FILES' order."""
    return collect(store, root)[0]


def parse(text, where):
    """A file's text parsed as get reads it at where: YAML loaded, XML's element tree, a README as it is."""
    if where[0] in ("dump", "yaml"):
        return yaml.safe_load(text)
    return ET.fromstring(text.encode()) if where[0].startswith("xml-") else text


def get(text, where, doc=None):
    """The value at where in a file's text, as parsed (a README as it is); doc: the text already parsed (parse)."""
    doc = parse(text, where) if doc is None else doc
    if where[0] == "dump":
        return doc.get(where[1]) if isinstance(doc, dict) else None
    if where[0] == "yaml":
        return yaml_get(doc, where[1])
    if where[0] == "text":
        return text
    if where[0] == "jinja-call":
        return jinja_get(text, where)
    return xml_get(text, where, doc)


def repeated(text, where, doc=None):
    """For an element or Config set in place that's there more than once, the problem saying so; else None (writing
    doesn't choose between the copies)."""
    if where[0] == "jinja-call":
        n = len(jinja_calls(text, where[1]))
        return f"{where[1]} is there {n} times (keep one)" if n > 1 else None
    if where[0] not in ("xml-text", "xml-attr"):
        return None
    what, n = xml_copies(parse(text, where) if doc is None else doc, where)
    return f"{what} is there {n} times (keep one)" if n > 1 else None


def put(text, where, value):
    """A file's text with the value at where set: app.yaml and item.yaml loaded and dumped whole, as TrueNAS's
    generate_metadata.py writes them (its common.py write_yaml: the file's own key order, lines folded at 80, so its
    check finds nothing to change), a README written whole, the rest set in place."""
    if where[0] == "dump":
        doc = yaml.safe_load(text)
        if not isinstance(doc, dict):
            raise ValueError("it isn't a mapping")
        doc[where[1]] = value
        return yaml.safe_dump(doc, default_flow_style=False, sort_keys=False)
    if where[0] == "yaml":
        return yaml_put(text, where[1], value, where[2])
    if where[0] == "text":
        return value
    if where[0] == "jinja-call":
        return jinja_put(text, where, value)
    return xml_put(text, where, value)


def _path(root, file):
    return os.path.join(root, *file.split("/"))


def _read(root, file):
    with open(_path(root, file), encoding="utf-8", newline="") as f:
        return f.read()


def _why(e):
    """A YAML or XML parse error in one line, with where it is."""
    mark = getattr(e, "problem_mark", None)
    if mark is not None:
        return f"{getattr(e, 'problem', None) or type(e).__name__}, line {mark.line + 1}"
    return " ".join(str(e).split()) or type(e).__name__


def _repeated_keys(node, path=""):
    """Each key a YAML mapping in node has more than once, as "<path> is there <n> times (keep one)": a reader keeps the
    last, and a splice would set the first."""
    out = []
    if isinstance(node, yaml.MappingNode):
        keys = [k.value for k, _ in node.value if isinstance(k, yaml.ScalarNode)]
        for k, n in collections.Counter(keys).items():
            if n > 1:
                out.append(f"{path + '.' if path else ''}{k} is there {n} times (keep one)")
        for k, v in node.value:
            out += _repeated_keys(v, f"{path + '.' if path else ''}{k.value if isinstance(k, yaml.ScalarNode) else '?'}")
    elif isinstance(node, yaml.SequenceNode):
        for i, item in enumerate(node.value):
            out += _repeated_keys(item, f"{path}[{i}]")
    return out


def _unreadable(root, file):
    """Why a store's file can't be read and set (it isn't there, doesn't parse, or gives a YAML key twice), or None."""
    try:
        text = _read(root, file)
        if file.endswith(".xml"):
            ET.fromstring(text.encode())
        elif file.endswith((".yaml", ".yml")) and file != TRUENAS_TEMPLATE:   # (that one is Jinja)
            twice = _repeated_keys(yaml.compose(text))
            if twice:
                return f"{file}: " + "; ".join(twice)
    except OSError as e:
        return f"{file} can't be read: {e.strerror}"
    except (yaml.YAMLError, ET.ParseError) as e:
        return f"{file} doesn't parse: {_why(e)}"
    return None


def _store(root):
    """(store.yaml, its problems)."""
    try:
        store = load(root)
    except OSError as e:
        return None, [f"{STORE} can't be read: {e.strerror}"]
    except yaml.YAMLError as e:
        return None, [f"{STORE} doesn't parse: {_why(e)}"]
    return store, problems(store, root)


def differs(f):
    return f"{f.file}: {f.name} isn't store.yaml's {f.source} (run python3 deploy/stores.py)"


def check(root=ROOT):
    """What isn't as store.yaml says, each a line naming the file and the field: store.yaml's own problems first (and
    only those, if it has any); then what has no words in it; then each field whose value differs (parsed: a YAML
    file's value, an XML element's or attribute's; the TrueNAS README as exact text), or whose Unraid element or
    Config is there more than once; then README.md's tagline."""
    store, out = _store(root)
    if out:
        return out
    fs, out = collect(store, root)
    texts, docs, unreadable = {}, {}, set()
    for f in fs:
        if f.file not in texts and f.file not in unreadable:
            why = _unreadable(root, f.file)
            if why:
                unreadable.add(f.file)
                out.append(why)
            else:
                texts[f.file] = _read(root, f.file)
        if f.file in unreadable:
            continue
        kind = "yaml" if f.where[0] in ("dump", "yaml") else "xml" if f.where[0].startswith("xml-") else f.where[0]
        parsed = (f.file, kind)   # each file parsed once
        if parsed not in docs:
            docs[parsed] = parse(texts[f.file], f.where)
        twice = repeated(texts[f.file], f.where, docs[parsed])
        if twice:
            out.append(f"{f.file}: {twice}")
        elif get(texts[f.file], f.where, docs[parsed]) != f.value:
            out.append(differs(f))
    try:
        readme = _read(root, README)
    except OSError:
        readme = ""
    first = re.search(r"^\*\*(.+)\*\*$", readme, re.M)
    if not first or first.group(1) != store["tagline"] + ".":
        out.append(f"{README}: its first bold line isn't store.yaml's tagline (change one to match the other)")
    return out


def write(root=ROOT):
    """(the files written, what's still wrong): every field put in its file, each time, so each is in stores.py's own
    form, and only the files whose bytes changed written. Writes nothing while store.yaml has a problem. Then reads
    them back (check): a field still not as store.yaml says is a bug in stores.py, and raises RuntimeError."""
    store, bad = _store(root)
    if bad:
        return [], bad
    fs, _ = collect(store, root)
    changed, refused = [], []
    for file in FILES:
        mine = [f for f in fs if f.file == file]
        if not mine or _unreadable(root, file):
            continue   # check says why
        old = text = _read(root, file)
        for f in mine:
            if repeated(old, f.where):
                continue   # check names it
            try:
                text = put(text, f.where, f.value)
            except ValueError as e:
                refused.append(f)
                bad.append(f"{f.file}: {f.name} can't be written: {e}")
        if text != old:
            with open(_path(root, file), "w", encoding="utf-8", newline="") as out:
                out.write(text)
            changed.append(file)
    left = check(root)
    for f in fs:
        if f not in refused and differs(f) in left:
            raise RuntimeError(f"stores.py wrote {f.file}: {f.name} but reads back something else")
    return changed, bad + left


# ---------------------------------------------------------------- the stores' files for a release (#1757)
IMAGE = "ghcr.io/sanguity/sanguity"   # the image every template runs (release.yml's IMAGE)
RELEASE = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")   # a release's version: stores take releases only, no prerelease
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")   # an image index's digest, as docker/build-push-action reports it
TRUENAS_TAG = ["images", "image", "tag"]   # ix_values.yaml: the app image's tag, which the catalog pins by digest
# where the CasaOS AppStore serves an app's pictures: its own Apps/<Name>/ folder, through jsDelivr
CASAOS_CDN = "https://cdn.jsdelivr.net/gh/IceWhaleTech/CasaOS-AppStore@main/Apps/Sanguity/"
UNRAID_PROFILE = "The Unraid template for {name}. {tagline}. Support: {support}"   # CA's <Profile>, which it requires
UNRAID_FORUM = "https://forums.unraid.net/"   # a support thread there is also CA's <Forum>


def yaml_quote(text, path, value):
    """text with the one-line value at path set to value in double quotes, as TrueNAS's catalog writes an image tag,
    every other byte as it was; ValueError, naming it, if it isn't there or value has a " or \\ or anything but printable ASCII."""
    if re.search(r'["\\]|[^\x20-\x7e]', value):
        raise ValueError(f"{value!r} can't go in double quotes as it is")
    node = yaml.compose(text)
    for i, step in enumerate(path):
        _, node = _find(node, step, path[:i + 1])
        if node is None:
            raise ValueError(f"{'.'.join(map(_say, path[:i + 1]))} isn't there")
    if not isinstance(node, yaml.ScalarNode) or node.style in ("|", ">"):
        raise ValueError(f"{'.'.join(map(_say, path))} isn't a value on one line")
    return text[:node.start_mark.index] + '"' + value + '"' + text[node.end_mark.index:]


def casaos_pictures(store):
    """[(its x-casaos key, the picture's path here, its name in the AppStore's Apps/Sanguity/)]: the icon, the
    thumbnail and the screenshots, named as its apps name them (icon, thumbnail, screenshot-1...: each file's own
    extension, the screenshots in store.yaml's order)."""
    ext, pic = (lambda p: os.path.splitext(p)[1]), icon(store, "casaos")[0]
    return [(["x-casaos", "icon"], pic, "icon" + ext(pic)),
            (["x-casaos", "thumbnail"], store["thumbnail"], "thumbnail" + ext(store["thumbnail"])),
            *((["x-casaos", "screenshot_link"], p, f"screenshot-{n}{ext(p)}") for n, p in enumerate(store["screenshots"], 1))]


def unraid_profile(store):
    """Community Applications' ca_profile.xml for a repository of Sanguity's Unraid template: the <Profile> it
    requires, its icon and web page, and <Forum> once stores.unraid.support is a thread on Unraid's forums."""
    links = store["links"]
    support = store["stores"]["unraid"].get("support") or links["support"]
    lines = ['<?xml version="1.0"?>', "<CommunityApplications>",
             f"  <Profile>{escape(UNRAID_PROFILE.format(name=store['name'], tagline=store['tagline'], support=support))}</Profile>",
             f"  <Icon>{escape(url(store, icon(store, 'unraid')[0]))}</Icon>", f"  <WebPage>{escape(links['home'])}</WebPage>"]
    if support.startswith(UNRAID_FORUM):
        lines.append(f"  <Forum>{escape(support)}</Forum>")
    return "\n".join(lines + ["</CommunityApplications>"]) + "\n"


def named(root, version):
    """Where the templates don't name the release, version, each a line naming the file and the field: the TrueNAS
    app's image tag and app_version, the CasaOS app's version and its services' images (deploy/check.py --version
    checks the same at the tag)."""
    why = _unreadable(root, TRUENAS_DIR + "ix_values.yaml")
    if why:
        return [why]
    ixv = yaml.safe_load(_read(root, TRUENAS_DIR + "ix_values.yaml"))
    app = yaml.safe_load(_read(root, TRUENAS_DIR + "app.yaml"))
    casa = yaml.safe_load(_read(root, CASAOS))
    said = [(TRUENAS_DIR + "ix_values.yaml", "images.image.tag", yaml_get(ixv, TRUENAS_TAG), version),
            (TRUENAS_DIR + "app.yaml", "app_version", app.get("app_version"), version),
            (CASAOS, "x-casaos.version", yaml_get(casa, ["x-casaos", "version"]), version),
            *((CASAOS, f"services.{n}.image", s.get("image"), f"{IMAGE}:{version}") for n, s in casa["services"].items())]
    return [f"{file}: {field} is {got}, not {want} (the templates name the release first: release.yml's header)"
            for file, field, got, want in said if str(got) != want]


def _tar(folder, path):
    """folder as a .tar.gz at path, under its own name: sorted (tarfile.add's order), owned by root, files 0644 and
    folders 0755."""
    def norm(t):
        t.uid = t.gid = 0
        t.mtime = 0   # no clock in the tarball
        t.uname = t.gname = "root"
        t.mode = 0o755 if t.isdir() else 0o644
        return t
    with tarfile.open(path, "w:gz") as tar:
        tar.add(folder, arcname=os.path.basename(folder), filter=norm)


def _put_file(path, text):
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def bundle(version, digest, out, root=ROOT):
    """(#1757) The stores' files for release version, ready to copy, in out/store-files-<version>/ (truenas/sanguity/,
    unraid/, casaos/Sanguity/, image-digest.txt), that folder as out/store-files-<version>.tar.gz, and
    out/image-digest.txt beside it: (the two files to attach, what's wrong). Writes nothing, not even out, while
    anything is wrong: a version or digest that isn't a release's, a tree stores.py --check doesn't pass, templates
    naming another version, those files there already, or no LICENSE. Nothing is sent anywhere: release.yml's stores
    job attaches the two files to the release."""
    bad = []
    release = bool(RELEASE.fullmatch(str(version)))
    if not release:
        bad.append(f"{version} isn't a release's version, X.Y.Z (stores take releases only, no prerelease)")
    if not DIGEST.fullmatch(str(digest)):
        bad.append(f"{digest} isn't an image digest (sha256: and 64 lowercase hex digits)")
    wrong = check(root)
    bad += wrong
    if release and not wrong:
        bad += named(root, version)
    name = f"store-files-{version}"
    folder, tgz, said = (os.path.join(out, n) for n in (name, name + ".tar.gz", "image-digest.txt"))
    bad += [f"{p} is there already (remove it, or give another --out)" for p in (folder, tgz, said) if os.path.lexists(p)]
    if not os.path.isfile(os.path.join(root, "LICENSE")):
        bad.append("LICENSE isn't there (the Unraid templates' repository needs it)")
    if bad:
        return [], bad
    store = load(root)
    # TrueNAS: the app as it is here, its image pinned by digest as the catalog's apps pin theirs
    t = os.path.join(folder, "truenas", "sanguity")
    shutil.copytree(_path(root, TRUENAS_DIR), t, ignore=shutil.ignore_patterns("__pycache__"))
    ixv = os.path.join(t, "ix_values.yaml")
    with open(ixv, encoding="utf-8", newline="") as f:
        _put_file(ixv, yaml_quote(f.read(), TRUENAS_TAG, f"{version}@{digest}"))
    # Unraid: a templates repository's layout, which Community Applications reads (the template stays on latest:
    # Unraid compares the digest itself)
    u = os.path.join(folder, "unraid")
    os.makedirs(os.path.join(u, "templates"))
    shutil.copyfile(_path(root, UNRAID), os.path.join(u, "templates", "sanguity.xml"))
    shutil.copyfile(os.path.join(root, "LICENSE"), os.path.join(u, "LICENSE"))
    _put_file(os.path.join(u, "ca_profile.xml"), unraid_profile(store))
    # CasaOS: the app with its pictures beside it, linked where the AppStore serves them; its images stay on the
    # version's tag, as its build pins each architecture's digest itself
    c = os.path.join(folder, "casaos", "Sanguity")
    os.makedirs(c)
    pics = casaos_pictures(store)
    text = _read(root, CASAOS)
    for key in (["x-casaos", "icon"], ["x-casaos", "thumbnail"]):
        text = put(text, ("yaml", key, None), next(CASAOS_CDN + n for k, _, n in pics if k == key))
    text = put(text, ("yaml", ["x-casaos", "screenshot_link"], None),
               [CASAOS_CDN + n for k, _, n in pics if k == ["x-casaos", "screenshot_link"]])
    _put_file(os.path.join(c, "docker-compose.yml"), text)
    for _, path, n in pics:
        shutil.copyfile(_path(root, path), os.path.join(c, n))
    line = f"{IMAGE}:{version}@{digest}\n"
    _put_file(os.path.join(folder, "image-digest.txt"), line)
    _put_file(said, line)
    _tar(folder, tgz)
    return [tgz, said], []


def bundle_main(argv):
    ap = argparse.ArgumentParser(prog="stores.py bundle", description="(#1757) the stores' files for a release, ready to copy")
    ap.add_argument("--version", required=True, help="the release, X.Y.Z, which the templates name")
    ap.add_argument("--digest", required=True, help="the app image's index digest, sha256:... (release.yml's image job)")
    ap.add_argument("--out", required=True, help="the folder to write them into")
    a = ap.parse_args(argv)
    written, bad = bundle(a.version, a.digest, a.out)
    for p in written:
        print("wrote", p)
    for p in bad:
        print("FAIL  ", p)
    print(f"no store files written, {len(bad)} wrong" if bad else
          f"store files for {a.version}: the TrueNAS app's image is {IMAGE}:{a.version}@{a.digest}")
    sys.exit(1 if bad else 0)


def unraid_run(path, image=None, name=None, values=None):
    """(#1757) The arguments of the docker command Unraid makes of the template at path (its webgui's
    dynamix.docker.manager Helpers.php, xmlToCommand, which creates and then starts it: one docker run here): every
    Config a -v, -p or -e, in order, then ExtraParams word for word. image, name and values ({a Config's Target: its
    value}) are what a person changes on its form. As there, a folder left empty isn't mounted, while a port left empty
    is still passed (":8443/tcp"), which Docker publishes on a free port of its own choosing."""
    root = ET.parse(path).getroot()
    def said(tag):
        return (root.findtext(tag) or "").strip()
    extra, values, name = said("ExtraParams"), dict(values or {}), name or said("Name")
    if re.search(r"[^A-Za-z0-9 =:/._-]", extra):   # Unraid hands it to a shell; nothing here needs one
        raise ValueError(f"ExtraParams has more than plain words: {extra}")
    args = ["run", "-d", f"--name={name}", f"--net={said('Network')}", "--pids-limit", "2048", "-e", "HOST_OS=Unraid",
            "-e", f"HOST_CONTAINERNAME={name}", "-l", "net.unraid.docker.managed=dockerman"]
    for c in root.findall("Config"):
        kind, target = c.get("Type"), c.get("Target")
        value = values.pop(target) if target in values else (c.text or c.get("Default") or "")
        if kind == "Path":
            args += ["-v", f"{value}:{target}:{c.get('Mode')}"] if value.strip() else []
        elif kind == "Port":
            args += ["-p", f"{value}:{target}/{c.get('Mode')}"]
        elif kind == "Variable":
            args += ["-e", f"{target}={value}"]
        else:
            raise ValueError(f"Config {c.get('Name')} is a {kind}, which this doesn't write")
    if values:
        raise ValueError("no Config has the Target " + ", ".join(sorted(values)))
    return [*args, *extra.split(), "--", image or said("Repository"), *said("PostArgs").split()]


def unraid_run_main(argv):
    ap = argparse.ArgumentParser(prog="stores.py unraid-run", description="(#1757) the docker command Unraid makes of the template, NUL-separated")
    ap.add_argument("--template", default=_path(ROOT, UNRAID))
    ap.add_argument("--image", help="another image than the template's")
    ap.add_argument("--name", help="another container name than the template's")
    ap.add_argument("--set", action="append", default=[], metavar="TARGET=VALUE", help="a field's value, by its Target")
    a = ap.parse_args(argv)
    if any("=" not in s for s in a.set):
        ap.error("--set takes TARGET=VALUE")
    try:
        args = unraid_run(a.template, a.image, a.name, dict(s.split("=", 1) for s in a.set))
    except ValueError as e:
        sys.exit(f"FAIL   {e}")
    sys.stdout.write("".join(x + "\0" for x in args))


def main():
    if sys.argv[1:2] == ["bundle"]:
        return bundle_main(sys.argv[2:])
    if sys.argv[1:2] == ["unraid-run"]:
        return unraid_run_main(sys.argv[2:])
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true",
                    help="change nothing; fail, naming the file and the field, where one isn't what store.yaml says")
    a = ap.parse_args()
    if a.check:
        bad = check()
    else:
        changed, bad = write()
        for file in changed:
            print("wrote", file)
    for p in bad:
        print("FAIL  ", p)
    store, wrong = _store(ROOT)
    n = 0 if wrong else len(fields(store))
    print(f"{n} fields from {STORE}, {len(bad)} not as it says")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
