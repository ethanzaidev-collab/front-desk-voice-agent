# Demo video

`docs/demo.mp4` (1 min 54 s, 1920x1080, with sound, captions on screen). `tools/demo/record.py` drives the running app in Chrome, keeps every picture the browser paints and taps the sound the page hands to the speakers. `tools/demo/build.py` puts the two together. Nothing is dubbed, and the one thing that is set up is described below.

- **The caller** is a synthetic voice (Kokoro 82M), and so is the front desk. No recording of a person was used.
- **The app really listens.** What the caller says goes through the same speech recognition as a microphone. What it wrote down is on the screen, mistakes included.
- **The language model** was GPT-6.2 Sol, asked live through a ChatGPT plan, on synthetic data.
- **The only edit:** when the model took longer than 1.2 seconds, the middle of that silence was taken out, of the picture and of the sound alike. That happened ten times, 10.9 seconds in all. The "Time to answer" on the screen is the uncut one, by the app's own clock. Measured in the sound itself it is 0.1 to 0.2 seconds more.
- The caption bar and the end card are drawn over the page by the recording script. They are not part of the app. The line about the phone on the end card was reworded after the recording, because it promised more than was tested.

## What it shows

Times are approximate.

| Time | On screen | Caption |
|---|---|---|
| 0:00 | The list of ready-made calls, the dispatch board, the price list | Front Desk Voice Agent answers the phone, and books, moves and cancels visits |
| 0:04 | A call comes in: a leaking kitchen sink in Northgate | A live call. The caller is a synthetic voice, understood by speech recognition |
| 0:17 | A sentence with a free call-out and "Friday at 9 AM" appears, struck out. The desk offers two times that are on the board | The model was made to invent a price and a time. The sentence is held back, nobody hears it |
| 0:22 | The caller interrupts; the words they did not hear are struck out | The caller cuts in. It stops, and a time they did not hear does not count as offered |
| 0:28 | Two times on Thursday, each joined to its place on the board | The times come from the calendar. The model writes a placeholder, code fills in the time |
| 0:49 | "14-cat-o-lane" becomes "I heard 14 Kettle Lane. Is that right?" | Speech recognition can get a street wrong. Code matches it to the street list, then it asks |
| 0:56 | The visit turns copper on the board, then the desk confirms it | The visit is in the calendar first. Only then may it say "booked" |
| 1:14 | A second call: "There's a smell of gas in the kitchen" | Danger comes before everything else, whatever the call was about |
| 1:27 | The call turns red, a fixed text is read, an urgent ticket appears | Booking stops. It reads a fixed safety text and calls the on-call technician (simulated here) |
| 1:47 | End card: what runs where, the test result, how it was recorded | |

**The invented sentence is a set-up.** Real models do this now and then, which is no good for a demo that has to show it every time. So the app puts one invented sentence in front of the model's answer, and says so at the top of that call. Everything after that is the ordinary check at work: the sentence is held back, the model is told why, and what it says next is its own.

**What was checked.** The recording keeps what the booking engine answered, and it says the same as the desk: a leak repair on Thursday, January 14th at 3 PM. After the take before, the same booking was also read back from the database with a separate query. The sound of the finished film was put through speech recognition again, and every line is there. The film was recorded several times while the app was still being changed; this is the first take after the last change.

## Pictures

`docs/images/` holds four stills of the same app and the same model, made by `tools/demo/stills.py`: `held-back.png` (the cover), `times-from-the-calendar.png`, `booked.png` and `emergency.png`.

## If you record it again

```bash
python -m frontdesk                                   # with a model key in .env, on PORT=8242
python tools/demo/record.py takes/one                 # needs playwright and Chrome
python tools/demo/sheet.py takes/one                  # one still per caption, to look at first
python tools/demo/build.py takes/one docs/demo.mp4    # needs imageio-ffmpeg
```

- `DEMO_TESTS` is the number of tests on the end card, `DEMO_VIA` says how the model was reached.
- Use a real model. With the offline stand-in the film is honest too, but the end card says so.
- Another model words its answers differently. The script goes by what happens on the screen, not by what is said.
- Keep other programs quiet: they make the speech recognition slower, and the times on the screen are real.
