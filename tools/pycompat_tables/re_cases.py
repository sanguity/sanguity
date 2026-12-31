"""re_cases: patterns, a text for each, and what Python's re makes of them, one a line, tabs between, each a JSON
string: the pattern, the flags as letters of "imsxa", the replacement, the text, then search(), match(), fullmatch(),
finditer(), split() and sub().

A match is each group's span in characters, group 0 first, "start-end" or "-" where the group took no part, commas
between; "no" for no match; finditer()'s matches have ";" between them. split()'s parts are each "length:text", or
"-" for None. Where Python refuses the pattern or the replacement, every result is "!".

First the constructs the server's patterns use, written by hand; then every set of characters that match each other
with re.I; then patterns drawn by a seeded random from the same constructs."""
import _sre, json, random, re, sys, warnings

CRATE = "pycompat"
UNICODE = "15.0.0"
FLAGS = {"i": re.I, "m": re.M, "s": re.S, "x": re.X, "a": re.A}


def span(m):
    return ",".join("-" if a < 0 else f"{a}-{b}" for a, b in m.regs)


def results(pattern, flags, repl, text):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            p = re.compile(pattern, sum(FLAGS[letter] for letter in flags))
        replaced = p.sub(repl, text)
    except (re.error, ValueError, OverflowError, IndexError):   # IndexError: a template naming no group
        return ("!",) * 6
    one = [("no" if m is None else span(m)) for m in (p.search(text), p.match(text), p.fullmatch(text))]
    parts = "".join("-" if part is None else f"{len(part)}:{part}" for part in p.split(text))
    return (*one, ";".join(map(span, p.finditer(text))), parts, replaced)


# the characters Python's text functions were held to that a pattern may treat its own way
AWKWARD = ("aAbBiI\u0130\u0131sS\u017fkK\u212a\u00df\u1e9e\u03a3\u03c3\u03c2\u00b5\u03bc\u0345\u03b9\u1fbe\u00e9\u00c9"
           "_-. 0159\u0663\u0967\uff15\U0001d7d7\u00b2\u2082\u00bd\u2160\u0301\n\n\r\t\x0b\x0c\x1c\x1d\x1e\x1f\x85\xa0"
           "\u1680\u2000\u200a\u200b\u2028\u2029\u202f\u205f\u3000\u180e\u24b6\u24d0\u0295\U0001171e\u0378\u1c89"
           "\U00010400\U00010428\U0010ffff\x00")

