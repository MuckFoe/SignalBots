"""Spec 001 FR16: the bot replies in the group when the group is renamed, on Signal and WhatsApp.

Only the network is replaced (the harness of test_delete_command), so the router and the messenger
clients run for real.
"""

from __future__ import annotations

import json
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import requests

from test_delete_command import ANNA, Network, app, http_answer

WA_GROUP = "120363000000000001@g.us"


class RenameNetwork(Network):
    """Adds WhatsApp sending and group lists to the delete tests' network."""

    def __init__(self) -> None:
        super().__init__()
        self.signal_names: dict[str, str] = {}
        self.whatsapp_names: dict[str, str] = {}

    def post(self, url: str, json: dict | None = None, **kwargs: object) -> requests.Response:
        if urlsplit(url).path == "/api/sendText":
            self.sent.append((json["chatId"], json["text"]))
            return http_answer(201, {})
        return super().post(url, json=json, **kwargs)

    def get(self, url: str, **kwargs: object) -> requests.Response:
        path = urlsplit(url).path
        if "/v1/groups/" in path:
            return http_answer(200, [{"internal_id": g, "name": n, "member": True} for g, n in self.signal_names.items()])
        if path.endswith("/me"):
            return http_answer(200, {"id": "491500000000@c.us"})
        if path.endswith("/groups"):
            return http_answer(200, [{"id": {"_serialized": g}, "name": n,
                                      "groupMetadata": {"participants": [{"id": {"_serialized": "491500000000@c.us"}}]}}
                                     for g, n in self.whatsapp_names.items()])
        return super().get(url, **kwargs)


class GroupRenameTests(unittest.TestCase):
    def setUp(self) -> None:
        self.group = f"rename-{self._testMethodName}"
        self.scope = f"group:{self.group}"
        self.net = RenameNetwork()
        for patcher in (patch("requests.post", self.net.post), patch("requests.get", self.net.get)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.drain)
        app.router.set_job(self.scope, "chores")
        app.router.set_job(f"group:{WA_GROUP}", "rentals")
        app.group_names.forget(self.scope)
        app.group_names.forget(f"group:{WA_GROUP}")

    def drain(self) -> None:
        while not app.outbound_messages.empty():
            app.outbound_messages.get()

    def deliver(self) -> list[str]:
        before = len(self.net.sent)
        while not app.outbound_messages.empty():
            app._send_next()
        return [message for _, message in self.net.sent[before:]]

    def signal(self, name: str, update: bool = True, message: str = "") -> list[str]:
        info = {"groupId": self.group, "groupName": name, "revision": 3, "type": "UPDATE" if update else "DELIVER"}
        data = {"groupInfo": info, **({"message": message} if message else {})}
        response = app.app.test_client().post("/webhook", json={"envelope": {"sourceNumber": ANNA, "dataMessage": data}})
        self.assertEqual(response.status_code, 200)
        return self.deliver()

    def whatsapp(self, subject: str, group: str = WA_GROUP) -> list[str]:
        body = {"event": "group.v2.update", "session": "default",
                "payload": {"group": {"id": group, "subject": subject}, "timestamp": 1, "_data": {}}}
        response = app.app.test_client().post("/webhook/whatsapp", json=body)
        self.assertEqual(response.status_code, 200)
        return self.deliver()

    def test_signal_rename_gets_a_reply_in_the_group_language(self) -> None:
        self.signal("WG Küche", update=False, message="hallo")   # the name the router knows
        self.assertEqual(self.signal("WG Bad"), ["✏️ Neuer Gruppenname: „WG Bad“. Ich bin weiter für euch da."])
        self.net.language = "en"
        self.assertEqual(self.signal("Flat"), ["✏️ New group name: “Flat”. I'm still here for you."])

    def test_whatsapp_rename_gets_a_reply(self) -> None:
        self.whatsapp("Urlaub 2027")                             # first sight: only noted
        self.assertEqual(self.whatsapp("Urlaub Tirol"),
                         ["✏️ Neuer Gruppenname: „Urlaub Tirol“. Ich bin weiter für euch da."])
        self.assertEqual(self.net.sent[-1][0], WA_GROUP)

    def test_silent_when_the_name_did_not_change(self) -> None:
        """Members joining or a new description send the same kind of update."""
        self.signal("WG", update=False, message="hallo")
        self.assertEqual(self.signal("WG"), [])
        self.whatsapp("Urlaub")
        self.assertEqual(self.whatsapp("Urlaub"), [])

    def test_silent_when_the_old_name_is_unknown(self) -> None:
        self.assertEqual(self.signal("WG"), [])
        self.assertEqual(app.group_names.get(self.scope), "WG")

    def test_silent_in_a_group_without_a_bot_or_after_a_move(self) -> None:
        other = f"group:{self.group}-free"
        app.group_names.remember(other, "Alt")
        info = {"groupId": f"{self.group}-free", "groupName": "Neu", "revision": 1, "type": "UPDATE"}
        app.app.test_client().post("/webhook", json={"envelope": {"sourceNumber": ANNA, "dataMessage": {"groupInfo": info}}})
        self.assertEqual(self.deliver(), [])
        self.assertEqual(app.group_names.get(other), "Neu")
        with patch.object(app.migration_store, "is_moved", lambda scope: True):
            self.signal("A", update=False, message="x")
            self.assertEqual(self.signal("B"), [])

    def test_ordinary_messages_still_reach_the_bot(self) -> None:
        self.assertEqual(self.signal("WG", update=False, message="hallo"), ["bot: hallo"])

    def test_names_are_learned_from_the_group_lists(self) -> None:
        self.net.signal_names[self.group] = "WG Küche"
        self.net.whatsapp_names[WA_GROUP] = "Urlaub"
        app.learn_group_names()
        self.assertEqual(app.group_names.get(self.scope), "WG Küche")
        self.assertEqual(app.group_names.get(f"group:{WA_GROUP}"), "Urlaub")
        self.assertEqual(len(self.signal("WG Bad")), 1)


if __name__ == "__main__":
    unittest.main()
