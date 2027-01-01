"""csv_rows: a row as csv.writer writes it with lines ending in CR LF, some of its cells passed through
server.taxreport._cell first. Two tab-separated JSON values: the cells, each [1 where _cell is used else 0, its text],
and the line written."""
import csv, io, json, random, sys

from pycompat_tables._labs import ROOT

CRATE = "records"
ROWS = 1500

# what the quoting or the guard could take another way
CHARS = (["a", "b", "1", " ", '"', '"', ",", ",", "\n", "\r", "=", "+", "-", "@", "\t", "'", ";"] +
         ["\x00", "\x0b", "\x0c", "\x1c", "\x85", "\u2028", "\u00fc", "\u20ac", "\U0001f600", "\\", "|", "\ufeff"])

FIXED = [[], [""], ["", ""], ["", "", ""], ["a"], [" "], [" a "], ['"'], ['""'], [","], ["a,b"], ['a"b'], ["\r"], ["\n"],
         ["\r\n"], ["=1+2"], ["+1"], ["-5.00"], ["@x"], ["\tx"], ["\rx"], ["\nx"], [" =1"], ["'=1"], ["=a,b"], ["=\"x\""],
         ["Row", "Date", "Paid to", "For", "Amount", "HSA/FSA", "From", "Receipt file"],
         ["1", "2026-03-21", "Made-up Clinic, West", "Visit", "-12.50", "HSA", "typed in", "receipts/001-2026-03-21.pdf"]]


def written(cells):
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server.taxreport import _cell
    f = io.StringIO()
    csv.writer(f, lineterminator="\r\n").writerow([_cell(text) if guarded else text for guarded, text in cells])
    return f.getvalue()


def cases():
    chance = random.Random("csv_rows")
    found = [[[guarded, text] for text in texts] for texts in FIXED for guarded in (0, 1)]
    for _ in range(ROWS):
        found.append([[chance.randrange(2), "".join(chance.choice(CHARS) for _ in range(chance.choice([0, 0, 1, 2, 5])))]
                      for _ in range(chance.choice([1, 1, 2, 3, 6]))])
    return found


def lines():
    return [json.dumps(cells) + "\t" + json.dumps(written(cells)) for cells in cases()]
