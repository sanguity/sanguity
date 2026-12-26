"""Direction controls in text (#1747): the invisible characters that embed, override, isolate or mark a direction
(U+202A-U+202E, U+2066-U+2069, U+200E, U+200F, U+061C). U+202E, the right-to-left override, turns the letters after it
round, so a name shows other than as typed: on a share link's page, a medication's could read as another. They're left
out of a medication's fields as they're saved, of what the share page is sent and of the emergency card; the pages
leave them out of every text they show (www/js/util.js, plainText), so text stored with them before shows as typed.
Right-to-left letters themselves are kept: an Arabic or Hebrew name shows as typed without them."""
import re

CONTROLS = re.compile("[؜‎‏‪-‮⁦-⁩]")


def strip(text):
    """text without its direction controls."""
    return CONTROLS.sub("", text)


# ---------------------------------------------------------------- a name in the app's own words (the phone app's)

QUOTES = re.compile(r'["“”„‟«»＂〝〞]')


def quoted(name, most=80):
    """A name of a file's, or one it gives, told from the app's own words: on one line, in quotes, with none inside to end them."""
    text = " ".join(strip(QUOTES.sub("", name)).split()) if isinstance(name, str) else ""
    return f"“{text if len(text) <= most else text[:most - 1].rstrip() + '…'}”"
