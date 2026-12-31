"""The operator's command line for deleted chats and their backups (spec 016).

    docker exec -i bot-router python operator_cli.py <command> ...

It runs inside the router's container, because /operator/* answers nobody else. It prints one
line of JSON, also for errors: {"error": code, "reason": English text, ...}.
Exit code: 0 done, 1 refused, 2 wrong usage, 3 no answer from the router.

It asks no questions: a changing command needs --yes, and the script on top of it asks first.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

import requests

# Counting asks every bot, and listing groups can take minutes on a large account.
TIMEOUT_SECONDS = 900

# Command: (arguments, needs --yes, help)
COMMANDS = {
    "chats": ((), False, "chats with data and groups the bot is in"),
    "amounts": (("chat",), False, "what is stored for a chat"),
    "delete": (("chat",), True, "back up and delete a chat's data, then leave the group"),
    "list": ((), False, "the backups"),
    "preview": (("reference", "chat"), False, "what a restore would do"),
    "restore": (("reference", "chat"), True, "restore a backup into a chat"),
    "remove": (("reference",), True, "remove a backup for good"),
    "job": (("reference",), False, "how the latest deletion or restore of a backup went"),
    "log": ((), False, "all recorded events"),
}


class _UsageError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):
        raise _UsageError(message)


def _parse(arguments: list[str]) -> argparse.Namespace:
    parser = _Parser(prog="operator_cli.py")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, (fields, changes, help_text) in COMMANDS.items():
        command = commands.add_parser(name, help=help_text)
        for field in fields:
            command.add_argument(field)
        if changes:
            command.add_argument("--yes", action="store_true", help="really do it")
    return parser.parse_args(arguments)


def _call(command: str, fields: dict) -> tuple[int, dict]:
    url = f"http://127.0.0.1:{os.getenv('BOT_PORT', '5100')}/operator/{command}"
    try:
        with requests.Session() as session:
            session.trust_env = False  # never through a proxy
            response = session.post(url, json=fields, timeout=TIMEOUT_SECONDS)
        answer = response.json()
    except requests.RequestException as error:
        return 3, {"error": "no_answer", "reason": f"the router gives no usable answer ({type(error).__name__})"}
    return 0 if response.ok else 1, answer


def main(arguments: list[str]) -> int:
    try:
        options = vars(_parse(arguments))
    except _UsageError as error:
        code, answer = 2, {"error": "usage", "reason": str(error)}
    else:
        command = options.pop("command")
        if options.pop("yes", True):
            code, answer = _call(command, options)
        else:
            code, answer = 1, {"error": "not_confirmed", "reason": f"{command} changes data and needs --yes"}
    print(json.dumps(answer))
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
