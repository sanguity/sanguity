#!/usr/bin/env python3
"""The stylesheets' ratchet (#252): values written out by hand instead of taken from the tokens may only get fewer.

It reads every stylesheet under www/ but tokens.css, the <style> and style="..." attributes of every page under
www/, and every script under www/, subfolders included (#307), and counts per file:
  colours        every hex colour (#fff), rgb()/rgba(), hsl()/hsla() or other colour function, and named colour
                 (white, red...) in a declaration's value, a custom property's too (quoted text and var() names are
                 skipped), in a style="..." attribute, and in a page's colour attribute (fill, stroke, color,
                 stop-color...; the theme-color <meta> is left alone: the browser needs a plain colour there).
                 The colours have tokens, so each one written out counts.
  px font sizes  the different px sizes given by font-size or the font shorthand
  radii          the different border-radius values (a corner's too) with a size of their own: not 0, inherit or a
                 lone var()
  shadows        the different box-shadow values with a size of their own: not none or a lone var()
  px spacing     the different px values in padding, margin and gap (row-gap, column-gap, grid-gap, a side's and a
                 logical longhand too), outside var() (#333). 0 and a nudge of 1, 2 or 3 px (or -1 to -3) don't count:
                 the redesign left nudges of that size on purpose (a 24 px target kept from growing its line, a hairline
                 lined up). Positional offsets (top, left, right, bottom, inset) and scroll-margin/scroll-padding aren't
                 counted: they place something (a menu under its button, a sticky sidebar under the bar) or clear a
                 sticky bar, measured from what they place it against, not spacing between things.
                 (These four have tokens, in tokens.css (#255, #256), and are counted by their different values: the
                 off-scale ones a file still has are listed in ALLOWED, so reusing one adds nothing and a new one fails.)
  font weights   each number given by font-weight or before the font shorthand's size ("600 12px/1.4 ..."); the
                 keywords (bold, normal) aren't numbers, and an @font-face rule's weights say what a font file covers,
                 not how text looks, so they aren't counted either
  durations      each time other than 0 in transition, animation and their -duration and -delay longhands (.3s, 150ms)
                 (the weights and durations have tokens too, so each one written out counts)
  style attributes  each style="..." on a page's elements
and in every script, comments skipped:
  script styles  each style handed to el() (a `style:` or "style": key in an object literal, an object or a string),
                 each write to an element's style (`.style.left = ...`, `.style[k] = ...`, `.style.setProperty(...)`,
                 `.style.cssText = ...`, `.style = "..."`, `Object.assign(x.style, ...)`) and each
                 `setAttribute("style", ...)`.
                 A value the page computes as it runs (a position, a bar's width) counts too: the number is what the
                 redesign brings down, not a ban. A `style:` whose value is a formatter's keyword ("currency",
                 "percent", "decimal", "unit", "long", "short", "narrow": Intl.NumberFormat, toLocaleString and the
                 like) isn't a style and isn't counted.
  colours        a colour written in a string ('...', "..." or a template's text), where it would reach an element
                 (el("svg:rect", {fill: "#f00"}), a style string, an iframe's srcdoc):
                 - a hex colour of 3, 4, 6 or 8 digits standing alone: not part of a longer word or id ("#add-form",
                   "#fade2"), not after a letter, digit, &, / or # ("&#160;", "page.html#abc", "/#abc"), and not in a
                   string handed to $(), $$(), querySelector(), closest(), matches() or getElementById(), or given
                   to an href or a hash: those are ids and fragments, not colours ("#list" isn't hex anyway); and
                   not in running prose, after a plain word and a space ("Issue #252", "Room #101"), unless the word
                   is one of CSS's that come before a colour ("1px solid #fff", "auto #000"), the hex is in a
                   declaration ("color: #fff") or the string is given to a colour key (border: "x #fff");
                 - a colour function, rgb() to oklch(), anywhere in a string;
                 - a named colour only where a colour goes: in a declaration of a colour property inside the string
                   ("fill:red", "border:1px solid white"), or anywhere in a string given to a colour key or
                   attribute (fill: "red", backgroundColor: "white", setAttribute("stroke", "black")), the branches
                   of a ternary or a default there too (fill: on ? "red" : "blue", x.style.color = c || "red"), or in
                   a colour attribute of markup inside the string ('<rect fill="red"/>'). So the word in
                   "e.g. Red patch, 3 cm" isn't one.
                 To find the strings, a / where a value can start begins a regex, skipped; after a name, a ")" or
                 a ++ or -- it divides (a++ / 2).
  px spacing, font weights, durations
                 as in a stylesheet, wherever a script writes them (#333): in a declaration inside any string
                 ("padding:4px 0", "font-weight:600", a srcdoc's <style>), and in a style it sets: each key of an object
                 handed to el() or Object.assign(x.style, ...), a ternary's branches there too (marginTop: "10px",
                 fontWeight: 500; a bare number in a spacing key is read as px, as el() would set it),
                 x.style.marginTop = ... and x.style.setProperty("margin-top", ...).
Known limits (#321): what the scanner can't see, so a review has to.
  - A colour put together as the page runs ("#" + hex, "r" + "ed", a template's ${c} with c from elsewhere) or kept in a
    variable first (const c = "red"; el("i", {fill: c})): only a hex or a colour function in the variable's string counts.
  - A ternary or default more than about 60 characters from its colour key, or one whose condition has a comma, a
    brace or a ":" (a call with two arguments), isn't followed back to the key.
  - A regex right after a ")" (if (x) /re/.test(s)) is taken for a division, so strings later on that line are missed.
  - Spacing, a weight or a time kept in a variable first (const m = "6px"; el("p", {style: {margin: m}})), or set
    through x.style[k] = ...: the value isn't followed back to the style. And "margin: 7px" in running text in a
    string counts, as a declaration would.
  - A style reached another way: x["style"] = ..., x.attributes, a CSSStyleSheet (insertRule, adoptedStyleSheets), a
    <style> element built by a script (its text is read as strings, so a hex or a colour declaration in it still counts).
  - A hex in prose after a CSS word ("see the top #252") still counts, and one after a lowercase "word:" counts as a
    declaration's ("note: issue #252"). A named colour in markup counts only in a colour attribute (not title="red"),
    and any " fill=red" in a string is taken for markup, prose or not.
  - The focus ring: a rule ringing every element of a kind through an attribute ([type=checkbox]:focus) passes as a
    component's own, as does one under a class (.app :focus-visible); :has(...) isn't opened up, only searched.

Each count is held against ALLOWED below, today's numbers. A count that goes up fails, naming the file, where, and
what to use instead; one that goes down fails too, asking for the lower number here, so it can't creep back. A file
not listed may have none. tokens.css itself may hold only custom properties and color-scheme.

Then the direction's colour and type rules (#1318), which tokens.css's comments state, over every declaration under www/
(tokens.css too), a page's style and colour attributes and a script's var()s, paint keys and fonts:
  one family         no font-family, font shorthand or --font-* names a serif face or serif: Inter is the one family
  data not in the accent  an SVG fill or stroke in var(--accent) only on a chart's own controls (ACCENT_MARKS)
  range is a band    var(--range) only in the reference band's rules (RANGE_RULES), a heatmap cell in range
  kinds only         a kind's var(--c-*) only in KIND_RULES, or in a script or page of KIND_FILES (the records' views,
                     #611), and never on a line about a warning, a banner or a .btn
  red where it is    var(--crit) and var(--crit-fill) per file, held at CRIT_ALLOWED as the raw values are

  python3 tests/test_css_tokens.py             # the check
  python3 tests/test_css_tokens.py --counts    # today's counts, as ALLOWED would list them
"""
import glob, json, os, re, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKENS = "www/css/tokens.css"

# file: {what: count}. Lower a number when a change brings it down; never raise one to let a new value in.
ALLOWED = {
    # its radius is a colour key's or swatch's 2 px (a data mark, not a component); its shadows are bars drawn inset
    # (a selected item's accent bar, a seg's underline), the sticky Save bar's shadow upward and the offline flash (#256)
    # its px spacing is a negative margin (#333): -4 px tucks a field's hint under it
    # its durations: the offline banner's .6s flash, and the reduced-motion rule's 1ms, which stops animations but still
    # lets them end (an animationend handler runs)
    "www/css/app.css": {"radii": 1, "shadows": 3, "px spacing": 1, "durations": 2},
    # (#1321) the records page's own rules (PAGE_SHEETS), app.css's till then (owner OK 2026-12-18): its two px font
    # sizes are outside the type scale on purpose (#255): the journal's body figure, in its own units, 9 px for its sides
    # and 7.5 px for a region's count; its radius a colour key's 2 px; its px spacing four negative margins (#333): -8 px
    # tucks the tiles' range note under them, -4 and -6 px pull Reset filters into its line, and -5 px keeps a 24 px
    # target (the ✎, a test link) from making its line taller
    "www/css/records.css": {"px font sizes": 2, "radii": 1, "px spacing": 4},
    "www/css/sources.css": {"colours": 1},   # (#1321) Sources' own rules: a video's black letterbox (#000) (owner OK 2026-12-18)
    # (#1321) sign-in's and setup's copies of app.css's rules: its duration is the reduced-motion rule's 1ms, copied
    # with the buttons' hover transition it calms
    "www/css/auth.css": {"durations": 1},
    # the pages have no colours or style attributes of their own: the brand mark's white highlight went with the
    # highlight, and the Labs chart's key to a value's line is .legend i.lab-key
    "www/js/app.js": {"script styles": 1},
    "www/js/charts.js": {"script styles": 1},   # the page held at its measured height (--ck-hold) till a gesture's charts are drawn anew (#985; owner OK 2026-12-16)
    "www/js/chartkit.js": {"script styles": 1},   # a legend key's colour (ckLegend, #291): Labs' and Body and activity's four, as one
    "www/js/core.js": {"script styles": 7},
    # its spacing is on lines #333 left alone: margins of 8 and 12 px (on the scale, written out)
    "www/js/costs.js": {"script styles": 15, "px spacing": 1},
    "www/js/cycle.js": {"script styles": 1},
    # the colour and the spacing are a record's own frame (srcdoc), which doesn't load the tokens: its text, its margin
    # and its table cells' padding
    "www/js/drawer.js": {"script styles": 5, "colours": 1, "px spacing": 2},
    "www/js/event-track.js": {"script styles": 1},   # the sticky track's height, focus in a chart kept clear of it (#294)
    "www/js/health.js": {"script styles": 5},
    "www/js/health-data.js": {"script styles": 1},   # (#1321) workoutZones' zone key, moved from health.js (owner OK 2026-12-18)
    "www/js/heatmap.js": {"script styles": 3},
    "www/js/journal.js": {"script styles": 2},
    "www/js/journal-spots.js": {"script styles": 1},   # the slider's place between two photos of a spot (--at, #1139), as it moves
    "www/js/medlog.js": {"script styles": 1},
    "www/js/meds.js": {"script styles": 3},
    "www/js/nav.js": {"script styles": 1},
    "www/js/overview.js": {"script styles": 2},   # a record's kind icon in its lane's colour, as on the Timeline (#274)
    "www/js/rename.js": {"script styles": 2},
    "www/js/timeline.js": {"script styles": 1},
    "www/js/trends.js": {"script styles": 4},
    "www/js/util.js": {"script styles": 2},   # el() itself, where a style object is applied; placeAt(), a popover placed without anchor positioning (#261)
}

