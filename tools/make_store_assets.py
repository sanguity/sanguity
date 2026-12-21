#!/usr/bin/env python3
"""Draws the app stores' pictures in docs/stores/ (#1757): the icons from the mark (docs/logo/sanguity-mark.svg), the
CasaOS thumbnail in the banner's layout (tools/make_banner.py), and the screenshots, taken fresh from the fictional
demo data the way tools/screenshots.py takes the README's: a throwaway install in a temporary folder, deleted after
the run, in dark mode, with the browser's clock on the demo's last morning.

  pip install -r requirements-dev.txt && playwright install chromium
  python3 tools/make_store_assets.py

Writes, in place of whatever docs/stores/ held:
  icon.svg                    the mark with a 10% margin round it (CasaOS's icon; attached for TrueNAS)
  icon-1024.png, -512, -256   the mark on a transparent square, a 10% margin round it (icon-512: TrueNAS's and
                              Unraid's icon; icon-1024: attached for TrueNAS)
  thumbnail-1200x630.png      the banner's layout (CasaOS's thumbnail)
  screenshot-N-1280x800.png   the pages in SHOTS, in order, at 1440 x 900 scaled down (every store's screenshots)
  gallery-N-2160x1350.png     the same pictures at 1.5x (attached for TrueNAS; Umbrel's gallery, once it's taken up)
deploy/store.yaml names the ones the stores link, and deploy/stores.py writes them into each store's files. Draw them
again in a release that changes those pages or the logo; run python3 deploy/stores.py after changing SHOTS.
"""
import base64, pathlib, shutil, sys, tempfile, time

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import make_banner, make_icons, screenshots  # noqa: E402  (the banner's layout, the icons' drawing, the demo install)

OUT = ROOT / "docs" / "stores"
MARK = ROOT / "docs" / "logo" / "sanguity-mark.svg"
SHOTS = ["overview", "documents", "trends", "timeline", "costs"]   # deploy/store.yaml's screenshots, in its order
PAGES = {**screenshots.TABS, "documents": ("documents", "")}
LOADED = {"documents": "typeof docList !== 'undefined' && docList !== null && Array.isArray(docList.docs)"}   # its list, asked for once the tab is drawn
BOOTED = "typeof booted !== 'undefined' && booted && tabsAllIn"
ICONS = (1024, 512, 256)
SHARE = 0.8   # of an icon's side the mark's 64-unit box takes: a 10% margin round it
SCREEN, GALLERY, THUMB = (1280, 800), (2160, 1350), (1200, 630)
BANNER = (2000, 1050)   # the banner's layout (make_banner draws it 2000 x 1000) at the thumbnail's shape, scaled 0.6


def icon_svg(mark):
    """The mark with the icons' margin round it: its 64-unit viewBox widened by 8 on each side."""
    if mark.count('viewBox="0 0 64 64"') != 1:
        sys.exit("docs/logo/sanguity-mark.svg: its viewBox isn't 0 0 64 64")
    return mark.replace('viewBox="0 0 64 64"', 'viewBox="-8 -8 80 80"')


def scaled(browser, png, out, size):
    """The PNG at png drawn at size (w, h) px by the browser, as a PNG at out."""
    w, h = size
    page = browser.new_page(viewport={"width": w, "height": h})
    data = base64.b64encode(png.read_bytes()).decode("ascii")
    page.set_content(f'<html><body style="margin:0"><img style="display:block;width:{w}px;height:{h}px" '
                     f'src="data:image/png;base64,{data}" alt=""></body></html>')
    page.wait_for_function("document.images[0].complete && document.images[0].naturalWidth > 0")
    page.screenshot(path=str(out))
    page.close()


def show(page, base, name):
    """The page SHOTS calls name, drawn and settled; stops the run if its tab isn't the one shown."""
    tab, setup = PAGES[name]
    page.goto(base + "/")
    page.wait_for_function(BOOTED, timeout=30000)
    page.evaluate(f"switchTab('{tab}')")
    if setup:
        page.evaluate(setup)
    if name in LOADED:
        page.wait_for_function(LOADED[name], timeout=15000)
    page.wait_for_timeout(700)
    shown = page.evaluate("state.tab")
    if shown != tab:
        sys.exit(f"{name}: the {tab} tab wasn't shown ({shown} was)")


def demo_profile():
    """The demo profile, added as Settings adds it (server/demo.py add), its records ending on the demo's last day: with
    every part of a profile's own the demo brings (the documents' catalogue, visit prep, appeals...), which the setup
    build screenshots.py shows has none of. Owned by screenshots.py's account, which is taken off the setup build's
    profile, so every page opens this one. -> its id"""
    import datetime
    from server import db as dbm, demo
    db = dbm.connect()
    try:
        uid = db.execute("SELECT id FROM users WHERE username=?", (screenshots.USER,)).fetchone()[0]
        pid = demo.add(db, uid, end=datetime.date.fromisoformat(screenshots.END))
        db.execute("DELETE FROM memberships WHERE user_id=? AND profile_id<>?", (uid, pid))
        return pid
    finally:
        db.close()


def main():
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="sanguity-store-"))
    stage, shots = tmp / "stores", tmp / "shots"
    stage.mkdir()
    shots.mkdir()
    srv, base = screenshots.start(str(tmp))
    try:
        demo_profile()
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = make_banner.context(browser, viewport={"width": screenshots.W, "height": screenshots.H},
                                      device_scale_factor=GALLERY[0] / screenshots.W)
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/login.html")
            page.fill("#u", screenshots.USER)
            page.fill("#p", screenshots.PW)
            page.click("#b")
            page.wait_for_function(BOOTED, timeout=30000)
            for n, name in enumerate(SHOTS, 1):
                show(page, base, name)
                big = stage / f"gallery-{n}-{GALLERY[0]}x{GALLERY[1]}.png"
                page.screenshot(path=str(big))
                scaled(browser, big, stage / f"screenshot-{n}-{SCREEN[0]}x{SCREEN[1]}.png", SCREEN)
            ctx.close()
            errors += make_banner.capture(browser, base, shots)
            make_banner.compose(browser, shots, tmp / "banner.png", *BANNER)
            scaled(browser, tmp / "banner.png", stage / f"thumbnail-{THUMB[0]}x{THUMB[1]}.png", THUMB)
            mark = MARK.read_text(encoding="utf-8")
            (stage / "icon.svg").write_text(icon_svg(mark), encoding="utf-8")
            for size in ICONS:
                make_icons.draw(browser, mark, str(stage / f"icon-{size}.png"), size, None, SHARE)
            browser.close()
            if errors:
                sys.exit("script errors while taking the stores' screenshots: " + "; ".join(errors))
        OUT.mkdir(exist_ok=True)
        for old in OUT.iterdir():
            old.unlink()
        for new in sorted(stage.iterdir()):
            shutil.move(str(new), str(OUT / new.name))
            print("wrote", (OUT / new.name).relative_to(ROOT))
    finally:
        srv.should_exit = True
        time.sleep(0.3)
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
