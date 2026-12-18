"""Document rules (documents 4, #1402; documents design §5.7): a profile's rules, each "when the text or file name has
[any of these words | all of these words | this phrase] ___, add tags ___, set Kind ___, set From ___", run on the
server in order on each document when it's added and again once its text is read (step, on the OCR thread), and on
every document at once by Apply (apply, with its Undo). What a person set is never changed: each choice a rule makes
is recorded in the catalogue row's "ruled" (run). Matching has no patterns: a document's name and text are made into
words once (lower case, whitespace folded, whole words), each rule a set lookup or a search for its phrase among
them, linear in the text (#1221 item 11). A rule only ever files a document: tags, a Kind, a From; nothing of what a
document says is read for anything else, and none of it is ever logged.
"""
import json, logging, re

from . import doccat, documents

log = logging.getLogger("sanguity.docrules")

MOST, WORDS_MOST, CHARS_MOST, TAGS_MOST, LABEL_MOST, BATCH = 100, 20, 200, 20, 60, 20
MATCHES, PLACES = ("any", "all", "phrase"), ("either", "text", "name")
NO_RULE = "That rule isn't one of this profile's."
KEY_WORDS = "A rule can't make a document a key document: that's set one document at a time, with its legal kind."
NOTHING = "There's nothing to change."
_WORD = re.compile(r"[^\W_]+")   # one fixed class, one pass: no rule's words are ever a pattern


class RuleError(doccat.CatalogError):
    """A rule the profile can't take, said in plain language."""


def tokens(s):
    """The words of s, lower case (casefolded), whole words of letters and digits: whitespace and punctuation between
    them folded away. [] for what isn't text."""
    return _WORD.findall(s.casefold()) if isinstance(s, str) else []


def prepared(name, text):
    """A document's name and text made into words once, for every rule: {place: (its words as a set, " a b c ")}."""
    out = {}
    for place, s in (("name", name), ("text", text)):
        w = tokens(s)
        out[place] = (frozenset(w), " " + " ".join(w) + " ")
    return out


def compiled(body, rid=None, position=0):
    """A rule as run: {"id", "position", "body", "words": its words as tokens}."""
    body = body if isinstance(body, dict) else {}
    return {"id": rid, "position": position, "body": body, "words": tokens(body.get("words"))}


def matches(rule, prep):
    """Whether the rule (compiled's) finds its words in the document (prepared's): any or all of them, each a set
    lookup in the name, the text or either; or its phrase, its words joined, among the document's words joined."""
    words, b = rule["words"], rule["body"]
    field = b.get("field", "either")
    places = ("name", "text") if field == "either" else (field,) if field in PLACES else ()
    if not words or not places:
        return False
    if b.get("match") == "phrase":
        needle = " " + " ".join(words) + " "
        return any(needle in prep[p][1] for p in places)
    hit = lambda w: any(w in prep[p][0] for p in places)   # noqa: E731
    if b.get("match") == "any":
        return any(map(hit, words))
    return b.get("match") == "all" and all(map(hit, words))


def check(change, tag_ids, was=None, named=0):
    """A rule's body: was (a rule's as kept; none, a new one's: any of its words, in either place, on) with change's
    keys (match, field, words, tags, kind, from, on) checked and made; a key given as None or "" (or tags as []) removes
    it. tag_ids: the ids of the profile's tags (a tag is checked only when tags are sent: one deleted since stays in the
    rule, Ruling 3). named: tags the rule adds by name (an export's), counted as tags it has. Words are kept as typed,
    whitespace folded and control and format characters taken out. RuleError, in the words a person reads."""
    if not isinstance(change, dict):
        raise RuleError(NOTHING)
    out = dict(was) if was else {"match": "any", "field": "either", "on": True}
    for k in ("match", "field", "words", "tags", "kind", "from", "on"):
        if k not in change:
            continue
        v = change[k]
        if k == "match":
            if not isinstance(v, str) or v not in MATCHES:
                raise RuleError("A rule looks for any of its words, all of them, or a phrase.")
        elif k == "field":
            if not isinstance(v, str) or v not in PLACES:
                raise RuleError("A rule looks in the text, the file name, or both.")
        elif k == "words":
            v = doccat._folded(v) or ""
            if len(v) > CHARS_MOST:
                raise RuleError(f"A rule's words are at most {CHARS_MOST} characters.")
        elif k == "tags":
            if v is None:
                v = []
            if not isinstance(v, list) or not all(isinstance(t, int) and not isinstance(t, bool) for t in v):
                raise RuleError(doccat.NO_TAG)
            v = list(dict.fromkeys(v))   # no repeats, in the order given
            if len(v) > TAGS_MOST:
                raise RuleError(f"A rule adds at most {TAGS_MOST} tags.")
            if any(t not in tag_ids for t in v):
                raise RuleError(doccat.NO_TAG)
        elif k == "kind":
            if v is None or v == "":
                v = ""
            elif v == "key":
                raise RuleError(KEY_WORDS)
            elif not isinstance(v, str) or v not in documents.KINDS:
                raise RuleError("A document's Kind is one of the list.")
        elif k == "from":
            if v is None:
                v = ""
            v = doccat._folded(v)
            if v is None or len(v) > doccat.FROM_MOST:
                raise RuleError(f"From is at most {doccat.FROM_MOST} characters.")
        elif k == "on":
            if not isinstance(v, bool):
                raise RuleError("On is yes or no.")
        if v in ("", []):
            out.pop(k, None)
        else:
            out[k] = v
    words = set(tokens(out.get("words")))
    if not words:
        raise RuleError("Type at least one word for the rule to look for.")
    if out.get("match") != "phrase" and len(words) > WORDS_MOST:
        raise RuleError(f"A rule looks for at most {WORDS_MOST} words.")
    if not (out.get("tags") or named or out.get("kind") or out.get("from")):
        raise RuleError("A rule adds a tag, or sets a Kind or From.")
    return out


def label(body):
    """What a rule is called where it's named (the card, the drawer's "by the rule"): its words, cut to LABEL_MOST
    characters with "…"."""
    w = (body or {}).get("words") or ""
    return w if len(w) <= LABEL_MOST else w[:LABEL_MOST - 1].rstrip() + "…"
