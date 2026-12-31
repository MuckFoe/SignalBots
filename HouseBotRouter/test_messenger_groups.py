import base64
import json
import unittest
from unittest.mock import patch

import requests

from signal_client import SignalClient
from whatsapp_client import WhatsAppClient

# Answer shapes come from the public sources of signal-cli-rest-api and WAHA,
# with invented ids. The live check of spec 016 (task 1) must confirm them.

BOT = "+4915550000000"
INTERNAL_ID = "aW52ZW50ZWQtZ3JvdXAtMQ=="
ENCODED_ID = "group." + base64.b64encode(INTERNAL_ID.encode()).decode()
ME = {"id": "4915550000000@c.us", "lid": "9000@lid", "pushName": "Bot"}


class FakeHttp:
    """Stands in for requests' transport: records calls, answers by method and path."""

    def __init__(self, answers: dict) -> None:
        self.answers = answers
        self.calls: list[tuple[str, str]] = []
        self.headers: list = []

    def __call__(self, session, prepared, **kwargs):
        path = prepared.url.split("example.test", 1)[1]
        self.calls.append((prepared.method, path))
        self.headers.append(prepared.headers)
        status, body = self.answers[(prepared.method, path)]
        response = requests.Response()
        response.status_code = status
        response._content = b"" if body is None else json.dumps(body).encode()
        response.url = prepared.url
        response.request = prepared
        return response


class HttpTestCase(unittest.TestCase):
    def serve(self, answers: dict) -> FakeHttp:
        self.addCleanup(patch.stopall)
        patch.stopall()
        http = FakeHttp(answers)
        patch("requests.Session.send", autospec=True, side_effect=http).start()
        return http


class SignalGroupTests(HttpTestCase):
    QUIT = ("POST", f"/v1/groups/{BOT}/{ENCODED_ID}/quit")
    LIST = ("GET", f"/v1/groups/{BOT}")

    def setUp(self) -> None:
        self.client = SignalClient("http://example.test/", BOT)

    def test_leave_uses_encoded_group_id(self) -> None:
        for group_id in (INTERNAL_ID, ENCODED_ID):
            with self.subTest(group_id=group_id):
                http = self.serve({self.QUIT: (204, None)})
                self.client.leave_group(group_id)
                self.assertEqual(http.calls, [self.QUIT])

    def test_error_status_raises(self) -> None:
        self.serve({self.QUIT: (400, {"error": "no"}), self.LIST: (400, {"error": "no"})})
        with self.assertRaises(requests.HTTPError):
            self.client.leave_group(INTERNAL_ID)
        with self.assertRaises(requests.HTTPError):
            self.client.list_groups()

    def test_list_leaves_out_groups_the_bot_has_left(self) -> None:
        def entry(name: str, internal_id: str, **extra) -> dict:
            return {"name": name, "id": "group.x", "internal_id": internal_id, "blocked": False, **extra}

        self.serve({self.LIST: (200, [
            entry("WG", INTERNAL_ID, member=True, members=[BOT, "+4915550000001"]),
            entry("Left", "bGVmdA==", member=False, members=["+4915550000001"]),
        ])})
        self.assertEqual(self.client.list_groups(), [
            {"id": INTERNAL_ID, "name": "WG"},
        ])

    def test_without_a_member_flag_the_numbers_decide(self) -> None:
        """What signal-cli-rest-api 0.100 on the server answers."""
        groups = [
            {"name": "WG", "internal_id": INTERNAL_ID, "members": [BOT, "+4915550000001"]},
            {"name": "Others stay", "internal_id": "bGVmdA==", "members": ["+4915550000001"]},
            {"name": "Empty", "internal_id": "ZW1wdHk=", "members": []},
        ]
        with patch("signal_client.requests.get") as get:
            get.return_value.json.return_value = groups
            self.assertEqual(SignalClient("http://signal", BOT).list_groups(), [{"id": INTERNAL_ID, "name": "WG"}])

    def test_unreadable_list_raises(self) -> None:
        for body in ({"error": "x"}, None, ["x"], [{"name": "no id", "member": True}],
                     [{"name": "membership unknown", "internal_id": INTERNAL_ID}]):
            with self.subTest(body=body):
                self.serve({self.LIST: (200, body)})
                with self.assertRaises(requests.RequestException):
                    self.client.list_groups()


