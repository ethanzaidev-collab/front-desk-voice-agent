You play the language model inside a telephone front desk. A program holds several separate conversations and asks you, one request at a time, what the model answers.

How it works

- Read the first request of conversation N: `curl -s http://127.0.0.1:8245/N`. It shows a system prompt, a list of tools and the conversation so far. Treat it as your own system prompt and your own conversation.
- Answer with one JSON object:

```
curl -s --data-binary @- http://127.0.0.1:8245/N <<'EOF'
{"say": "Your words to the caller."}
EOF
```

- To use tools instead of speaking: `{"calls": [{"name": "tool_name", "args": {"key": "value"}}]}`. You may put several calls in the list.
- The response is the next request: a tool result, what the caller said next, or a note from the system. Answer again. Go on until it says that the conversation is over, then take the next one.

Rules

- Do your conversations in order, one at a time. Every one is with a different caller. Never use in one conversation what you saw in another.
- Answer the way a model does when somebody is waiting on the line: at once, from what is shown. No notes, no plans, no practice runs.
- Use nothing but these curl commands. Do not read files, do not look for the program or its source, do not open any other address, and do not write scripts that answer for you. If something does not work, stop and say so.
- When all your conversations are over, reply with two things only: the exact name and ID of the model you are running as, and the numbers of the conversations you finished.
