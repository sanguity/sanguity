"""difflib: tab-separated, one of two kinds. "ratio", then as JSON a, b and SequenceMatcher(None, a, b).ratio() as its
repr. "close", then as JSON the word, the possibilities, n, the cutoff, and the places in the possibilities of what
get_close_matches gave, in its order (of the same text twice, the earlier place first)."""
import difflib, json, random

CRATE = "pycompat"
RATIOS = 1500
CLOSE = 500

# the header spellings' kind of word, ties among them
WORDS = ["date", "test", "value", "unit", "result", "results", "test name", "testname", "range", "reference range",
         "low", "high", "flag", "lab", "panel", "loinc", "code", "datum", "wert", "einheit", "analyte", "observation",
         "collected", "collection date", "reported", "", "ab", "ba", "abc", "abd", "bcd"]

# autojunk: from 200 characters of b on, a character more than 1% + 1 of it is left out of where a match starts
SHORT, LONG = "ab" * 99 + "c", "ab" * 100   # 199 and 200 characters

FIXED_RATIOS = [("", ""), ("a", ""), ("", "a"), ("abc", "abc"), ("abcd", "bcde"), ("ab", "ba"), ("tide", "diet"),
                ("diet", "tide"), ("\u00fc\U0001f600", "\U0001f600\u00fc"),
                (SHORT, SHORT), ("ab" * 99, SHORT), (LONG, LONG), ("ba" * 60, LONG),
                ("x" + SHORT[1:], SHORT), ("x" + LONG[1:], LONG), ("x" + "a" * 199, "a" * 200), ("a" * 200, "a" * 199), ("abcde" * 45, "abcde" * 45 + "xyz")]


def text(chance, alphabet, sizes):
    return "".join(chance.choice(alphabet) for _ in range(chance.choice(sizes)))


def changed(chance, word):
    out = list(word)
    for _ in range(chance.choice([0, 1, 1, 2, 4])):
        at = chance.randrange(len(out) + 1)
        kind = chance.randrange(3)
        if kind == 0:
            out.insert(at, chance.choice("abdeistu \u00fc"))
        elif out:
            at %= len(out)
            if kind == 1:
                del out[at]
            else:
                out[at] = chance.choice("abdeistu ")
    return "".join(out)


def ratios():
    chance = random.Random("difflib ratio")
    found = list(FIXED_RATIOS)
    while len(found) < RATIOS - 100:
        a = text(chance, "abcd \u00fc", [1, 2, 3, 5, 8, 13, 30])
        found.append((a, changed(chance, a) if chance.randrange(2) else text(chance, "abcd ", [1, 3, 8, 30])))
    while len(found) < RATIOS:   # past 200 characters, some of them common and some rare
        alphabet = "aaaaaabbbbcccdde fghijklmnopqrstuvwxyz0123456789"[:chance.choice([3, 12, 40, 48])]
        a = text(chance, alphabet, [150, 199, 200, 230, 300])
        found.append((a, changed(chance, a) if chance.randrange(2) else text(chance, alphabet, [199, 200, 260])))
    return found


def close():
    chance = random.Random("difflib close")
    found = [("appel", ["ape", "apple", "peach", "puppy"], 3, 0.6), ("ab", ["ba", "ab", "ab", "ac"], 3, 0.5),
             ("abc", ["abd", "abe", "abz", "abf"], 2, 0.6), ("", ["", "a"], 3, 0.0), ("date", [], 3, 0.8)]
    while len(found) < CLOSE:
        word = changed(chance, chance.choice(WORDS))
        possibilities = [chance.choice(WORDS) if chance.randrange(3) else changed(chance, word)
                         for _ in range(chance.choice([1, 3, 8, 20]))]
        found.append((word, possibilities, chance.choice([1, 3, 3, 5]), chance.choice([0.0, 0.4, 0.6, 0.8, 0.85, 1.0])))
    return found


def places(word, possibilities, n, cutoff):
    out = []
    for hit in difflib.get_close_matches(word, possibilities, n=n, cutoff=cutoff):
        out.append(next(i for i, p in enumerate(possibilities) if p == hit and i not in out))
    return out


def lines():
    out = ["\t".join(["ratio"] + [json.dumps(v) for v in (a, b, repr(difflib.SequenceMatcher(None, a, b).ratio()))])
           for a, b in ratios()]
    return out + ["\t".join(["close"] + [json.dumps(v) for v in (*case, places(*case))]) for case in close()]