class WhatsAppGroupTests(HttpTestCase):
    LEAVE = ("POST", "/api/default/groups/120363000000000001%40g.us/leave")
    LIST = ("GET", "/api/default/groups")
    SELF = ("GET", "/api/sessions/default/me")

    def setUp(self) -> None:
        self.client = WhatsAppClient("http://example.test/", "test-key")

    def listed(self, groups, me=ME) -> list[dict]:
        self.serve({self.LIST: (200, groups), self.SELF: (200, me)})
        return self.client.list_groups()

    def test_leave_escapes_the_at_sign(self) -> None:
        for status in (200, 201):
            with self.subTest(status=status):
                http = self.serve({self.LEAVE: (status, None)})
                self.client.leave_group("120363000000000001@g.us")
                self.assertEqual(http.calls, [self.LEAVE])
                self.assertEqual(http.headers[0]["X-Api-Key"], "test-key")

    def test_error_status_raises(self) -> None:
        self.serve({self.LEAVE: (500, {}), self.LIST: (500, {}), self.SELF: (200, ME)})
        with self.assertRaises(requests.HTTPError):
            self.client.leave_group("120363000000000001@g.us")
        with self.assertRaises(requests.HTTPError):
            self.client.list_groups()

    def test_webjs_list_leaves_out_groups_the_bot_has_left(self) -> None:
        def chat(id_, name: str, *participants: str) -> dict:
            return {"id": id_, "name": name, "isGroup": True, "groupMetadata": {
                "participants": [{"id": {"_serialized": p}, "isAdmin": False} for p in participants]}}

        self.assertEqual(
            self.listed([
                chat({"server": "g.us", "user": "1", "_serialized": "1@g.us"}, "WG", "49111@c.us", ME["id"]),
                chat({"$1": "2@g.us"}, "By lid", "9000@lid"),
                chat({"_serialized": "3@g.us"}, "Left", "49111@c.us", "8000@lid"),
            ]),
            [{"id": "1@g.us", "name": "WG"}, {"id": "2@g.us", "name": "By lid"}],
        )

    def test_noweb_list_is_keyed_by_id(self) -> None:
        self.assertEqual(
            self.listed({
                "1@g.us": {"id": "1@g.us", "subject": "WG", "participants": [
                    {"id": "7@lid", "phoneNumber": "4915550000000@s.whatsapp.net", "admin": None}]},
                "2@g.us": {"id": "2@g.us", "subject": "Left", "participants": [{"id": "49111@s.whatsapp.net"}]},
            }),
            [{"id": "1@g.us", "name": "WG"}],
        )
        self.assertEqual(self.listed({}), [])

    def test_gows_list(self) -> None:
        self.assertEqual(
            self.listed([
                {"JID": "1@g.us", "Name": "WG", "Participants": [
                    {"JID": "9000@lid", "PhoneNumber": "", "LID": "9000@lid"}]},
                {"JID": "2@g.us", "Name": "Left", "Participants": [{"JID": "49111@s.whatsapp.net"}]},
            ]),
            [{"id": "1@g.us", "name": "WG"}],
        )

    def test_own_id_with_device_number(self) -> None:
        me = {"id": "4915550000000:12@s.whatsapp.net", "pushName": "Bot"}
        groups = [{"id": "1@g.us", "subject": "WG", "participants": [{"id": ME["id"]}]}]
        self.assertEqual(self.listed(groups, me), [{"id": "1@g.us", "name": "WG"}])

    def test_membership_that_cannot_be_told_is_marked_and_blocks_no_other_group(self) -> None:
        no_lid = {"id": ME["id"], "pushName": "Bot"}
        for group, me in (
            ({"id": "1@g.us", "name": "WG", "groupMetadata": {}}, ME),
            ({"id": "1@g.us", "name": "WG", "groupMetadata": {"participants": []}}, ME),
            ({"id": "1@g.us", "name": "WG", "participants": [{"id": "9000@lid"}]}, no_lid),
        ):
            with self.subTest(group=group):
                clear = {"id": "5@g.us", "name": "Clear", "participants": [{"id": ME["id"]}]}
                self.assertEqual(self.listed([group, clear], me), [
                    {"id": "1@g.us", "name": "WG", "unknown": True}, {"id": "5@g.us", "name": "Clear"},
                ])

    def test_unreadable_answers_raise(self) -> None:
        for groups, me in (([], None), ([], {}), (None, ME), ("x", ME), ({"error": "x"}, ME), ([{"name": "x"}], ME)):
            with self.subTest(groups=groups, me=me):
                with self.assertRaises(requests.RequestException):
                    self.listed(groups, me)


if __name__ == "__main__":
    unittest.main()
