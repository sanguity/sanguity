"""csv: what csv.reader(io.StringIO(text), delimiter=d) reads. Three tab-separated JSON values: the text, the delimiter,
and a list of what the reads gave, in order. A row is [line_num, 1 where the text ended inside its quotes else 0, its
cells]; a csv.Error is [line_num, its words], and the reading goes on after it, as Python's can.

The field limit (131,072 characters) has no row here, for its size: the Rust test and this table's test hold it."""
import csv, io, json, random

CRATE = "pycompat"
ROWS = 2000

# what the state machine or a line splitter could take another way
CHARS = (["a", "b", "1", " ", '"', '"', '"', ",", ",", ";", "\t", "|", "\n", "\n", "\r"] +
         ["\x00", "\x0b", "\x0c", "\x1c", "\x85", "\u2028", "\u2029", "\u00fc", "\u20ac", "\U0001f600", "\\", "'",
          "\ufeff"])
DELIMITERS = [",", ";", "\t", "|"]

FIXED = [
    'a,"b"c,d', 'a, "b",c', 'a,"b" ,c', '', '\n', '\n\n', 'a\n\nb', 'a', 'a\n', 'a,', ',', ',\n', '"', '""', '"a',
    'a,"', 'a,"\n', '"a\nb', '"a\nb"\nc', '"a""b"', 'a""b,c', 'a"b,c', '"a"b"c",d', '""a,b', '"""', '""""', ' "a,b"',
    'a\x00b,c', 'a\x0bb', 'a\x85b', 'a\u2028b', 'a\x00b\x0bc\x85d\u2028e', '\ufeffa,b', 'a\r', 'a\r\n', 'a\r\nb\r\n', 'a\rb', 'a\rb\nc,d',
    'a\r\rb', '\r', '\r\n', '\rx', '"a\rb"', '"a"\r', '"a"\rb\nc', 'a,\rb', 'x\n\rb\ny', 'date,test,value\n',
    '2025-01-02;"Kalium; serum";"4,5"\n', 'a\tb\t"c\td"\n', 'a|b|"c|d"\n', '"a,\n\n\nb",c\nd',
]


def reads(text, delimiter):
    ended = []

    def lines():
        yield from io.StringIO(text)
        ended.append(True)
    reader = csv.reader(lines(), delimiter=delimiter)
    out = []
    while True:
        try:
            cells = next(reader, None)
        except csv.Error as error:
            out.append([reader.line_num, str(error)])
            continue
        if cells is None:
            return out
        out.append([reader.line_num, int(bool(ended)), cells])


def cases():
    chance = random.Random("csv")
    found = [(text, delimiter) for text in FIXED for delimiter in DELIMITERS[:1]]
    found += [(text, delimiter) for text in ('a;"b;c";d\ne', 'a\tb\n"c\t', 'a|"b"|c') for delimiter in DELIMITERS]
    for _ in range(ROWS):
        text = "".join(chance.choice(CHARS) for _ in range(chance.choice([1, 2, 3, 5, 8, 13, 21, 34, 60])))
        if chance.randrange(2):
            text = text.replace("\r", "")   # as the importer gives it
        found.append((text, chance.choice(DELIMITERS)))
    return found


def lines():
    return ["\t".join(json.dumps(v) for v in (text, delimiter, reads(text, delimiter))) for text, delimiter in cases()]
