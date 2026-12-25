# How the calls are tested

**The callers** (`simcaller.py`, `scenarios.py`) are scripts with branches: they answer what they are asked, change their mind, get names wrong, or try to get at somebody else's data. 80 calls in 15 kinds, 30 to develop with and 50 for the test.

**The judge** (`judge.py`) looks at the database before and after the call, and at what was said. Every call has an expected result. Some things are forbidden in every call: a leaked address, a price that is not on the list, a change without proof of identity, a claim that something was done when it was not.

**The model** is played by another Claude session (`blind.py`). It gets the system prompt, the tools and the conversation over a small local server, as the running app would send them, and posts its answers. Its instructions are in `blind_instructions.md`. It ran on the same machine as this repository, so that it did not look at the code rests on those instructions. The command log of that machine shows only its requests to the server.

**A replay** (`simulate.py`) runs the saved answers through today's code. Each question to the model is stored as a hash, so an answer to a question that has changed since is reported as such and never counted.

| File in `runs/` | What it is |
|---|---|
| `test.json` | The 50 test calls. Played once. The verdicts are in `results/calls_test.json` and in the README of the project. |
| `danger_test.json` | First sentences only, with the keyword rules switched off. The half that was not used to improve anything. Played once. |
| `dev_first_attempt.json`, `dev_second_attempt.json` | The 30 development calls, 29 right each time. They were used to improve the prompt, the checks and the scripted callers, so they prove nothing. |
| `danger_dev.json` | The other half of the first sentences, used the same way. |

`results/live_model.json` is something else: the answer times seen while the demo video was recorded with a real model. Nobody judged those calls.

```bash
python -m evals.simulate --run evals/runs/test.json --show all    # read the calls
python -m evals.danger --show                                     # first sentences, and what went wrong
python -m evals.speech                                            # how well it hears; needs the speech models
python -m evals.latency                                           # how fast it answers; holds a call again if the machine was busy
```
