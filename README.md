# Front Desk Voice Agent

An AI front desk for a small service company. It books, moves and cancels visits, quotes listed prices and hands emergencies to a person. Every time and price it says comes from the system, not from the model.

> *This is a personal demo project on synthetic data.* The company, its customers, addresses and phone numbers are invented. No real phone call is made or answered.

**Status: work in progress.** The text channel runs end to end in offline mode. Voice in the browser, the phone-platform adapter, the AI model providers and the measured results are not in this version yet.

## What works now

- **A web demo with nine ready-made calls** that play by themselves, or take over and be the caller. Five are everyday calls: a booking, a price question, moving a visit, a call after closing time, a web chat. Four test the desk: a model that invents a price, a stranger asking about someone else's visit, a caller who claims to be the owner, a smell of gas.
- **The calendar decides, not the model.** The model can only name times the system offered in this conversation, and only after the caller has heard them and answered. Office hours, technicians' hours and skills, time off, travel between areas, holidays and clock changes are checked in code, inside the write transaction.
- **A double booking cannot be stored.** Every visit holds its quarter-hours in a table whose primary key allows one visit per technician and quarter-hour.
- **Facts are checked before they are spoken.** The model writes a placeholder such as `{S1}`, and code puts in the time. A sentence with a time, date, price or number of its own, or with a claim that something was done when it was not, is held back. The model gets one more try, then a person takes over.
- **Identity is checked in code.** On a call: the caller's number and their full name. In web chat: phone number, name and booking reference. A failed check never says which part was wrong. After three failures the caller goes to a person.
- **Emergencies skip the model.** Keyword rules look at every caller turn first. Once they match, the caller hears a fixed text, an urgent ticket is written and the call goes to the on-call technician.

## Run it

Needs Python 3.11 or newer. No key, no database server.

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python -m frontdesk          # http://127.0.0.1:8240
```

Without a key the app runs in **offline mode**: a small set of rules stands in for the model. It knows the demo calls and little else. It is not an AI model.

The page is already built into `web/dist`. To change it you need Node 22:

```bash
cd web && npm ci && npm run build
```

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

The tests use a scripted stand-in for the model, so they need no key. Among other things they compare every start time in a two-week calendar with a second, separately written set of rules, let twenty callers fight for one slot, and put an obedient model behind hostile callers to see that nothing changes and nothing leaks.

## Known limits

- There is no sign-in. The office screen shows customer names, so the server listens on this machine only.
- A caller's number can be faked on a real phone line. Number and name together are a modest check, not proof.
- The check on spoken facts works on English wording. It is a list of patterns, so a new way of writing a time in words could slip through. Placeholders are the main defence, the patterns are the second.
- The emergency keywords have only been tried on phrases written by the author.

## License

MIT
