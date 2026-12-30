# Bugs found by the user tests

Found by running the chats in `scenarios/` (2026-12-30). Each fixed bug has a
check in a scenario and a unit test in `test_read_failures.py` or
`test_listing_render.py`. A bug that is still open is marked `@known` in its
scenario, so `run.py` lists it and reports when it starts to pass.

| # | Bug | Where it showed | Status |
|---|-----|-----------------|--------|
| 1 | A website that was down for one check was announced as a change ("booked", no price), and again as a change when it came back. | 05 | **Fixed.** A failed read changes nothing; after 3 in a row the group gets one notice, then nothing until it works again. `check` says the website could not be read right now. |
| 2 | The overview's location line showed the rental's title when the site gave no place. | 01 | **Fixed.** Shows "n/a" / "k.A.". |
| 3 | fewo-direkt links were sent to the HomeToGo API reader, which needs an offer id they don't have: "Unknown error". | 02 | **Fixed** (routed to the generic page reader). fewo-direkt's price itself is still unread: the page loads it with JavaScript. That needs the browser tiers of spec 015 (`@known` in 02). |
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

## Not a bug, but worth knowing

- **Casamundo has no drive time.** The API gives no coordinates and the page is
  behind a bot check (403), so there is nothing to compute it from. It would
  need the place looked up by name, which can be wrong for small villages.
- **Prices for a requirement are unknown until the first scheduled check** of
  the trip's dates. By design (spec 014): the price is the one for the trip's
  dates, not the listing's own.
- Scenario 20 runs only with `--llm` (local model on the Mac mini). The LLM's
  reading can vary between runs; the last run passed on 2026-12-30.