# (pattern, flags, texts) or (pattern, flags, texts, replacement)
HAND = (
    # literals, the dot, classes and the escapes in them
    ("abc", "", ["abc", "xabcabc", "ab"]),
    ("a.c", "", ["abc a\nc a\rc a\u2028c"]),
    ("a.c", "s", ["a\nc"]),
    ("(?s:a.c)a.c", "", ["a\ncaxc a\nca\nc"]),
    (r"\.\*\+\?\(\)\[\]\{\}\|\^\$\\\-\ \#\!\"\'\/\<\>\=\,\:\;\&\~\@\%", "", [".*+?()[]{}|^$\\- #!\"'/<>=,:;&~@%"]),
    (r"\n\r\t\f\v\a\x41\u0042\U00010400\0\07\101[\b]", "", ["\n\r\t\x0c\x0b\x07AB\U00010400\x00\x07A\x08"]),
    ("[a-c]+", "", ["xxabcabdxx", ""]),
    ("[^a-c]+", "", ["abcxyzabc\n\U0010ffff"]),
    ("[]a]+[^]a]", "", ["]a]b"]),
    ("[-a]+[a-]+", "", ["-a--aa-"]),
    (r"[\]\\^]+", "", ["a]\\^b"]),
    ("[[&&~~||]+", "", ["a[&~|b"]),
    ("[a&&b]", "", ["a&b"]),
    (r"[^\s\S]", "", ["a \n"]),
    (r"[\s\S]+", "", ["a \n\U0010ffff"]),
    ("[^\\x00-\\U0010fffe]", "", ["a\U0010ffff"]),
    (r"[\x41-\u0043\n]+", "", ["xAB\nCD"]),
    ("a{,2}b{2,}c{3}d{1,2}", "", ["aabbbbcccdd", "bbcccd", "aaabbcccd"]),
    ("a{}b{,}c{x}d{1,2,3}{", "", ["a{}c{x}d{1,2,3}{", "a{}bbc{x}d{1,2,3}{"]),
    ("a{,}", "", ["aaa b"]),
    # the classes by name
    (r"\w+", "", [AWKWARD]), (r"\W+", "", [AWKWARD]), (r"\d+", "", [AWKWARD]), (r"\D+", "", [AWKWARD]),
    (r"\s+", "", [AWKWARD]), (r"\S+", "", [AWKWARD]),
    (r"\w+", "a", [AWKWARD]), (r"\W+", "a", [AWKWARD]), (r"\d+", "a", [AWKWARD]), (r"\D+", "a", [AWKWARD]),
    (r"\s+", "a", [AWKWARD]), (r"\S+", "a", [AWKWARD]),
    (r"[\w.]+@[^\s@]+", "", ["x a\u00b2.b@c\u0301 d\x1c"]),
    (r"(?a:\d+)\s\d+", "", ["12\xa0\u0663 \u0663 12"]),
    (r"[^\W\d_]+", "", [AWKWARD]),
    # where words begin and end
    (r"\b", "", [AWKWARD, "", "ab cd", "a\u0301 \u00b2x_"]), (r"\B", "", [AWKWARD, "", "ab cd", " "]),
    (r"\b", "a", [AWKWARD]), (r"\B", "a", [AWKWARD]),
    (r"\bor\b", "", ["or for or\u00b2 or\u0301 (or)"]),
    (r"\b\w+\b", "", ["\u03b2\u2082-microglobulin, na\u00efve"]),
    # the ends of the text and of lines, before a last line feed too
    ("$", "", ["", "a", "a\n", "a\n\n", "a\r\n", "\n"]), ("a$", "", ["a", "a\n", "a\n\n", "a\r\n", "a\u2028"]),
    (r"a\Z", "", ["a", "a\n"]), ("$", "m", ["a\nb\n", "\n\n", ""]), ("^", "", ["a\nb", ""]),
    ("^", "m", ["a\nb\n", "\n\n", ""]), ("^a|b$", "m", ["a\nab\nb\n", "b\ra"]), (r"\Aa|b\Z", "m", ["a\nab\nb\n"]),
    (r"(?m)^\s*$", "", ["\n \na\n\n"]), (r"^\s*", "", ["  a  "]), (r"\s*$", "", ["a  \n", "  a"]),
    (r"a$\n", "", ["a\n", "a\n\n"]),
    # alternation and groups
    ("a|ab|abc", "", ["abcabc"]), ("abc|ab|a", "", ["abcab"]), ("(a|ab)(c|bcd)(d*)", "", ["abcd"]),
    ("a||b", "", ["ab"]), ("|a", "", ["a", "aa"]), ("(|a)(b|)", "", ["ab"]),
    ("(?:ab)+|(c)d", "", ["ababcdxcd"]), ("(a)|b", "", ["abab"]), ("(a)|(b)|c", "", ["cba"]),
    ("a(b(c)?)d", "", ["abd abcd ad"]), ("((a)b)+", "", ["ababab"]), ("(?:a(b)c)*d", "", ["abcabcd abcabd"]),
    ("(?:(?:a)b|ac)*", "", ["abac", "acab"]), ("(a+)+b", "", ["aaab aaa"]), ("(?:(a)x)+(?:(a)y)?", "", ["axaxay"]),
    ("(?P<year>\\d{4})-(?P<month>\\d\\d)", "", ["on 2024-03-05 and 1999-12"], r"\g<month>/\g<year> \g<0> \1\n\.\\"),
    ("(a)(b)?", "", ["a ab"], r"[\2\1\g<2>\101\0\x]"),
    ("(a)", "", ["a"], r"\01\10"), ("(a)", "", ["a"], r"\2"), ("a", "", ["a"], "\\"), ("a", "", ["b"], r"\q"),
    ("a", "", ["a"], r"\777"), ("a", "", ["a"], r"\g<x>"), ("a", "", ["a"], r"\g<1"), ("(a)", "", ["a"], r"\g<01>$0&"),
    ("(?#a comment)a(?# another )+", "", ["aaa"]),
    # quantifiers, greedy, lazy and possessive
    ("a*", "", ["aaab", "", "b"]), ("a*?", "", ["aaab"]), ("a+?b", "", ["aaab"]), ("a??b", "", ["ab"]),
    ("a*", "", ["baaac"]), ("x*|a", "", ["abxd"]), (r"\s*|x", "", [" x y"]), ("|a|", "", ["aaa"]),
    ("a{2,3}?", "", ["aaaaaaa"]), ("(?:ab){2,3}", "", ["abababababab"]),
    ("a*+a", "", ["aaa"]), (r"\d++\.", "", ["12. 3"]), ("a?+a", "", ["a", "aa"]), ("a{1,3}+a", "", ["aaa", "aaaa"]),
    (r"\s*+x", "", ["  x"]), ('"[^"\\\\]*+(?:\\\\.[^"\\\\]*+)*+"?|[^"]++', "", ['a "b\\"c" d "e', '"\\']),
    ("(?:ab|a)*+c", "", ["ababac abc aac"]), ("(?:a|ab)++c", "", ["abac aac"]), ("(?:ab?){2,3}+b", "", ["ababab abab"]),
    ("(?:a+b)?+a", "", ["aaba a"]),
    ("(?>a|ab)c", "", ["abc ac"]), ("(?>a*)a", "", ["aaa"]), ("(?>(a)b|a)c", "", ["abc ac"]),
    ("x(?>[0-9]+)(.*)", "", ["x12ab"]),
    # looking ahead and behind
    ("a(?=b)", "", ["ab ac ab"]), ("a(?!b)", "", ["ab ac a"]), ("(?=(a+))a*b", "", ["baaabac"]),
    ("(?!(a)c)a.", "", ["ab ac"]), (r"\d(?!\d*-[a-z])", "", ["12-a 34- 5"]),
    ("(?<=a)b", "", ["ab cb b"]), ("(?<!a)b", "", ["ab cb b"]), ("(?<=ab|cd)e", "", ["abe cde ade"]),
    ("(?<![a-z]{2})\\d", "", ["ab1 a2 3"]), (r"(?<=\A.)b", "", ["ab\nab", "b", "xbxb"]), ("(?<=^a)b", "m", ["ab\nab"]),
    (r"(?<![\w.,])1", "", ["1 a1 .1 ,1 \u00b21 \u03011"]), ("(?<=\U00010400)a", "", ["\U00010400a a"]),
    ("(?=a)", "", ["aaa"]), ("(?<=a)", "", ["aaa"]), ("(?<=a)|b", "", ["abab"]),
    # one group again
    (r"(\d\d)([-/.])(\d\d)\2(\d\d)", "a", ["12-03-24 12-03/24 01.02.03"]), (r"(?P<q>[\"'])x(?P=q)", "", ["'x' \"x' \"x\""]),
    (r"([\"'])data:[a-z]+\1", "i", ["'DATA:ab' \"data:x'"]), ("(a)\\1", "", ["aaaaa"]), ("(a|b)x\\1", "", ["axa bxb axb"]),
    ("(?:(a|b)\\1)+", "", ["aabbab"]), ("(a+)\\1", "", ["aaaaa"]),
    # flags
    ("abc", "i", ["ABC aBc"]), ("(?i)abc", "", ["ABC"]), ("(?i)(?s)a.", "", ["A\n"]), ("a(?i:bc)d", "", ["aBCd abcD"]),
    ("(?i:a(?-i:b)c)", "", ["AbC aBc"]), ("[a-z]+", "i", ["aZ\u0130\u0131\u017f\u212a\u00e9"]),
    ("[a-z]+", "ia", ["aZ\u0130\u0131\u017f\u212a\u00e9"]), ("[^a-z]+", "i", ["aZ\u0130\u0131\u017f\u212a1"]),
    ("\u0130|\u0131|i|I", "i", ["\u0130\u0131iI"]), ("\u00e9", "i", ["\u00e9\u00c9e"]), ("\u00e9", "ia", ["\u00e9\u00c9"]),
    ("(?a)\\w+", "i", ["aB\u00e9"]), (r"[\W\d]+", "i", ["\u0345\u03b9\u2126\u24b6a1 "]), (r"[a\W]+", "i", ["A\u0345\u03b9!"]),
    ("\U00010400", "i", ["\U00010400\U00010428"]), ("[\U00010400a]+", "i", ["\U00010400\U00010428A"]),
    ("a|\U00010428", "i", ["\U00010400\U00010428A"]), ("[^\U00010428b]+", "i", ["\U00010400\U00010428Bc"]),
    ("a  b # c\n  [ #]+ \\ \\#  d {2}", "x", ["ab  ## #dd", "a  b"]), ("(?x) a b * c {1, 2} ", "", ["abbc{1,2}"]),
    ("(?x:a b)c d", "", ["abc d"]),
    # a backslash and what follows it are one in a comment too
    ("a # \\\n b\n c", "x", ["ac", "abc"]), ("a(?#\\)b)c", "", ["ac", "abc"]), ("a #\\", "x", ["a"]), ("a(?#\n)b # no", "", ["ab # no"]),
    # what Python refuses
    ("(", "", [""]), (")", "", [""]), ("[", "", [""]), ("[]", "", [""]), ("a**", "", [""]), ("*a", "", [""]),
    ("a|+b", "", [""]), (r"\b+", "", [""]), ("^*", "", [""]), ("a{2,1}", "", [""]), (r"\q", "", [""]), ("\\", "", [""]),
    (r"[\q]", "", [""]), (r"[\A]", "", [""]), (r"[a-\d]", "", [""]), ("[z-a]", "", [""]), (r"\x4", "", [""]),
    (r"\u123", "", [""]), (r"\U00110000", "", [""]), (r"\777", "", [""]), (r"\1", "", [""]), (r"(a\1)", "", [""]),
    (r"(a)\2", "", [""]), ("(?<=a+)b", "", [""]), ("(?<=a|bc)d", "", [""]), ("(?P<1>a)", "", [""]),
    ("(?P<a>x)(?P<a>y)", "", [""]), ("(?P=a)", "", [""]), ("(?z)", "", [""]), ("a(?i)", "", [""]), ("(?-i)a", "", [""]),
    ("(?au)a", "", [""]), ("(?u)a", "a", [""]), ("(?L)a", "", [""]), ("(?i-i:a)", "", [""]), ("(?P>a)", "", [""]),
    ("(?|a)", "", [""]), ("(?#", "", [""]), ("a{4294967296}", "", [""]), (r"\Z*", "", [""]), ("(?<a>x)", "", [""]),
)