NAMED = """aliceblue antiquewhite aqua aquamarine azure beige bisque black blanchedalmond blue blueviolet brown burlywood
cadetblue chartreuse chocolate coral cornflowerblue cornsilk crimson cyan darkblue darkcyan darkgoldenrod darkgray
darkgreen darkgrey darkkhaki darkmagenta darkolivegreen darkorange darkorchid darkred darksalmon darkseagreen
darkslateblue darkslategray darkslategrey darkturquoise darkviolet deeppink deepskyblue dimgray dimgrey dodgerblue
firebrick floralwhite forestgreen fuchsia gainsboro ghostwhite gold goldenrod gray green greenyellow grey honeydew
hotpink indianred indigo ivory khaki lavender lavenderblush lawngreen lemonchiffon lightblue lightcoral lightcyan
lightgoldenrodyellow lightgray lightgreen lightgrey lightpink lightsalmon lightseagreen lightskyblue lightslategray
lightslategrey lightsteelblue lightyellow lime limegreen linen magenta maroon mediumaquamarine mediumblue mediumorchid
mediumpurple mediumseagreen mediumslateblue mediumspringgreen mediumturquoise mediumvioletred midnightblue mintcream
mistyrose moccasin navajowhite navy oldlace olive olivedrab orange orangered orchid palegoldenrod palegreen
paleturquoise palevioletred papayawhip peru pink plum powderblue purple rebeccapurple red rosybrown royalblue
saddlebrown salmon sandybrown seagreen seashell sienna silver skyblue slateblue slategray slategrey snow springgreen
steelblue tan teal thistle tomato turquoise violet wheat white whitesmoke yellow yellowgreen""".split()
COLOUR = re.compile(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch)\(|\b(?:" + "|".join(NAMED) + r")\b", re.I)
PX = re.compile(r"\d*\.?\d+px")
A_SIZE = re.compile(r"(?<![\w.#-])(?:\d*\.\d+|[1-9]\d*)")   # a number that isn't a lone 0
RADIUS = re.compile(r"border(?:-[a-z]+)*-radius")
VAR = re.compile(r"var\([^()]*(?:\([^()]*\)[^()]*)*\)")
JS_COMMENTS = r"/\*.*?\*/|(?<![:\"'`\\])//[^\n]*"   # not the // of "https://"
FORMATTER = r"""\s*["'`](?:currency|percent|decimal|unit|long|short|narrow)["'`]"""   # {style: "currency"} isn't a style
SCRIPT_STYLE = re.compile(r"""(?<![\w$.-])["']?style["']?\s*:(?!%s)""" % FORMATTER +   # style: and "style": (not font-style:)
                          r"|\.style\.(?:[A-Za-z]+\s*[-+]?=(?!=)|setProperty\s*\()|\.style\s*\[[^\]]*\]\s*[-+]?=(?!=)"
                          r"|\.style\s*[-+]?=(?!=)"   # x.style = "left:0" sets the attribute
                          r"""|\bsetAttribute(?:NS\s*\([^,()]*,|\()\s*["'`]style["'`]|\bObject\.assign\(\s*[^,()]*\.style\s*,""")
# colours in a script's strings (the rules are in the docstring)
JS_HEX = re.compile(r"(?<![\w&/#])#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})(?![\w-])")
JS_FUNC = re.compile(r"\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch)\(", re.I)
NAME = re.compile(r"\b(?:" + "|".join(NAMED) + r")\b", re.I)
COLOUR_PROP = r"(?:color|fill|stroke|background|border|outline|shadow|decoration|caret|accent|rule)"
JS_DECL = re.compile(r"(?<![\w-])[a-z-]*" + COLOUR_PROP + r"[a-z-]*\s*:\s*([^;{}]*)")   # fill:red inside a string
# a ternary's or a default's branches, between a colour key and its string: fill: on ? "red" : "blue", c || "red"
_ATOM = r"""(?:"[^"\n]*"|'[^'\n]*'|[^,;{}\n?:|&"'`])"""
TERNARY = r"(?:%s*(?:\?\??|\|\||&&)\s*(?:%s*:\s*)?)*" % (_ATOM, _ATOM)
COLOUR_KEY = re.compile(COLOUR_PROP + r"""[\w-]*["']?\s*(?:[:,]|[!=]?==?)\s*""" + TERNARY + "$", re.I)   # fill: "…", ("stroke", "…")
# a colour attribute in markup written in a string: '<rect fill="red"/>', `<stop stop-color=${c}>`
JS_MARKUP = re.compile(r"""(?<=\s)(?:stop-color|flood-color|lighting-color|fill|stroke|color|bgcolor)\s*=\s*\\?"""
                       r"""(?:"([^"]*)"|'([^']*)'|([^\s"'>\\]+))""", re.I)
# a hex after a plain word and a space is prose ("Issue #252", "Room #101"), not a colour: unless the word is one of CSS's
# that come before a colour (1px solid #fff), or the hex is in a declaration (color: #fff) or a colour key's string
PROSE = re.compile(r"(?<![\w-])([A-Za-z]+)\s+$")
CSS_WORDS = set("""solid dashed dotted double groove ridge inset outset wavy underline overline thin medium thick none
hidden auto center top bottom left right repeat cover contain fixed scroll local at to in""".split())
IN_DECL = re.compile(r"""(?<![\w-])[a-z-]+\s*:[^;{}"'<>]*$""")
NOT_A_COLOUR = re.compile(r"""(?:(?:\$\$?|querySelector(?:All)?|closest|matches|getElementById)\s*\(\s*"""
                          r"""|\b(?:href|hash)["']?\s*(?:[:=]|[!=]==?))\s*$""")   # an id or a fragment
# a page's tags, its style="..." and the attributes that take a colour
TAG = re.compile(r"""<[a-zA-Z][\w:-]*(?:\s+[^\s"'>=/]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'>]+))?)*\s*/?>""")
ATTR = re.compile(r"""\s([^\s"'>=/]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""")
COLOUR_ATTR = ("fill", "stroke", "color", "bgcolor", "stop-color", "flood-color", "lighting-color")
# spacing, weights and motion (#333): the properties that take spacing (positional offsets and scroll-margin/-padding
# aren't: they place a thing or clear a sticky bar, measured from what they clear), a px value in one (a nudge of 3 px
# or less is fine), a bare number (a weight, or the font shorthand's before its size) and a time
SPACING = re.compile(r"(?:padding|margin)(?:-(?:top|right|bottom|left|inline|block)(?:-(?:start|end))?)?"
                     r"|(?:row-|column-|grid-|grid-row-|grid-column-)?gap")
MOTION = re.compile(r"(?:transition|animation)(?:-duration|-delay)?")
PX_SPACE = re.compile(r"(?<![\w.#-])-?(?:\d*\.)?\d+px\b")
NUMBER = re.compile(r"(?<![\w.#/$-])-?(?:\d*\.)?\d+(?![\w.%/(-])")
TIME = re.compile(r"(?<![\w.#-])(?:\d*\.)?\d+m?s\b")
# (#1364) a px font size a script writes: in a declaration (font-size:12px, the font shorthand) or a style object's key
SCRIPT_PX_FONT = re.compile(r"(?:font(?:-size)?|fontSize)[\"'`]?\s*:\s*[\"'`]?[^;\"'`}]*?\d(?:\.\d+)?px")
DISTINCT = ("px font sizes", "radii", "shadows", "px spacing")   # counted by their different values, not their uses

FIX = {
    "colours": "use a colour token from www/css/tokens.css (var(--ink), var(--accent)...); if none fits, add one there, "
               "light and dark",
    "px font sizes": "use a size token from www/css/tokens.css, var(--fs-1) (11.5 px) to var(--fs-7) (34 px), or em",
    "radii": "use a radius token: var(--r-sm), var(--r-md), var(--r-lg), var(--r-pill) or var(--r-chip)",
    "shadows": "use an elevation token: var(--shadow-1) (raised a little) or var(--shadow-2) (floating: menus, dialogs)",
    "px spacing": "use a spacing token, var(--sp-1) (4 px) to var(--sp-7) (48 px), or a nudge of 3 px or less; in a "
                  "script, give the element a class and space it in www/css/app.css",
    "font weights": "use a weight token: var(--fw-regular), var(--fw-medium), var(--fw-semibold) or var(--fw-bold)",
    "durations": "use a motion token: var(--dur-1) (120 ms: hover, press, menus) or var(--dur-2) (200 ms: the drawer), "
                 "with var(--ease-out)",
    "script styles": "give the element a class and style it in www/css/app.css with the tokens, instead of setting "
                     "its style from the script",
    "style attributes": "give the element a class and style it in www/css/app.css with the tokens, instead of a "
                        "style=\"...\" attribute",
}


def rel(path):
    return os.path.relpath(path, ROOT).replace(os.sep, "/")


def blank_comments(text, pattern):
    """the text without its comments, their newlines kept, so line numbers stay right"""
    return re.sub(pattern, lambda m: "\n" * m.group().count("\n"), text, flags=re.S)


def declarations(css, first_line=1):
    """(line, property, value) for every declaration in a stylesheet"""
    css = blank_comments(css, r"/\*.*?\*/")
    for m in re.finditer(r"(?<=[{;])\s*(--[\w-]+|[a-zA-Z-]+)\s*:\s*([^;{}]*)(?=[;}])", css):
        yield first_line + css.count("\n", 0, m.start(1)), m.group(1).lower(), " ".join(m.group(2).split())


def on_scale(prop, value):
    """{what: [value, ...]} that one declaration writes out instead of a spacing, weight or motion token (#333): px
    spacing past a 3 px nudge, a numeric weight, a time other than 0 (quoted text and var() already taken out)"""
    out = {}
    if SPACING.fullmatch(prop):
        out["px spacing"] = [v for v in PX_SPACE.findall(value) if abs(float(v[:-2])) > 3]
    if prop in ("font-weight", "font"):   # the shorthand's weight comes before its size: "600 12px/1.4 ..."
        out["font weights"] = NUMBER.findall(value if prop == "font-weight" else value.split("/")[0])
    if MOTION.fullmatch(prop):
        out["durations"] = [t for t in TIME.findall(value) if float(t.rstrip("ms"))]
    return out


def css_found(css, first_line=1):
    """{what: [(line, value), ...]} for one stylesheet's text"""
    out = {"colours": [], "px font sizes": [], "radii": [], "shadows": [], "px spacing": [], "font weights": [], "durations": []}
    css = re.sub(r"@font-face\s*\{[^{}]*\}", lambda m: "\n" * m.group().count("\n"),   # a font's own weights, not a style's
                 blank_comments(css, r"/\*.*?\*/"))
    for line, prop, value in declarations(css, first_line):
        bare = re.sub(r"\"[^\"]*\"|'[^']*'", '""', value).replace("!important", "").strip()   # content:"✓" and the like
        out["colours"] += [(line, c) for c in COLOUR.findall(re.sub(r"--[\w-]+", "", bare))]   # not var(--red)'s name
        own = VAR.sub("", bare)
        if prop in ("font-size", "font") and PX.search(own):
            out["px font sizes"].append((line, PX.search(own).group()))
        if RADIUS.fullmatch(prop) and A_SIZE.search(own):
            out["radii"].append((line, bare))
        if prop == "box-shadow" and A_SIZE.search(own):
            out["shadows"].append((line, bare))
        for what, values in on_scale(prop, own).items():
            out[what] += [(line, v) for v in values]
    return out


def html_found(html):
    """{what: [(line, value), ...]} for one page: its <style>, its style="..." attributes and its colour attributes"""
    out = {}
    def add(found):
        for what, hits in found.items():
            out.setdefault(what, []).extend(hits)
    for m in re.finditer(r"<style[^>]*>(.*?)</style>", html, re.S | re.I):
        add(css_found(m.group(1), html.count("\n", 0, m.start(1)) + 1))
    markup = re.sub(r"<!--.*?-->|<(style|script)\b[^>]*>.*?</\1\s*>", lambda m: "\n" * m.group().count("\n"), html,
                    flags=re.S | re.I)
    for tag in TAG.finditer(markup):
        for a in ATTR.finditer(tag.group()):
            name, value = a.group(1).lower(), next(v for v in a.group(2, 3, 4) if v is not None)
            line = markup.count("\n", 0, tag.start() + a.start(1)) + 1
            if name == "style":
                out.setdefault("style attributes", []).append((line, f'style="{value}"'))
                add(css_found("{" + value + "}", line))
            elif name in COLOUR_ATTR:
                add({"colours": [(line, c) for c in COLOUR.findall(VAR.sub("", value))]})
    return out


REGEX_AFTER = ("return", "typeof", "case", "in", "of", "void", "delete", "throw", "new", "yield", "await", "do", "else")


def js_strings(js):
    """(offset, text) of every string in a script (comments already blanked): '...', "..." and each text part of a
    template, the strings inside its ${...} on their own. A / where a value can start begins a regex, skipped."""
    out, i, n, prev, inside = [], 0, len(js), "", []   # inside: for each open ${, the depth of braces within it

    def template(i):   # the text from i to the template's end or its next ${
        j = i
        while j < n and js[j] != "`" and not js.startswith("${", j):
            j += 2 if js[j] == "\\" else 1
        out.append((i, js[i:j]))
        return (j + 2, True) if js.startswith("${", j) else (j + 1, False)

    while i < n:
        c = js[i]
        if c in "\"'":
            j = i + 1
            while j < n and js[j] not in (c, "\n"):
                j += 2 if js[j] == "\\" else 1
            out.append((i + 1, js[i + 1:j]))
            i, prev = j + 1, "a"
        elif c == "`" or (c == "}" and inside and inside[-1] == 0):
            if c == "}":
                inside.pop()
            i, opened = template(i + 1)
            if opened:
                inside.append(0)
            prev = "(" if opened else "a"
        elif c == "/" and (prev == "" or prev in REGEX_AFTER or (len(prev) == 1 and prev in "(,=:[!&|?{};+-*%<>~^")):
            j, in_class = i + 1, False
            while j < n and js[j] != "\n" and (js[j] != "/" or in_class):
                if js[j] == "\\":
                    j += 1
                elif js[j] in "[]":
                    in_class = js[j] == "["
                j += 1
            i, prev = j + 1, "a"
        elif js.startswith(("++", "--"), i):   # a++ / 2 divides: no regex starts after ++ or --
            i, prev = i + 2, ")"
        elif c.isalnum() or c in "_$":
            prev = re.match(r"[\w$]+", js[i:]).group()
            i += len(prev)
        else:
            if inside and c in "{}":
                inside[-1] += 1 if c == "{" else -1
            if not c.isspace():
                prev = c
            i += 1
    return out


def prose(text):
    """whether a hex after this text (a string's, up to the hex) is in running prose, as in "Issue #252" """
    word = PROSE.search(text)
    return bool(word) and word.group(1).lower() not in CSS_WORDS and not IN_DECL.search(text)


def js_colours(js):
    """[(line, colour)] written in a script's strings (comments already blanked); the rules are in the docstring"""
    out = []
    for at, s in js_strings(js):
        before = js[max(0, at - 60):at].rstrip("\"'`")   # the code just before the string
        key = COLOUR_KEY.search(before)
        hits = [] if NOT_A_COLOUR.search(before) else [(m.start(), m.group()) for m in JS_HEX.finditer(s)
                                                       if key or not prose(s[:m.start()])]
        hits += [(m.start(), m.group()) for m in JS_FUNC.finditer(s)]
        bare = re.sub(r"--[\w-]+", lambda v: " " * len(v.group()), s)   # var(--red) and "--red" aren't red
        if key:
            hits += [(m.start(), m.group()) for m in NAME.finditer(bare)]
        else:
            hits += [(d.start(1) + m.start(), m.group()) for d in JS_DECL.finditer(bare) for m in NAME.finditer(d.group(1))]
            hits += [(a.start(g) + m.start(), m.group()) for a in JS_MARKUP.finditer(bare) for g in (1, 2, 3)
                     if a.group(g) is not None for m in NAME.finditer(a.group(g))]
        out += [(js.count("\n", 0, at + o) + 1, v) for o, v in sorted(hits)]
    return out


def past_string(js, i):
    """the index just past the string that starts at js[i] (a template's ${...} included)"""
    q, j = js[i], i + 1
    while j < len(js) and js[j] != q:
        if js[j] == "\\":
            j += 1
        elif q == "`" and js.startswith("${", j):
            j = scan(js, j + 2, "}")
        j += 1
    return j + 1


def scan(js, i, stops):
    """the index of the first of stops from i that isn't in a string or in brackets opened after i, or of a bracket
    closing one opened before i, or the end"""
    depth = 0
    while i < len(js):
        c = js[i]
        if c in "\"'`":
            i = past_string(js, i)
            continue
        if depth == 0 and c in stops:
            return i
        depth += (c in "([{") - (c in ")]}")
        if depth < 0:
            return i
        i += 1
    return i


def kebab(name):
    return re.sub(r"[A-Z]", lambda c: "-" + c.group().lower(), name).lower()   # marginTop: margin-top


def style_values(expr):
    """(offset, value) of what a script's expression can set a style to: each string in it, and each number outside
    them as the style would read it (a weight's 500; a margin's 8, which is 8px to el())"""
    bare = re.sub(r""""[^"\n]*"|'[^'\n]*'|`[^`]*`""", lambda m: " " * len(m.group()), expr)
    return js_strings(expr) + [(m.start(), m.group()) for m in NUMBER.finditer(bare)]


def js_objects(js, start, end):
    """(offset, property, expression) for each key of the object literals between start and end: {marginTop: "4px"}"""
    out, i = [], start
    while i < end:
        if js[i] in "\"'`":
            i = past_string(js, i)
        elif js[i] == "{":
            close, k = scan(js, i + 1, "}"), i + 1
            while k < close:
                e = scan(js, k, ",}")
                m = re.match(r"""\s*(?:["'`]([\w-]+)["'`]|([A-Za-z_$][\w$]*))\s*:""", js[k:e])
                if m:
                    out.append((k + m.end(), kebab(m.group(1) or m.group(2)), js[k + m.end():e]))
                k = e + 1
            i = close + 1
        else:
            i += 1
    return out


def js_scale(js):
    """{what: [(line, value), ...]} for the spacing, weights and times a script writes out (comments already blanked):
    in a declaration inside any string ("padding:4px 0", a srcdoc's <style>), and in a style it sets: an object handed
    to el() or Object.assign(x.style, ...) ({gap: "6px", fontWeight: 500}, a ternary's branches there too),
    x.style.marginTop = ... and x.style.setProperty("margin-top", ...)"""
    out = {"px spacing": [], "font weights": [], "durations": []}
    line = lambda at: js.count("\n", 0, at) + 1

    def add(at, prop, values):
        for off, v in values:
            v = v + "px" if re.fullmatch(NUMBER.pattern, v) and SPACING.fullmatch(prop) else VAR.sub("", v)
            for what, hits in on_scale(prop, v).items():
                out[what] += [(line(at + off), h) for h in hits]

    for at, s in js_strings(js):
        if ":" in s:
            for ln, prop, value in declarations("{" + s + "}", line(at)):
                for what, hits in on_scale(prop, VAR.sub("", re.sub(r"\"[^\"]*\"|'[^']*'", '""', value))).items():
                    out[what] += [(ln, h) for h in hits]
    for m in SCRIPT_STYLE.finditer(js):
        one = re.match(r"\.style\.([A-Za-z]+)\s*[-+]?=", m.group())
        if one:   # x.style.marginTop = ...
            add(m.end(), kebab(one.group(1)), style_values(js[m.end():scan(js, m.end(), ";\n,)}")]))
        elif m.group().endswith("("):   # x.style.setProperty("margin-top", ...)
            args = js[m.end():scan(js, m.end(), ")")]
            names = js_strings(args)
            if names:
                add(m.end(), names[0][1].lower(), [(o, v) for o, v in style_values(args) if o > names[0][0] + len(names[0][1])])
        elif not re.search(r"\[|=$|setAttribute", m.group()):   # style: {...} (or a ternary of them), Object.assign(x.style, {...})
            end = scan(js, m.end(), ")" if m.group().startswith("Object") else ",)}")
            for at, prop, expr in js_objects(js, m.end(), end):
                add(at, prop, style_values(expr))
    return {what: sorted(hits, key=lambda h: h[0]) for what, hits in out.items()}


def js_found(js):
    """{what: [(line, value), ...]} for one script"""
    js = blank_comments(js, JS_COMMENTS)
    return {"script styles": [(js.count("\n", 0, m.start()) + 1, m.group()) for m in SCRIPT_STYLE.finditer(js)],
            "colours": js_colours(js), **js_scale(js)}


def files(ext):
    return sorted(glob.glob(os.path.join(ROOT, "www", "**", "*." + ext), recursive=True))


def found():
    """{file: {what: [(line, value), ...]}} over the stylesheets, the pages and the scripts, under www/ at any depth"""
    out = {}
    for path in files("css"):
        if rel(path) != TOKENS:
            with open(path, encoding="utf-8") as f:
                out[rel(path)] = css_found(f.read())
    for path in files("html"):
        with open(path, encoding="utf-8") as f:
            out[rel(path)] = html_found(f.read())
    for path in files("js"):
        with open(path, encoding="utf-8") as f:
            out[rel(path)] = js_found(f.read())
    return {f: {w: h for w, h in c.items() if h} for f, c in out.items()}


def selector_list(text):
    """a selector list split at its own commas, not those inside :is(...) and the like"""
    out, depth, start = [], 0, 0
    for i, c in enumerate(text):
        depth += (c in "([") - (c in ")]")
        if c == "," and depth == 0:
            out.append(text[start:i]); start = i + 1
    return [s.strip() for s in out + [text[start:]]]


def closing(text, i):
    """the index just past the ) that closes the ( before i"""
    depth = 1
    while i < len(text) and depth:
        depth += (text[i] == "(") - (text[i] == ")"); i += 1
    return i


def opened(selector):
    """a selector's alternatives, its :is(...) and :where(...) lists opened up: ":is(a,b):focus" is a:focus and b:focus"""
    m = re.search(r":(?:is|where|matches|-webkit-any|-moz-any)\(", selector)
    if not m:
        return [selector]
    end = closing(selector, m.end())
    return [o for alt in selector_list(selector[m.end():end - 1]) for o in opened(selector[:m.start()] + alt + selector[end:])][:64]


def rings_every(selector):
    """whether a selector reaches whatever has focus, or every element of a kind with it: no class, id or attribute
    narrows it (a :not(...) doesn't), so "a:focus-visible", "body :focus-visible", ":is(button,input):focus" do, and
    ".btn:focus-visible", "svg[role=application]:focus" (a component's) don't"""
    for alt in opened(selector):
        while (m := re.search(r":not\(", alt)):
            alt = alt[:m.start()] + alt[closing(alt, m.end()):]
        if re.search(r":focus(?:-visible)?(?![\w-])", alt) and not re.search(r"[.#\[]", alt):
            return True
    return False


def focus_rings():
    """["file: selector"] for every rule under www/ (stylesheets and pages' <style>, at any depth) that sets an outline
    for every element or every element of a kind that has focus"""
    def text(p):
        with open(p, encoding="utf-8") as f:
            return f.read()
    sources = [(rel(p), text(p)) for p in files("css")]
    sources += [(rel(p), "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", text(p), re.S | re.I))) for p in files("html")]
    rings = []
    for path, css in sources:
        for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", blank_comments(css, r"/\*.*?\*/")):
            if "outline" in m.group(2) and any(rings_every(s) for s in selector_list(m.group(1))):
                rings.append(f"{path}: {' '.join(m.group(1).split())}")
    return rings


