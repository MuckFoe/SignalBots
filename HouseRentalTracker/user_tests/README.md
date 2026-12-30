# Rental bot user tests

Whole chats with the rental bot, written the way people type them. Unlike the
`test_*.py` unit tests, nothing here calls a function directly. Each message
goes through `POST /internal/handle`, the endpoint the router uses, and
syncing goes through the real scheduled check of `app.py` (`_run_poll`). What
that check would send to a chat is captured and can be checked.

```
cd HouseRentalTracker
../.venv/bin/python user_tests/run.py              # every offline scenario (under a second)
../.venv/bin/python user_tests/run.py 05 trips     # only file names containing 05 or trips
../.venv/bin/python user_tests/run.py -v           # print every chat, not only failing ones
../.venv/bin/python user_tests/run.py --out /tmp/chats.txt   # all chats to a file
../.venv/bin/python user_tests/run.py --llm        # also free text, against the Mac mini LLM (~70 s)
```

Exit code 1 when a scenario fails. Every scenario starts on an empty database.

## The web is fake

`fakeweb.py` answers every HTTP request the bot makes. Nothing reaches a real
rental site, and a request it doesn't know fails and is listed after the chat.
With `--llm` only the LLM host is let through (`LLM_BASE_URL`, default the Mac
mini). The fake sites:

| Site | What it is |
|---|---|
| `www.casamundo.de/rental/950127ede8c77b30` | The real listing, its HomeToGo API answers recorded on 2026-12-30 (`fixtures/casamundo/`). Its HTML page is a Cloudflare check (403), as on the real site. |
| `www.fewo-direkt.de/ferienwohnung-ferienhaus/p1332801a` | The real listing's page head, recorded on 2026-12-30 (`fixtures/fewo-direkt/`). Title yes, price no, as on the real site. |
| `haus-am-see.example/...` | A made-up page with a full schema.org VacationRental: price, availability, coordinates, rating, 4 bedrooms, sleeps 6. |
| nominatim / OSRM | Freiburg, Stuttgart, München, Karlsruhe, Colmar, Basel; drive time at 80 km/h on 1.3× the straight line. |

Scenarios change a site between messages with `@site`, which is how syncing is
tested.

## Scenario files

`scenarios/*.chat`, run in name order. A line is one of:

| Line | Meaning |
|---|---|
| `# Title: …` | the scenario's title; other `#` lines are comments |
| `anna: <message>` | anna sends this (any lowercase name; each name gets its own phone number) |
| `  ~ text` | the last reply contains this (case matters) |
| `  !~ text` | the last reply does not contain this |
| `  = text` | the last reply is exactly this |
| `  silent` | the bot did not answer |
| `@chat dm <name>` | a direct chat with that person (the default: the first sender's direct chat) |
| `@chat group <id>` | a group chat |
| `@setup <name> de\|en` | that person sets the group's language; the replies are not checked |
| `@site <site> <change>` | `casamundo`, `fewo-direkt` or `haus-am-see`: `price 399` (total follows), `total 5400`, `cleaning 120`, `booked`, `available yes`, `title …`, `down`, `up` |
| `@scheduled-check` | the 08:00/20:00 check runs for every chat |
| `  push ~ text` / `push !~ text` / `push none` | what that check sent to the current chat |
| `@db listings <n>` | the chat tracks n houses |
| `@clock <yyyy-mm-dd HH:MM>` | Berlin time for the page reader from here on (default 2027-01-04 10:00) |
| `@background-read` | the page reader (spec 015) takes its next due fewo-direkt stay; `push …` expectations check what it sent |
| `@site fewo-direkt refuses` / `allows` | the site's bot protection refuses the page reader, or lets it through again |
| `@needs llm` | the scenario runs only with `--llm` |
| `@known <why>` | the expectations right below it describe how the bot *should* behave and fail today. A failure there is shown as a known issue (`ok*`), not a failure. When it starts passing, the run says so: delete the `@known` line. |

Expectation lines are indented. Replies made of several messages are joined
with a blank line. A chart reply ends in `[n chart attachment(s)]`.

## Adding a scenario

Write the messages first, run with `-v` to see what the bot says, then add the
`~` lines that matter. Check what a person would notice, such as names,
prices and the question asked, not the whole text, so wording changes don't
break every scenario. When the bot does something wrong that isn't fixed
yet, write the expectation as it should be and put `@known <why>` above it. Bugs found this way, and what became of them, are listed in `BUGS.md`.

To record a new real listing: fetch its pages once with curl, trim them to what
the bot reads, put them under `fixtures/<site>/` and add a handler in
`fakeweb.py`. Don't point tests at fewo-direkt live: its rate limits are part
of an ongoing trial (spec 011).