ALL_CASED = "".join(c for c in map(chr, range(sys.maxunicode + 1)) if _sre.unicode_iscased(ord(c)))

# each against every cased character, so that re.I matches nothing Python doesn't
AGAINST_ALL = (("[a-z]", "i"), ("[^a-z]", "i"), ("[a-z]", "ia"), ("i", "i"), ("[^k]", "i"), ("\u017f", "i"),
               ("[\u03b1-\u03c9\u00b5]", "i"), ("[\\x00-\\uffff]", "i"))


def case_sets():
    """Every set of characters re.I takes for one another, by what re does"""
    found = {}
    for c in ALL_CASED:
        same = "".join(re.findall(re.escape(c), ALL_CASED, re.I))
        if len(same) > 1:
            found.setdefault(same, None)
    return list(found)


def escaped(c):
    return "\\U%08x" % ord(c)


ALPHABET = "aaabbbAB12 _-.\n\u00b2\u0301i\u0130\u0131s\u017fk\u212a\xa0\x1c\u0663\u03a3\u03c3\u03c2"
ATOMS = ("a", "a", "b", "b", "1", " ", "-", "\\.", ".", "\\w", "\\W", "\\d", "\\D", "\\s", "\\S", "[ab]", "[^a]",
         "[a-z]", "[^\\w\\s]", "[\\d_]", "i", "s", "k", "\u03c3", "\\n", "\u00b2")