def hex6(c):
    c = "".join(c.lower().split())
    return "#" + "".join(ch * 2 for ch in c[1:]) if re.fullmatch(r"#[0-9a-f]{3,4}", c) else c


def token_hint(value):
    """' (the light theme's var(--raised))' when a colour written out is exactly a token's light value"""
    with open(os.path.join(ROOT, TOKENS), encoding="utf-8") as f:
        light = re.search(r":root\s*\{(.*?)\}", blank_comments(f.read(), r"/\*.*?\*/"), re.S)
    pairs = re.findall(r"(--[\w-]+)\s*:\s*([^;]+)", light.group(1) if light else "")
    first = lambda v: re.sub(r"^light-dark\(\s*([^,]+),.*", r"\1", v.strip())   # a light-dark() pair's light value (#254)
    names = [p for p, v in pairs if hex6(first(v)) == hex6(value)]
    return f" (the light theme's {' or '.join(f'var({p})' for p in names[:3])})" if names else ""


def count(what, hits):
    return len({v for _, v in hits}) if what in DISTINCT else len(hits)


def where(what, hits):
    """where to look: each line and its value (a colour that is a token's light value says which), or for the distinct
    counts each value with its first line, the rarest first (a new one is used once)"""
    if what not in DISTINCT:
        hint = token_hint if what == "colours" else lambda v: ""
        return "; ".join(f"line {line}: {v}{hint(v)}" for line, v in hits[:40]) + (" ..." if len(hits) > 40 else "")
    first, uses = {}, {}
    for line, v in hits:
        first.setdefault(v, line); uses[v] = uses.get(v, 0) + 1
    return "; ".join(f"{v} (line {first[v]}, {uses[v]} use{'s' if uses[v] > 1 else ''})" for v in sorted(first, key=lambda v: (uses[v], first[v]))[:8]) + " ..."


