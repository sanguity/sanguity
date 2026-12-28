#!/usr/bin/env python3
"""The kinds of record's colours (#301): eight at most, validated as one categorical palette in light and in dark.

Reads the --c-* pairs from www/css/tokens.css and the Timeline's kinds, in order, from www/js/util-app.js (CATS), and holds
each theme's colours to the data-viz palette checks that can be measured (the same as its validator's, with the same
thresholds and colour-blindness model, so a palette passing here passes there):
  lightness band   OKLCH L 0.43-0.77 in light, 0.48-0.67 in dark (on the card: #ffffff, #121214)
  chroma floor     OKLCH C 0.10 or more: under it a hue reads as grey
  CVD separation   neighbours in the Timeline's order, OKLab distance x100 under protanopia and deuteranopia
                   (Machado, Oliveira and Fernandes 2009, severity 1): 6 at least (8 the target)
  normal vision    the same neighbours unsimulated: 15 at least
  contrast         3:1 against the card in dark; in light the two under it are named (aqua, yellow), each mark having
                   its words, its icon and a list or table beside it; cycle tracking 3:1 against the page too (#183)
and with every pair, not only neighbours, for the four colours that meet on a Labs chart: the lab's line, procedures'
and imaging's marks and the journal's row. Then: the kinds without a colour of their own (chart activity, immunizations,
letters, medications, claims, the watch's, ECGs) are in the data's neutral grey, --other (#1265; #612: claims 3:1 on the
card), a grey 3:1 or more on the card, 8 or more from a hospital stay's --stay-line and at night no lighter (OKLab L)
than the lightest kind's colour; its other shade --other-mark (a Medications bar's fills, doses, changes and stops, on
or by the bar) a grey 3:1 or more on the card, 1.4:1 or more from --other and 6 or more from the text's inks (a grey
between them); the series colours (--series-2, --series-3, #1265: a second and a third series, once ink) are 3:1 or more
on the card, 10 or more from every kind's colour, 15 from --crit and from the accent (8 from --crit for colour-blind
eyes, red held), and 15 apart (8 colour-blind) from what they're drawn with: the labs' blue and each other on Compare,
--measure on Costs and Body and activity, the sequential steps beside --series-2 in the glucose bar (not from imaging's
and procedures' colours for colour-blind eyes: Trends' smoothed line in --series-2 is a line on the plot, their marks
shapes in the event track's own labelled rows, so an exemption, as tokens.css says);
--measure (a value over time that isn't a kind of record) is not one of the kinds' colours, sits in their lightness band
3:1 on the card, and stays 8 from the labs' colour for colour-blind eyes (#1318); the steps calendar's levels (--grid,
then --seq3 to --seq1) are a monotone sequential ramp, each step further from the card and told apart from the next (#1318); --warn (a warning, status
and not data, #1263) is 3:1 or more on the card in both themes and 15 or more from every kind's colour, so a warning
never reads as a record; the Labs heatmap's cell in range, the reference band's wash on the card, is 8 or more from
its grey (--div-mid: a result with no range, where its reds start), for colour-blind eyes too (#1300); and Body and activity and Costs draw none of the kinds' colours but the Labs colour, on lab
results. A document's tags (#1401): twelve chips, --tag-0-bg/--tag-0-ink to --tag-11-bg/--tag-11-ink, each a
light-dark() pair, every two grounds 5 or more apart in normal vision (a swatch in the tags' colour picker never
looks like another), each chip's ink 4.5:1 or more on its ground (WCAG AA for text), and each ground and each ink 8 or
more from every kind's colour as the Timeline's kinds give it (a hospital stay's --stay-line and the data's grey too),
so a tag never reads as a kind of record. Not told apart for colour-blind eyes, an exemption: twelve pale (or deep)
grounds can't all be, and a tag always shows its name, the chip's colour only an aid to it. All of it in both tones (#1316): the person's neutrals, warm (the default) or cool, change the card, the page,
the inks, --grid, a hospital stay's --stay-line and the reference band's wash, and every check above holds with either.

    python tests/test_palette.py
"""
import math, os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
read = lambda *p: open(os.path.join(ROOT, *p), encoding="utf-8").read()
BAND = {"light": (0.43, 0.77), "dark": (0.48, 0.67)}
MACHADO = {"protan": [[0.152286, 1.052583, -0.204868], [0.114503, 0.786281, 0.099216], [-0.003882, -0.048116, 1.051998]],
           "deutan": [[0.367322, 0.860646, -0.227968], [0.280085, 0.672501, 0.047413], [-0.011820, 0.042940, 0.968881]]}