def atom(rng):
    return rng.choice(ATOMS)


def repeated(rng, item):
    often = rng.choice(("*", "+", "?", "{2}", "{1,3}", "{,2}", "{2,}"))
    return item + often + rng.choice(("", "", "", "?", "+"))


def piece(rng, depth, groups):
    """One part of a random pattern. groups counts the groups opened. A group is repeated only where its capture takes
    part in every turn, and nothing that can be empty is repeated more than once"""
    pick = rng.randrange(20 if depth < 3 else 9)
    if pick < 5:
        return atom(rng)
    if pick < 8:
        return repeated(rng, atom(rng))
    if pick == 8:
        return rng.choice(("^", "$", "\\b", "\\B", "\\A", "\\Z"))
    body = "".join(piece(rng, depth + 1, groups) for _ in range(rng.randrange(1, 4)))
    if pick == 9:
        return f"(?:{body}|{piece(rng, depth + 1, groups)}|)"
    if pick == 10:
        return f"(?:{body}|{piece(rng, depth + 1, groups)})"
    if pick == 11:
        groups[0] += 1
        return f"({body})"
    if pick == 12:
        groups[0] += 1
        return f"({body})?" if rng.randrange(2) else f"({body}|{atom(rng)})"
    if pick == 13:
        return f"(?={body})"
    if pick == 14:
        return f"(?!{body})"
    if pick == 15:
        behind = "".join(atom(rng) for _ in range(rng.randrange(1, 3)))
        return f"(?<{rng.choice('=!')}{behind})"
    if pick == 16:
        return f"(?>{body})"
    core = atom(rng) + "".join(rng.choice((atom(rng), repeated(rng, atom(rng)))) for _ in range(rng.randrange(0, 3)))
    if pick == 17:
        return repeated(rng, f"(?:{core}|{atom(rng)}{atom(rng)})")
    if pick == 18:
        groups[0] += 1
        return f"({core})" + rng.choice(("*", "+", "{2}", "{1,3}")) + rng.choice(("", "?"))
    return repeated(rng, f"(?:{core})")


