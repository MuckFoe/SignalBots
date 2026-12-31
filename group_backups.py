"""Delete a chat's data on the server, and list, restore or remove the backups (spec 016).

    python group_backups.py chats                        # chats with data, and groups the bot is in
    python group_backups.py delete <chat>                # back up and delete a chat's data, then leave the group
    python group_backups.py list                         # the backups
    python group_backups.py restore <reference> <chat> --preview   # what a restore would do
    python group_backups.py restore <reference> <chat>
    python group_backups.py remove <reference>           # delete a backup for good
    python group_backups.py log                          # what happened, without chat names

<chat> is an id from `chats` (group:... or dm:..., in quotes) or a name that only one chat has.
delete, restore and remove show what they are about to do and go on only after "yes" or "ja".

The work is done by operator_cli.py in the router's container; this script reaches it over SSH.
Exit code: 0 done, 1 refused, failed, not confirmed or not finished, 2 wrong usage.
"""

import argparse
import json
import shlex
import sys
import time
import unicodedata
from datetime import datetime
from zoneinfo import ZoneInfo

import paramiko

from deploy_stack import run
from ssh_config import HOST, PASSWORD, SU, USER

CLI = ("docker", "exec", "-i", "bot-router", "python", "operator_cli.py")
# Longer than operator_cli.py itself waits for the router.
CALL_TIMEOUT = 930
POLL_SECONDS = 3
POLLS = 200  # about 10 minutes
POLL_TIMEOUT = 60
MAX_LOST_POLLS = 5  # in a row

# The same clock as in the messages to the chats.
GERMAN_TIME = ZoneInfo("Europe/Berlin")
PLATFORMS = {"signal": "Signal", "whatsapp": "WhatsApp"}
WARNINGS = {
    "goodbye_failed": "The goodbye message could not be sent.",
    "leave_failed": "The bot could not leave the group. It stays silent there; please remove it from the group.",
    "announce_failed": "The chat could not be told that its data is back.",
}
FAILURES = {
    "group_list": "the messenger did not say which groups the bot is in",
    "backup_file": "the backup file could not be written",
    "backup": "the backup cannot be read",
    "expired": "the backup has expired",
    "bad_target": "the target is not the id of a chat",
    "not_member": "the bot is not in the target group",
    "in_use": "the target chat already has data",
    "unknown_bot": "the backup has data of a bot that no longer runs",
    "unreachable": "a bot did not answer",
    "refused": "the data could not be imported",
    "interrupted": "the router was restarted",
    "error": "unexpected error, details are in the router's log",
}


class Refused(Exception):
    """The text is for the operator. lost: no answer came, so a change may have started all the same."""

    def __init__(self, reason: str, lost: bool = False) -> None:
        super().__init__(reason)
        self.lost = lost


def call(ssh: paramiko.SSHClient, *arguments: str, timeout: int = CALL_TIMEOUT) -> dict:
    """The answer of operator_cli.py, or Refused."""
    command = SU + shlex.quote(shlex.join([*CLI, *arguments]))
    try:
        _, out, _ = run(ssh, command, timeout=timeout)
    except (OSError, EOFError, paramiko.SSHException) as error:  # a timeout is an OSError
        raise Refused(f"no answer from the server ({type(error).__name__})", lost=True) from error
    for line in out.splitlines():
        try:
            answer = json.loads(line[line.find("{"):])  # su's "Password:" can be on the same line
        except ValueError:
            continue
        if isinstance(answer, dict):
            if "error" in answer:
                raise Refused(clean(answer["reason"]), lost=answer["error"] == "no_answer")
            return answer
    raise Refused(f"unexpected answer from the server: {clean(' '.join(out.split()))[-300:] or 'nothing'}", lost=True)


# Texts


def clean(text: str) -> str:
    """Group names come from strangers: nothing in them may control the terminal."""
    return "".join(character for character in text if character.isprintable())


def when(moment: str) -> str:
    local = datetime.fromisoformat(moment.replace("Z", "+00:00")).astimezone(GERMAN_TIME)
    return f"{local.day} {local:%b %Y, %H:%M}"


def title(chat: dict) -> str:
    return f"{clean(chat['name'] or '') or '(name not known)'} ({PLATFORMS.get(chat['platform'], chat['platform'])})"