# The direction's colour and type rules (#1318), which tokens.css's comments state: one family, Inter; the accent for
# controls only, never a chart's mark; --range for a reference band only; a kind's --c-* for that kind only; --crit
# held where it is. Each reads every declaration under www/ (uses()), tokens.css included.
SERIF = re.compile(r"(?<![\w-])(?:ui-)?serif\b|\b(?:georgia|times|cambria|garamond|palatino|baskerville|charter|didot|"
                   r"bodoni|constantia|book antiqua|iowan|merriweather|lora|playfair|caslon|minion|hoefler|charis|"
                   r"crimson|libre caslon|lucida bright|century schoolbook)\b", re.I)
PAINT = ("fill", "stroke", "stop-color", "flood-color", "lighting-color")
ACCENT = re.compile(r"var\(\s*--accent(?:-fill)?\s*[,)]")
# a chart's own controls drawn in the accent: the period strip's window, its grips and the grip with focus (chartkit.js),
# the chart picker's stage outline and its ring (#1266), and the featured trend's zoom strip's window, grips and the grip
# with focus (chartkit.js ckZoom, #1316)
ACCENT_MARKS = re.compile(r"\.(?:sb-win|sb-grip|sb-a|sb-b|cc-stage|cc-ring|zm-win|zm-grip|zm-a|zm-b)(?![\w-])")
RANGE = re.compile(r"var\(\s*--range\s*[,)]")
# the reference band, its key, the range strip (#1268), and the heatmap's cell in range and its key's swatch (#1300, by
# way of --hm-in)
RANGE_RULES = {".refband", ".legend i.refband", ".ck-pos-band", "#hm", ".hm-legend"}
KIND = re.compile(r"var\(\s*--c-[a-z]+\s*[,)]")
# the rules that draw a kind in its colour: a lab's line, points and range strip (its band, the band's end ticks and its dot), a
# procedure's shape on the heatmap, the journal's severity bar and slider and its body map's regions, the Labs chart's key to a
# value's line; the featured trend's ring (.pt.hollow, #1316)
KIND_RULES = {".line", ".pt", ".pt.hollow", ".ck-pos-band", ".ck-pos-edge", ".ck-pos-dot", "#hm .hm-proc", ".jsev-bar span", ".jsev-in input",
              ".jbody .jreg.on", ".jbmap .jreg.has", ".legend i.lab-key"}
# the scripts and pages that show the records by kind (#611): the Timeline's kinds (util-app.js), the chart kit, Labs and its
# ledger, the journal, cycle tracking, Body and activity's lab results, an import's review of what it found
KIND_FILES = {"www/js/util-app.js", "www/js/chartkit.js", "www/js/trends.js", "www/js/lab-ledger.js", "www/js/journal.js",
              "www/js/cycle.js", "www/js/health.js", "www/js/import-jobs.js", "www/js/import-records.js"}
STATUS_WORDS = re.compile(r"warn|caution|alert|danger|error|offline|\blate\b|banner|callout|\bbtn\b", re.I)   # a status, not a kind
CRIT = re.compile(r"var\(\s*--crit(?:-fill)?\s*[,)]")
# file: var(--crit) and var(--crit-fill) uses, today's. Red is for out of range or wrong: lower a number when a change
# brings it down; a new use goes through review, and the number with it. (#1321) auth.css's four: sign-in's error line
# and plain-HTTP warning (three, moved from app.css) and a field marked invalid (copied from app.css, which keeps it).
# (#1321, cold-load 2b) the page sheets' (PAGE_SHEETS), app.css's till then (owner OK 2026-12-18)
CRIT_ALLOWED = {"www/css/app.css": 32, "www/css/records.css": 3, "www/css/sources.css": 3, "www/css/settings.css": 1, "www/css/share.css": 1,   # weakened: app.css +1 for .sg-ended (#1598: rolled-back or stuck update banner)
                "www/css/auth.css": 4, "www/css/summary.css": 3, "www/js/core.js": 1, "www/js/heatmap.js": 2,
                "www/js/timeline.js": 1, "www/js/trends.js": 2}


def layered_rules(css):
    """(#1321) (context, selector, declarations) for each style rule of a stylesheet, in its order: context the @layer
    and @media blocks it's in, outermost first. Comments are taken out and each part's whitespace collapsed; a statement
    at-rule ("@layer reset, tokens;") isn't a rule, and a string's braces are its own"""
    css, out, ctx, buf, i = blank_comments(css, r"/\*.*?\*/"), [], [], [], 0
    one = lambda text: " ".join(text.split())
    while i < len(css):
        c = css[i]
        if c in "\"'":
            j = css.index(c, i + 1)
            buf.append(css[i:j + 1])
            i = j + 1
            continue
        if c == "{":
            head, buf = one("".join(buf)), []
            if head.startswith("@"):
                ctx.append(head)
            else:   # a style rule: its declarations to its "}" (strings skipped)
                j, body = i + 1, []
                while css[j] != "}":
                    k = css.index(css[j], j + 1) + 1 if css[j] in "\"'" else j + 1
                    body.append(css[j:k])
                    j = k
                out.append((tuple(ctx), head, one("".join(body))))
                i = j
        elif c == "}":
            ctx.pop()
            buf = []
        elif c == ";" and not ctx:
            buf = []
        else:
            buf.append(c)
        i += 1
    return out


def www_texts():
    """[(path, text)] for every stylesheet (tokens.css too), page and script under www/"""
    out = []
    for ext in ("css", "html", "js"):
        for path in files(ext):
            with open(path, encoding="utf-8") as f:
                out.append((rel(path), f.read()))
    return out


def css_rules(css, first_line=1):
    """(line, selector, property, value) for every declaration in a stylesheet's rules, the selector on one line"""
    css = blank_comments(css, r"/\*.*?\*/")
    for m in re.finditer(r"([^{}]*)\{([^{}]*)\}", css):
        sel = " ".join(m.group(1).split())
        for line, prop, value in declarations("{" + m.group(2) + "}", first_line + css.count("\n", 0, m.start(2))):
            yield line, sel, prop, value


def uses(texts):
    """(path, line, where, property, value) for every declaration and colour attribute under www/: a stylesheet's and a
    page's <style> rules (where: the selector), a page's style="..." and colour attributes (where: the tag), and in a
    script (where: "a script") each var(--...), a paint key or attribute (fill: "...", setAttribute("stroke", ...),
    "fill:..." in a string) and a font (font: or fontFamily: in an object or a string, x.font = ...)"""
    out = []
    for path, text in texts:
        if path.endswith(".css"):
            out += [(path, *u) for u in css_rules(text)]
        elif path.endswith(".html"):
            for m in re.finditer(r"<style[^>]*>(.*?)</style>", text, re.S | re.I):
                out += [(path, *u) for u in css_rules(m.group(1), text.count("\n", 0, m.start(1)) + 1)]
            markup = re.sub(r"<!--.*?-->|<(style|script)\b[^>]*>.*?</\1\s*>", lambda m: "\n" * m.group().count("\n"), text,
                            flags=re.S | re.I)
            for tag in TAG.finditer(markup):
                name = re.match(r"<([\w:-]+)", tag.group()).group(1)
                for a in ATTR.finditer(tag.group()):
                    attr, value = a.group(1).lower(), next(v for v in a.group(2, 3, 4) if v is not None)
                    line = markup.count("\n", 0, tag.start() + a.start(1)) + 1
                    if attr == "style":
                        out += [(path, line, f"<{name} style>", p, v) for _, p, v in declarations("{" + value + "}")]
                    elif attr in PAINT:
                        out.append((path, line, f"<{name}>", attr, value))
        else:
            js = blank_comments(text, JS_COMMENTS)
            line = lambda i: js.count("\n", 0, i) + 1
            for m in re.finditer(r"var\(\s*--[\w-]+\s*[,)]", js):   # where: its line, for the words around it
                at = js.rfind("\n", 0, m.start()) + 1
                out.append((path, line(m.start()), "script: " + js[at:js.find("\n", m.start()) % (len(js) + 1)].strip()[:160], "",
                            m.group()))
            for m in re.finditer(r"""\b(fill|stroke|stop-?[cC]olor)["']?\s*[:=,]\s*([^,;}\n]{0,80})""", js):
                out.append((path, line(m.start()), "a script", m.group(1).lower(), m.group(2)))
            for m in re.finditer(r"""(?:\bfont(?:-family|Family)?["']?\s*:|\.font(?:Family)?\s*=)\s*([^;}\n]*)""", js):
                out.append((path, line(m.start()), "a script", "font", m.group(1)))
    return out


def rule_breaks(texts):
    """{rule: ["path line N: where { property: value }", ...]} for each of the direction's colour and type rules"""
    out = {"one family": [], "data not in the accent": [], "range is a band": [], "kinds only": []}
    say = lambda u: f"{u[0]} line {u[1]}: {u[2]} {{ {u[3] + ': ' if u[3] else ''}{u[4]} }}"
    for u in uses(texts):
        path, _, where, prop, value = u
        rule = not where.startswith(("script", "a script", "<"))   # a stylesheet's or a <style>'s rule, not a script or a tag
        if (prop in ("font-family", "font") or prop.startswith("--font")) and SERIF.search(VAR.sub("", value)):
            out["one family"].append(say(u))
        if prop in PAINT and ACCENT.search(value) and not (rule and all(ACCENT_MARKS.search(s) for s in selector_list(where))):
            out["data not in the accent"].append(say(u))
        if where.startswith("a script"):
            continue   # a script's paint key or font: its var()s are each read on their own too
        if RANGE.search(value) and not (rule and set(selector_list(where)) <= RANGE_RULES):
            out["range is a band"].append(say(u))
        if KIND.search(value) and not (set(selector_list(where)) <= KIND_RULES if rule else
                                       path in KIND_FILES and not STATUS_WORDS.search(where + " " + value)):
            out["kinds only"].append(say(u))
    return out


def crit_counts(texts):
    """{path: var(--crit) and var(--crit-fill) uses}, comments skipped, tokens.css's own declaration not counted"""
    out = {}
    for path, text in texts:
        bare = blank_comments(text, JS_COMMENTS if path.endswith(".js") else r"/\*.*?\*/|<!--.*?-->")
        n = len(CRIT.findall(bare))
        if n:
            out[path] = n
    return out

# (#1321, cold-load 2) a page's own stylesheet: app.css's pages-layer rules that page alone can match, which it alone
# links, right after app.css (sharing.html: before summary.css). {sheet: its page}
PAGE_SHEETS = {"records.css": "index.html", "sources.css": "sources.html", "settings.css": "settings.html", "sharing.css": "sharing.html",
               "share.css": "share.html"}
SHARED_SHEETS = ("tokens.css", "base.css", "app.css", "auth.css", "summary.css")


def css_links(page):
    """the stylesheets www/<page> links, in order ("tokens.css", …)"""
    with open(os.path.join(ROOT, "www", page), encoding="utf-8") as f:
        return re.findall(r'<link rel="stylesheet" href="(?:\.\./)?css/([\w.-]+)">', f.read())


def app_pages():
    """the pages that link app.css ("index.html", …)"""
    return [rel(p)[4:] for p in files("html") if "app.css" in css_links(rel(p)[4:])]


def page_files(page):
    """(#1321) the texts a page is made of: its markup and every script it runs, those it inserts too (the records
    page's tabs' scripts, app.js's TAB_FILES; the upload dialog's, which drop.js inserts on a page that loads it)"""
    def read(*p):
        with open(os.path.join(ROOT, "www", *p), encoding="utf-8") as f:
            return f.read()
    html = read(page)
    names = re.findall(r'<script src="(?:\.\./)?js/([\w-]+)\.js"', html)
    if page == "index.html":
        tabs = re.search(r"(?m)^const TAB_FILES = (\{.*\});", read("js", "app.js"))
        names += [f for fs in (json.loads(tabs.group(1)).values() if tabs else ()) for f in fs]
    if "drop" in names:
        names += re.findall(r'"js/([\w-]+)\.js"', re.search(r"for \(const s of \[([^\]]*)\]\) await script", read("js", "drop.js")).group(1))
    return [html] + [read("js", n + ".js") for n in dict.fromkeys(names)]