def drawn(rng, count):
    for _ in range(count):
        groups = [0]
        pattern = "".join(piece(rng, 0, groups) for _ in range(rng.randrange(1, 5)))
        flags = "".join(letter for letter in "imsa" if rng.randrange(5) == 0)
        if rng.randrange(8) == 0:
            # with re.I a group that is referred to again holds nothing that has a case
            held = "(1| |-)" if "i" in flags else "(a|b|1)"
            pattern = f"{held}(?:{pattern})\\1"
        elif rng.randrange(8) == 0:
            pattern += "|" + piece(rng, 0, groups)
        # a few characters a text, so that they come together often enough to match
        few = [rng.choice(ALPHABET) for _ in range(rng.randrange(2, 7))] + ["a", "b"]
        yield pattern, flags, "".join(rng.choice(few) for _ in range(rng.randrange(0, 15)))


def cases():
    for row in HAND:
        pattern, flags, texts, repl = (*row, "<\\g<0>>")[:4]
        for text in texts:
            yield pattern, flags, repl, text
    for same in case_sets():
        yield escaped(same[0]), "i", "<\\g<0>>", same + "1 "
        yield "[^" + escaped(same[-1]) + "]", "i", "<\\g<0>>", same + "1"
    for pattern, flags in AGAINST_ALL:
        yield pattern, flags, "", ALL_CASED
    for pattern, flags, text in drawn(random.Random(1), 4000):
        yield pattern, flags, "<\\g<0>>", text


def lines():
    return ["\t".join(json.dumps(part) for part in (*case, *results(*case))) for case in cases()]
