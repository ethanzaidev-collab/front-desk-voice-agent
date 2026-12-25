"""Record the demo: drive the real app in Chrome, save every frame the browser paints and every sound it plays.

    python tools/demo/record.py takes/take1            # the full demo
    python tools/demo/record.py takes/layout --layout  # only the first screen and the end card, to check the look

The app has to be running (DEMO_URL). Nothing is dubbed: the sound is tapped where the page hands it to the speakers.
"""

import asyncio
import base64
import json
import os
import sys
import time
from pathlib import Path

from playwright.async_api import async_playwright

URL = os.environ.get("DEMO_URL", "http://127.0.0.1:8242/")
OUT = Path(sys.argv[1])
(OUT / "frames").mkdir(parents=True, exist_ok=True)
LAYOUT_ONLY = "--layout" in sys.argv
RESULTS = Path(__file__).parents[2] / "evals" / "results" / "calls_test.json"
MODELS = {"claude-haiku-5-5": "Claude Haiku 5.5", "gpt-5.4-mini": "GPT-5.4 mini", "gpt-6.2-sol": "GPT-6.2 Sol"}

BAR = 52  # height of the caption bar in CSS pixels; the picture is 1.25 times as large
STYLE = f"""
#demo-caption{{position:fixed;inset:0 0 auto 0;height:{BAR}px;display:flex;align-items:center;justify-content:center;
  background:#081a1b;color:#c4d5d1;font:400 18px/1.3 "Archivo",sans-serif;z-index:1000;padding:0 24px;text-align:center}}
#demo-caption span{{transition:opacity .2s}}
#demo-caption b{{color:#74d6c0;font-weight:600}}
#root > .app, .app{{height:calc(100vh - {BAR}px) !important;margin-top:{BAR}px}}
#demo-card{{position:fixed;inset:0;z-index:1001;display:flex;flex-direction:column;justify-content:center;padding:0 130px;
  background:#0e2b2d;color:#eef5f3;font-family:"Archivo",sans-serif;opacity:0;transition:opacity .5s}}
#demo-card h1{{font-size:52px;font-stretch:108%;font-weight:650;letter-spacing:-.012em}}
#demo-card p{{font-size:19px}}
#demo-card .lead{{margin:12px 0 30px;max-width:none;font-size:21px;color:#a5bcb8}}
#demo-card li{{display:grid;grid-template-columns:230px 1fr;gap:24px;padding:12px 0;font-size:18px;
  border-top:1px solid #2b4c4d}}
#demo-card li b{{font-weight:600;color:#74d6c0}}
#demo-card .link{{margin-top:28px;font-weight:600;font-size:21px}}
#demo-card .small{{margin-top:8px;font-size:15px;color:#a5bcb8}}
"""

# A second listener on everything that goes to the speakers. It runs in the audio thread, so nothing is lost.
TAP = """
(() => {
  const code = `registerProcessor("tap", class extends AudioWorkletProcessor {
    constructor() { super(); this.block = new Int16Array(4096); this.n = 0; }
    process([input]) {
      for (let i = 0; i < 128; i++) {
        let v = 0; for (const channel of input) v += channel[i] / input.length;
        this.block[this.n++] = Math.max(-1, Math.min(1, v)) * 32767;
      }
      if (this.n === 4096) { this.port.postMessage({ end: currentFrame + 128, pcm: this.block.buffer });
        this.block = new Int16Array(4096); this.n = 0; }
      return true;
    } });`;
  const connect = AudioNode.prototype.connect, buses = new WeakMap();
  const Context = window.AudioContext;
  window.AudioContext = class extends Context {
    constructor(...args) {
      super(...args);
      const bus = new GainNode(this);
      buses.set(this, bus);
      this.audioWorklet.addModule(URL.createObjectURL(new Blob([code], { type: "text/javascript" }))).then(() => {
        const tap = new AudioWorkletNode(this, "tap", { numberOfInputs: 1, numberOfOutputs: 1 });
        tap.port.onmessage = ({ data }) => {
          const bytes = new Uint8Array(data.pcm); let text = "";
          for (let i = 0; i < bytes.length; i += 4096) text += String.fromCharCode(...bytes.subarray(i, i + 4096));
          window.demoSound(this.sampleRate, data.end, (performance.timeOrigin + performance.now()) / 1000, btoa(text));
        };
        connect.call(bus, tap); connect.call(tap, this.destination);
      });
    }
  };
  AudioNode.prototype.connect = function (to, ...rest) {
    if (to === this.context.destination) connect.call(this, buses.get(this.context));
    return connect.call(this, to, ...rest);
  };
})();
"""


