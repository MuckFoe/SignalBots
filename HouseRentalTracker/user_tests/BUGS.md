# Bugs found by the user tests

Found by running the chats in `scenarios/` (2026-12-30). Each fixed bug has a
check in a scenario and a unit test in `test_read_failures.py` or
`test_listing_render.py`. A bug that is still open is marked `@known` in its
scenario, so `run.py` lists it and reports when it starts to pass.

| # | Bug | Where it showed | Status |
|---|-----|-----------------|--------|
| 1 | A website that was down for one check was announced as a change ("booked", no price), and again as a change when it came back. | 05 | **Fixed.** A failed read changes nothing; after 3 in a row the group gets one notice, then nothing until it works again. `check` says the website could not be read right now. |
| 2 | The overview's location line showed the rental's title when the site gave no place. | 01 | **Fixed.** Shows "n/a" / "k.A.". |
| 3 | fewo-direkt links were sent to the HomeToGo API reader, which needs an offer id they don't have: "Unknown error". fewo-direkt's price was never read: the page loads it with JavaScript. | 02 | **Fixed.** Routed to the generic page reader; price and availability come from the page reader on the Mac mini at spec 015's pace (`browser_sites.py`). |
| 4 | The first check of a trip's dates was stored without a message, so a change it found was never told. | 07 | **Fixed.** Compares with the listing's own values when it is the same stay, else tells the prices it found ("First check of … for these dates"). |
| 5 | Internal keys in chat texts: "Notiz gespeichert: note:kamin_ist_kaputt = …", "max_guests", "price_nights", "calc\|price_per_night", "price_total=5085.97". | 10, 14, 20 | **Fixed.** Facts have names in both languages; a free note shows only its text. |
| 6 | German grammar: "von ein Gruppenmitglied". | 10 | **Fixed:** "von einem Gruppenmitglied". |
| 7 | "Notiz Haus 7: …" with only 1 house offered to put the note on house 1. | 10 | **Fixed.** A house number that does not exist asks which listing; a number is never matched loosely. |
| 8 | Questions about a Casamundo house ("how many bathrooms?", "price per night?", "sauna?") answered "I don't know": the listing file was only filled from a web page, and Casamundo is read through its API. | 20 | **Fixed.** The API read fills the listing file; the title counts as page text. |
| 9 | Dates and guests written in an add ("für 8 Leute vom 7.8. bis 21.8.2027") were ignored; the bot asked for them again. | 20 | **Fixed.** |
| 10 | "hat sich bei den Preisen was getan?" was taken as chatter. | 20 | **Fixed** (the LLM's description of `check` names this kind of question). |
| 11 | German dates (07.08.2027) were rejected: "Bitte das Datum im Format JJJJ-MM-TT". | 08 | **Fixed.** 7.8.2027, 07.08.2027 and 7.8.27 work. |
| 12 | German answers mixed in English: "yes", "363.28 €". | 20 | **Fixed.** "ja", "363,28 €". |
| 13 | English prices were written the German way: "€5.085,97". | 01, 06, 11, 13 | **Fixed:** "€5,085.97". |

## Found by the LLM chat tests (scenarios 21–24, 2026-12-30)

| # | Bug | Where it showed | Status |
|---|-----|-----------------|--------|
| 14 | The model often leaves the dates and guests out of an add ("für 10 Leute vom 5.6. bis 19.6.2027"), so the bot asked for them again. | 20, 21 | **Fixed.** Read from the message text (`stay_text.py`), like the link. |
| 15 | "here's one for the ski trip <link>": the model leaves the trip out, so the house went into no trip and the bot asked for dates the trip has. | 22 | **Fixed.** Trips named word for word in the message count; a house for a trip with dates takes the trip's dates and guests. |
| 16 | A step-by-step add swallowed the adder's later messages ("der Vermieter sagt, Hunde sind ok" → "Das Datum konnte ich nicht lesen", "Bitte antworte mit ja, nein …"). | 21, 22 | **Fixed.** A message without a number and of three words or more is no answer: it goes its normal way and the add keeps waiting. A whole stay in one answer ("7.8. bis 21.8.2027, 8 Gäste") fills every step. |
| 17 | "passt", "ok", "klar", "👍", "sure", "nö" were not taken as yes or no. | 21, 22 | **Fixed** (`utils.yes_no`, for every yes/no question). |
| 18 | There was no way to remove a house in plain words; "schmeiß das Chalet raus" became "remove a note". | 21 | **Fixed.** New kind `remove_listing`, always confirmed before anything is removed. |
| 19 | "Haus am See" did not name "Haus am See mit Steg", so every note asked for confirmation; and while a plan waited, every later message of that person became a new plan to confirm. | 23 | **Fixed.** The start of a name counts; a question or the overview during a pending plan is answered right away. |
| 20 | "nur 3 Schlafzimmer, nicht 4" was saved as a free note, not as the bedroom count. | 23 | **Fixed.** One room count (bedrooms, bathrooms, beds) is that fact; the number after "nicht"/"not" is the wrong one. |
| 21 | Notes were only found by their exact words: "vergesst das mit dem Fernseher" did not find "es gibt keinen Fernseher", and "dürfen wir den Hund mitnehmen?" did not find "Hunde sind ok". | 21, 23 | **Fixed.** A note that shares a telling word stem is found. |
| 22 | "actually we're 8 now" and "forget the sauna requirement" named no trip and got no answer or "which trip?". | 22 | **Fixed.** With one trip it is that one; a requirement belongs to the one trip that has it. |
| 23 | After a fewo-direkt read, questions about price or size got "I don't know": the plain page's "no price found" kept the listing file empty. | 21 | **Fixed.** |
| 24 | "ist das Chalet noch frei?" gets "I don't know": availability is not in the listing file (it depends on the dates). | 21 | Open (`@known`). The overview and the check messages show it. |
| 25 | A remark about another house ("Das Haus von Tante Erika hat auch einen Steg") can land as a note on the chat's only house when the model names no house; an opinion ("ist doof") is saved as a note. | 24 | Open (`@known`): the model's judgement; the prompt says both are chatter. |

## Not a bug, but worth knowing

- **Casamundo has no drive time.** The API gives no coordinates and the page is
  behind a bot check (403), so there is nothing to compute it from. It would
  need the place looked up by name, which can be wrong for small villages.
- **Prices for a requirement are unknown until the first scheduled check** of
  the trip's dates. By design (spec 014): the price is the one for the trip's
  dates, not the listing's own.
- Scenarios 20–24 run only with `--llm` (local model on the Mac mini). The LLM's
  reading can vary between runs; the last run passed on 2026-12-30.
