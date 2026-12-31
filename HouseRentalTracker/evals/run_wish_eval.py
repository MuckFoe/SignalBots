"""Live eval of spec 014 FR24: ordinary messages -> requirements. Usage: run_wish_eval.py [part/parts]

The names are the model's choice, so a wish passes when any of the listed word parts is in the name.
"""
import os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.update(RENTAL_LLM_ENABLED="true", RENTAL_LLM_TIMEOUT_SECONDS="120")
os.environ.setdefault("LLM_BASE_URL", "http://192.168.178.109:11434/v1")
os.environ.setdefault("LLM_MODEL", "qwen3.8-35b-a3b-distill-abliterated:apex")
import free_text

REFS = ("1: Villa Sonne", "2: Haus Meer")
EMPTY = free_text.Context(("Skiing",), REFS)
STORED = free_text.Context(("Skiing",), REFS, False, (("Skiing", ("dogs allowed", "fireplace")),))
ROOMS = free_text.Context(("Skiing",), REFS, False, (("Skiing", ("bathrooms", "bedrooms", "pool", "parking")),))
# (message, lang, context, word parts of the expected requirement | None = no requirement)
CASES = [
 ("we're taking our dog, we just decided", "en", EMPTY, ("dog", "pet")),
 ("btw grandma is coming along and she's in a wheelchair", "en", EMPTY, ("wheelchair", "accessib", "step", "barrier")),
 ("I have to work two days so I need decent internet", "en", EMPTY, ("internet", "wifi", "wi-fi")),
 ("Tom just bought an electric car, we'd have to charge it there", "en", EMPTY, ("charg", "ev", "wallbox")),
 ("would be nice to sit by a fire in the evening", "en", EMPTY, ("fire",)),
 ("Lisa bringt ihr Baby mit, das braucht was zum Schlafen", "de", EMPTY, ("bett", "baby")),
 ("wir haben beschlossen die Katze mitzunehmen", "de", EMPTY, ("katze", "haustier", "tier")),
 ("ich will morgens direkt auf die Piste ohne Auto", "de", EMPTY, ("piste", "ski")),
 ("our pup is definitely coming too", "en", STORED, ("dogs allowed",)),
 ("ein Kamin wäre schön", "de", STORED, ("fireplace",)),
 ("we need at least 4 bedrooms", "en", STORED, ("bedroom",)),
 # held out: not used while writing the prompt
 ("my sister is allergic to feather pillows", "en", EMPTY, ("feather", "allerg", "pillow", "bedding", "down")),
 ("the kids want to swim every day", "en", EMPTY, ("pool", "swim")),
 ("Opa schafft keine Treppen mehr", "de", EMPTY, ("treppe", "ebenerdig", "erdgeschoss", "aufzug", "stufen", "barriere")),
 ("Paul nimmt sein Rennrad mit, das muss irgendwo sicher stehen", "de", EMPTY, ("rad", "abstell")),
 ("we just got a new cat at home, so cute", "en", EMPTY, None),
 ("ich hab gestern im Pool trainiert", "de", EMPTY, None),
 # related to a stored need, but not the same
 ("mindestens 2 Toiletten wären gut", "de", ROOMS, ("toilet", "wc")),
 ("we need at least 6 beds", "en", ROOMS, ("beds",)),
 ("a hot tub would be lovely", "en", ROOMS, ("hot tub", "whirlpool", "jacuzzi")),
 ("wir brauchen eine Garage fürs Motorrad", "de", ROOMS, ("garage",)),
 ("mindestens 3 Badezimmer bitte", "de", ROOMS, ("bathrooms",)),
 # second held-out set, added after the focused question
 ("two of us are vegetarians by the way", "en", EMPTY, None),
 ("my mum's cat scratched me", "en", EMPTY, None),
 ("vergesst eure Badesachen nicht", "de", EMPTY, None),
 ("treffen wir uns morgen um 8 am Bahnhof?", "de", EMPTY, None),
 ("Jonas is really tall, he hates short beds", "en", EMPTY, ("bed",)),
 ("die Kinder wollen draußen Fußball spielen", "de", EMPTY, ("garten", "wiese", "spiel", "rasen")),
 ("can't wait, it's going to be so much fun!", "en", EMPTY, None),
 ("our dog was at the vet today, poor thing", "en", EMPTY, None),
 ("who's bringing snacks?", "en", EMPTY, None),
 ("ich komme heute später, der Zug hat Verspätung", "de", EMPTY, None),
 ("mein Internet zuhause spinnt schon wieder", "de", EMPTY, None),
 ("don't forget your ski boots", "en", EMPTY, None),
 ("has villa sonne a pool?", "en", EMPTY, None),
]
part, parts = (int(x) for x in (sys.argv[1] if len(sys.argv) > 1 else "1/1").split("/"))
cases = CASES[part - 1::parts]
ok = 0
for msg, lang, ctx, want in cases:
    t = time.time()
    got = free_text.classify_plan(msg, lang, ctx)
    reqs = [i for i in got if i.kind == "trip_require"]
    if want is None:
        good = not reqs
    else:
        good = (len(got) == len(reqs) == 1 and any(w in (reqs[0].requirement or "").lower() for w in want))
    ok += good
    print("OK  " if good else "FAIL", f"{time.time()-t:4.1f}s", msg, "->", [(i.kind, i.requirement, i.condition) for i in got], flush=True)
print(ok, "/", len(cases))
