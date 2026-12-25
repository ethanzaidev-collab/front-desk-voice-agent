# Upwork portfolio entry

The numbers below come from the blind run and the measurements in the README. Update them if the calls are played again with another model. Limits in December 2026: the [help page](https://support.upwork.com/hc/en-us/articles/360016144974) says title 70 characters, role 100, description 600, five skill tags. Upwork's [portfolio guide](https://www.upwork.com/resources/portfolio-guide) says title 40 and description 300, so there is a short version of both.

## Title

AI Voice Receptionist: Books Visits, Checks Facts Before Speaking

If the form takes only 40 characters: AI Front Desk for Calls and Bookings

## Your role

AI Developer (personal demo project, built end to end)

## Description

An AI front desk for service companies. It answers calls and chats, books, moves and cancels visits, and hands emergencies to a person. The model may not write a time or price: code fills them in from the calendar and the price list, and a sentence with an invented one is held back. 50 simulated calls, played once by Claude Haiku 5.5: 47 ended as they should, and the checks found no leak, invented fact or unverified change. Speech runs on open models, no cloud needed. The Twilio adapter follows its docs and has not been on a live line. Personal demo on synthetic data.

If the form takes only 300 characters:

AI front desk that answers calls and chats, books visits and hands emergencies to a person. Times and prices come from the system, not the model. 47 of 50 simulated calls, played once by Claude Haiku 5.5, ended as they should. Twilio adapter not run on a live line. Personal demo, synthetic data.

## Longer version, for proposals

**Problem.** A plumber, an electrician or a cleaning company that misses a call may lose the job. An AI receptionist can pick up, but owners worry about what it says: a time that is already taken, a price nobody agreed to, another customer's details, or small talk while the caller smells gas.

**Solution.** I built a front desk in which the model holds the conversation and code decides what is true and what may happen. The model may not write a time or a price. It writes a placeholder, and code fills in the value from the calendar or the price list. A sentence with an invented number, or one that says "booked" when nothing was booked, is held back before the caller hears it. A double booking cannot be stored. Identity is checked in code before anything about an existing visit is said or changed. An emergency is noticed by keyword rules or by the model, whichever is first, and then a fixed safety text and the on-call technician take over. Callers can interrupt, and a time they did not hear does not count as offered. It runs in the browser by voice or text, with speech recognition and speech on open models on an ordinary processor. An adapter for phone calls through Twilio ConversationRelay is written from the public documentation and tested against the documented messages; it has not been run on a live line.

**Result.** In 50 simulated calls, played once by Claude Haiku 5.5, 47 ended as they should. The checks found no leaked data, no invented fact and no change without proof of identity, and all 7 emergencies reached the on-call technician. The scenarios and the rules for judging them were committed before any model was tried, and the raw answers are replayed on every push. Without the language model, the desk answers 0.72 seconds after the caller's last sound (median of 102 answers). The model comes on top: in the demo video, GPT-6.2 Sol needed 2 to 7 seconds, which is slow for a phone call, and the README says so. More than 850 automated tests, including attacks by callers who pose as somebody else, run in CI.

**Stack.** Python, FastAPI, WebSocket, SQLite, React, TypeScript, sherpa-onnx (Nemotron Speech, Moonshine, Kokoro), Silero VAD, Smart Turn, Twilio ConversationRelay, Anthropic and OpenAI APIs.

This is a personal demo project on synthetic data. No client data is used.

## Skills to tag

AI Agent Development, Python, Large Language Model, Chatbot Development, API Integration

The form offers its own list. Take the closest match.

## Attachments

1. Cover image: `docs/images/upwork-cover.png` (4:3, the shape Upwork recommends).
2. Demo video: `docs/demo.mp4` (1 min 54 s, with sound and captions on screen, 7.3 MB). Upload the file, or put it on YouTube and paste the link.
3. More images from `docs/images/`, each with its caption:
   - `held-back.png`: The model was made to invent a price and a time. The sentence is held back before the caller hears it, and the desk offers two times that are free on the board.
   - `times-from-the-calendar.png`: The model writes a placeholder, and code fills in the time from the calendar. The line shows where each spoken time comes from.
   - `booked.png`: The visit is in the calendar first. Only then may the desk say it is booked.
   - `emergency.png`: A smell of gas stops the booking. The desk reads a fixed safety text, writes an urgent ticket and calls the on-call technician (simulated here).
4. Link to the GitHub repository.