def top_split(text, seps=",", strip=True):
    """text cut at each of seps outside brackets, parentheses and strings"""
    out, depth, buf, quote = [], 0, [], None
    for c in text:
        if quote:
            quote = None if c == quote else quote
        elif c in seps and depth == 0:
            out.append("".join(buf))
            buf = []
            continue
        elif c in "\"'":
            quote = c
        elif c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
        buf.append(c)
    out.append("".join(buf))
    return [p.strip() for p in out] if strip else out


def compounds(selector):
    """a selector's compound selectors, left to right (its combinators dropped)"""
    return [c for c in top_split(selector, " >+~\n\t") if c]


PSEUDO_ELEMENTS = ("before", "after", "first-line", "first-letter")   # (with one colon, as CSS 2 wrote them)


def simple_parts(compound):
    """[(kind, name, argument)] of a compound selector: kind "el", "*", "id", "class", "attr", "pc" (a pseudo-class)
    or "pe" (a pseudo-element); argument the text in a functional one's parentheses, else None"""
    out, i = [], 0
    while i < len(compound):
        c = compound[i]
        m = re.compile(r"-?[_a-zA-Z][\w-]*").match(compound, i + (c in "#.:"))
        if c == "*":
            out.append(("*", "*", None))
            i += 1
        elif c == "[":
            j = top_split(compound[i + 1:], "]", strip=False)[0]
            out.append(("attr", j, None))
            i += len(j) + 2
        elif c in "#.":
            out.append(("id" if c == "#" else "class", m.group(), None))
            i = m.end()
        elif c == ":":
            pe = compound.startswith("::", i)
            m = re.compile(r"-?[_a-zA-Z][\w-]*").match(compound, i + 1 + pe)
            j, arg = m.end(), None
            if compound[j:j + 1] == "(":
                arg = top_split(compound[j + 1:], ")", strip=False)[0]
                j += len(arg) + 2
            out.append(("pe" if pe or m.group() in PSEUDO_ELEMENTS else "pc", m.group().lower(), arg))
            i = j
        else:
            m = re.compile(r"-?[_a-zA-Z][\w-]*").match(compound, i)
            out.append(("el", m.group().lower(), None))
            i = m.end()
    return out


ALTERNATIVES = ("is", "where", "not", "matches", "-webkit-any", "-moz-any")   # pseudo-classes taking selectors as alternatives


def specificity(selector):
    """(ids, classes, elements) as CSS counts them: :where() nothing, :is(), :not() and :has() their most specific
    argument, :nth-child(An+B of S) a class and S's"""
    a = b = c = 0
    for comp in compounds(selector):
        for kind, name, arg in simple_parts(comp):
            if kind == "id":
                a += 1
            elif kind in ("class", "attr"):
                b += 1
            elif kind in ("el", "pe"):
                c += 1
            elif kind == "pc" and name == "where":
                pass
            elif kind == "pc" and (name in ALTERNATIVES or name == "has"):
                x = max(specificity(s) for s in top_split(arg))
                a, b, c = a + x[0], b + x[1], c + x[2]
            elif kind == "pc":
                x = max(specificity(s) for s in top_split(arg.split(" of ", 1)[1])) if arg and " of " in arg else (0, 0, 0)
                a, b, c = a + x[0], b + 1 + x[1], c + x[2]
    return a, b, c


def subject(selector):
    """the classes (".x"), ids ("#x") and element names of a selector's right-most compound, those its :is() or
    :where() alternatives each name too, not those of a :not(); empty: it could be any element"""
    out = set()
    for kind, name, arg in simple_parts(compounds(selector)[-1]):
        if kind in ("id", "class"):
            out.add(("#" if kind == "id" else ".") + name)
        elif kind == "el":
            out.add(name)
        elif kind == "pc" and name in ALTERNATIVES and name != "not":
            alts = [subject(s) for s in top_split(arg)]
            out |= set().union(*alts) if all(alts) else set()
    return out


def required_names(selector):
    """the classes and ids (by name) an element, or one around or beside it, must have for selector to match: not
    those in an :is(), :where() or :not(), each an alternative or a refusal; those in a :has() are"""
    out = set()
    for comp in compounds(selector):
        for kind, name, arg in simple_parts(comp):
            if kind in ("id", "class"):
                out.add(name)
            elif kind == "pc" and name == "has":
                out |= set().union(*(required_names(s) for s in top_split(arg)))
    return out


BOX_SIDES = {"top": {"top"}, "right": {"right"}, "bottom": {"bottom"}, "left": {"left"}, "inline": {"left", "right"},
             "block": {"top", "bottom"}, "inline-start": {"left", "right"}, "inline-end": {"left", "right"},
             "block-start": {"top", "bottom"}, "block-end": {"top", "bottom"}}
SIDE_WORDS = "|".join(sorted(BOX_SIDES, key=len, reverse=True))
# a shorthand and what it sets beyond the properties its name starts (border and border-left-color are found by name)
SETS_TOO = {"font": ("line-height",), "gap": ("row-gap", "column-gap"), "grid-gap": ("gap", "row-gap", "column-gap"),
            "place-items": ("align-items", "justify-items"), "place-content": ("align-content", "justify-content"),
            "place-self": ("align-self", "justify-self"), "flex-flow": ("flex-direction", "flex-wrap"),
            "grid": ("grid-template-rows", "grid-template-columns", "grid-template-areas", "grid-auto-rows", "grid-auto-columns", "grid-auto-flow"),
            "grid-area": ("grid-row-start", "grid-row-end", "grid-column-start", "grid-column-end", "grid-row", "grid-column"),
            "columns": ("column-width", "column-count"), "white-space": ("text-wrap", "text-wrap-mode", "white-space-collapse"),
            "contain-intrinsic-size": ("contain-intrinsic-width", "contain-intrinsic-height", "contain-intrinsic-inline-size", "contain-intrinsic-block-size"),
            "width": ("inline-size",), "height": ("block-size",), "min-width": ("min-inline-size",), "min-height": ("min-block-size",),
            "max-width": ("max-inline-size",), "max-height": ("max-block-size",)}


def property_parts(prop):
    """what a property sets, as box sides: margin-inline -> {margin-left, margin-right}, border -> every side's width,
    style and colour, border-radius every corner; any other, itself"""
    p = re.sub(r"^-(?:webkit|moz|ms)-", "", prop.lower())
    for f in ("margin", "padding", "scroll-margin", "scroll-padding", "inset"):
        m = re.fullmatch(re.escape(f) + r"(?:-(%s))?" % SIDE_WORDS, p)
        if m:
            return {f"{f}-{s}" for s in BOX_SIDES.get(m.group(1), {"top", "right", "bottom", "left"})}
    if p in ("top", "right", "bottom", "left"):
        return {"inset-" + p}
    m = re.fullmatch(r"border(?:-(%s))?(?:-(width|style|color))?" % SIDE_WORDS, p)
    if m:
        return {f"border-{s}-{k}" for s in BOX_SIDES.get(m.group(1), {"top", "right", "bottom", "left"})
                for k in ([m.group(2)] if m.group(2) else ["width", "style", "color"])}
    m = re.fullmatch(r"border(?:-(top|bottom)-(left|right)|-((?:start|end)-(?:start|end)))?-radius", p)
    if m:
        return {f"radius-{m.group(1)}-{m.group(2)}"} if m.group(1) else {f"radius-{v}-{h}" for v in ("top", "bottom") for h in ("left", "right")}
    return {p}


def properties_meet(p, q):
    """whether two declarations' properties set something in common: the same one, one the other's shorthand
    (margin and margin-top, border and border-left-color, font and font-size or line-height, inset and top, gap and
    row-gap, place-items and align-items, overflow and overflow-x), or the same side in logical and physical words"""
    a, b = (re.sub(r"^-(?:webkit|moz|ms)-", "", x.lower()) for x in (p, q))
    return (a == b or "all" in (a, b) or a.startswith(b + "-") or b.startswith(a + "-") or b in SETS_TOO.get(a, ())
            or a in SETS_TOO.get(b, ()) or bool(property_parts(a) & property_parts(b)))


def declared(body):
    """the properties a rule's declarations set"""
    return {d.split(":", 1)[0].strip().lower() for d in top_split(body, ";") if ":" in d}


def order_pairs(sheet_rules, app_rules):
    """(#1321) [(rule of a page sheet, rule of app.css)] whose order decides an element's style: a selector of each
    as specific as one of the other's, their right-most compounds sharing a class, an id or an element name, and a
    property in common. app_rules: layered_rules(app.css), its pages layer's counted (in any @media), not a @keyframes'
    steps. A selector whose right-most compound names none (.x>*) is left to the browser checks (page_sheets_check)"""
    app, by_spec = [], {}
    for r in app_rules:
        if r[0][:1] == ("@layer pages",) and not any(c.startswith("@keyframes") for c in r[0]):
            for s in top_split(r[1]):
                by_spec.setdefault(specificity(s), []).append((len(app), subject(s)))
            app.append((r, declared(r[2])))
    out = []
    for m in sheet_rules:
        hits, props = set(), declared(m[2])
        for s in top_split(m[1]):
            mine = subject(s)
            hits |= {n for n, theirs in by_spec.get(specificity(s), ()) if mine & theirs}
        out += [(m, app[n][0]) for n in sorted(hits) if any(properties_meet(p, q) for p in props for q in app[n][1])]
    return out


