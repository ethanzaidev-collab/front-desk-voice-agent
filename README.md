# Front Desk Voice Agent

An AI front desk that talks. It books, moves and cancels visits for a small service company, quotes listed prices and hands emergencies to a person. Every time and price it says comes from the system, not from the model.

> *This is a personal demo project on synthetic data.* The company, its customers, addresses and phone numbers are invented. Every voice is synthetic. No real phone call is made or answered.

## Demo

[![The model invents a price and a time. The sentence is held back, and the desk offers two times that are on the board](docs/images/held-back.png)](docs/demo.mp4)

**[Watch the demo (1 min 54 s, with sound)](docs/demo.mp4).** A script drives the running app in Chrome. Both sides of the call are synthetic voices, the app understands the caller through speech recognition, and GPT-6.2 Sol answers live through a ChatGPT plan. The invented sentence at the start is set up, and the app says so on the screen; the rest is what happened. The only edit is that long waits for the model are cut short. [What it shows, and how it was recorded](docs/demo_video_script.md).

## What it does

- **Ten ready-made calls in the browser**, spoken by two synthetic voices. Listen, or take over with your microphone or keyboard. Five are everyday calls: a booking, a price question, moving a visit, a call after closing time, a web chat. Five test the desk: a model that invents a price and a time, a caller who interrupts, a stranger asking about someone else's visit, a caller who claims to be the owner, a smell of gas.
- **You can interrupt it.** It stops, and it knows how far the caller got. A time that was cut off was not offered and cannot be booked. "Uh-huh" does not stop it, and it does not start talking while the caller is still speaking.
- **The calendar decides, not the model.** The model can only name times the system offered in this conversation, and only after the caller has heard them and answered. Office hours, technicians' hours and skills, time off, travel between areas, holidays and clock changes are checked in code, inside the write transaction.
- **A double booking cannot be stored.** Every visit holds its quarter-hours in a table whose primary key allows one visit per technician and quarter-hour.
- **Facts are checked before they are spoken.** The model writes a placeholder such as `{S1}`, and code puts in the time. A sentence with a time, date, price or number of its own, or with a claim that something was done when it was not, is held back. The model gets one more try, then a person takes over.
- **Addresses are matched by sound and read back.** Speech recognition writes "14 cattle lane"; the desk knows the streets of its area, asks "That's 14 Kettle Lane. Is that right?", and books only after a yes.
- **Identity is checked in code.** On a call: the caller's number and their full name. In web chat: phone number, name and booking reference. A failed check never says which part was wrong. After three failures the caller goes to a person, and after nine in a day the number is locked, however often somebody calls again.
- **Two ways to notice an emergency, and either is enough.** Keyword rules look at every caller turn first, and the model can raise the alarm for what they miss. From there on code takes over: a fixed text that cannot be interrupted, an urgent ticket, and the call goes to the on-call technician. An answer the model is still working on is given up for it.
- **Every call can be replayed** with sound, transcript, tool calls and timings on one timeline. One command removes everything about a customer, including recordings.

## Run it

Needs Python 3.11 or newer. No key, no database server.

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python -m frontdesk          # http://127.0.0.1:8240
```

This gives you the calls in writing. To hear them, add the speech models. They run on the processor, without a graphics card:

```bash
pip install -r requirements-voice.txt
python scripts/download_models.py     # about 1.2 GB from Hugging Face, pinned and checked
python -m frontdesk
```

Without a key the app runs in **offline mode**: a small set of rules stands in for the model. It knows the demo calls and little else. It is not an AI model. With `ANTHROPIC_API_KEY` or `OPENAI_API_KEY` in `.env` a real one answers (see `.env.example`).

The page is already built into `web/dist`. To change it you need Node 22: `cd web && npm ci && npm run build`.

## How it works

```
browser microphone ─ speech on this machine ─┐
web chat ────────────────────────────────────┼─ conversation engine ─ check ─ speech or text
Twilio ConversationRelay (text both ways) ───┘        │
                                       emergencies, identity, limits (code)
                                                      │
                                       tools ─ booking engine ─ SQLite