LIGHT_UNDER_3 = {"procedure", "study"}   # aqua and yellow on white: their marks have words beside them
ON_A_LAB_CHART = ["lab", "imaging", "procedure", "journal"]
TONES = ("warm", "cool")
WARM = ':root:not([data-tone="cool"]){'


def css(tone):
    """tokens.css as the tone has it: cool is the file without the warm rule (#1316), warm the file with that rule's
    pairs taking the place of the first ones"""
    text = read("www", "css", "tokens.css")
    head, rule = text.split(WARM, 1)
    rule, tail = rule.split("}", 1)
    return head + tail if tone == "cool" else rule + "\n" + head + tail


def lin(h):
    return [(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4) for c in (int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))]


def oklab(rgb):
    r, g, b = rgb
    l, m, s = (math.copysign(abs(v) ** (1 / 3), v) for v in (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b,
                                                              0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b,
                                                              0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b))
    return (0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s, 1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s,
            0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s)


def sim(h, kind):
    c = lin(h)
    return c if not kind else [min(1, max(0, sum(row[i] * c[i] for i in range(3)))) for row in MACHADO[kind]]


def delta(a, b, kind=None):
    return 100 * math.dist(oklab(sim(a, kind)), oklab(sim(b, kind)))


def contrast(a, b):
    lum = lambda h: sum(w * c for w, c in zip((0.2126, 0.7152, 0.0722), lin(h)))
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def tokens(tone):
    """{name: (light, dark)} for each --c-*, --measure, --warn, --seq1 to --seq3, --grid, --other, --series-2 and 3,
    --other-mark, --stay-line, --crit, --accent, the heatmap's grey (--div-mid), the text's inks, the card (--surface),
    the page and the tags' chips (--tag-N-bg, --tag-N-ink) in tokens.css, in the tone: the first of each a name has (css)"""
    out = {}
    for name, val in re.findall(r"--((?:c-[a-z]+)|measure|warn|seq[1-3]|grid|other|other-mark|series-[23]|ink2|ink|muted|stay-line|crit|accent|div-mid|surface|page|tag-\d+-(?:bg|ink)):\s*([^;]+);",
                                css(tone)):
        m = re.fullmatch(r"light-dark\((#[0-9a-f]{6}),\s*(#[0-9a-f]{6})\)", val.strip())
        out.setdefault(name, (m[1], m[2]) if m else (val.strip(), val.strip()))
    return out


def kinds():
    """the Timeline's kinds in order, [(k, its colour as CATS gives it)]"""
    util = read("www", "js", "util-app.js")   # a colour by its name too (OTHER: #1053's, #1265), as util-app.js gives it
    cats, named = util.split("const CATS = [", 1)[1].split("];", 1)[0], dict(re.findall(r'\b([A-Z][A-Z0-9]*) = "(var\([^"]+\))"', util))
    return [(k, named.get(c, c.strip('"'))) for k, c in re.findall(r'\{k:"(\w+)",\s*label:"[^"]*",\s*color:("[^"]+"|[A-Z][A-Z0-9]*)', cats)]


def main():
    fails = []
    for tone in TONES:
        print(f"-- {tone}")
        check(tone, lambda msg: fails.append(msg) or print("FAIL", tone, msg))
    print("FAILED" if fails else "OK: the kinds' colours pass in light and dark, warm and cool")
    sys.exit(1 if fails else 0)