def print_amounts(counts: dict[str, dict[str, int]]) -> None:
    for part, tables in counts.items():
        amounts = ", ".join(f"{table.replace('_', ' ')} {amount}" for table, amount in tables.items() if amount)
        print(f"  {part}: {amounts or 'nothing'}")


def print_backup(backup: dict) -> None:
    if backup["error"]:
        print(f"{backup['reference']}  UNREADABLE: {clean(backup['error'])}")
        return
    print(f"{backup['reference']}  {title(backup)}")
    print(f"  bots: {', '.join(backup['bots']) or 'none'}")
    print(f"  deleted {when(backup['deleted_at'])}, expires {when(backup['expires_at'])}")


def print_unreadable(answer: dict) -> None:
    if answer["unreadable"]:
        print(
            f"Warning: no answer from {', '.join(answer['unreadable'])}. "
            "Chats, names or data may be missing from the list."
        )


# Steps


def confirmed(question: str) -> bool:
    try:
        answer = input(f'{question} Type "yes" to go on: ')
    except (EOFError, KeyboardInterrupt):
        print()
        answer = ""
    if answer.strip().lower() in ("yes", "ja"):
        return True
    print("Not confirmed. Nothing was changed.")
    return False


def change(ssh: paramiko.SSHClient, *arguments: str) -> dict:
    try:
        return call(ssh, *arguments, "--yes")
    except Refused as refused:
        if refused.lost:
            raise Refused(f"{refused}. The {arguments[0]} may have started: check `log` and `chats` or `list`.") from refused
        raise


def find_chat(ssh: paramiko.SSHClient, wanted: str) -> str:
    """The id of a chat given by id or name."""
    if wanted.startswith(("group:", "dm:")):
        return wanted

    def key(name: str) -> str:
        return unicodedata.normalize("NFC", clean(name)).strip().casefold()

    answer = call(ssh, "chats")
    print_unreadable(answer)
    found = [chat for chat in answer["chats"] if chat["name"] and key(chat["name"]) == key(wanted)]
    if not found:
        raise Refused(f'No chat is called "{wanted}". `chats` shows names and ids.')
    if len(found) > 1:
        ids = "\n".join(f"  {clean(chat['id'])}  {title(chat)}" for chat in found)
        raise Refused(f'Several chats are called "{wanted}". Use the id:\n{ids}')
    return found[0]["id"]


def wait(ssh: paramiko.SSHClient, kind: str, reference: str) -> int:
    """Follow a started deletion or restore to its end."""
    noun = "deletion" if kind == "delete" else "restore"
    print(f"The {noun} {reference} has started. Waiting for it to finish ...", flush=True)
    lost = 0
    for _ in range(POLLS):
        time.sleep(POLL_SECONDS)
        try:
            job = call(ssh, "job", reference, timeout=POLL_TIMEOUT)
        except Refused:
            lost += 1
            if lost == MAX_LOST_POLLS:
                break
            continue
        lost = 0
        if job["status"] == "running":
            if not job["stuck"]:
                continue
            if kind == "delete":
                print("The deletion is stuck: a part of the data could not be removed. The backup exists.")
            else:
                print("The restore failed and is stuck: data already imported could not be removed again.")
            print("The router tries again every minute; until then the chat gets no answers. `log` shows the end.")
            return 1
        if job["status"] == "failed":
            code, _, part = job["detail"].partition(", ")
            reason = FAILURES.get(code, f"{code} did not hand over its data") + (f" ({part})" if part else "")
            print(f"The {noun} failed: {reason}. Nothing was changed.")
            return 1
        if kind == "delete":
            print(f"Done. The data is deleted. Backup: {reference}, kept for 90 days.")
        else:
            print("Done. The data is back in the chat. The backup stays until it expires.")
        for warning in job["warnings"]:
            print(f"Warning: {WARNINGS.get(warning, warning)}")
        return 0
    print(f"The {noun} is still running, or the server does not answer. It goes on without this script; see `log`.")
    return 1


# Commands


