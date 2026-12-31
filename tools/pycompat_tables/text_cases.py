"""text_cases: 3,000 strings of awkward characters and what Python makes of each, one a line, tabs between, each a
JSON string: the string, strip(), split() with a line feed between its words (no word has one), " ".join(split()),
lower(), casefold(), NFC, NFKC, its first 5 characters."""
import json, random, unicodedata

CRATE = "pycompat"
UNICODE = "15.0.0"

POOLS = (
    # every character Python takes for a space, and some that only look like one
    "\t\n\x0b\x0c\r\x1c\x1d\x1e\x1f \x85\xa0\u1680" + "".join(map(chr, range(0x2000, 0x200B)))
    + "\u2028\u2029\u202f\u205f\u3000\u180e\u200b\u2060\ufeff",
    # sigma, and what is and isn't a letter beside it
    "\u03a3\u03a3\u03a3\u03a3\u03c3\u03c2\u0391\u03b1abAZ",
    # ignored when a sigma looks around it
    "'\u2019.:\u00b7\u00ad\u02b0\u0345\u0301\u200d",
    # combining marks of several classes, so that they come in the wrong order, and what composes with them
    "\u0300\u0301\u0302\u0308\u0307\u0323\u0327\u0328\u0315\u031b\u0334\u0338\u0345\u05b0\u064b\u093c\u094d"
    "\u0f71\u0f72\u0f74\u3099\u0344\u0340eEoAaqs=<\u212b\u1e69\u0958\ufb1d\u09c7\u09be\u0dd9\u0dcf\u0dca",
    # Hangul: jamo, syllables with and without a final, the jamo beside those, compatibility jamo
    "\u1100\u1112\u1113\u1161\u1175\u1176\u11a7\u11a8\u11c2\u11c3\uac00\uac01\ud7a3\u3131\uffa1",
    # what lower, casefold and the normal forms change in more than one way
    "\u0130\u0131Ii\u00df\u1e9e\ufb00\ufb03\u0149\u01c4\u01c5\u2160\u00bd\u00b2\u2082\u03b2\u2126\u212a\uff21\ufdfa"
    "\u1f88\u1fe4\u13a0\u13f8\ua7b0\U0001d400\U0001e900\U00010400",
    # the two whose category later versions changed, and characters Unicode 15.0 doesn't have (later ones among them)
    "\u0295\U0001171e\u0378\u0560\u1c89\u1c8a\ua7cb\ua7dc\u0897\U000105c9\U0001ccd6\U00010d50\U00016ea0\U000e0080",
    # the ends of the planes, private use, and digits
    "\x00\x7f\ue000\ufffd\uffff\U000e0100\U000f0000\U0010ffff0159\u0663\u0967\uff15\U0001d7d7",
)


def results(s):
    words = s.split()
    return (s, s.strip(), "\n".join(words), " ".join(words), s.lower(), s.casefold(),
            unicodedata.normalize("NFC", s), unicodedata.normalize("NFKC", s), s[:5])


def lines():
    rng = random.Random(1)
    found = []
    for _ in range(3000):
        # a few pools a string, so that what belongs together often comes together
        pools = [rng.choice(POOLS) for _ in range(rng.randrange(1, 4))]
        s = "".join(rng.choice(rng.choice(pools)) for _ in range(rng.randrange(0, 13)))
        found.append("\t".join(json.dumps(part) for part in results(s)))
    return found
