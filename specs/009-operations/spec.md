# 009 — Operations: stack, deploy, release broadcast, monitoring, LLM host

**Status:** draft · written 2026-11-24 from the code (`docker-compose.yml`,
`deploy_stack.py`, `ssh_config.py`, `broadcast_changelog.py`,
`check_signal_link.sh`, `check_bots.py`, `audit_server_data.py`, `macmini/`)
and the root README. Updated 2026-11-25 for MarstallwacheBot (spec 010):
FR1, FR2, FR4, FR5, FR9, FR10.

## Summary

How the bots run, ship and get announced. One VM runs the Docker stack, and a
Mac mini on the same LAN runs the model that specs 006 and 008 use.

## Functional requirements

- **FR1** — The stack is one compose file (`docker-compose.yml`): signal-api,
  whatsapp-api (WAHA), bot-router, chore-bot, rental-bot, expense-bot (see
  *Deprecated* in spec 001), marstallwache-bot (spec 010, port 5003). Every
  port binds to `127.0.0.1` only.
  Signal-api sends to `bot-router:5100/webhook` and WAHA to
  `/webhook/whatsapp`.
- **FR2** — Each bot keeps its own SQLite database on its own volume:
  `housechoretracker_bot-data` (chores.db), `rental-bot-data`, `router-data`,
  `whatsapp-sessions`, `marstallwache-bot-data` (marstallwache.db), plus
  `housechoretracker_signal-cli-config` for the Signal link. The two `housechoretracker_*` volumes are external and must exist
  before the stack starts.
- **FR3** — Each bot migrates its own schema on startup without losing data.
- **FR4** — `python deploy_stack.py` uploads each bot directory over SSH to
  `/home/signalbot/bots` on the VM, except tests, caches, `.env` files and
  databases. The uploaded directories include `MarstallwacheBot`; the root
  `secrets/` directory is never uploaded (FR9). It makes sure the remote
  `.env` has the required keys (it generates `WHATSAPP_API_KEY` if missing, and
  appends `MARSTALLWACHE_BOT_URL`, `FESTIVAL_KEYWORD=Marstallwache`,
  `GOOGLE_TOKEN_FILE=/secrets/marstallwache-google-token.json`,
  `FESTIVAL_TZ=Europe/Berlin` and `PLAN_POLL_MINUTES=10` when absent) and backs
  up every bot database (chores.db, rentals.db, router.db, expenses.db,
  marstallwache.db; one that does not exist yet is skipped) with a timestamp. Then it removes the old containers and builds and starts
  the stack. If a backup fails, nothing is stopped. `python deploy_stack.py files`
  lists locally what would be uploaded. (Built 2026-11-24. Before that it
  uploaded a hand-kept file list and backed up only chores.db.)
  It ends with a health check of every bot (marstallwache-bot on
  `127.0.0.1:5003`) and the Google token line (FR9). `python deploy_stack.py verify`
  runs only the checks, and also reports whether `FESTIVAL_SHEET_ID` and
  `OPERATOR_CHAT` are set in the remote `.env` (`set` / `MISSING`, never the
  values; they have no default and are set by hand) and shows the last log
  lines of bot-router, chore-bot and marstallwache-bot. Credentials come from the local `.env` through
  `ssh_config.py`.
- **FR5** — Release: every release a group can notice gets a
  `## <date> – <title>` entry at the top of `CHANGELOG.md`, with a
  `<bot>-de` / `<bot>-en` block for each bot that changed. After deploying,
  `python broadcast_changelog.py` (dry run) and then `--send` send only the
  newest entry, each set-up group getting its own bot's block in its language.
  `--only <bot>` limits the send to one bot's groups. MarstallwacheBot
  (`marstallwache`) has direct chats only: its chats are the ones it has let in
  with the keyword (accepted), each getting the `marstallwache-de` or
  `marstallwache-en` block in its language.
- **FR6** — Signal link monitor: `check_signal_link.sh` runs on the VM by cron
  every 15 minutes and logs a line only when the link state changes
  (OK ↔ BROKEN).
