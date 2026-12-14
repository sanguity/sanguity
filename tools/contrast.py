#!/usr/bin/env python3
"""The contrast of the colour tokens (#254): each pair that is text on a surface, or an edge that has to be seen, in
light and dark, as the browser resolves www/css/tokens.css. Prints the table in docs/accessibility.md, and fails
(exit 1) when a pair is under what WCAG 2.2 AA asks of it or when the three ways a theme is reached disagree.

  pip install -r requirements-dev.txt && playwright install chromium
  python3 tools/contrast.py

Each token is read from an element that uses it (getComputedStyle), so light-dark() pairs, rgb() with an alpha and
color-scheme are resolved by Chromium itself, in four states: the system's light and dark with no theme chosen, and a
chosen light and dark theme (data-theme on <html>, as theme.js sets it) under the other system setting, each in both
tones (#1316): warm, the default, and cool (data-tone="cool" on <html>, as theme.js sets it). A token with an
alpha (--hover and --ring in dark) is laid over the surface it's on before measuring, and a background app.css makes with
color-mix() (a pressed chip's, the profile button's when open) is written as the mix and resolved by Chromium too.
"""
import os, re, sys

from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# (foreground, background, needs, what): background "a/b" is token a laid over token b (and "a/b/c" b over c), and
# ("a", n, "b") is color-mix(in srgb, var(a) n%, var(b)), as app.css writes one; needs is WCAG's minimum, 4.5 for text
# (1.4.3), 3 for an edge or a focus ring (1.4.11), None for a decorative step shown for reference
TEXT = [(fg, bg, 4.5, what) for fg, what in (("--ink", "text"), ("--ink2", "secondary text"), ("--muted", "muted text"),
                                             ("--accent", "a link, a selected control's text"), ("--crit", "out of range, an error"),
                                             ("--good-text", "in range, done"))
        for bg in ("--page", "--surface", "--raised", "--hover/--surface", "--hover/--raised")]
