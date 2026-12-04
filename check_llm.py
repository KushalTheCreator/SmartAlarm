"""Prove the configured model actually answers, before trusting a demo to it.

    python check_llm.py

Reads the same environment variables the app does and makes one real call.
This exists because a misconfigured provider fails *silently*: every agent
falls back to its rule policy and the app keeps working, so "llm mode" can
look fine while no model is involved at all. Found exactly that with a model
ID that did not exist.
"""
import json
import os
import sys

import llm

llm.reload_config()

print("provider :", "hosted" if llm.hosted() else "ollama")
print("endpoint :", llm.BASE_URL or llm.HOST)
print("model    :", llm.MODEL)
print("key set  :", bool(llm.API_KEY) if llm.hosted() else "n/a")
print()

names = llm.models()
if not names:
    print("FAIL  the provider listed no models: wrong base URL, or a bad key.")
    sys.exit(1)
print(f"{len(names)} models offered. First few:")
for n in names[:8]:
    print("   ", n)

bare = [n.split("/")[-1] for n in names]
if llm.MODEL not in names and llm.MODEL not in bare:
    print(f"\nFAIL  '{llm.MODEL}' is not one of them. Set LLM_MODEL to a name "
          "from the list above.")
    sys.exit(1)
print(f"\n'{llm.MODEL}' is offered. Calling it...")

llm.reset_log()
out = llm.chat_json(
    "You reply with JSON only, no prose.",
    "Reply with an object whose key ok has the value true.",
    label="check")

print("\nreturned :", out)
print("call log :", json.dumps(llm.CALL_LOG, indent=1)[:900])

if out is None:
    print("\nFAIL  the call did not return usable JSON. The log above gives "
          "the HTTP error.")
    sys.exit(1)
note = (llm.CALL_LOG[-1] or {}).get("note")
if note:
    print(f"\nNote: {note}")
print("\nPASS  this model answers. The app's llm mode will really use it.")
