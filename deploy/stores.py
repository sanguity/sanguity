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