def chats(ssh: paramiko.SSHClient, _: argparse.Namespace) -> int:
    answer = call(ssh, "chats")
    for chat in answer["chats"]:
        print(title(chat))
        print(f"  id: {clean(chat['id'])}")
        print(f"  bot in use: {chat['active_job'] or 'none'}; data: {', '.join(chat['bots']) or 'none'}")
        if chat["in_chat"] is not True:
            print("  the bot is not in this group" if chat["in_chat"] is False else "  not known if the bot is in it")
        if chat["job"]:
            print(f"  unfinished deletion or restore: {chat['job']}")
    print(f"{len(answer['chats'])} chat(s).")
    print_unreadable(answer)
    return 0


def delete(ssh: paramiko.SSHClient, options: argparse.Namespace) -> int:
    scope_id = find_chat(ssh, options.chat)
    stored = call(ssh, "amounts", scope_id)
    chat = stored["chat"]
    print(title(chat))
    print(f"  id: {clean(chat['id'])}")
    print("Stored data:")
    print_amounts({**{bot: data["counts"] for bot, data in stored["bots"].items()}, "router": stored["router"]})
    if chat["in_chat"] is False:
        print("The bot is not in this group any more, so there will be no goodbye message.")
    elif scope_id.startswith("group:"):
        print("The bot will say goodbye and leave the group.")
    else:
        print("The bot will say goodbye.")
    if not confirmed("Back up and delete all of this?"):
        return 1
    return wait(ssh, "delete", change(ssh, "delete", scope_id)["reference"])


def list_backups(ssh: paramiko.SSHClient, _: argparse.Namespace) -> int:
    backups = call(ssh, "list")["backups"]
    for backup in backups:
        print_backup(backup)
    print(f"{len(backups)} backup(s).")
    return 0


def restore(ssh: paramiko.SSHClient, options: argparse.Namespace) -> int:
    scope_id = find_chat(ssh, options.chat)
    preview = call(ssh, "preview", options.reference, scope_id)
    print(f"Backup {preview['reference']}, deleted {when(preview['deleted_at'])}, expires {when(preview['expires_at'])}")
    for label in ("source", "target"):
        print(f"{label.capitalize()}: {title(preview[label])}")
        print(f"  id: {clean(preview[label]['scope_id'])}")
    print("Data to restore:")
    print_amounts(preview["counts"])
    if options.preview:
        print("Preview only. Nothing was changed.")
        return 0
    if not confirmed("Restore this into the target chat?"):
        return 1
    return wait(ssh, "restore", change(ssh, "restore", options.reference, scope_id)["reference"])


def remove(ssh: paramiko.SSHClient, options: argparse.Namespace) -> int:
    found = [backup for backup in call(ssh, "list")["backups"] if backup["reference"] == options.reference]
    if not found:
        raise Refused(f"No backup {options.reference}. `list` shows them all.")
    print_backup(found[0])
    if not confirmed("Remove this backup for good? The chat can then never be restored."):
        return 1
    change(ssh, "remove", options.reference)
    print(f"Backup {options.reference} is removed.")
    return 0


def log(ssh: paramiko.SSHClient, _: argparse.Namespace) -> int:
    for event in call(ssh, "log")["events"]:
        detail = f" ({event['detail']})" if event["detail"] else ""
        print(f"{when(event['at'])}  {event['reference']}  {event['event'].replace('_', ' ')}{detail}")
    return 0


def parse(arguments: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, function, fields in (
        ("chats", chats, ()),
        ("delete", delete, ("chat",)),
        ("list", list_backups, ()),
        ("restore", restore, ("reference", "chat")),
        ("remove", remove, ("reference",)),
        ("log", log, ()),
    ):
        command = commands.add_parser(name)
        command.set_defaults(function=function)
        for field in fields:
            # References are typed by hand.
            command.add_argument(field, type=str.upper if field == "reference" else str)
        if name == "restore":
            command.add_argument("--preview", action="store_true", help="only show what would be restored")
    return parser.parse_args(arguments)


def main(arguments: list[str]) -> int:
    options = parse(arguments)
    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        ssh.connect(HOST, username=USER, password=PASSWORD, timeout=20)
        ssh.get_transport().set_keepalive(30)  # the operator may think for a while before the "yes"
        return options.function(ssh, options)
    except Refused as refused:
        print(f"Error: {refused}")
    except (OSError, paramiko.SSHException) as error:
        print(f"Error: no connection to the server ({type(error).__name__})")
    except KeyboardInterrupt:
        print("\nStopped. A deletion or restore that has started goes on; see `log`.")
    finally:
        ssh.close()
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
