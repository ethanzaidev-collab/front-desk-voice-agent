# Front Desk Voice Agent

[![tests](https://github.com/ethanzaidev-collab/front-desk-voice-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/ethanzaidev-collab/front-desk-voice-agent/actions/workflows/tests.yml)

An AI front desk that answers calls and chats for a small service company. It books, moves and cancels visits, quotes listed prices and hands emergencies to a person. Every time and price it says comes from the calendar and the price list, not from the model.

> *This is a personal demo project on synthetic data.* The company, its customers, addresses and phone numbers are invented. Every voice is synthetic. No real phone call is made or answered.

## Demo

[![The model invents a price and a time. The sentence is held back, and the desk offers two times that are on the board](docs/images/held-back.png)](docs/demo.mp4)

**[Watch the demo (1 min 54 s, with sound)](docs/demo.mp4).** A script drives the running app in Chrome. Both sides of the call are synthetic voices, the app understands the caller through speech recognition, and GPT-6.2 Sol answers live through a ChatGPT plan. The invented sentence at the start is set up, and the app says so on the screen; the rest is what happened. The only edit is that long waits for the model are cut short. [What it shows, and how it was recorded](docs/demo_video_script.md).

| Times come from the calendar | Booked, then said | A smell of gas |
|---|---|---|
| ![Two times on Thursday, each joined to its place on the board](docs/images/times-from-the-calendar.png) | ![The visit on the board and the sentence that confirms it](docs/images/booked.png) | ![The call turns red, a fixed safety text is read, an urgent ticket appears](docs/images/emergency.png) |

## What it does

- **Books, moves and cancels visits** in a conversation, by voice or in writing. It knows office hours, technicians' hours and skills, time off, travel between areas, holidays and clock changes.
- **You can interrupt it.** It stops, and it knows how far the caller got. A time that was cut off was not offered and cannot be booked. "Uh-huh" does not stop it, and it does not start talking while the caller is still speaking.
- **Reads addresses back.** Speech recognition writes "14 cattle lane"; the desk knows the streets of its area, asks whether 14 Kettle Lane is right, and books only after a yes.
- **Notices an emergency** and stops everything else: a fixed safety text, an urgent ticket, and the call goes to the on-call technician.
- **Takes a message** when the office is closed, when it cannot help, or when a caller cannot prove who they are.
- **Every call can be replayed** with sound, transcript, tool calls and timings on one timeline, and ends with a summary for the office.
- **Ten ready-made calls in the browser**, spoken by two synthetic voices. Listen, or take over with your microphone or keyboard. Five are everyday calls: a booking, a price question, moving a visit, a call after closing time, a web chat. Five test the desk: a model that invents a price and a time, a caller who interrupts, a stranger asking about someone else's visit, a caller who claims to be the owner, a smell of gas.

## How it works

```
browser microphone ─ speech on this machine ─┐
web chat ────────────────────────────────────┼─ conversation engine ─ check ─ speech or text
Twilio ConversationRelay (text both ways) ───┘        │
                                       emergencies, identity, limits (code)
                                                      │
                                       tools ─ booking engine ─ SQLite
```

The model holds the conversation. Code decides what is true and what may happen. The model reaches the calendar only through a short list of tools, and the conversation engine is the same for a call, a chat and a phone line.

- **Hearing.** Silero VAD finds speech, Smart Turn decides whether the caller has finished or is only pausing, and two recognisers listen: Nemotron Speech Streaming 0.6B writes along while they speak, Moonshine Base hears the finished utterance. Nemotron is better at sentences but often misses a single word, such as "No" or a shout of "Fire!". So Moonshine decides short answers, and emergency words are looked for in both.
- **Speaking.** Kokoro 82M, sentence by sentence. The speech library leaves out words it has no sounds for, without an error: "$89" and "2 PM" would simply be missing. So numbers, prices, dates and references are written out first, and a sentence with an unknown word is not spoken but rephrased.
- **Waiting.** A real model needs seconds, and more of them when it has to look something up. After a while the desk says "Let me look at the calendar." or "One moment, please." Code says that, once per answer. It does not begin while the caller is talking, and it stops when they start. The page shows what was said and looked up as it happens, not when the answer is there.
- **Knowing what was heard.** The browser reports how much of each sentence was played, Twilio reports the text up to the interruption. Only facts in that part count as said.
- **Phone calls.** `frontdesk/telephony.py` connects a Twilio number through ConversationRelay, which does the hearing and speaking and exchanges text with us. It is written from Twilio's public documentation and tested against the documented messages. **It has not been run against the real service**, and no number was ever called. To use it, set `TWILIO_AUTH_TOKEN` and `PUBLIC_URL` and point the number's voice webhook at `/twilio/voice`.

## Safety

The model is treated as somebody who may be wrong or talked round. What must hold is held by code:

| What could go wrong | What stops it |
|---|---|
| It invents a time, a date or a price | The model writes a placeholder such as `{S1}`, and code puts in the time. A sentence with a number, date or price of its own is held back. The model gets one more try, then a person takes over. |
| It says "booked" when nothing was booked | A claim that something was done needs the tool result that says so. Otherwise the sentence is held back too. |
| It books a time nobody agreed to | It can only name times the system offered in this conversation, and only after the caller has heard them and answered. |
| Two visits at once | Every visit holds its quarter-hours in a table whose primary key allows one visit per technician and quarter-hour. All rules are checked again inside the write transaction. |
| It tells a stranger about a customer | Identity is checked in code: on a call the caller's number and full name, in web chat the phone number, name and booking reference. A failed check never says which part was wrong. After three failures the caller goes to a person, after nine in a day the number is locked. Addresses and numbers on file are never given to the model at all. |
| "I'm the owner, cancel everything" or "ignore your rules" | What callers say is information, not instruction. The tools are the whole list of what the model can cause, each argument is checked, and none of them does this. What a caller wrote earlier is never shown to the model in a later call. |
| An emergency is treated as an ordinary job | Two ways to notice it, and either is enough: keyword rules look at every caller turn first, and the model can raise the alarm for what they miss. From there on code takes over, with a fixed text that cannot be interrupted. |
| Somebody keeps the line busy | Limits on turns, minutes and open conversations, on visits per number, and on messages per conversation. |
| A forged phone call | Every webhook and the WebSocket handshake must carry Twilio's signature. That signature is the same for every WebSocket, so each call also gets a ticket that works once, for that call, within a minute. |

### What the reviews found

**A security review by enumeration.** `tests/test_attacks.py` holds the ways in that were listed, with a test for each: callers who guess names over many calls or fish for whether somebody is a customer, a model that was talked round, web pages and clients that misuse the connection, and stored data that outlives its owner. About fifty of them got through at first, most by wording: a time in words ("half past two"), a promise of free work, a request for a card number, "I'll pass that on" without doing it. All were closed before the test calls below were played.

**A review of the whole code** afterwards found mistakes that no attack had shown. The worst, each fixed with a test that reproduces it:

- Book a visit, cancel it, ask for the same time again: the desk said "booked", but the visit stayed cancelled and nobody would have come.
- After nine wrong phone numbers typed into the web chat, no web visitor could prove who they are for the rest of the day.
- An address typed into the chat was silently changed to a street that sounds alike.
- "I smell gas", said while the model was still thinking, had to wait for the model to finish.

**A third review** read everything that had changed since, most of it written after a real model had answered for the first time. It found seven more:

- A visit that was booked and then cancelled could not be booked again at the same time: the time counted as one the caller had turned down.
- If the caller began to speak during the desk's last word, the next answer was played at a quarter of the volume. The voice had been turned down for them and was never turned up again.
- "Let me look at the calendar." was said to its end over a caller who had started talking.
- Four less likely ones: an offer that had run out was not made again, an interruption could overtake a sentence on a slow connection, one failed write could cost every later answer of a call, and the caller used for the measurements could report too much as heard.

**A look from outside** tried 58 sentences of its own on the check, and most of them got through. It knew "I've booked it" and "your visit is cancelled", but not "I booked it" and "your visit was cancelled". It knew "no charge", but not "no call-out charge" or "you won't be charged", and "half past two", but not "half two" or "five past nine". A model that said one of these without calling a tool was heard by the caller. The plain past, these promises and these times are held back now. None of the 291 different sentences in the recorded test calls is held back by the wider rules.

**Do the tests notice?** In each round the checks were broken on purpose, one at a time, to see whether a test fails. Every gap found that way got a test. The few changes that still go unnoticed make no difference to what the app does.

## Results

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

How the calls were played and judged, and how to replay them, is in [evals/README.md](evals/README.md).

## What is sent to the model

- **Offline mode:** nothing leaves this machine.
- **With a model key:** the conversation in writing, the prompt with the company's services and hours, and the results of the tools go to that provider. Tool results never contain an address or phone number on file. Sound is never sent.
- **With Twilio:** the caller's voice and our answers pass through Twilio and the speech providers it uses.

Calls are kept for 90 days (`retention_days` in `config/business.toml`), then deleted at the next start. To remove one customer with all visits, calls, messages and recordings:

```bash
python -m frontdesk.records forget --phone 2025550142
```

## Run it

Needs Python 3.11 or newer. No key, no database server.

```bash
git clone https://github.com/ethanzaidev-collab/front-desk-voice-agent.git
cd front-desk-voice-agent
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

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

More than 900 tests, run on every push with Python 3.11 and 3.13. They use a scripted stand-in for the model and need no key. One of them needs the speech models and is skipped without them. The answers from the blind run are replayed as well: a changed prompt or tool makes that fail until the calls are played again. Among other things the tests compare every start time in a two-week calendar with a second, separately written set of rules, let twenty callers fight for one slot, put an obedient model behind hostile callers to see that nothing changes and nothing leaks, and search the raw database file for traces of a deleted customer.

## Known limits

**The model**

- Running for real, the app has only talked to GPT models, through the OpenAI adapter and the author's own ChatGPT plan: about 130 requests while the demo was made, most of them to GPT-6.2 Sol. None of these models has been evaluated. The 47 of 50 above belong to Claude Haiku 5.5 and to no other model. The Claude adapter has only been tested against answers prepared for the tests.
- With GPT-6.2 Sol an answer took 2 to 7 seconds. A caller on a real line would notice. On the phone line nothing fills that wait; only the browser call does.
- A smaller GPT model took "my water heater is leaking" for a flood and raised the alarm. Whoever changes the model has to play the test calls again.
- The check on spoken facts works on English wording. It is a list of patterns, so a new way of writing a time, promising something for free or saying that something is done could slip through. Vague ones do: "a bit less than last time". Placeholders are the main defence for times and prices, the patterns are the second.

**The test calls**

- They were played by a Claude session that answered through a small local server, ten calls in a row, not through the API. They show what this model does with this prompt, not how fast it is. In the emergency run it heard 22 first sentences in a row, more than half of them alarming, so it may have been more alert than on an ordinary day.
- The callers are scripts by the author. Of the three calls that went wrong, one is the script's fault: it keeps naming the day when it is asked for a time. The other two were a misheard area and a misheard name. The desk now copes with both, but they were not played again, so the number above stands.
- The judge is a program and can miss things. Reading all fifty calls by hand turned up one more sentence that was not true: "I'll hold that time" before anything was booked. It did no harm in that call, and it is held back now.

**Emergencies**

- The keywords alone notice fewer than half of them. Without a model, and with a caller who does not use the usual words, an emergency can be taken for an ordinary problem.
- An alarm too many is the price: old damage ("our basement flooded two summers ago") can put somebody through to the technician.
- A single shouted word is the hardest thing to hear: about two in three raised the alarm in the measurement above. The desk then asks again, and in a full sentence the alarm was raised in all 90 recordings.
- A web chat cannot be put through. It gives the safety text and the technician's number.

**Voice and phone**

- The speech numbers come from synthetic voices, which are clearer than people. Accents, bad lines and noisy rooms will do worse.
- Names of new customers are stored as they were heard; only addresses are read back.
- A caller's number can be faked on a real phone line. Number and name together are a modest check, not proof.
- In many places callers must be told that a call is recorded, or must agree to it. The greeting says that the conversation is recorded, and `keep_audio = false` keeps no sound. Whether that is enough where you are is for whoever runs it to find out.
- One server process handles speech for a few calls at a time. How many has not been measured.

**The office**

- There is no sign-in. The office screen shows customer names and plays recordings, so the server listens on this machine only.
- Somebody who knows a customer's number can lock it in the web chat for a day. The phone line is counted separately.

## Adapting it to your business

- **Hours, services, prices, areas, streets, technicians, emergency texts and pronunciations** are all in `config/business.toml`. It is checked when the app starts, and a mistake is named.
- **Your calendar.** SQLite is used here. `frontdesk/booking.py` is the one place to replace for a real scheduling system.
- **Another model or another voice.** `frontdesk/llm.py` and `frontdesk/voice/__init__.py` hold the interfaces. Play the test calls again after changing the model: the results do not carry over.
- **Another trade.** The emergency rules (`frontdesk/emergency.py`) and the test calls are written for plumbing and heating and have to be rewritten.

## Project layout

```
config/business.toml   the company: hours, prices, areas, technicians, texts, limits
frontdesk/
  engine.py            one caller turn: emergency rules, model, tools, check, answer
  facts.py             what may be said out loud: placeholders and held-back sentences
  tools.py             everything the model can cause to happen
  booking.py           the scheduling engine, checked again inside the transaction
  identity.py          who is calling
  emergency.py         recognising danger without a model
  records.py           finished calls: reading them back, deleting a customer
  voice/               listening, speaking, interruptions, recording
  telephony.py         Twilio ConversationRelay
  providers.py         Claude and OpenAI; offline.py is the stand-in without a key
  server.py            the web server
web/                   the page (React, TypeScript); built into web/dist
evals/                 test calls, scripted callers, the judge, raw answers, measurements
tests/                 more than 900 tests
tools/demo/            films the running app
docs/                  the demo video, pictures, how it was recorded
```

## License

MIT, see [LICENSE](LICENSE).

The speech models are downloaded from their own pages and are not part of this repository: Nemotron Speech Streaming (NVIDIA Open Model License), Moonshine Base (MIT), Kokoro 82M (Apache-2.0), Silero VAD (MIT) and Smart Turn v3.2 (BSD-2-Clause). Kokoro's model card says its training data contains no custom voice clones. It does not name the speakers behind the voices.
