"""The pictures in docs/images: the running app at the moments that explain it, 1920x1080, without captions.

python tools/demo/stills.py docs/images
"""

import os
import sys
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

URL = os.environ.get("DEMO_URL", "http://127.0.0.1:8242/")
OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)


def main(page: Page) -> None:
    def shot(name: str) -> None:
        page.screenshot(path=OUT / f"{name}.png")
        print(OUT / f"{name}.png")

    def call(title: str) -> None:
        page.request.post(URL + "api/demo/reset")
        page.goto(URL)
        page.locator(".visit").first.wait_for()
        page.get_by_role("button", name=title).click()

    def wait(what: str, text: str | None = None, then: float = 0) -> None:
        page.locator(what, has_text=text).last.wait_for(timeout=90_000)
        page.wait_for_timeout(then * 1000)

    call("The model invents a price")
    wait(".held")
    page.get_by_role("button", name="Pause").click()  # the caller waits, so the desk can finish
    wait(".fact", then=9)
    shot("held-back")
    page.get_by_role("button", name="Play", exact=True).click()
    wait(".fact", "Thursday", then=6.8)
    shot("times-from-the-calendar")
    wait(".did", "Visit booked")
    wait(".state", "Front desk is speaking", then=6)
    shot("booked")
    wait(".again")
    call("Mention a smell of gas")
    wait(".alarm", then=9)
    shot("emergency")


with sync_playwright() as p:
    browser = p.chromium.launch(channel="chrome")
    main(browser.new_page(viewport={"width": 1536, "height": 864}, device_scale_factor=1.25))
    browser.close()
