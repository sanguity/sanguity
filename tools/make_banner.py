#!/usr/bin/env python3
"""Draws docs/logo/sanguity-banner.png (2000 x 1000), the repository's social preview on GitHub and the picture for a
showcase post: the wordmark and headline over the social preview's burgundy-to-blue glow, beside the Labs chart on a
desktop and Body and activity on a phone.

  pip install -r requirements-dev.txt && playwright install chromium
  python3 tools/make_banner.py

The two screenshots are taken fresh from the fictional demo data, the way tools/screenshots.py takes the README's (a
throwaway install in a temporary folder, deleted after the run), so a new banner shows the interface as it is. Draw it
again when the interface changes. GitHub's social preview is uploaded by hand: Settings → General → Social preview
(2:1, under 1 MB).
"""
import pathlib, shutil, sys, tempfile, time

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import screenshots  # noqa: E402  (the throwaway demo install, its account and its end date)

OUT = ROOT / "docs" / "logo" / "sanguity-banner.png"
W, H = 2000, 1000
NOW = screenshots.END + "T09:30:00-06:00"   # the browser's clock: the demo's last morning, so "last 90 days" holds still

PAGE = """<!doctype html><html><head><meta charset="utf-8"><style>
@font-face{font-family:Inter;src:url(%(fonts)s/inter-v4.001-latin.woff2);font-weight:100 900}
@font-face{font-family:"Source Serif 4";src:url(%(serif)s/source-serif-4-v4.004-wght-latin.woff2);font-weight:200 900}
html,body{margin:0;width:%(w)dpx;height:%(h)dpx;overflow:hidden;background:#0b0909}
body{position:relative;font-family:Inter,sans-serif;color:#f4f0ea}
.glow{position:absolute;inset:-160px;filter:blur(140px)}
.glow i{position:absolute;border-radius:50%%}
.glow i:nth-child(1){width:1000px;height:900px;left:-120px;top:-220px;background:rgb(150 36 62 / .78)}
.glow i:nth-child(2){width:1000px;height:860px;right:-140px;top:-160px;background:rgb(57 135 229 / .40)}
.glow i:nth-child(3){width:900px;height:620px;left:640px;top:720px;background:rgb(164 147 242 / .28)}
.fade{position:absolute;inset:0;background:radial-gradient(75%% 85%% at 40%% 50%%,transparent 45%%,rgb(11 9 9 / .55))}

.copy{position:absolute;left:110px;top:0;bottom:0;width:740px;display:flex;flex-direction:column;justify-content:center}
.copy img{width:500px;display:block;margin-left:-6px}
h1{margin:44px 0 0;font:560 60px/1.06 "Source Serif 4",serif;letter-spacing:-.025em}
.g{background:linear-gradient(100deg,#ff9aa9,#e0607a 35%%,#a493f2 70%%,#8db4ee);-webkit-background-clip:text;background-clip:text;color:transparent}
.lede{margin:30px 0 0;font-size:29px;line-height:1.4;color:#d9d2c8;max-width:690px}
.chips{display:flex;flex-wrap:wrap;gap:10px;margin-top:36px;max-width:500px}
.chips span{font-size:21px;font-weight:500;padding:8px 17px;border-radius:999px;background:rgb(244 240 234 / .07);
  border:1px solid rgb(244 240 234 / .16);color:#efe9e1}
.runs{margin-top:40px;font-size:22px;color:#b9b1a6;letter-spacing:.01em}
.runs b{color:#efe9e1;font-weight:600}
.foot{margin-top:12px;font-size:22px;color:#b9b1a6}

.desk{position:absolute;left:930px;top:120px;width:1240px;border-radius:18px;overflow:hidden;
  border:1px solid rgb(255 255 255 / .14);box-shadow:0 40px 120px rgb(0 0 0 / .65),0 0 0 1px rgb(0 0 0 / .4)}
.bar{height:40px;background:#1b1918;display:flex;align-items:center;gap:10px;padding:0 18px;border-bottom:1px solid rgb(255 255 255 / .07)}
.bar i{width:13px;height:13px;border-radius:50%%;background:#3a3634}
.desk img{display:block;width:100%%}
.phone{position:absolute;left:830px;top:318px;width:318px;padding:11px;border-radius:52px;background:#1a1817;
  border:1px solid rgb(255 255 255 / .18);box-shadow:0 40px 110px rgb(0 0 0 / .75),0 0 0 2px rgb(0 0 0 / .5)}
.phone img{display:block;width:100%%;border-radius:42px}
</style></head><body>
<div class="glow"><i></i><i></i><i></i></div><div class="fade"></div>

<div class="desk"><div class="bar"><i></i><i></i><i></i></div><img src="%(shots)s/labs.png" alt=""></div>
<div class="phone"><img src="%(shots)s/phone-body.png" alt=""></div>

<div class="copy">
  <img src="%(logo)s/sanguity-wordmark-dark.svg" alt="">
  <h1>Your whole health story<br><span class="g">on your own server</span></h1>
  <p class="lede">Medical records, insurance claims and wearable data on one private, encrypted timeline.</p>
  <div class="chips"><span>Labs</span><span>Timeline</span><span>Documents</span><span>Medications</span><span>Body &amp; activity</span><span>Costs</span></div>
  <div class="runs">Runs on <b>Docker</b> · <b>TrueNAS</b> · <b>Unraid</b> · <b>CasaOS</b></div>
  <div class="foot">Open source (AGPL-3.0) · sanguity.com</div>
</div>
</body></html>"""