def check(tone, fail):
    tok, ks = tokens(tone), kinds()
    SURFACE = {m: tok["surface"][i] for m, i in (("light", 0), ("dark", 1))}
    PAGE = {m: tok["page"][i] for m, i in (("light", 0), ("dark", 1))}
    own = [(k, re.fullmatch(r"var\(--(c-[a-z]+)\)", c)[1]) for k, c in ks if re.fullmatch(r"var\(--c-[a-z]+\)", c)]
    order = list(dict.fromkeys(t for _, t in own))   # mood shares the journal's
    print(f"{len(order)} colours, in the Timeline's order: {', '.join(t[2:] for t in order)}")
    if len(order) > 8:
        fail(f"{len(order)} kinds' colours: eight at most")
    unused = sorted(t for t in tok if t.startswith("c-") and t not in order)
    if unused:
        fail(f"tokens no kind uses: {unused}")
    for mode, i in (("light", 0), ("dark", 1)):
        pal = [tok[t][i] for t in order]
        lo, hi = BAND[mode]
        for t, h in zip(order, pal):
            L, a, b = oklab(lin(h))
            if not lo <= L <= hi:
                fail(f"{mode} {t} {h}: lightness {L:.3f} outside {lo}-{hi}")
            if math.hypot(a, b) < 0.10:
                fail(f"{mode} {t} {h}: chroma {math.hypot(a, b):.3f} under 0.10")
            cr = contrast(h, SURFACE[mode])
            if cr < 3 and not (mode == "light" and t[2:] in LIGHT_UNDER_3):
                fail(f"{mode} {t} {h}: {cr:.2f}:1 against the card, under 3:1")
        if contrast(tok["c-cycle"][i], PAGE[mode]) < 3:
            fail(f"{mode}: cycle tracking's lane under 3:1 against the page (#183)")
        pairs = list(zip(order, order[1:]))
        cvd = min((min(delta(tok[a][i], tok[b][i], k) for k in MACHADO), a, b) for a, b in pairs)
        nv = min((delta(tok[a][i], tok[b][i]), a, b) for a, b in pairs)
        print(f"{mode}: neighbours' worst CVD {cvd[0]:.1f} ({cvd[1][2:]}, {cvd[2][2:]}), normal vision {nv[0]:.1f} ({nv[1][2:]}, {nv[2][2:]})")
        if cvd[0] < 6:
            fail(f"{mode}: {cvd[1]} and {cvd[2]} {cvd[0]:.1f} apart for colour-blind eyes, under 6")
        if nv[0] < 15:
            fail(f"{mode}: {nv[1]} and {nv[2]} {nv[0]:.1f} apart, under 15")
        chart = ["c-" + k for k in ON_A_LAB_CHART]
        every = [(x, y) for n, x in enumerate(chart) for y in chart[n + 1:]]
        cvd4 = min(min(delta(tok[x][i], tok[y][i], k) for k in MACHADO) for x, y in every)
        nv4 = min(delta(tok[x][i], tok[y][i]) for x, y in every)
        print(f"{mode}: on a Labs chart, every pair: worst CVD {cvd4:.1f}, normal vision {nv4:.1f}")
        if cvd4 < 8 or nv4 < 15:
            fail(f"{mode}: the colours on a Labs chart ({', '.join(ON_A_LAB_CHART)}) don't pass with every pair")
        m = tok["measure"][i]   # a measure's line (#1318): in the kinds' lightness band, 3:1 on the card, none of theirs
        near = min((delta(m, tok[t][i]), t) for t in order)
        print(f"{mode}: --measure {m} is {near[0]:.1f} from the nearest kind's colour ({near[1][2:]})")
        if near[0] < 8:
            fail(f"{mode}: --measure {m} is {near[0]:.1f} from {near[1]}: too like a kind of record")
        if not lo <= oklab(lin(m))[0] <= hi or contrast(m, SURFACE[mode]) < 3:
            fail(f"{mode}: --measure {m} outside the lightness band {lo}-{hi} or under 3:1 against the card")
        lab = min(delta(m, tok["c-lab"][i], k) for k in MACHADO)   # Body and activity and a watched lab's ledger draw both
        if lab < 8:
            fail(f"{mode}: --measure {m} and the labs' colour {lab:.1f} apart for colour-blind eyes, under 8")
        # the sequential steps (#1318): the steps calendar's levels 1 to 3 are --seq3, --seq2, --seq1 on the empty level's
        # --grid (chartkit.js ckCalendar), so each step is further from the card than the one before, apart from it and
        # from the empty level for every eye (15 in normal vision, 8 colour-blind)
        steps = [tok["grid"][i]] + [tok[f"seq{n}"][i] for n in (3, 2, 1)]
        far = [contrast(h, SURFACE[mode]) for h in steps]
        print(f"{mode}: the calendar's levels against the card " + ", ".join(f"{c:.2f}" for c in far))
        if far != sorted(set(far)):
            fail(f"{mode}: --grid, --seq3, --seq2, --seq1 aren't each further from the card than the one before")
        for a, b in zip(steps, steps[1:]):
            if delta(a, b) < 15 or min(delta(a, b, k) for k in MACHADO) < 8:
                fail(f"{mode}: the calendar's steps {a} and {b} too close to tell apart")
        w = tok["warn"][i]   # a warning's colour (#1263): an edge to see, and no kind's, the reports' amber included
        if contrast(w, SURFACE[mode]) < 3:
            fail(f"{mode}: --warn {w} {contrast(w, SURFACE[mode]):.2f}:1 against the card, under 3:1")
        near = min((delta(w, tok[t][i]), t) for t in order)
        print(f"{mode}: --warn {w} is {near[0]:.1f} from the nearest kind's colour ({near[1][2:]})")
        if near[0] < 15:
            fail(f"{mode}: --warn {w} is {near[0]:.1f} from {near[1]}: a warning would read as a kind of record")
    colour = dict(ks)
    # the kinds without a colour of their own (#1265): the data's neutral grey, the system's text in forced colours (#1053)
    for k in ("contact", "immunization", "letter", "med", "claim", "watch", "ecg"):
        if colour.get(k) != "var(--fc-ink,var(--other))":
            fail(f"{k} is {colour.get(k)}, not the data's neutral grey (OTHER, --other)")
    CV = tuple(MACHADO)
    apart = lambda x, y: (delta(x, y), min(delta(x, y, k) for k in CV))
    for mode, i in (("light", 0), ("dark", 1)):
        g, surf = tok["other"][i], SURFACE[mode]
        L, a, b = oklab(lin(g))
        top = max(oklab(lin(tok[t][i]))[0] for t in order)
        print(f"{mode}: --other {g} {contrast(g, surf):.2f}:1 on the card, {delta(g, tok['stay-line'][i]):.1f} from --stay-line, "
              f"lightness {L:.2f} (the kinds' up to {top:.2f})")
        if contrast(g, surf) < 3:   # (#612: claims in --axis were 1.8:1)
            fail(f"{mode}: --other {g} under 3:1 against the card")
        if math.hypot(a, b) > 0.02:
            fail(f"{mode}: --other {g} isn't a neutral grey (chroma {math.hypot(a, b):.3f})")
        if delta(g, tok["stay-line"][i]) < 8:
            fail(f"{mode}: --other {g} too like a hospital stay's --stay-line {tok['stay-line'][i]}")
        if mode == "dark" and L > top:
            fail(f"dark: --other {g} lighter (OKLab L) than the lightest kind's colour: the neutral kinds' dots would outshine the coloured ones")
        # its other shade (#1265): a Medications bar's marks, told from the bar and kept off the text's inks
        om = tok["other-mark"][i]
        ink = min((delta(om, tok[t][i]), t) for t in ("ink", "ink2", "muted"))
        print(f"{mode}: --other-mark {om} {contrast(om, surf):.2f}:1 on the card, {contrast(om, g):.2f}:1 from --other, "
              f"{ink[0]:.1f} from --{ink[1]}")
        if contrast(om, surf) < 3:
            fail(f"{mode}: --other-mark {om} under 3:1 against the card")
        if math.hypot(*oklab(lin(om))[1:]) > 0.02:
            fail(f"{mode}: --other-mark {om} isn't a neutral grey")
        if contrast(om, g) < 1.4:
            fail(f"{mode}: --other-mark {om} too like --other {g}: a bar's marks would vanish into it")
        if ink[0] < 6:
            fail(f"{mode}: --other-mark {om} {ink[0]:.1f} from --{ink[1]}: data in a text ink")
        # the series colours (#1265): a second and a third series, apart from the kinds, red and the controls' ink
        s2, s3 = tok["series-2"][i], tok["series-3"][i]
        with_ = {"series-2": ["c-lab", "series-3", "measure", "seq1", "seq2", "seq3"], "series-3": ["c-lab", "series-2"]}
        for n, x in (("series-2", s2), ("series-3", s3)):
            near = min((delta(x, tok[t][i]), t) for t in order)
            crit, acc = apart(x, tok["crit"][i]), delta(x, tok["accent"][i])
            beside = min((min(apart(x, tok[t][i])[0] / 15, apart(x, tok[t][i])[1] / 8), t) for t in with_[n])
            print(f"{mode}: --{n} {x} {contrast(x, surf):.2f}:1 on the card, {near[0]:.1f} from the nearest kind's colour "
                  f"({near[1][2:]}), {crit[0]:.1f} ({crit[1]:.1f} colour-blind) from --crit, {acc:.1f} from the accent")
            if contrast(x, surf) < 3:
                fail(f"{mode}: --{n} {x} under 3:1 against the card")
            if near[0] < 10:
                fail(f"{mode}: --{n} {x} is {near[0]:.1f} from {near[1]}: too like a kind of record")
            if crit[0] < 15 or crit[1] < 8:
                fail(f"{mode}: --{n} {x} too near --crit: red is for out of range only")
            if acc < 15:
                fail(f"{mode}: --{n} {x} {acc:.1f} from the accent: a series would read as a control")
            if beside[0] < 1:
                fail(f"{mode}: --{n} {x} too near --{beside[1]}, drawn beside it (15 apart, 8 for colour-blind eyes)")
        three = [tok["c-lab"][i], s2, s3]
        print(f"{mode}: Compare's three, every pair: normal vision {min(delta(x, y) for n, x in enumerate(three) for y in three[n + 1:]):.1f}, "
              f"colour-blind {min(delta(x, y, k) for n, x in enumerate(three) for y in three[n + 1:] for k in CV):.1f}")
    # the heatmap's cells (#1300): in range the reference band's wash (--range) on the card, told from its grey (a result
    # with no range, where the reds start) by 8 or more, for colour-blind eyes too
    wash = re.findall(r"--range:light-dark\(rgba\((\d+),(\d+),(\d+),([\d.]+)\),rgba\((\d+),(\d+),(\d+),([\d.]+)\)\)", css(tone))
    if not wash:
        fail("--range isn't light-dark(rgba(...),rgba(...)) in tokens.css: the heatmap's check can't read it")
    for mode, i in (("light", 0), ("dark", 1)) if wash else ():
        *c, a = (float(v) for v in wash[0][4 * i:4 * i + 4])
        sf = SURFACE[mode]; card = [int(sf[j:j + 2], 16) for j in (1, 3, 5)]
        cell = "#" + "".join(f"{round(c[j] * a + card[j] * (1 - a)):02x}" for j in range(3))
        d = (delta(cell, tok["div-mid"][i]), min(delta(cell, tok["div-mid"][i], k) for k in MACHADO))
        print(f"{mode}: the heatmap's cell in range {cell} on the card, {d[0]:.1f} ({d[1]:.1f} colour-blind) from its grey --div-mid")
        if min(d) < 8:
            fail(f"{mode}: the heatmap's in-range wash {cell} too like its grey --div-mid {tok['div-mid'][i]}: in range and no range would read alike")
    # a document's tags (#1401): twelve chips, each its ink readable on its ground, none a kind of record's colour
    # the token each kind's colour names: its own --c-*, a hospital stay's --stay-line, or the data's grey
    # (var(--fc-ink,var(--other))): the last var() in it
    named = [re.findall(r"var\(--((?:c-[a-z]+)|stay-line|other)\)", c) for _, c in ks]
    kind_colours = sorted({n[-1] for n in named if n})
    for mode, i in (("light", 0), ("dark", 1)):
        chips = [(tok.get(f"tag-{n}-bg"), tok.get(f"tag-{n}-ink")) for n in range(12)]
        if not all(bg and ink for bg, ink in chips):
            fail(f"{mode}: the tags' chips aren't --tag-0-bg/--tag-0-ink to --tag-11-bg/--tag-11-ink in tokens.css")
            continue
        chips = [(bg[i], ink[i]) for bg, ink in chips]
        close = min((delta(a[0], b[0]), x, y) for x, a in enumerate(chips) for y, b in enumerate(chips) if x < y)
        if close[0] < 5:
            fail(f"{mode}: tags {close[1]} and {close[2]}'s grounds {close[0]:.1f} apart, under 5: their swatches would look the same")
        for n, (bg, ink) in enumerate(chips):
            cr = contrast(ink, bg)
            if cr < 4.5:
                fail(f"{mode}: tag {n}'s ink {ink} {cr:.2f}:1 on its chip {bg}, under 4.5:1")
            for what, h in (("chip", bg), ("ink", ink)):
                near = min((delta(h, tok[t][i]), t) for t in kind_colours)
                if near[0] < 8:
                    fail(f"{mode}: tag {n}'s {what} {h} is {near[0]:.1f} from --{near[1]}: a tag would read as a kind of record")
        print(f"{mode}: the tags' chips, ink on ground {min(contrast(k, b) for b, k in chips):.2f}:1 at least, every two "
              f"grounds {close[0]:.1f} apart at least, {min(delta(h, tok[t][i]) for c in chips for h in c for t in kind_colours):.1f} "
              f"at least from a kind's colour")
    for f in ("health.js", "health-data.js", "costs.js"):   # (#1321: health-data.js moved out of health.js, owner OK 2026-12-18)
        used = sorted(set(re.findall(r"--c-[a-z]+", read("www", "js", f))) - {"--c-lab"})
        if used:
            fail(f"{f} draws a measure in a kind's colour: {used}")


if __name__ == "__main__":
    main()
