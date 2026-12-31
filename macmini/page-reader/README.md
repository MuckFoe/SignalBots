# Page reader (Mac mini)

Opens a fewo-direkt page in a normal, visible Chrome and returns its text to the
rental bot (specs 011, 015). It does not hide what it is: if the site refuses or shows
a bot check, it reports that and stops.

A Chrome window opens for a few seconds on each load. That is expected.

## Set up

1. **On the Mac mini:** install Google Chrome from <https://www.google.com/chrome/>
   into *Applications* and open it once.

2. **On your Mac**, from the root of this repository, copy the files over:

   ```bash
   ssh moritz@Moritzs-Mac-Mini.local 'mkdir -p ~/page-reader ~/Library/LaunchAgents' && scp macmini/page-reader/{reader.py,trial.py,requirements.txt,local.page-reader.plist} moritz@Moritzs-Mac-Mini.local:page-reader/
   ```

3. **On the Mac mini**, create the environment:

   ```bash
   cd ~/page-reader && ~/.local/bin/uv venv --python 3.12 .venv && ~/.local/bin/uv pip install --python .venv/bin/python -r requirements.txt
   ```

4. Make a token. Only this user can read the file:

   ```bash
   (umask 077 && openssl rand -hex 32 > ~/page-reader/token)
   ```

5. Start the reader. It then starts by itself after every login:

   ```bash
   cp ~/page-reader/local.page-reader.plist ~/Library/LaunchAgents/ && launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.page-reader.plist
   ```

6. Check it, then restart the Mac mini and check once more:

   ```bash
   curl -s http://127.0.0.1:8765/health
   ```

   It answers `{"status": "ok"}`. The log is `~/Library/Logs/page-reader.log`.

### Calendar mode (spec 011)

With `"calendar_months": N` (1–24) in the request, the reader also opens the
page's date picker after a clear load and pages forward until it has seen N
months, or there is no next month. The answer then has `"calendar"`: one entry
per day, `{"date", "state", "selectable", "price"}`, or `null` if the picker
did not open. `state` is the site's word (`available`, `unavailable`,
`am-unavailable`, `pm-unavailable`); `price` is the average a night shown on
days an arrival is possible. The calendar comes with the page load, so paging
sends the site no data request. Nothing else is clicked: dates are not picked
and "Senden" is never pressed (it sends ~10 data requests and was refused). With
`"calendar_from": "YYYY-MM"` it first pages back to that month if the picker
opened later (it opens at the link's check-in month); the answer then holds
exactly the N months from there. `testdata/calendar/` holds two
views saved by the probe load of 2026-12-31.

### Tier 3: the last-resort browser (spec 015)

The bot asks for `"browser": "last_resort"` only when a site has refused the
ordinary browser. That load goes through [Patchright](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python)
instead of Playwright. It opens the same installed Chrome, visible, with its own
user agent, `de-DE`, a fresh profile and optional cookies declined. No proxy, no
account, no CAPTCHA solving.

`patchright` is in `requirements.txt`, so step 3 installs it. On a reader that
is already set up, copy the new files over (step 2), then on the Mac mini:

```bash
cd ~/page-reader && ~/.local/bin/uv pip install --python .venv/bin/python -r requirements.txt && launchctl kickstart -k gui/$(id -u)/local.page-reader
```

No `patchright install` is needed: it uses Google Chrome from *Applications*.

The reader answers on the Mac mini's wired address in the home network
(`PAGE_READER_HOST` 192.168.178.109 in the plist, since 2026-12-31; until then only
127.0.0.1), so the rental bot on the server can reach it. Every request still needs
the token. A trial run on the mini itself then uses `http://192.168.178.109:8765`.

## Run the trial

`stays.csv` has one stay per line: link, check-in, nights, guests.

```
https://www.fewo-direkt.de/ferienwohnung-ferienhaus/p5063037,2027-10-02,7,10
```

Start it at about 07:00 to spread the loads over a whole day. It keeps running
after you log out of the terminal:

```bash
cd ~/page-reader && nohup .venv/bin/python -u trial.py stays.csv > trial.log 2>&1 &
```

It reads each stay once, between 07:00 and 23:00, at least 5 minutes apart, and
stops at the first refusal. Results are in `~/page-reader-trial/`.

## Stop or remove

```bash
launchctl bootout gui/$(id -u)/local.page-reader
```

Delete `~/Library/LaunchAgents/local.page-reader.plist` and `~/page-reader` to
remove it for good.

## Tests

```bash
python -m unittest discover -p 'test_*.py'
```