- **FR7** — LLM host: official Ollama build (not Homebrew, which lacks
  structured output on MLX) on the Mac mini with
  `qwen3.8-35b-a3b-distill-abliterated:apex` (since 2026-12-02: IsValorum's Qwen3.8-35B-A3B
  distill, mixture of experts, GGUF on Ollama's llama.cpp engine, 14.7 GB).
  `huihui_ai/qwen3.8-abliterated:27b-q4_K_M` and `qwen3.6:35b` stay on disk as
  fallbacks. A daily launchd
  job installs the newest signed release and rolls back unless the new version
  answers a structured-output request; the release lookup retries up to 5 times
  and logs why each try failed. The model unloads after 5 min idle
  (`OLLAMA_KEEP_ALIVE=5m`, spec 006 FR9). Context must be at least 16384
  tokens for page reading.
- **FR8** — Rental page reads run at night (`POLL_TIMES=02:00` UTC) so that
  they do not hold up chore messages, because the Mac mini serves one request
  at a time.
- **FR9** — Google access for MarstallwacheBot (spec 010). Once, by hand: a
  Google Cloud project with the Sheets API on, an OAuth client of type
  *Desktop app*, and the consent screen set to **In production** (in
  *Testing*, Google drops the refresh token after 7 days). The app stays
  unverified; the login shows a warning to click through. On the operator's
  machine, `python MarstallwacheBot/google_login.py <client_secret.json>
  <out_token.json>` (needs `google-auth-oauthlib`, not in any
  requirements.txt; scope `spreadsheets`) writes the token file, which the
  operator copies to `/home/signalbot/bots/secrets/marstallwache-google-token.json`.
  The token acts as the operator's Google account: `secrets/` is in
  `.gitignore`, never uploaded by `deploy_stack.py`, and the login script is
  not copied into the image. Compose mounts the file read-only at
  `/secrets/marstallwache-google-token.json`. Deploy and `verify` print one
  line: `present`, `MISSING` because Docker made a directory in its place (the
  file was missing when the container started: remove it, copy the file,
  restart marstallwache-bot), or `MISSING` with the path to copy the file to.
- **FR10** — Live layout eval, run by hand, not in CI:
  `python MarstallwacheBot/evals/run_layout_eval.py --base-url <ollama>/v1
  --model <model>` sends each plan fixture to the local model and prints one
  PASS/FAIL line per fixture (exit code 1 if any fails). With `--sheet-id <id>
  --token-file <token.json>` it reads the real sheet instead and passes when the
  layout is valid and yields at least one shift (`--verbose` prints them). Run
  it when the real sheet arrives, as the go-live check of spec 010.

## Acceptance criteria

- **FR1** — `docker ps` on the VM shows the containers from FR1, and none
  listens on a non-loopback address.
- **FR2** — `docker compose down` followed by `up -d` keeps every chore,
  rental and job assignment.
- **FR3** — A bot started on a database from the previous release starts and
  keeps its rows.
- **FR4** — `python deploy_stack.py verify` reports `/health` ok for every bot,
  marstallwache-bot included, and `set` for `FESTIVAL_SHEET_ID` and
  `OPERATOR_CHAT` without printing their values.
  A new module added to a bot ships without touching `deploy_stack.py`. After a
  deploy, the VM has a fresh timestamped backup of each database.
- **FR5** — The dry run lists every group with the block it would get, and a
  group whose bot has no block in the newest entry gets nothing. Every
  accepted MarstallwacheBot chat appears with its `marstallwache-<language>`
  block when the newest entry has one; a chat not yet let in does not appear.
- **FR6** — Unlinking the device produces one BROKEN line within 15 minutes and
  no further lines while it stays broken.
- **FR7** — After the updater runs, `/api/ps` answers and a structured-output
  request returns valid JSON.
- **FR8** — No rental LLM request is logged on the Mac mini between 06:00 and
  24:00 local time, except for a manual `check`.
- **FR9** — `git status` never shows the token file, `python deploy_stack.py
  files` does not list it, and `verify` prints `google token: present` once
  the file is copied (`MISSING` before).
- **FR10** — The eval prints PASS for every fixture against the live model
  before the bot goes live.

## Open questions

None. Decided 2026-11-24: every database is backed up before a deploy, and
whole directories are uploaded instead of a file list (FR4). Whether SSH copy
stays the permanent deploy mechanism remains open in `TASKS.md` section 3. It
is not a requirement here.

## Not covered here

Security debt (host-key checking off, root password through `su`, `:latest`
images) is tracked in `TASKS.md` section 2, and is not a requirement.
