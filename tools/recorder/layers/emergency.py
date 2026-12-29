"""The emergency card (routes_emergency): what GET /api/profiles/{pid}/emergency suggests from the records and says on
the card, and, once a card is saved, its PDFs (POST .../emergency/pdf) and the image's file name (POST .../image).
Nothing where there is neither a saved card nor anything to suggest."""
import canon

NAME = "emergency"

# a made-up code of the smallest size, as the page sends one it drew from the view's text
QR = ["".join("1" if (row * 7 + col * 3) % 5 < 2 else "0" for col in range(21)) for row in range(21)]


def record(run):
    from server import ecard, emergency, settings, summary
    db, pid, uid = run.db, run.pid, run.uid
    name = db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()["name"]
    card = ecard.check(settings.stored(db, "profile", pid).get("emergency.card") or {})
    suggestions, gone = emergency.offered(card, emergency.suggestions(db, pid, uid))
    if not card["saved"] and not suggestions:
        return None
    view = emergency.view(card, name, summary.date_format(db, uid))
    out = {"suggestions": suggestions, "gone": gone, "view": view, "version": ecard.version(card)}
    if card["saved"]:
        qr = QR if view["qr"].get("on") else None
        out["pdfs"] = [{"paper": paper, "form": form, "filename": emergency.filename(view, "pdf", form),
                        "pdf": canon.pdf(emergency.render_pdf(view, paper, form, code))}
                       for paper, form, code in (("letter", "page", qr), ("a4", "page", None), ("letter", "wallet", qr))]
        out["image"] = emergency.filename(view, "png")
    return out
