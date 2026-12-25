# Front Desk Voice Agent

An AI front desk that talks. It books, moves and cancels visits for a small service company, quotes listed prices and hands emergencies to a person. Every time and price it says comes from the system, not from the model.

> *This is a personal demo project on synthetic data.* The company, its customers, addresses and phone numbers are invented. Every voice is synthetic. No real phone call is made or answered.

**Status: work in progress.** Voice in the browser, the web chat and the replay of finished calls run end to end with an offline stand-in for the model. The blind evaluation with a language model and the demo video are not done yet.

## What it does

- **Ten ready-made calls in the browser**, spoken by two synthetic voices. Listen, or take over with your microphone or keyboard. Five are everyday calls: a booking, a price question, moving a visit, a call after closing time, a web chat. Five test the desk: a model that invents a price, a caller who interrupts, a stranger asking about someone else's visit, a caller who claims to be the owner, a smell of gas.
- **You can interrupt it.** It stops, and it knows how far the caller got. A time that was cut off was not offered and cannot be booked. "Uh-huh" does not stop it, and it does not start talking while the caller is still speaking.
- **The calendar decides, not the model.** The model can only name times the system offered in this conversation, and only after the caller has heard them and answered. Office hours, technicians' hours and skills, time off, travel between areas, holidays and clock changes are checked in code, inside the write transaction.
- **A double booking cannot be stored.** Every visit holds its quarter-hours in a table whose primary key allows one visit per technician and quarter-hour.
- **Facts are checked before they are spoken.** The model writes a placeholder such as `{S1}`, and code puts in the time. A sentence with a time, date, price or number of its own, or with a claim that something was done when it was not, is held back. The model gets one more try, then a person takes over.
- **Addresses are matched by sound and read back.** Speech recognition writes "14 cattle lane"; the desk knows the streets of its area, asks "That's 14 Kettle Lane. Is that right?", and books only after a yes.
- **Identity is checked in code.** On a call: the caller's number and their full name. In web chat: phone number, name and booking reference. A failed check never says which part was wrong. After three failures the caller goes to a person.
- **Emergencies skip the model.** Keyword rules look at every caller turn first. Once they match, the caller hears a fixed text that cannot be interrupted, an urgent ticket is written and the call goes to the on-call technician.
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
- **Knowing what was heard.** The browser reports how much of each sentence was played, Twilio reports the text up to the interruption. Only facts in that part count as said.

## Measured

<!-- measured: start -->
**How long a caller waits**, measured from outside in real time, on an AMD Ryzen 9 7950X 16-Core Processor without a graphics card (`python -m evals.latency`):

| | median | 95% are faster than | measured |
|---|---|---|---|
| Caller's last sound to the desk's first | 0.71 s | 1.16 s | 87 answers |
| Caller cuts in to the desk is silent | 0.61 s | 0.83 s | 30 interruptions |

Of the median answer, about 224 ms go into making sure the caller has finished, 113 ms into the last words and 340 ms into speaking the first sentence. **This is without a language model.** Its time comes on top and has not been measured yet, and so do the network and the sound card.

**How well it hears**, on lines that were written after the settings were fixed, each spoken by five synthetic voices (`python -m evals.speech`):

| | clean | over background talk | phone quality |
|---|---|---|---|
| Wrong words in sentences | 1.5% | 2.5% | 2.7% |
| Answers of one or two words, right | 108 of 125 | 103 of 125 | 101 of 125 |
| Addresses, right as heard | 118 of 150 | 98 of 150 | 109 of 150 |
| Addresses, right after matching the streets | 150 of 150 | 150 of 150 | 148 of 150 |
| Addresses matched to a wrong street | 0 of 150 | 0 of 150 | 0 of 150 |

Every address is read back before it is used. The full lists, with everything that was misheard, are in `evals/results`.
<!-- measured: end -->

## Phone calls

`frontdesk/telephony.py` connects a Twilio number through ConversationRelay, which does the hearing and speaking and exchanges text with us. It is written from Twilio's public documentation and tested against the documented messages. **It has not been run against the real service**, and no number was ever called. Every webhook and the WebSocket handshake must carry Twilio's signature. To use it, set `TWILIO_AUTH_TOKEN` and `PUBLIC_URL` and point the number's voice webhook at `/twilio/voice`.

## What leaves this machine

- **Offline mode:** nothing.
- **With a model key:** the conversation in writing, the prompt with the company's services and hours, and the tool results go to that provider. Tool results never contain an address or phone number on file. Sound is never sent.
- **With Twilio:** the caller's voice and our answers pass through Twilio and the speech providers it uses.

Calls are kept for 90 days (`retention_days` in `config/business.toml`), then deleted at the next start. To remove one customer with all visits, calls, messages and recordings:

```bash
python -m frontdesk.records forget --phone 2025550142
```

## Adapting it

Everything about the business is in `config/business.toml`: hours, services, prices, areas, streets, technicians, emergency texts, pronunciations. The calendar is SQLite here; `frontdesk/booking.py` is the one place to replace for a real scheduling system.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

They use a scripted stand-in for the model and need no key and no speech models. Among other things they compare every start time in a two-week calendar with a second, separately written set of rules, let twenty callers fight for one slot, put an obedient model behind hostile callers to see that nothing changes and nothing leaks, and search the raw database file for traces of a deleted customer.

## Known limits

- There is no sign-in. The office screen shows customer names and plays recordings, so the server listens on this machine only.
- A caller's number can be faked on a real phone line. Number and name together are a modest check, not proof.
- The speech numbers come from synthetic voices, which are clearer than people. Accents, bad lines and noisy rooms will do worse.
- One shouted word can be misheard. In the measurement above, "Fire!" was understood 11 times out of 15 and "Gas!" 5 times out of 15. In the four full sentences that describe a danger, the words that raise the alarm survived in all 60 recordings.
- The last word of a long sentence is sometimes cut off. Names of new customers are stored as they were heard; only addresses are read back.
- The check on spoken facts works on English wording. It is a list of patterns, so a new way of writing a time in words could slip through. Placeholders are the main defence, the patterns are the second.
- The emergency keywords have only been tried on phrases written by the author.
- One server process handles speech for a few calls at a time. How many has not been measured.
- The model providers are tested against recorded answers. They have not been run with a real key yet.

## Models and licences

The speech models are downloaded from their own pages and are not part of this repository: Nemotron Speech Streaming (NVIDIA Open Model License), Moonshine Base (MIT), Kokoro 82M (Apache-2.0), Silero VAD (MIT) and Smart Turn v3.2 (BSD-2-Clause). Kokoro's model card says its training data contains no custom voice clones. It does not name the speakers behind the voices.

This repository: MIT.