class CssTokens(unittest.TestCase):
    def test_the_token_file_holds_only_tokens(self):
        with open(os.path.join(ROOT, TOKENS), encoding="utf-8") as f:
            css = f.read()
        other = [f"line {line}: {prop}" for line, prop, _ in declarations(css) if not prop.startswith("--") and prop != "color-scheme"]
        self.assertEqual(other, [], f"{TOKENS} holds the tokens (custom properties) and color-scheme only; "
                                    "style elements in www/css/app.css")
        self.assertRegex(css, r"^(?:\s|/\*(?s:.*?)\*/)*@layer reset, tokens, base, components, pages, utilities;",
                         "tokens.css declares the layers' order first (every page loads it first)")

    def test_container_queries_move_with_the_text_size(self):   # #1462
        """a container query switches a layout at a width, so one in px switches at the same width however large the text, while its
        words need room that grows with it: each width is in rem (or em), and a px part is allowed only where it's added to
        one in em (calc(450px + 14em): the fixed strips beside the words)"""
        bad = []
        for path in files("css"):
            with open(path, encoding="utf-8") as f:
                css = blank_comments(f.read(), r"/\*.*?\*/")
            for m in re.finditer(r"@container\b([^{]*)\{", css):
                cond = m.group(1)
                if re.search(r"\d\s*px", cond) and not re.search(r"calc\([^)]*\d\s*r?em\b", cond):
                    bad.append(f"{rel(path)} line {css.count(chr(10), 0, m.start()) + 1}: @container{cond.rstrip()}")
        self.assertEqual(bad, [], "a container query's width is in rem or em, so it moves with the text size (#1462)")

    def test_one_focus_ring(self):
        """the ring for whatever has keyboard focus is one rule, in base.css, which every page loads (#310): no stylesheet
        or page's <style>, in a subfolder too, rings focus again for every element or every element of a kind (a
        component's own ring is fine), in a list (:is(button,input):focus-visible) or under another (body :focus-visible)
        included (#321)"""
        self.assertEqual(focus_rings(), ["www/css/base.css: :where(:focus-visible)"],
                         "one focus ring, in www/css/base.css; a page or component sets its own only to look different")
        for path in files("html"):
            with open(path, encoding="utf-8") as f:
                links = re.findall(r'<link rel="stylesheet" href="(?:\.\./)?css/([\w.-]+)">', f.read())
            self.assertEqual(links[:2], ["tokens.css", "base.css"], f"{rel(path)} loads tokens.css, then base.css, first")

    def test_sign_in_sheet_is_the_apps_own_rules(self):   # #1321
        """sign-in and setup load auth.css instead of app.css (#1321: a cold load paints them sooner): app.css's own
        rules they use, copied word for word, each in its layer and @media and in app.css's order, and their own .auth
        rules, which are only there. A rule changed or moved in app.css and not in auth.css fails here; a transition
        copied brings app.css's reduced-motion rule with it"""
        self.assertEqual(layered_rules('/* a{b:c} */ @layer a, b;\n@layer a {\n.x { color : var(--ink) ;\n }\n'
                                       '@media (max-width:640px),(pointer:coarse){ .y{a:b} .z::before{content:"}"} }\n}\n.q{d:e}'),
                         [(("@layer a",), ".x", "color : var(--ink) ;"), (("@layer a", "@media (max-width:640px),(pointer:coarse)"), ".y", "a:b"),
                          (("@layer a", "@media (max-width:640px),(pointer:coarse)"), ".z::before", 'content:"}"'), ((), ".q", "d:e")])
        with open(os.path.join(ROOT, "www", "css", "app.css"), encoding="utf-8") as f:
            app_css = f.read()
        with open(os.path.join(ROOT, "www", "css", "auth.css"), encoding="utf-8") as f:
            auth_css = f.read()
        order = re.search(r"(?m)^@layer [\w, ]+;", app_css).group()
        self.assertRegex(auth_css, r"^(?:\s|/\*(?s:.*?)\*/)*" + re.escape(order), "auth.css starts with app.css's layers' order")
        app, auth = layered_rules(app_css), layered_rules(auth_css)
        self.assertEqual([r for r in auth if not r[0] or not r[0][0].startswith("@layer ")], [], "every rule of auth.css in a layer")
        self.assertEqual([r for r in auth if ".auth" not in r[1] and r not in app], [],
                         "a rule changed in app.css: change it in www/css/auth.css too")
        # and in app.css's order (in a layer, of two rules as specific the later wins): each found after the last
        at, unordered = -1, []
        for r in (r for r in auth if ".auth" not in r[1] and r in app):
            try:
                at = app.index(r, at + 1)
            except ValueError:
                unordered.append(r[1])
        self.assertEqual(unordered, [], "auth.css's copies out of app.css's order: put them as app.css has them")
        self.assertEqual([r for r in app if ".auth" in r[1]], [], "sign-in's and setup's own rules (.auth) are in auth.css only")
        calm = next(r for r in app if r[0][-1].startswith("@media (prefers-reduced-motion"))
        if any(re.search(r"(?<![\w-])(?:transition|animation)(?![\w-])", d) for _, _, d in auth):
            self.assertIn(calm, auth, "a transition or animation in auth.css comes with app.css's reduced-motion rule")
        for path in files("html"):
            with open(path, encoding="utf-8") as f:
                links = re.findall(r'<link rel="stylesheet" href="(?:\.\./)?css/([\w.-]+)">', f.read())
            if rel(path) in ("www/login.html", "www/setup.html"):
                self.assertEqual(links, ["tokens.css", "base.css", "auth.css"], rel(path))
            else:
                self.assertNotIn("auth.css", links, rel(path))

    def test_no_more_raw_values_than_allowed(self):
        now, problems = found(), []
        for path in sorted(set(now) | set(ALLOWED)):
            have, allowed = now.get(path, {}), ALLOWED.get(path, {})
            for what in sorted(set(have) | set(allowed)):
                n, cap = count(what, have.get(what, [])), allowed.get(what, 0)
                if n > cap:
                    problems.append(f"{path}: {n} {what}, {cap} allowed ({where(what, have[what])}). Instead, {FIX[what]}. "
                                    "Don't raise the number in tests/test_css_tokens.py to let a new one in.")
                elif n < cap:
                    problems.append(f"{path}: {what} down to {n} from {cap}, thank you. Lower ALLOWED[{path!r}][{what!r}] "
                                    f"to {n} in tests/test_css_tokens.py, so it stays down.")
        self.assertEqual(problems, [], "\n" + "\n".join(problems))

    def test_the_allow_list_names_files_that_exist(self):
        for path in ALLOWED:
            self.assertTrue(os.path.isfile(os.path.join(ROOT, path)), f"{path} in ALLOWED: no such file (take it out)")
            self.assertNotEqual(path, TOKENS, "tokens.css isn't counted: it's where the values belong")

    def test_the_counter_finds_what_it_should(self):
        css = """.a{color:#fff;background:rgba(0,0,0,.1);border:1px solid red;content:"red";stroke:var(--red)}
.b{font-size:13px;font:600 12px/1.4 system-ui;font-size:1.1em;font-size:13px!important;border-radius:8px;border-top-left-radius:0}
.c{border-radius:var(--r);border-radius:8px;box-shadow:none;box-shadow:0 1px 2px var(--ring);box-shadow:var(--lift)}
@media (forced-colors:active){.d:hover{color:CanvasText;border-color:currentColor;fill:var(--ink)}}"""
        got = {w: count(w, h) for w, h in css_found(css).items()}
        self.assertEqual(got, {"colours": 3, "px font sizes": 2, "radii": 1, "shadows": 1, "px spacing": 0, "font weights": 1,
                               "durations": 0})
        js = 'el("p", {style: {color: "var(--ink2)"}}); x.style.left = "4px"; if (x.style.left == "") {}\n' \
             '// el("i", {style: {}})\nx.style.setProperty("--w", w); fetch("https://example.test/"); y.style.top = 0 /* .style.x = 1 */'
        self.assertEqual(len(SCRIPT_STYLE.findall(blank_comments(js, JS_COMMENTS))), 4)

    def test_no_way_round_it_in_scripts(self):   # #307
        styles = ['el("p", {"style": {color: "var(--ink)"}})', "el('p', {'style': 'left:0'})", 'p.setAttribute("style", s)',
                  "p.setAttributeNS(null, 'style', s)", "Object.assign(p.style, {left: 0})", 'p.style["left"] = x',
                  "p.style[k] = v", "p.style.left += 4", "el('p', {style: ''})"]
        for js in styles:
            self.assertEqual(len(js_found(js)["script styles"]), 1, js)
        for js in ['n.toLocaleString(undefined, {style: "currency", currency: "USD"})', "new Intl.NumberFormat(u, {style: 'percent'})",
                   'new Intl.RelativeTimeFormat(u, {style: "narrow"})', '{unit: "kilogram", style: `unit`}', 'p.textContent = "font-style: italic"',
                   'if (p.style[k] === v) {}', "el('p', {fontStyle: 1})", "if (p.style == s) {}"]:
            self.assertEqual(js_found(js)["script styles"], [], js)

        colours = {'el("svg:rect", {fill: "#ff0000"})': ["#ff0000"], 'el("i", {stroke: "white"})': ["white"],
                   'r.setAttribute("stroke", "Black")': ["Black"], "el('i', {'stop-color': '#0f08'})": ["#0f08"],
                   'p.style.backgroundColor = "tomato"': ["tomato"], 'el("p", {style: "border:1px solid red;color:var(--ink)"})': ["red"],
                   'el("rect", {style: `fill:${on ? "#abc" : "rgb(1 2 3)"}`})': ["#abc", "rgb("],
                   'f.srcdoc = `<style>body{color:#111}</style>${html}<p style="color:hsl(0 0% 0%)">`': ["#111", "hsl("],
                   "const C = ['#123456', '#12345678']": ["#123456", "#12345678"]}
        for js, want in colours.items():
            self.assertEqual([v for _, v in js_found(js)["colours"]], want, js)
        for js in ['$("#add").onclick = go', "document.querySelector('#bed .x')", 'p.closest("#fade")', 'a.href = "#cafe"',
                   'el("a", {href: "#deed"})', 'if (location.hash === "#face") {}', 'el("p", {id: "add-form", text: "#add-form"})',
                   'p.textContent = "&#160;"', 'go("page.html#abc"); go("/#abc")', 'el("a", {href: "#list"})', '"#abcde #fade2"',
                   'el("input", {placeholder: "e.g. Red patch, 3 cm, left forearm"})', 'el("p", {class: "tag red"})',
                   'p.textContent = "white blood cells"', 's.replace(/["\']#fff/g, "")', '// fill: "#fff"\n/* stroke: "red" */',
                   'el("i", {fill: "var(--red)", style: "fill:var(--red);background:color-mix(in srgb, var(--muted) 12%, transparent)"})',
                   'el("rect", {fill: "transparent", stroke: "currentColor"})']:
            self.assertEqual(js_found(js)["colours"], [], js)
        self.assertEqual(js_found('a = 1;\nb = `x ${c ? `y` : "z"}`;\nel("i", {fill: "#f00"})')["colours"], [(3, "#f00")],
                         "a template inside a template keeps the strings in step, and the lines right")

    def test_no_way_round_it_in_scripts_either(self):   # #321
        for js in ['x.style = "left:0"', "x.style += ';top:0'", "x.style=s"]:
            self.assertEqual(len(js_found(js)["script styles"]), 1, js)
        colours = {'el("i", {fill: on ? "red" : "blue"})': ["red", "blue"],
                   'x.style.color = on ? "red" : "blue"': ["red", "blue"],
                   'r.setAttribute("stroke", k === "a" ? "White" : a && b ? "black" : "navy")': ["White", "black", "navy"],
                   'el("i", {fill: c || "red", stroke: c ?? "#abc"})': ["red", "#abc"],
                   """const m = '<svg><rect width="4" fill="red"/></svg>'""": ["red"],
                   'f.srcdoc = `<stop stop-color=${c}><text x="0" fill=\'White\' stroke=navy>`': ["White", "navy"],
                   'q = "<rect fill=\\"red\\">"': ["red"],
                   'i++ / 2; el("i", {fill: "#f00"}); n-- / 2; el("i", {fill: "red"})': ["#f00", "red"],
                   'el("i", {style: {border: "1px solid #fff"}}); x.style.outline = "auto #123"': ["#fff", "#123"],
                   'const B = "1px dashed #abc", C = "color: see #def", D = "#999"': ["#abc", "#def", "#999"]}
        for js, want in colours.items():
            self.assertEqual([v for _, v in js_found(js)["colours"]], want, js)
        for js in ['el("p", {text: "Issue #252"})', 'say(`Fixed in issue #252, Room #101 at ${t}`)', "p.textContent = 'Bed #12a'",
                   'el("i", {fill: on ? "var(--red)" : "none", title: on ? "Red" : "Blue"})', 'go("?color=red")',
                   """const m = '<p class="red" title="white">'""", 'n = a++ / 2 + b; s = "Issue #fab"']:
            self.assertEqual(js_found(js)["colours"], [], js)

    def test_spacing_weights_and_durations(self):   # #333
        found_in = lambda css: {w: [v for _, v in h] for w, h in css_found(css).items() if w in ("px spacing", "font weights", "durations") and h}
        for css, want in {".a{margin:7px}": {"px spacing": ["7px"]}, ".a{font-weight:550}": {"font weights": ["550"]},
                          ".a{transition:.3s}": {"durations": [".3s"]}, ".a{padding:var(--sp-2) 10px;gap:6px 0}": {"px spacing": ["10px", "6px"]},
                          ".a{margin-top:-5px;row-gap:12px}": {"px spacing": ["-5px", "12px"]},
                          ".a{font:600 12px/1.4 var(--font-ui)}": {"font weights": ["600"]},
                          ".a{transition:opacity var(--dur-1) var(--ease-out),transform 150ms;animation-delay:2s}": {"durations": ["150ms", "2s"]}}.items():
            self.assertEqual(found_in(css), want, css)
        for css in [".a{margin:1px}", ".a{margin:var(--sp-2)}", ".a{padding:2px 3px 0;margin:-3px 0 -1px}", ".a{gap:calc(var(--sp-2) + 1px)}",
                    ".a{top:7px;left:10px;inset:5px;scroll-padding-top:44px;scroll-margin-top:30px}", ".a{font-weight:var(--fw-bold)}",
                    ".a{font-weight:bold;font:var(--fs-3)/1.45 var(--font-ui)}", ".a{transition-duration:0s;transition:none;animation:spin var(--dur-2) linear}",
                    ".a{width:7px;border:5px solid;line-height:1.5;font-size:var(--fs-2)}",
                    "@font-face{font-family:x;font-weight:100 900;src:url(x.woff2)}@font-face{font-family:y;font-weight:700}"]:
            self.assertEqual(found_in(css), {}, css)
        # pages: a <style> and a style attribute
        got = html_found('<style>p{margin:7px}</style><p style="font-weight:550;transition:.3s;padding:1px">')
        self.assertEqual([(w, [v for _, v in got[w]]) for w in ("px spacing", "font weights", "durations")],
                         [("px spacing", ["7px"]), ("font weights", ["550"]), ("durations", [".3s"])])
        # scripts: an object handed to el(), a style string, a declaration in any string, x.style.x =, setProperty
        js_in = lambda js: {w: [v for _, v in h] for w, h in js_found(js).items() if w in ("px spacing", "font weights", "durations") and h}
        for js, want in {'el("p", {style: {margin: "7px"}})': {"px spacing": ["7px"]},
                         'el("p", {style: {marginTop: "4px", gap: on ? "10px" : "6px", fontWeight: 550}})': {"px spacing": ["4px", "10px", "6px"], "font weights": ["550"]},
                         'el("p", {"style": {"padding-left": 18, transition: "opacity .3s"}})': {"px spacing": ["18px"], "durations": [".3s"]},
                         "el('i', {style: 'fill:var(--ink);font-weight:600;margin:0 7px'})": {"px spacing": ["7px"], "font weights": ["600"]},
                         'f.srcdoc = `<style>body{margin:14px}</style>${h}`': {"px spacing": ["14px"]},
                         'x.style.marginLeft = 8 + "px"; y.style.transition = "all .3s"': {"px spacing": ["8px"], "durations": [".3s"]},
                         'x.style.setProperty("margin-top", "7px")': {"px spacing": ["7px"]},
                         'Object.assign(x.style, {padding: "5px 2px"})': {"px spacing": ["5px"]},
                         'el("dd", {style: k ? {fontWeight: "700"} : null})': {"font weights": ["700"]}}.items():
            self.assertEqual(js_in(js), want, js)
        for js in ['el("p", {style: {margin: 0, marginTop: "1px", padding: "var(--sp-2) 3px", fontWeight: "var(--fw-bold)"}})',
                   'el("p", {class: "mt-2", style: {left: x + "px", top: "7px", width: "7px"}})', 'x.style.scrollPaddingTop = h + 4 + "px"',
                   '{type: "line", data: d, gap: 45, width: 2}', 'el("p", {text: "Leave 7px, a weight of 550 and .3s"})',
                   'el("p", {style: {transition: "none", animationDuration: "0s"}})', 'x.style.setProperty("--w", "7px")']:
            self.assertEqual(js_in(js), {}, js)

    def test_the_focus_ring_check_finds_what_it_should(self):   # #321
        for sel in ["*:focus", "a:focus-visible", ":where(:focus-visible)", ":is(button,input):focus-visible", "body :focus-visible",
                    "main :where(a, .x):focus", "button:not(.plain):focus-visible", "label:has(>input:focus-visible)"]:
            self.assertTrue(rings_every(sel), sel)
        for sel in [".btn:focus-visible", "svg[role=application]:focus-visible", "#add:focus", ":is(.a, .b):focus",
                    "form:focus-within", "input:not(:focus)", "a:hover"]:
            self.assertFalse(rings_every(sel), sel)
        self.assertEqual(selector_list(":is(button,input):focus-visible, .a , b"), [":is(button,input):focus-visible", ".a", "b"])
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            for path, text in {"www/css/base.css": ":where(:focus-visible){outline:2px solid}",
                               "www/css/kit/x.css": ".a:focus{outline:0}:is(button,input):focus-visible{outline:1px solid}",
                               "www/kit/p.html": "<style>body :focus-visible{outline:none}</style>"}.items():
                os.makedirs(os.path.dirname(os.path.join(tmp, path)), exist_ok=True)
                with open(os.path.join(tmp, path), "w", encoding="utf-8") as f:
                    f.write(text)
            with mock.patch.object(sys.modules[__name__], "ROOT", tmp):
                self.assertEqual(focus_rings(), ["www/css/base.css: :where(:focus-visible)",
                                                 "www/css/kit/x.css: :is(button,input):focus-visible",
                                                 "www/kit/p.html: body :focus-visible"])

    def test_no_way_round_it_in_pages(self):   # #307
        html = """<!doctype html><meta name="theme-color" content="#f9f9f7"><style>p{color:#fff}</style>
<p style="color:#f00;margin:0">a</p><div style='border-radius:3px; font-size:11px'>b</div>
<svg><path fill="red" stroke="var(--ink)"/><path fill=none stroke=#00ff00 /></svg>
<!-- <p style="color:red"> --><p>Never write style="..." here, or a fill="red"</p><p title="a > b" style="top:0">c</p>"""
        got = html_found(html)
        self.assertEqual(got["style attributes"], [(2, 'style="color:#f00;margin:0"'), (2, "style=\"border-radius:3px; font-size:11px\""),
                                                   (4, 'style="top:0"')])
        self.assertEqual(got["colours"], [(1, "#fff"), (2, "#f00"), (3, "red"), (3, "#00ff00")])
        self.assertEqual((got["radii"], got["px font sizes"]), ([(2, "3px")], [(2, "11px")]))

    def test_no_way_round_it_in_subfolders(self):   # #307
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            for path, text in {"www/css/kit/x.css": ".a{color:#f00}", "www/js/charts/y.js": 'el("rect", {fill: "#f00"})',
                               "www/kit/p.html": '<p style="top:0">', "www/css/tokens.css": ":root{--ink:#f00}"}.items():
                os.makedirs(os.path.dirname(os.path.join(tmp, path)), exist_ok=True)
                with open(os.path.join(tmp, path), "w", encoding="utf-8") as f:
                    f.write(text)
            with mock.patch.object(sys.modules[__name__], "ROOT", tmp):
                self.assertEqual(found(), {"www/css/kit/x.css": {"colours": [(1, "#f00")]},
                                           "www/js/charts/y.js": {"colours": [(1, "#f00")]},
                                           "www/kit/p.html": {"style attributes": [(1, 'style="top:0"')]}})
                self.assertEqual(where("colours", [(1, "#f00"), (2, "#FF0000")]),
                                 "line 1: #f00 (the light theme's var(--ink)); line 2: #FF0000 (the light theme's var(--ink))")

    def test_type_scale_in_rem(self):   # #1364: text follows the root and the browser's text size
        with open(os.path.join(ROOT, TOKENS), encoding="utf-8") as f:
            sizes = dict(re.findall(r"--fs-(\d):\s*([^;]+);", f.read()))
        self.assertEqual(sorted(sizes), list("1234567"))
        for n, px in zip("1234567", (11.5, 12.5, 14, 15.5, 19, 26, 34)):   # today's look at a 16 px root
            self.assertTrue(sizes[n].endswith("rem"), f"--fs-{n} is {sizes[n]}: give it in rem")
            self.assertAlmostEqual(float(sizes[n][:-3]) * 16, px, places=3)

    def test_no_px_font_in_scripts(self):   # #1364: a frame or style a script writes follows the text size too
        found = []
        for path in files("js"):
            with open(path, encoding="utf-8") as f:
                js = blank_comments(f.read(), JS_COMMENTS)
            found += [f"{rel(path)}: {m}" for m in SCRIPT_PX_FONT.findall(js)]
        self.assertEqual(found, [])

    def test_script_px_font_forms(self):   # #1364: every way a script names a px font size, a style object's key too
        for said in ('font-size:12px', '"font: 600 13px Inter"', 'style: {fontSize: "12px"}', "{'font-size': '12.5px'}",
                     '{"font-size": "12px"}', 'fontSize: `9px`'):
            self.assertTrue(SCRIPT_PX_FONT.search(said), said)
        for said in ('getComputedStyle(e).fontSize', 'font-size:var(--fs-2)', "fontSize: '1.2em'", 'font: inherit; width: 12px'):
            self.assertFalse(SCRIPT_PX_FONT.search(said), said)

    def test_one_family(self):   # #1318
        """Inter is the one family (#253): no font-family, font shorthand or --font-* token names a serif face or serif"""
        self.assertEqual(rule_breaks(www_texts())["one family"], [], "Inter is the one family: use var(--font-ui) or "
                         "var(--font-display), never a serif face (the wordmark's serif is in its image, tools/make_*.py)")

    def test_data_not_in_the_accent(self):   # #1318
        """a chart's marks are never in the accent (#334): an SVG fill or stroke in var(--accent) only on a chart's own
        controls (ACCENT_MARKS), never in a script or a page's attribute"""
        self.assertEqual(rule_breaks(www_texts())["data not in the accent"], [], "--accent is for controls: draw data in "
                         "its kind's --c-*, --measure or a neutral ink, a mark under the pointer in --mark-sel")

    def test_range_is_a_band(self):   # #1318
        """--range is the reference band's wash: only in RANGE_RULES (the band, its key, the range strip, a heatmap cell in range)"""
        self.assertEqual(rule_breaks(www_texts())["range is a band"], [], "--range is a reference range's band only: a "
                         "banner or a control takes --hover with a --ring edge, a selection --accent-fill")

    def test_kinds_only(self):   # #1318, #611
        """a kind's --c-* means that kind and nothing else: in a stylesheet only in KIND_RULES, in a script or a page only
        in KIND_FILES (the records' views), and never on a line about a warning, a banner or a .btn (a chart's point
        with role "button" is the kind's own mark)"""
        self.assertEqual(rule_breaks(www_texts())["kinds only"], [], "a --c-* colour is a kind of record's: a warning takes "
                         "--warn, a control --accent; a new chart rule drawing a kind goes in KIND_RULES")

    def test_red_where_it_is(self):   # #1318
        """var(--crit) (out of range, or wrong) may only get rarer, per file, as the raw values do"""
        now, problems = crit_counts(www_texts()), []
        for path in sorted(set(now) | set(CRIT_ALLOWED)):
            n, cap = now.get(path, 0), CRIT_ALLOWED.get(path, 0)
            if n > cap:
                problems.append(f"{path}: {n} uses of var(--crit), {cap} allowed. Red is for out of range or wrong only: a "
                                "warning takes --warn, a control --accent. A new flag that is red raises the number in review.")
            elif n < cap:
                problems.append(f"{path}: var(--crit) down to {n} from {cap}. Lower CRIT_ALLOWED[{path!r}] to {n} in "
                                "tests/test_css_tokens.py.")
        self.assertEqual(problems, [], "\n" + "\n".join(problems))

    def test_the_colour_rules_catch_what_they_should(self):   # #1318
        """each rule fails when it's broken on purpose, and lets the right thing by"""
        breaks = lambda path, text: {r: len(v) for r, v in rule_breaks([(path, text)]).items() if v}
        for path, text, rule in [("www/css/app.css", ".a{font-family:Georgia,serif}", "one family"),
                                 ("www/css/app.css", ".a{font:600 14px/1.4 \"Source Serif 4\"}", "one family"),
                                 ("www/css/tokens.css", ":root{--font-ui:ui-serif,system-ui}", "one family"),
                                 ("www/js/x.js", 'el("p", {style: {fontFamily: "Times New Roman"}})', "one family"),
                                 ("www/css/app.css", ".ck-line{fill:var(--accent)}", "data not in the accent"),
                                 ("www/css/app.css", ".sb-win,.ck-line{stroke:var(--accent-fill)}", "data not in the accent"),
                                 ("www/js/x.js", 'el("svg:circle", {fill: on ? "var(--accent)" : "none"})', "data not in the accent"),
                                 ("www/js/x.js", 'c.setAttribute("stroke", "var(--accent)")', "data not in the accent"),
                                 ("www/index.html", '<svg><path stroke="var(--accent)"/></svg>', "data not in the accent"),
                                 ("www/css/app.css", ".btn{background:var(--range)}", "range is a band"),
                                 ("www/css/app.css", ".refband,.btn{fill:var(--range)}", "range is a band"),
                                 ("www/js/trends.js", 'el("rect", {fill: "var(--range)"})', "range is a band"),
                                 ("www/css/app.css", ".warn{border-color:var(--c-study)}", "kinds only"),
                                 ("www/js/backups.js", 'el("span", {class: "tag", style: {color: "var(--c-study)"}})', "kinds only"),
                                 ("www/js/trends.js", 'el("p", {class: "warn", style: {borderColor: "var(--c-study)"}})', "kinds only")]:
            self.assertEqual(breaks(path, text), {rule: 1}, text)
        for path, text in [("www/css/app.css", ".a{font-family:var(--font-ui);font:var(--fs-3)/1.4 Inter,sans-serif}"),
                           ("www/css/app.css", ".sb-win{fill:color-mix(in srgb,var(--accent) 12%,transparent)}.cc-stage polygon{stroke:var(--accent)}"),
                           ("www/css/app.css", ".tab[aria-selected=true]{color:var(--accent);border-color:var(--accent)}"),
                           ("www/css/app.css", ".refband{fill:var(--range)}.legend i.refband{background:var(--range)}"),
                           ("www/css/app.css", ".line{stroke:var(--c-lab)}/* .warn{color:var(--c-study)} */"),
                           ("www/js/journal.js", 'el("i", {fill: "var(--c-journal)", role: "button"})')]:
            self.assertEqual(breaks(path, text), {}, text)
        self.assertEqual(crit_counts([("www/js/x.js", 'a = "var(--crit)"; // var(--crit)\nb = "var(--crit-fill)"'),
                                      ("www/css/x.css", "/* var(--crit) */.a{color:var(--crit)}")]),
                         {"www/js/x.js": 2, "www/css/x.css": 1})

    def test_a_page_sheet_is_linked_by_its_page_alone_after_app_css(self):   # #1321, cold-load 2
        """each sheet of PAGE_SHEETS is its page's, linked right after app.css (sharing.html's before summary.css), by
        no other page; it starts with app.css's layers' order and holds only pages-layer rules; and every stylesheet
        but the shared ones is a page's"""
        with open(os.path.join(ROOT, "www", "css", "app.css"), encoding="utf-8") as f:
            order = re.search(r"(?m)^@layer [\w, ]+;", f.read()).group()
        for sheet, page in PAGE_SHEETS.items():
            path = os.path.join(ROOT, "www", "css", sheet)
            self.assertTrue(os.path.isfile(path), f"www/css/{sheet}: no such file")
            self.assertEqual(css_links(page), ["tokens.css", "base.css", "app.css", sheet] + (["summary.css"] if page == "sharing.html" else []),
                             f"{page} links tokens.css, base.css, app.css, then its own {sheet}")
            for other in (rel(p)[4:] for p in files("html")):
                if other != page:
                    self.assertNotIn(sheet, css_links(other), f"{other} links {page}'s own {sheet}")
            with open(path, encoding="utf-8") as f:
                text = f.read()
            self.assertRegex(text, r"^(?:\s|/\*(?s:.*?)\*/)*" + re.escape(order), f"{sheet} starts with app.css's layers' order")
            self.assertEqual([r for r in layered_rules(text) if r[0][:1] != ("@layer pages",)], [], f"every rule of {sheet} in @layer pages")
        for path in files("css"):
            name = os.path.basename(path)
            self.assertTrue(name in SHARED_SHEETS or name in PAGE_SHEETS, f"{rel(path)}: a stylesheet no page's own (PAGE_SHEETS) and none shared")

    def test_a_page_sheet_holds_only_its_pages_rules(self):   # #1321, cold-load 2
        """every selector of a page sheet's rules needs a class or an id (not one it refuses or offers as an
        alternative) that its page's files name, a whole word, and no other page's do: its markup and its scripts,
        those it inserts too (page_files)"""
        self.assertEqual(sorted(required_names(".a:not(.b) :is(.c,.d)>#e:has(.f)")), ["a", "e", "f"])
        self.assertEqual(sorted(re.findall(r"el\(\s*\"script\"", "\n".join(t for _, t in www_texts() if _.endswith(".js")))), ['el("script"'] * 2,
                         "a script inserting scripts: page_files reads app.js's TAB_FILES and drop.js's list; add a third there")
        words = {p: set(re.findall(r"[\w-]+", "\n".join(page_files(p)))) for p in app_pages()}
        for sheet, page in PAGE_SHEETS.items():
            with open(os.path.join(ROOT, "www", "css", sheet), encoding="utf-8") as f:
                rules = layered_rules(f.read())
            others = set().union(*(w for p, w in words.items() if p != page))
            loose = [s for _, sel, _ in rules for s in top_split(sel) if not required_names(s) & words[page] - others]
            self.assertEqual(loose, [], f"{sheet}: a rule another page can match stays in app.css")

    def test_doc_suggest_row_keeps_layout(self):   # #1973
        """In a wrapping Inbox row (.doc-list>li:has(>.doc-suggest)), .doc-row must use flex-basis 0 and width:auto so
        its base width:100% doesn't push the checkbox, row and Mark filed onto separate lines, and .doc-suggest must
        indent to the title column both with and without .doc-pick."""
        with open(os.path.join(ROOT, "www", "css", "records.css"), encoding="utf-8") as f:
            rules = layered_rules(f.read())
        by_sel = {sel: body for _, sel, body in rules}
        row = by_sel[".doc-list>li>.doc-row"]
        self.assertIn("flex:1 1 0", row)
        self.assertIn("min-width:0", row)
        self.assertIn("width:auto", row)
        suggest = by_sel[".doc-suggest"]
        self.assertIn("calc(var(--sp-2) + var(--fs-3) + var(--sp-3))", suggest)
        picked = by_sel[".doc-list>li:has(>.doc-pick)>.doc-suggest"]
        self.assertIn("padding-left:calc(var(--sp-1) + var(--sp-5) + var(--sp-1) + var(--sp-2) + var(--fs-3) + var(--sp-3))", picked)

    def test_add_shows_in_forced_colours(self):
        """Add in the sidebar is filled with the bar's ink, which forced colours make the text's own: there its ground is
        a button's, so its + and caret show."""
        with open(os.path.join(ROOT, "www", "css", "app.css"), encoding="utf-8") as f:
            forced = [body for at, sel, body in layered_rules(f.read()) if "forced-colors" in str(at) and "#addMenuBtn:is(" in sel]
        self.assertEqual([("background:ButtonFace" in b, "color:ButtonText" in b) for b in forced], [(True, True)])

    def test_a_share_links_history_heads_sit_over_their_values(self):
        """On a share link's Lab results only the list's own last heading (Results) is at the right, not the last one of
        a test's history, a table inside it."""
        with open(os.path.join(ROOT, "www", "css", "app.css"), encoding="utf-8") as f:
            right = [sel for _, sel, body in layered_rules(f.read()) if ".share-latest" in sel and "last-child" in sel and "text-align:right" in body]
        self.assertEqual(right, [".share-latest td.share-n,.share-latest>thead th:last-child"])

    def test_a_long_test_name_wraps_on_a_share_link(self):
        """A share link's Lab results: a test's name on one line up to a width, then wrapped, a long word too, so the table
        stays inside its card; on a phone and printed, inside its own column."""
        with open(os.path.join(ROOT, "www", "css", "share.css"), encoding="utf-8") as f:
            rules = [(str(at), body) for at, sel, body in layered_rules(f.read()) if sel == ".share-latest .share-open"]
        self.assertEqual(len(rules), 3, rules)
        for want in ("max-width:18rem", "white-space:normal", "overflow-wrap:anywhere"):
            self.assertIn(want, rules[0][1])
        self.assertEqual([("640px" in at, "print" in at, body) for at, body in rules[1:]], [(True, False, "max-width:100%"), (False, True, "max-width:100%")])

    def test_the_visit_summarys_buttons_have_room_between_them(self):
        """Questions and notes for this visit: Add a question, Add a note and Add from since the last visit apart, as in
        the appointment's drawer, where .btn's own margin spaces them (none in an .acct page)."""
        with open(os.path.join(ROOT, "www", "css", "summary.css"), encoding="utf-8") as f:
            by_sel = {sel: body for _, sel, body in layered_rules(f.read())}
        self.assertEqual(by_sel.get("#sumPrep .prep-adds"), "display:flex;flex-wrap:wrap;gap:var(--sp-2)")

    def test_a_supply_rows_name_stays_whole(self):
        """On Medications' Supply a ledger row's name has a width to start from, so on a narrow screen the count wraps
        under it; from the ledger's own basis of 0 the count took its room and the name broke every two or three letters."""
        with open(os.path.join(ROOT, "www", "css", "app.css"), encoding="utf-8") as f:
            ledger = {sel: body for _, sel, body in layered_rules(f.read())}
        self.assertIn("flex:1 1 0", ledger[".ov-row:not(.ov-out>*)>.n"])
        self.assertIn("flex:1 1 9em", ledger[".ov-row.sup-row:not(.ov-out>*)>.n"])   # (a class more than the ledger's: it wins)

    def test_no_page_sheet_rule_depends_on_its_order_against_app_css(self):   # #1321, cold-load 2
        """a rule of a page sheet comes after every rule of app.css now: none may meet one of app.css's pages layer on
        a property (or its shorthand) with a selector as specific whose right-most compound shares a class, an id or an
        element, where which comes later decides an element's style"""
        L = layered_rules
        self.assertEqual(len(order_pairs(L("@layer pages{.lt-row>svg{width:1px}}"), L("@layer pages{svg.ck-pos{width:2px}}"))), 1)
        self.assertEqual(order_pairs(L("@layer pages{.a .b{color:x}}"), L("@layer pages{.c .d{color:y}}")), [])
        self.assertEqual(len(order_pairs(L("@layer pages{.a .b{margin-top:0}}"), L("@layer pages{@media (x){.c>.b{margin:1px}}}"))), 1)
        self.assertEqual(len(order_pairs(L("@layer pages{.a .b{margin-inline-start:0}}"), L("@layer pages{.c b.b{margin-left:1px}}"))), 0)   # (more specific)
        self.assertEqual(len(order_pairs(L("@layer pages{.a b{margin-inline-start:0}}"), L("@layer pages{.c b{margin-left:1px}}"))), 1)
        self.assertEqual(order_pairs(L("@layer pages{.a .b{color:x}}"), L("@layer pages{.c .b:hover{color:y}}")), [])   # (more specific)
        self.assertEqual(order_pairs(L("@layer pages{.a .b{color:x}}"), L("@layer utilities{.b .q{color:y}}")), [])   # (another layer)
        with open(os.path.join(ROOT, "www", "css", "app.css"), encoding="utf-8") as f:
            app = layered_rules(f.read())
        for sheet in PAGE_SHEETS:
            with open(os.path.join(ROOT, "www", "css", sheet), encoding="utf-8") as f:
                pairs = order_pairs(layered_rules(f.read()), app)
            self.assertEqual([f"{m[1]}{{{m[2]}}} and app.css's {s[1]}{{{s[2]}}}" for m, s in pairs], [],
                             f"{sheet}: this rule's place against app.css's decides an element's style: keep it in app.css")

    def test_offsite_choice_hint_overrides_utilities_margin_reset(self):   # #1321, #156
        """p.hint.ofs-choice-hint carries both classes: .ofs-dlg .ofs-choice-hint must follow .ofs-dlg :is(.hint,.ofs-err)
        inside app.css's @layer utilities so margin:0 doesn't drop its left indent."""
        with open(os.path.join(ROOT, "www", "css", "app.css"), encoding="utf-8") as f:
            app = layered_rules(f.read())
        with open(os.path.join(ROOT, "www", "css", "settings.css"), encoding="utf-8") as f:
            settings = layered_rules(f.read())
        self.assertEqual([s for _, s, _ in settings if s == ".ofs-dlg .ofs-choice-hint"], [])
        util = [(s, d) for ctx, s, d in app if "@layer utilities" in ctx]
        reset_i = next(i for i, (s, d) in enumerate(util) if s == ".ofs-dlg :is(.hint,.ofs-err)" and "margin:0" in d)
        hint_i = next((i for i, (s, d) in enumerate(util) if s == ".ofs-dlg .ofs-choice-hint" and "margin-left:" in d), -1)
        self.assertGreater(hint_i, reset_i, ".ofs-dlg .ofs-choice-hint must follow .ofs-dlg :is(.hint,.ofs-err) in @layer utilities")


if __name__ == "__main__":
    if "--counts" in sys.argv[1:]:
        print("ALLOWED = {")
        for path, c in found().items():
            if c:
                print(f"    {path!r}: {{" + ", ".join(f"{w!r}: {count(w, h)}" for w, h in c.items()) + "},")
        print("}")
        sys.exit(0)
    unittest.main(verbosity=2)
