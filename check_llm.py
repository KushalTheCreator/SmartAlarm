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
# Providers disagree about how a model is named on the wire: some want the
# bare id, some the full resource path the listing returns. Rather than make
# the user guess, try the plausible spellings and report which one works.
candidates = [llm.MODEL]
if "/" not in llm.MODEL:
    full = next((n for n in names if n.rsplit("/", 1)[-1] == llm.MODEL), None)
    if full:
        candidates.append(full)
else:
    candidates.append(llm.MODEL.rsplit("/", 1)[-1])

out = None
winner = None
for cand in candidates:
    print(f"\ncalling '{cand}' ...")
    llm.reset_log()
    out = llm.chat_json(
        "You reply with JSON only, no prose.",
        "Reply with an object whose key ok has the value true.",
        label="check", model=cand)
    last = llm.CALL_LOG[-1] if llm.CALL_LOG else {}
    if out is not None:
        winner = cand
        print("  returned:", out)
        break
    print("  failed  :", last.get("error", "")[:400])

if out is None:
    print("\nFAIL  none of these spellings worked:", candidates)
    print("The error above is the provider's own words -- read it before "
          "changing anything else.")
    sys.exit(1)

if winner != llm.MODEL:
    print(f"\n>>> Set LLM_MODEL to '{winner}' -- '{llm.MODEL}' is listed but "
          "not callable under that spelling.")
note = (llm.CALL_LOG[-1] or {}).get("note")
if note:
    print(f"\nNote: {note}")
print("\nPASS  this model answers. The app's llm mode will really use it.")