PAIRS = TEXT + [
    ("--on-accent", "--accent-fill", 4.5, "a filled button's text"),
    ("--on-accent", "--accent", 4.5, "a count's badge, a picked source's label"),
    ("--on-crit", "--crit-fill", 4.5, "a filled button's text, for something that can't be undone"),
    ("--field-line", "--raised", 3, "a field's edge, against its inside"),
    ("--field-line", "--surface", 3, "a field's edge, a reference band's edge (#671), a document tag's chip's edge (#1401), against the card"),
    ("--field-line", "--page", 3, "a field's edge, against the page (sign-in, setup)"),
    ("--accent", "--page", 3, "the focus ring"),
    ("--accent", "--surface", 3, "the focus ring, a pressed chip's edge against the card"),
    ("--accent", "--raised", 3, "the focus ring, a pressed chip's edge against a menu or dialog"),
    ("--ink", ("--accent", 15, "--raised"), 4.5, "a pressed chip's, segment's or toggle's words, on its ground"),
    ("--crit", "--raised", 3, "a field marked wrong"),
    ("--warn", "--page", 3, "a warning's edge (#1263), the offline banner's on the page"),
    ("--warn", "--surface", 3, "a warning's edge (#1263), a callout on a card"),
    ("--warn", "--raised", 3, "a warning's edge (#1263), a late backup's badge in a menu"),
    ("--warn", "--page", 4.5, "a warning's words: a settings page's header, two-factor sign-in off (#1311)"),
    ("--seq1", "--surface", 3, "the import review's split on its card: what's new (#1307; already here --muted, possibly the same --warn)"),
] + [(f"--tag-{n}-ink", f"--tag-{n}-bg", 4.5, f"a document tag's name on its chip, colour {n} (#1401)") for n in range(12)] + [(c, "--raised", needs, f"an Add a record chip's icon (#1310): {what}") for c, needs, what in (
    ("--c-visit", 3, "a visit's, an upcoming appointment's"), ("--c-lab", 3, "lab results'"), ("--c-imaging", 3, "imaging's"),
    # (procedures' and reports' are under 3:1 on a white chip, so theirs are --other, as the uncategorised kinds', #1265)
    ("--stay-line", 3, "a hospital stay's"), ("--other", 3, "the rest's, procedures' and reports' too (#1265)"))] + [
    # the data's neutral grey and the series colours (#1265): marks, 3:1 or more on the card
    ("--other", "--surface", 3, "a kind's marks without a colour of its own (chart activity, letters...), Paid by insurance"),
    ("--other-mark", "--surface", 3, "a Medications bar's fill, dose, change and stop marks, on or by the bar in --other"),
    ("--series-2", "--surface", 3, "a second series: Bills paid, a reading at a visit, a second lab compared"),
    ("--series-3", "--surface", 3, "a third series: a third lab compared"),
] + [
    ("--milestone", "--surface", 4.5, "a milestone's label on a chart (its dashed rule needs 3)"),
    ("--cursor", "--surface", 3, "a chart's cursor, a crosshair or an ECG trace's"),
    ("--mark-sel", "--surface", 3, "a mark's outline under the pointer or selected (#1266)"),
    ("--range-edge", "--surface", 3, "the featured trend's dashed band edge, against the card (#671)"),
    ("--c-lab", "--range/--surface", 3, "a lab's line and marks inside its reference band (--range)"),
    ("--c-lab", "--range/--grid", 3, "a range strip's dot in range, on its band over the track (chartkit.js ckPos)"),
    ("--crit", "--grid", 3, "a range strip's dot out of range, on the track"),
] + [("--mark-sel", c, 3, f"the same, on a mark in {what}") for c, what in (
    ("--c-visit", "a visit's colour"), ("--c-lab", "a lab's"), ("--c-imaging", "imaging's"), ("--c-procedure", "a procedure's"),
    ("--c-study", "a study's"), ("--c-message", "a message's"), ("--c-journal", "the journal's"), ("--c-cycle", "the cycle's"),
    ("--measure", "a measure's"), ("--other", "the data's neutral grey"))] + [
    # the heatmap's cells (#1300): in range the reference band's wash on the card, a result with no range --div-mid,
    # out of range --div-mid mixed toward --crit, either way (heatmap.js hmFill). On each, its ▲, ▼ or ◆ (app.css
    # .hm-mark) and its ring under the pointer (#1054): --ink2 and the selection's colour on the wash, the grey and the
    # lightest red, the card's colour on the three deeper; the 60% step is the thinnest margin (3.5:1 in light)
    ("--ink2", "--range/--surface", 3, "the heatmap's ◆ on a cell in range, the reference band's wash"),
    ("--mark-sel", "--range/--surface", 3, "the heatmap's ring under the pointer, on a cell in range"),
    ("--ink2", "--div-mid", 3, "the heatmap's ◆ on a result with no range, its grey"),
    ("--mark-sel", "--div-mid", 3, "the heatmap's ring under the pointer, on that grey"),
    ("--ink2", "--hm-out1", 3, "the heatmap's ▲ or ▼ on its lightest red (40%)"),
    ("--mark-sel", "--hm-out1", 3, "the heatmap's ring under the pointer, on its lightest red")] + [
    ("--surface", f"--hm-out{lv}", 3, f"the heatmap's ▲ or ▼ and its ring, in the card's colour, on its {what} red") for lv, what in (
    (2, "second (60%)"), (3, "third (80%)"), (4, "deepest (--crit)"))] + [
    # the app's bar on its wine (#1271): the sidebar and its rail (a share link's header too), words and icons alike 4.5:1
    (fg, bg, 4.5, what) for fg, bg, what in (
    ("--side-ink", "--side", "the bar's words and icons, its focus ring"),
    ("--side-mut", "--side", "the bar's quieter words and icons (Search, a group's name, the watch's sync)"),
    ("--side-dim", "--side", "a tab not shown in the sidebar, its words and icon (#1316)"),
    ("--side", "--side-avatar", "the profile's initials on their circle (#1316)"),
    ("--side-ink", "--side-sel/--side", "the tab shown, and the profile's name, on their ground"),
    ("--side-mut", "--side-sel/--side", "the profile's role and caret on its ground"),
    ("--side-ink", "--side-hov/--side", "a tab or button under the pointer"),
    ("--side-mut", "--side-hov/--side", "Search's icon under the pointer"),
    ("--side-ink", ("--side-ink", 16, "--side"), "the profile's name with its menu open or under the pointer"),
    ("--side-mut", ("--side-ink", 16, "--side"), "the profile's role and caret on that ground"),
    ("--side", "--side-ink", "Add's words, the bar's one filled control"),
    ("--side", ("--side-ink", 86, "--side"), "Add's words, under the pointer or open"))] + [
    ("--side-line", "--side", None, "a rule on the bar, Search's edge: decorative, Search named by its icon and word"),
    ("--surface", "--page", None, "a card against the page"),
    ("--ring", "--page", None, "a card's edge against the page"),
    ("--grid", "--surface", None, "a divider, a chart's grid"),
    ("--axis", "--surface", None, "a chart's axis"),
]
# colours that aren't tokens but are made of them, measured as the pairs above: name to the CSS that makes it
MIXES = {f"--hm-out{lv}": f"color-mix(in oklab, var(--div-mid), var(--crit) {20 + lv * 20}%)" for lv in (1, 2, 3, 4)}
MIXES.update({f"{a} {n}% {b}": f"color-mix(in srgb, var({a}) {n}%, var({b}))" for _, bg, _, _ in PAIRS if isinstance(bg, tuple)
              for a, n, b in [bg]})
