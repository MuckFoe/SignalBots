import os, sys, time, json
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.update(RENTAL_LLM_ENABLED="true", LLM_BASE_URL="http://192.168.178.109:11434/v1",
                  LLM_MODEL="qwen3.8-35b-a3b-distill-abliterated:apex", RENTAL_LLM_TIMEOUT_SECONDS="120")
import free_text
ctx = free_text.Context(("Sommer 2027", "Skifahren"), ("1: Villa Sonne", "2: Haus Meer", "3: Berghütte Alm"), False)
# (message, lang, expected list of (kind, key-field))
cases = [
 ("was beobachten wir gerade?", "de", [("command", "overview")]),
 ("how did the price of Haus Meer change?", "en", [("command", "history")]),
 ("zeig mir die übersicht und den preisverlauf von villa sonne", "de", [("command", "overview"), ("command", "history")]),
 ("schau mal ob sich was geändert hat", "de", [("command", "check")]),
 ("put the berghütte in the winter trip", "en", [("trip_assign", None)]),
 ("pack vila sone in den sommer", "de", [("trip_assign", None)]),
 ("Haus Meer in den Herbsttrip und notier dass es eine Sauna hat", "de", [("trip_assign", None), ("add_note", None)]),
 ("löschen wir alles", "de", []),
 ("who's bringing snacks?", "en", []),
 ("has villa sonne a pool?", "en", [("question", None)]),
 ("Danke euch!", "de", []),
]
ok = 0
for msg, lang, exp in cases:
    t = time.time()
    got = free_text.classify_plan(msg, lang, ctx)
    kinds = [(i.kind, i.command) if i.kind == "command" else (i.kind, None) for i in got]
    good = [(k, c) for k, c in kinds] == [(k, c) for k, c in exp]
    ok += good
    print(("OK  " if good else "FAIL"), f"{time.time()-t:5.1f}s", msg, "->", [(i.kind, i.command, i.listing_ref, i.trips or i.trip) for i in got])
print(ok, "/", len(cases))