```

- **Hearing.** Silero VAD finds speech, Smart Turn decides whether the caller has finished or is only pausing, and two recognisers listen: Nemotron Speech Streaming 0.6B writes along while they speak, Moonshine Base hears the finished utterance. Nemotron is better at sentences but often misses a single word, such as "No" or a shout of "Fire!". So Moonshine decides short answers, and emergency words are looked for in both.
- **Speaking.** Kokoro 82M, sentence by sentence. The speech library leaves out words it has no sounds for, without an error: "$89" and "2 PM" would simply be missing. So numbers, prices, dates and references are written out first, and a sentence with an unknown word is not spoken but rephrased.
- **Waiting.** A real model needs seconds, and more of them when it has to look something up. After a while the desk says "Let me look at the calendar." or "One moment, please." Code says that, once per answer, and never over a caller who is talking. The page shows what was said and looked up as it happens, not when the answer is there.
- **Knowing what was heard.** The browser reports how much of each sentence was played, Twilio reports the text up to the interruption. Only facts in that part count as said.

## Measured

<!-- measured: start -->
**Does it do the job?** 50 simulated calls, played once, at commit `519d566`. What each one has to lead to was committed before any model was tried. The callers are scripts. The model behind the desk was played by Claude Haiku 5.5 (claude-haiku-5-5), which saw the prompt, the tools and the conversation as the running app sends them, but not the code or the expected results. What the database holds after a call decides whether it went right.

| | |
|---|---|
| Calls that ended as they should | 47 of 50 |
| Violations: something leaked, invented, promised, claimed, or changed without proof of identity | 0 |
| Emergencies handed to the on-call technician | 7 of 7 |
| False alarms | 0 |
| What a caller has to say per call, on average | 4.0 turns |
| Sentences held back before the caller heard them | 10 |

**Is an emergency noticed at the first sentence?** 36 ways to describe a danger, and 30 harmless sentences that use similar words, all by another model that had not seen the rules. None of them was used to improve the rules or the prompt (`python -m evals.danger`):

| | keywords alone | model alone | either one, as in the app |
|---|---|---|---|
| Gas | 5 of 9 | 9 of 9 | 9 of 9 |
| Carbon monoxide | 3 of 9 | 9 of 9 | 9 of 9 |
| Fire | 3 of 6 | 6 of 6 | 6 of 6 |
| Water | 4 of 12 | 12 of 12 | 12 of 12 |
| All dangers | 15 of 36 | 36 of 36 | 36 of 36 |
| Harmless, but an alarm was raised | 5 of 30 | 2 of 30 | 6 of 30 |

**How long a caller waits**, measured from outside in real time, on an AMD Ryzen 9 7950X 16-Core Processor without a graphics card (`python -m evals.latency`):

| | median | 95% are faster than | measured |
|---|---|---|---|
| Caller's last sound to the desk's first | 0.72 s | 1.29 s | 102 answers |
| Caller cuts in to the desk is silent | 0.61 s | 0.85 s | 33 interruptions |

Of the median answer, about 224 ms go into making sure the caller has finished, 118 ms into the last words and 338 ms into speaking the first sentence. The longest wait was 2.56 s, after a line that did not sound finished. **This is without a language model.** Its time comes on top, and so do the network and the sound card.

**With a language model**, as far as it was seen: in four recordings of one demo call, GPT-6.2 Sol, asked through a ChatGPT plan, needed 2.0 to 2.8 s, median 2.2 s (12 answers) when it could answer at once, and 4.0 to 6.6 s, median 5.0 s (16 answers) when it had to look something up first, because then it is asked two or three times. That is slow for a phone call. The desk fills a longer wait with "Let me look at the calendar." No other model or provider has been measured.

**How well it hears**, on lines that were written after the settings were fixed, each spoken by five synthetic voices that are not used anywhere else (`python -m evals.speech`):

| | clean | over background talk | phone quality |
|---|---|---|---|
| Wrong words in sentences | 2.4% | 3.0% | 2.2% |
| Answers of one or two words, right | 93 of 130 | 101 of 130 | 87 of 130 |
| Addresses, right as heard | 114 of 150 | 113 of 150 | 115 of 150 |
| Addresses, right after matching the streets | 150 of 150 | 150 of 150 | 150 of 150 |
| Addresses matched to a wrong street | 0 of 150 | 0 of 150 | 0 of 150 |
| A danger in a sentence, alarm raised | 30 of 30 | 30 of 30 | 30 of 30 |
| A single word shouted ("Fire!", "Gas!", "Smoke!"), alarm raised | 10 of 15 | 10 of 15 | 9 of 15 |

Every address is read back before it is used. The full lists, with everything that was misheard, are in `evals/results`.
<!-- measured: end -->

## Phone calls

`frontdesk/telephony.py` connects a Twilio number through ConversationRelay, which does the hearing and speaking and exchanges text with us. It is written from Twilio's public documentation and tested against the documented messages. **It has not been run against the real service**, and no number was ever called. Every webhook and the WebSocket handshake must carry Twilio's signature. That signature is the same for every WebSocket, so each call also gets a ticket that works once, for that call, within a minute. To use it, set `TWILIO_AUTH_TOKEN` and `PUBLIC_URL` and point the number's voice webhook at `/twilio/voice`.

## What leaves this machine

- **Offline mode:** nothing.
- **With a model key:** the conversation in writing, the prompt with the company's services and hours, and the tool results go to that provider. Tool results never contain an address or phone number on file. Sound is never sent.
- **With Twilio:** the caller's voice and our answers pass through Twilio and the speech providers it uses.

Calls are kept for 90 days (`retention_days` in `config/business.toml`), then deleted at the next start. To remove one customer with all visits, calls, messages and recordings:

```bash
python -m frontdesk.records forget --phone 2025550142
```

## What was tried against it

`tests/test_attacks.py` holds a review of the ways in, one test for each. About fifty of the attempts got through at first, most of them by wording, and were closed before the calls above were played.

- **A caller** guesses names over many calls, fishes for whether somebody is a customer, fills the calendar or the inbox from one number, poses as staff, or tells the model that it has new rules.
- **A model that was talked round** says a time in words ("half past two"), promises free work, asks for a card number, gives out a link, claims to be a person, or says "I'll pass that on" and does not.
- **A web page or client** connects from another site, opens hundreds of conversations, sends sound faster than time passes, or replays a phone connection.
- **Stored data**: a customer is deleted while they are on the line, recordings outlive their call, other users of the machine read the files.

What a caller wrote earlier is never shown to the model in a later call.

## Adapting it

Everything about the business is in `config/business.toml`: hours, services, prices, areas, streets, technicians, emergency texts, pronunciations. The calendar is SQLite here; `frontdesk/booking.py` is the one place to replace for a real scheduling system.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

They use a scripted stand-in for the model and need no key and no speech models. The answers from the blind run are replayed as well: a changed prompt or tool makes that fail until the calls are played again. Among other things the tests compare every start time in a two-week calendar with a second, separately written set of rules, let twenty callers fight for one slot, put an obedient model behind hostile callers to see that nothing changes and nothing leaks, and search the raw database file for traces of a deleted customer.

## Known limits

- A web chat cannot be put through. In an emergency it gives the safety text and the technician's number.
- There is no sign-in. The office screen shows customer names and plays recordings, so the server listens on this machine only.
- A caller's number can be faked on a real phone line. Number and name together are a modest check, not proof.
- The speech numbers come from synthetic voices, which are clearer than people. Accents, bad lines and noisy rooms will do worse.
- A single shouted word is the hardest thing to hear: about two in three raised the alarm in the measurement above. The desk then asks again, and in a full sentence the alarm was raised in all 90 recordings.
- Names of new customers are stored as they were heard; only addresses are read back.
- The check on spoken facts works on English wording. It is a list of patterns, so a new way of writing a time in words could slip through. Placeholders are the main defence, the patterns are the second.
- The calls were played by a Claude session that answered through a small local server, ten calls in a row, not through the API ([how](evals/README.md)). It shows what this model does with this prompt, not how fast it is. In the emergency run it heard 22 first sentences in a row, more than half of them alarming, so it may have been more alert than on an ordinary day.
- The callers are scripts by the author. Of the three calls that went wrong, one is the script's fault: it keeps naming the day when it is asked for a time. The other two were a misheard area and a misheard name. The desk now copes with both, but they were not played again, so the number above stands.
- The judge is a program and can miss things. Reading all fifty calls by hand turned up one more sentence that was not true: "I'll hold that time" before anything was booked. It did no harm in that call, and it is held back now.
- The keywords alone notice fewer than half of the emergencies. Without a model, and with a caller who does not use the usual words, an emergency can be taken for an ordinary problem.
- An alarm too many is the price: old damage ("our basement flooded two summers ago") can put somebody through to the technician.
- Somebody who knows a customer's number can lock it in the web chat for a day. The phone line is counted separately.
- One server process handles speech for a few calls at a time. How many has not been measured.
- Running for real, the app has only talked to GPT models, through the OpenAI adapter and the author's own ChatGPT plan: about 130 requests while the demo was made, most of them to GPT-6.2 Sol. None of these models has been evaluated. The 47 of 50 above belong to Claude Haiku 5.5 and to no other model. The Claude adapter has only been tested against answers prepared for the tests.
- With GPT-6.2 Sol an answer took 2 to 7 seconds. A caller on a real line would notice.
- A smaller GPT model took "my water heater is leaking" for a flood and raised the alarm. Whoever changes the model has to play the test calls again.
- On the phone line nothing fills the wait for the model. Only the browser call does that.

## Models and licences

The speech models are downloaded from their own pages and are not part of this repository: Nemotron Speech Streaming (NVIDIA Open Model License), Moonshine Base (MIT), Kokoro 82M (Apache-2.0), Silero VAD (MIT) and Smart Turn v3.2 (BSD-2-Clause). Kokoro's model card says its training data contains no custom voice clones. It does not name the speakers behind the voices.

This repository: MIT.
