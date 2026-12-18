#!/usr/bin/env python3
"""The words, links and pictures every app store shows for Sanguity, from one file, deploy/store.yaml (#1757).

  python3 deploy/stores.py            write them into each store's files
  python3 deploy/stores.py --check    change nothing; fail, naming the file and the field, where one isn't what
                                      store.yaml says (check.yml's templates job runs this)

The stores' files: the TrueNAS app (deploy/truenas/sanguity/: app.yaml, item.yaml, README.md and questions.yaml's
descriptions), the Unraid template (deploy/unraid/sanguity.xml) and the CasaOS app (deploy/casaos/Sanguity/
docker-compose.yml: x-casaos, and each service's own). Only the fields store.yaml gives are written; every other byte
of a file stays as it was (questions.yaml, the CasaOS file and the Unraid template are set in place, comments and
layout kept). The services themselves (images, ports, folders, users, commands) stay written by hand in each template,
and deploy/check.py compares them with compose.release.yaml.

Reads and writes files in this repository only: nothing is sent anywhere, no store is contacted. Needs PyYAML.
"""
import argparse, collections, os, re, string, sys, textwrap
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
STORE_KEYS, STORE_OPTIONAL = ("category", "log", "data", "key"), ("descriptions", "support")
PORTS = ("web", "receiver", "https")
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
                 *((f"stores.{s}.support", stores[s].get("support")) for s in STORES if isinstance(stores.get(s), dict))]:
        if isinstance(v, str) and v and not re.fullmatch(r"https://[!-~]+", v):
            out.append(f"{STORE}: {k} isn't an https:// link")
    if isinstance(links.get("files"), str) and links["files"].startswith("https://") and not links["files"].endswith("/"):
        out.append(f"{STORE}: links.files isn't a folder's address: the pictures' paths follow it, so it ends with /")
    for k, want in PLACEHOLDERS.items():
        if isinstance(store.get(k), str) and _fields_of(store[k]) != want:
            out.append(f"{STORE}: {k} uses exactly " + " and ".join("{" + w + "}" for w in sorted(want, reverse=True)))
    pictures = [("icon", store.get("icon")), ("thumbnail", store.get("thumbnail"))]
    if isinstance(store.get("screenshots"), list):
        pictures += [("screenshots", p) for p in store["screenshots"]]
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


CONFIG_TAG = r"<Config\b(?:[^>\"']|\"[^\"]*\"|'[^']*')*>"   # a Config's start tag (a quoted > doesn't end it)


def xml_put(text, where, value):
    """Unraid's template with one field set in place, every other byte as it was:
    ("xml-text", tag) an element's text; ("xml-list", tag, after) one element per value, each on its own line after
    the after element's; ("xml-attr", target, attr) the attribute of the Config whose Target is target. Raises
    ValueError, naming it, if the element (or the after element, or the Config) isn't there."""
    kind = where[0]
    if kind == "xml-text":
        tag = where[1]
        out, n = re.subn(rf"<{tag}\s*/>|<{tag}>.*?</{tag}>", lambda m: f"<{tag}>{escape(value)}</{tag}>", text, count=1,
                         flags=re.S)
        if not n:
            raise ValueError(f"<{tag}> isn't there")
        return out
    if kind == "xml-list":
        tag, after = where[1], where[2]
        text = re.sub(rf"^[ \t]*(?:<{tag}>.*?</{tag}>|<{tag}\s*/>)[ \t]*\n", "", text, flags=re.M)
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


def xml_get(text, where):
    """The value xml_put sets, read back with ElementTree (None if it isn't there)."""
    root = ET.fromstring(text.encode())
    if where[0] == "xml-text":
        e = root.find(where[1])
        return None if e is None else (e.text or "")
    if where[0] == "xml-list":
        return [e.text or "" for e in root.findall(where[1])]
    c = next((c for c in root.findall("Config") if c.get("Target") == where[1]), None)
    return None if c is None else c.get(where[2])