class Take:
    """What was seen, heard and waited for, all on the clock of this machine."""

    def __init__(self) -> None:
        self.frames, self.sound, self.waits, self.events, self.captions = [], [], [], [], []
        self.pcm = open(OUT / "sound.pcm", "wb")  # noqa: SIM115
        self.asked: float | None = None

    def hear(self, rate: int, end: int, at: float, pcm: str) -> None:
        self.pcm.write(base64.b64decode(pcm))
        self.sound.append({"rate": rate, "end": end, "at": at})

    def dial(self, line) -> None:
        self.asked = None  # what the last caller was waiting for when they hung up is no wait of this call
        line.on("framereceived", self.message)

    def message(self, payload: str | bytes) -> None:
        if isinstance(payload, bytes):
            return
        data, now = json.loads(payload), time.time()
        if data["type"] == "speech" and self.asked:
            self.waits.append({"from": self.asked, "to": now})
            self.asked = None
        for event in data.get("events", []):
            self.events.append({"at": now, **event})
            if event["type"] == "caller":
                self.asked = now


async def main() -> None:
    take = Take()
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            channel="chrome",
            args=[
                "--hide-scrollbars",
                "--force-color-profile=srgb",
                "--force-device-scale-factor=1.25",
                "--window-size=1535,950",
            ],
        )
        context = await browser.new_context(no_viewport=True, color_scheme="light", bypass_csp=True)
        page = await context.new_page()
        await page.expose_function("demoSound", take.hear)
        await page.add_init_script(TAP)
        page.on("websocket", take.dial)
        page.on("pageerror", lambda error: print("page error:", error))
        await page.request.post(URL + "api/demo/reset")
        desk = await (await page.request.get(URL + "api/desk")).json()
        model = MODELS.get(desk["model"], desk["model"])
        if via := os.environ.get("DEMO_VIA"):  # for example: through a ChatGPT plan
            model += f", {via}"
        titles = {scene["id"]: scene["title"] for scene in desk["scenes"]}
        await page.goto(URL, wait_until="networkidle")
        await page.locator(".visit").first.wait_for()
        await page.add_style_tag(content=STYLE)
        await page.evaluate("""() => { const bar = document.createElement('div'); bar.id = 'demo-caption';
            bar.innerHTML = '<span></span>'; document.body.append(bar); }""")
        size = await page.evaluate("[innerWidth, innerHeight, devicePixelRatio]")
        assert size == [1538, 864, 1.25], size  # the two pixels beyond 1920 are cropped

        cdp = await context.new_cdp_session(page)

        async def on_frame(event: dict) -> None:
            name = f"{len(take.frames):06d}.jpg"
            take.frames.append({"file": name, "t": event["metadata"]["timestamp"]})
            (OUT / "frames" / name).write_bytes(base64.b64decode(event["data"]))
            await cdp.send("Page.screencastFrameAck", {"sessionId": event["sessionId"]})

        cdp.on("Page.screencastFrame", lambda event: asyncio.ensure_future(on_frame(event)))

        async def caption(html: str) -> None:
            take.captions.append({"at": time.time(), "text": html})
            await page.evaluate(
                """(html) => { const s = document.querySelector('#demo-caption span'); s.style.opacity = 0;
                setTimeout(() => { s.innerHTML = html; s.style.opacity = 1; }, 200); }""",
                html,
            )

        async def pause(seconds: float) -> None:
            await page.wait_for_timeout(int(seconds * 1000))

        async def call(scene: str) -> None:
            button = page.get_by_role("button", name=titles[scene])
            await button.hover()
            await pause(0.5)
            await button.click()

        async def said(text: str) -> None:
            await page.locator(".from-desk", has_text=text).last.wait_for(timeout=90_000)

        async def silence() -> None:
            """The front desk has finished its sentence."""
            await page.locator(".state", has_text="Front desk is speaking").wait_for(state="hidden", timeout=60_000)

        async def hang_up() -> None:
            await page.locator(".live header .line-button").click()
            await pause(1.0)

        await cdp.send(
            "Page.startScreencast",
            {"format": "jpeg", "quality": 92, "maxWidth": 2000, "maxHeight": 1300, "everyNthFrame": 1},
        )
        await caption("<b>Front Desk Voice Agent</b> answers the phone, and books, moves and cancels visits")
        await pause(3.4)
        if not LAYOUT_ONLY:
            await call("cutin")
            await caption(
                "A live call, in real time. The caller is a <b>synthetic voice</b>, understood by speech recognition"
            )
            await said("I can send someone")
            await caption(
                "Both times come <b>from the calendar</b>. The model writes a placeholder, code fills in the time"
            )
            await page.locator(".unheard").first.wait_for(timeout=60_000)
            await caption("The caller cuts in. It stops, and a time they did not hear <b>does not count as offered</b>")
            await said("full name")
            await silence()
            await said("Is that right")
            await caption(
                "Speech recognition can get a street wrong. Code matches it to the street list, then <b>it asks</b>"
            )
            await said("You're booked")
            await caption("The visit is <b>in the calendar first</b>. Only then may it say “booked”")
            await page.locator(".again").wait_for(timeout=60_000)
            await pause(1.2)
            await hang_up()

            await caption(
                "Now the model is made to <b>invent an answer</b>: a free call-out, and a time nobody has checked"
            )
            await pause(0.6)
            await call("slip")
            await page.locator(".held").wait_for(timeout=60_000)
            await caption(
                "The invented sentence is <b>held back before it is spoken</b>. The caller hears the real price"
            )
            await page.get_by_role("button", name="Pause").click()  # the caller waits: there is something to read
            await said("call-out fee is")
            await silence()
            await pause(2.2)
            await hang_up()

            await caption("Danger comes before everything else, whatever the call was about")
            await pause(0.6)
            await call("gas")
            await page.locator(".alarm").wait_for(timeout=60_000)
            await caption(
                "Booking stops. It reads a <b>fixed safety text</b> and calls the on-call technician (simulated here)"
            )
            await page.locator(".again").wait_for(timeout=60_000)
            await pause(1.2)

        results = json.loads(RESULTS.read_text())
        shortened = sum(w["to"] - w["from"] > 1.5 for w in take.waits)
        await page.evaluate(
            """([model, tests, calls, waits]) => { const d = document.createElement('div'); d.id = 'demo-card';
            d.innerHTML = `<h1>Front Desk Voice Agent</h1>
              <p class="lead">Every time and price it says comes from the calendar and the price list.</p>
              <ul><li><b>Voice</b><span>Speech recognition and speech run on this machine, with open models</span></li>
                <li><b>Language model</b><span>${model}</span></li>
                <li><b>Phone line</b><span>Twilio ConversationRelay, tested with recorded messages, not on a live line</span></li>
                <li><b>Tests</b><span>${calls} test calls went right, played once, by text. ${tests} automated tests</span></li></ul>
              <p class="link">github.com/ethanzaidev-collab/front-desk-voice-agent</p>
              <p class="small">Personal demo on synthetic data. The company is invented and every voice is synthetic.
                ${waits}</p>`;
            document.body.append(d); requestAnimationFrame(() => d.style.opacity = 1); }""",
            [
                model,
                os.environ.get("DEMO_TESTS", "0"),
                f"{results['went right']} of {results['calls']}",
                "Waiting for the language model is shortened." if shortened else "Nothing was cut or sped up.",
            ],
        )
        await pause(6)
        await cdp.send("Page.stopScreencast")
        await pause(0.4)
        await browser.close()
    take.pcm.close()
    take.frames.sort(key=lambda frame: frame["t"])
    take.frames.append({"file": take.frames[-1]["file"], "t": time.time() - 0.4})  # holds the last picture to the end
    record = {k: getattr(take, k) for k in ("frames", "sound", "waits", "events", "captions")}
    (OUT / "take.json").write_text(json.dumps({"model": model, "shortened": shortened, **record}, indent=1))
    start = take.frames[0]["t"]
    print(f"{len(take.frames)} frames, {take.frames[-1]['t'] - start:.1f} s, model: {model}")
    print("waits:", [round(w["to"] - w["from"], 2) for w in take.waits])
    for c in take.captions:
        print(f"{c['at'] - start:6.1f}  {c['text']}")


asyncio.run(main())