def context(browser, **kw):
    ctx = browser.new_context(color_scheme="dark", timezone_id="America/Chicago", locale="en-US",
                              bypass_csp=True, **kw)   # for the waits below (they evaluate strings)
    ctx.add_init_script("try { localStorage.setItem('ht-theme', 'dark') } catch (e) {}")
    ctx.clock.set_system_time(NOW)
    return ctx


def tab(page, base, setup):
    page.goto(base + "/")
    page.wait_for_function("typeof booted !== 'undefined' && booted && tabsAllIn", timeout=30000)
    page.evaluate(setup)
    page.wait_for_timeout(900)


def capture(browser, base, shots):
    """Signs in and takes the banner's two screenshots into the folder shots (labs.png, phone-body.png): the script
    errors the pages raised."""
    desk = context(browser, viewport={"width": screenshots.W, "height": screenshots.H})
    page = desk.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(base + "/login.html")
    page.fill("#u", screenshots.USER)
    page.fill("#p", screenshots.PW)
    page.click("#b")
    page.wait_for_function("typeof booted !== 'undefined' && booted && tabsAllIn", timeout=30000)
    tab(page, base, "switchTab('labs', 'chart'); applyPreset('2y'); state.sel = new Set(['Hemoglobin', 'WBC']); renderAll(); renderLabs()")
    page.screenshot(path=str(shots / "labs.png"))

    phone = context(browser, viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
    phone.add_cookies(desk.cookies())
    pp = phone.new_page()
    pp.on("pageerror", lambda e: errors.append(str(e)))
    tab(pp, base, "switchTab('health'); applyPreset('90d')")
    pp.screenshot(path=str(shots / "phone-body.png"))
    desk.close()
    phone.close()
    return errors


def compose(browser, shots, out, w=W, h=H):
    """The banner, w x h px, with capture()'s screenshots in the folder shots, as a PNG at out (its page is written
    beside shots, in their temporary folder)."""
    html = PAGE % {"w": w, "h": h, "fonts": (ROOT / "www" / "fonts").as_uri(), "serif": (ROOT / "tools" / "fonts").as_uri(), "logo": (ROOT / "docs" / "logo").as_uri(),
                   "shots": shots.as_uri()}
    page_file = shots.parent / "banner.html"
    page_file.write_text(html, encoding="utf-8")
    art = browser.new_page(viewport={"width": w, "height": h})
    art.goto(page_file.as_uri())
    art.evaluate("document.fonts.ready")
    art.wait_for_timeout(400)
    art.screenshot(path=str(out))
    art.close()


def main():
    tmp = tempfile.mkdtemp(prefix="sanguity-banner-")
    shots = pathlib.Path(tmp) / "shots"
    shots.mkdir()
    srv, base = screenshots.start(tmp)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            errors = capture(browser, base, shots)
            compose(browser, shots, OUT)
            browser.close()
            if errors:
                sys.exit("script errors while taking the banner's screenshots: " + "; ".join(errors))
    finally:
        srv.should_exit = True
        time.sleep(0.3)
        shutil.rmtree(tmp, ignore_errors=True)
    print("wrote", OUT.relative_to(ROOT))


if __name__ == "__main__":
    main()