STATES = {"light": ("light", None), "dark": ("dark", None), "chosen light": ("dark", "light"), "chosen dark": ("light", "dark")}
TONES = ("warm", "cool")   # (#1316) the person's neutrals: warm with no data-tone, cool with data-tone="cool"
READ = """names => Object.fromEntries(names.map(([n, css]) => { const s = document.createElement('span'); s.style.color = css;
  document.body.append(s); const c = getComputedStyle(s).color; s.remove(); return [n, c]; }))"""


def rgba(css):
    n = [float(x) for x in re.findall(r"-?[\d.]+", css)]
    if css.startswith("oklab("):   # a color-mix() in oklab (MIXES) comes back in oklab: to sRGB, 0 to 255
        return oklab_rgb(*n[:3]) + (n[3] if len(n) > 3 else 1.0,)
    if css.startswith("color(srgb"):   # a color-mix() in srgb (--side-sel, a pair's mix) comes back as color(srgb r g b / a), 0 to 1
        n[:3] = [v * 255 for v in n[:3]]
    return (n[0], n[1], n[2], n[3] if len(n) > 3 else 1.0)


def oklab_rgb(L, a, b):
    l, m, s = ((L + .3963377774 * a + .2158037573 * b) ** 3, (L - .1055613458 * a - .0638541728 * b) ** 3,
               (L - .0894841775 * a - 1.2914855480 * b) ** 3)
    lin = (4.0767416621 * l - 3.3077115913 * m + .2309699292 * s, -1.2684380046 * l + 2.6097574011 * m - .3413193965 * s,
           -.0041960863 * l - .7034186147 * m + 1.7076147010 * s)
    return tuple(255 * min(1, max(0, 12.92 * v if v <= .0031308 else 1.055 * v ** (1 / 2.4) - .055)) for v in lin)


def over(top, under):
    a = top[3]
    return tuple(top[i] * a + under[i] * (1 - a) for i in range(3)) + (1.0,)


def luminance(c):
    lin = [(v / 255) / 12.92 if v / 255 <= 0.04045 else ((v / 255 + 0.055) / 1.055) ** 2.4 for v in c[:3]]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def ratio(a, b):
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def hexed(c):
    return "#" + "".join(f"{round(v):02x}" for v in c[:3])


def measure():
    with open(os.path.join(ROOT, "www", "css", "tokens.css"), encoding="utf-8") as f:
        css = f.read()
    names = sorted(set(re.findall(r"(--[\w-]+)\s*:", re.sub(r"/\*.*?\*/", "", css, flags=re.S))) - {"--font-ui", "--font-display", "--font-mono"})
    out = {}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for (state, (system, chosen)), tone in ((st, tone) for st in STATES.items() for tone in TONES):
            page = browser.new_page(color_scheme=system)
            attrs = (f" data-theme={chosen}" if chosen else "") + (" data-tone=cool" if tone == "cool" else "")
            page.set_content(f"<!doctype html><html{attrs}><style>{css}</style><body></body></html>")
            out[f"{tone} {state}"] = {n: rgba(c) for n, c in page.evaluate(READ, [[n, f"var({n})"] for n in names] + [[n, m] for n, m in MIXES.items()]).items()}
            page.close()
        browser.close()
    return out


def background(bg):
    """a pair's background as colour() takes it, and as the table names it"""
    if isinstance(bg, tuple):
        a, n, b = bg
        return f"{a} {n}% {b}", f"`{a}` at {n}% on `{b}`"
    return bg, " on ".join(f"`{t}`" for t in bg.split("/"))


def colour(tokens, name, base="--page"):
    """a token as an opaque colour: laid over what's after its "/", or over the page if it has an alpha of its own"""
    top, _, under = name.partition("/")
    c = tokens[top]
    return over(c, colour(tokens, under or base)) if c[3] < 1 else c


def main():
    got = measure()
    problems = [f"{a} and {b} differ at {n}: {got[a][n]} vs {got[b][n]}"
                for a, b in ((f"{t} {m}", f"{t} chosen {m}") for t in TONES for m in ("light", "dark"))
                for n in got[a] if got[a][n] != got[b][n]]
    rows = ["| Foreground | Background | What it is | Warm light | Warm dark | Cool light | Cool dark | Needs |",
            "|---|---|---|---:|---:|---:|---:|---:|"]
    for fg, bg, needs, what in PAIRS:
        bg, bg_name = background(bg)
        cells = []
        for theme in (f"{t} {m}" for t in TONES for m in ("light", "dark")):
            t = got[theme]
            back, front = colour(t, bg), colour(t, fg, bg)
            r = ratio(front, back)
            cells.append(f"{r:.2f} ({hexed(front)} on {hexed(back)})")
            if needs and r < needs:
                problems.append(f"{fg} on {bg} in {theme}: {r:.2f}, needs {needs}")
        rows.append(f"| `{fg}` | {bg_name} | {what} | {' | '.join(cells)} | {f'{needs}:1' if needs else '–'} |")
    print("\n".join(rows))
    if problems:
        print("\n" + "\n".join(problems), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
