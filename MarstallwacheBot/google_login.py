"""One-time Google login for MarstallwacheBot (operator machine only).

Usage:
    python google_login.py <client_secret.json> <out_token.json>

Runs the installed-app OAuth flow on localhost with the scope
https://www.googleapis.com/auth/spreadsheets and writes the authorized-user
JSON (client id, client secret, refresh token) that the bot reads. Copy the
written file to /home/signalbot/bots/secrets/marstallwache-google-token.json.

Needs google-auth-oauthlib, which is deliberately not in requirements.txt:
it is imported only inside main(), so the bot and its tests never need it.
This script is not imported by the bot and not copied into the image.

The client must be an OAuth client of type "Desktop app" and the consent
screen must be "In production"; in "Testing" Google drops the refresh token
after 7 days.

Check by hand once: the written token loads with
google.oauth2.credentials.Credentials.from_authorized_user_file(<out_token.json>).
"""

import sys

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]

USAGE = "usage: python google_login.py <client_secret.json> <out_token.json>"


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        print(USAGE, file=sys.stderr)
        return 2
    client_secret, out_token = args

    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_secrets_file(client_secret, SCOPES)
    # offline + consent so Google always returns a refresh token
    creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")
    if not creds.refresh_token:
        print("Google returned no refresh token; nothing written.", file=sys.stderr)
        return 1
    with open(out_token, "w", encoding="utf-8") as fh:
        fh.write(creds.to_json())
    print(f"Token written to {out_token}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
