"""Tests for sheets.py (Google Sheet client) and the shared test doubles.

No network: AuthorizedSession and the credentials loader are patched.
"""
import unittest
from unittest import mock

import requests
from google.auth.exceptions import RefreshError

import sheets
from sheets import GoogleSheetClient, SheetAuthError, SheetError
from testing_fakes import FakeLlm, FakeSheet


class FakeResponse:
    def __init__(self, status=200, payload=None):
        self.status_code = status
        self._payload = payload if payload is not None else {}
        self.text = str(self._payload)

    def json(self):
        return self._payload


class GoogleClientCase(unittest.TestCase):
    def setUp(self):
        self.creds_patch = mock.patch.object(
            sheets.Credentials, "from_authorized_user_file", return_value=object())
        self.load_creds = self.creds_patch.start()
        self.addCleanup(self.creds_patch.stop)
        self.session = mock.Mock()
        self.session_patch = mock.patch.object(
            sheets, "AuthorizedSession", return_value=self.session)
        self.session_cls = self.session_patch.start()
        self.addCleanup(self.session_patch.stop)
        self.client = GoogleSheetClient("SHEET123", "/secret/token.json")


class TestAuth(GoogleClientCase):
    def test_loads_authorized_user_token_with_spreadsheets_scope(self):
        self.session.get.return_value = FakeResponse(200, {"sheets": []})
        self.client.read_all()
        self.load_creds.assert_called_once_with(
            "/secret/token.json",
            scopes=["https://www.googleapis.com/auth/spreadsheets"])
        self.session_cls.assert_called_once()

    def test_unreadable_token_file_raises_auth_error(self):
        self.load_creds.side_effect = FileNotFoundError("nope")
        with self.assertRaises(SheetAuthError):
            self.client.read_all()


class TestReadAll(GoogleClientCase):
    def test_reads_every_tab_formatted(self):
        self.session.get.side_effect = [
            FakeResponse(200, {"sheets": [
                {"properties": {"title": "Samstag"}},
                {"properties": {"title": "Ben's Tab"}},
            ]}),
            FakeResponse(200, {"valueRanges": [
                {"range": "Samstag!A1:C2", "values": [["Tor", "14:00"], ["Anna"]]},
                {"range": "'Ben''s Tab'!A1:A1"},
            ]}),
        ]
        self.assertEqual(self.client.read_all(), {
            "Samstag": [["Tor", "14:00"], ["Anna"]],
            "Ben's Tab": [],
        })
        meta_call, values_call = self.session.get.call_args_list
        self.assertIn("/spreadsheets/SHEET123", meta_call.args[0])
        self.assertEqual(meta_call.kwargs["params"],
                         {"fields": "sheets.properties.title"})
        self.assertIn("/spreadsheets/SHEET123/values:batchGet", values_call.args[0])
        params = values_call.kwargs["params"]
        self.assertEqual(params["valueRenderOption"], "FORMATTED_VALUE")
        self.assertEqual(params["ranges"], ["'Samstag'", "'Ben''s Tab'"])

    def test_no_tabs_skips_batch_get(self):
        self.session.get.return_value = FakeResponse(200, {"sheets": []})
        self.assertEqual(self.client.read_all(), {})
        self.assertEqual(self.session.get.call_count, 1)


class TestReadCells(GoogleClientCase):
    def test_returns_value_per_ref_and_empty_for_blank(self):
        self.session.get.return_value = FakeResponse(200, {"valueRanges": [
            {"range": "Samstag!E5", "values": [["Ben"]]},
            {"range": "Samstag!E6"},
        ]})
        got = self.client.read_cells(["'Samstag'!E5", "'Samstag'!E6"])
        self.assertEqual(got, {"'Samstag'!E5": "Ben", "'Samstag'!E6": ""})
        params = self.session.get.call_args.kwargs["params"]
        self.assertEqual(params["ranges"], ["'Samstag'!E5", "'Samstag'!E6"])
        self.assertEqual(params["valueRenderOption"], "FORMATTED_VALUE")

    def test_empty_refs_no_request(self):
        self.assertEqual(self.client.read_cells([]), {})
        self.session.get.assert_not_called()


class TestWriteCells(GoogleClientCase):
    """FR27: the swap is written with nothing else changed in the sheet."""

    def test_one_batch_update_with_only_given_cells(self):
        self.session.post.return_value = FakeResponse(200, {})
        self.client.write_cells({"'Samstag'!E5": "Clara", "'Sonntag'!B3": "Ben"})
        self.session.post.assert_called_once()
        self.session.get.assert_not_called()
        self.session.put.assert_not_called()
        call = self.session.post.call_args
        self.assertTrue(call.args[0].endswith("/spreadsheets/SHEET123/values:batchUpdate"))
        self.assertEqual(call.kwargs["json"], {
            "valueInputOption": "RAW",
            "data": [
                {"range": "'Samstag'!E5", "values": [["Clara"]]},
                {"range": "'Sonntag'!B3", "values": [["Ben"]]},
            ],
        })

    def test_nothing_to_write_sends_nothing(self):
        self.client.write_cells({})
        self.session.post.assert_not_called()

    def test_http_error_raises_sheet_error(self):
        self.session.post.return_value = FakeResponse(400, {"error": "bad"})
        with self.assertRaises(SheetError):
            self.client.write_cells({"'Samstag'!E5": "Clara"})


class TestErrors(GoogleClientCase):
    """FR4: the plan cannot be reached."""

    def test_network_error_raises_sheet_error(self):
        self.session.get.side_effect = requests.ConnectionError("down")
        with self.assertRaises(SheetError) as ctx:
            self.client.read_all()
        self.assertNotIsInstance(ctx.exception, SheetAuthError)

    def test_server_error_raises_sheet_error(self):
        self.session.get.return_value = FakeResponse(503, {})
        with self.assertRaises(SheetError):
            self.client.read_all()

    def test_bad_json_raises_sheet_error(self):
        resp = FakeResponse(200)
        resp.json = mock.Mock(side_effect=ValueError("not json"))
        self.session.get.return_value = resp
        with self.assertRaises(SheetError):
            self.client.read_all()

    def test_refused_refresh_raises_auth_error(self):
        self.session.get.side_effect = RefreshError("invalid_grant")
        with self.assertRaises(SheetAuthError):
            self.client.read_all()
        self.session.post.side_effect = RefreshError("invalid_grant")
        with self.assertRaises(SheetAuthError):
            self.client.write_cells({"'Samstag'!E5": "Clara"})

    def test_auth_error_is_a_sheet_error(self):
        self.assertTrue(issubclass(SheetAuthError, SheetError))


class TestA1(unittest.TestCase):
    def test_cell_ref_round_trip(self):
        ref = sheets.cell_ref("Ben's Tab", 5, 5)
        self.assertEqual(ref, "'Ben''s Tab'!E5")
        self.assertEqual(sheets.parse_ref(ref), ("Ben's Tab", 5, 5))
        self.assertEqual(sheets.cell_ref("X", 1, 28), "'X'!AB1")
        self.assertEqual(sheets.parse_ref("Samstag!AB1"), ("Samstag", 1, 28))


class TestFakeSheet(unittest.TestCase):
    def setUp(self):
        self.tabs = {"Samstag": [["Tor", "14:00", "Ben"], ["Schranke", "16:00", "Anna, Clara"]]}
        self.sheet = FakeSheet(self.tabs)

    def test_returns_tabs_as_copy(self):
        got = self.sheet.read_all()
        self.assertEqual(got, self.tabs)
        got["Samstag"][0][0] = "changed"
        self.assertEqual(self.sheet.read_all()["Samstag"][0][0], "Tor")

    def test_read_cells(self):
        self.assertEqual(
            self.sheet.read_cells(["'Samstag'!C1", "'Samstag'!C2", "'Samstag'!Z9"]),
            {"'Samstag'!C1": "Ben", "'Samstag'!C2": "Anna, Clara", "'Samstag'!Z9": ""})

    def test_records_and_applies_writes(self):
        self.sheet.write_cells({"'Samstag'!C1": "Clara", "'Samstag'!E1": "x"})
        self.assertEqual(self.sheet.writes, [{"'Samstag'!C1": "Clara", "'Samstag'!E1": "x"}])
        self.assertEqual(self.sheet.read_all()["Samstag"][0], ["Tor", "14:00", "Clara", "", "x"])

    def test_raises_when_set_to_fail(self):
        self.sheet.fail = True
        with self.assertRaises(SheetError):
            self.sheet.read_all()
        with self.assertRaises(SheetError):
            self.sheet.write_cells({"'Samstag'!C1": "Clara"})
        self.assertEqual(self.sheet.writes, [])
        self.sheet.fail = False
        self.assertEqual(self.sheet.read_all(), self.tabs)

    def test_fail_next_n_calls_with_custom_error(self):
        self.sheet.fail_next(2, SheetAuthError("refused"))
        for _ in range(2):
            with self.assertRaises(SheetAuthError):
                self.sheet.read_all()
        self.assertEqual(self.sheet.read_all(), self.tabs)

    def test_changes_between_calls(self):
        later = {"Samstag": [["Tor", "14:00", "Clara"]]}
        self.sheet.change_after_next_read(later)
        self.assertEqual(self.sheet.read_all(), self.tabs)
        self.assertEqual(self.sheet.read_all(), later)
        self.sheet.change_after_next_read({"Samstag": [["Tor", "14:00", "Dora"]]})
        self.sheet.read_all()
        self.assertEqual(self.sheet.read_cells(["'Samstag'!C1"]), {"'Samstag'!C1": "Dora"})

    def test_counts_calls(self):
        self.sheet.read_all()
        self.sheet.read_cells([])
        self.assertEqual(self.sheet.calls, ["read_all", "read_cells"])


class TestFakeLlm(unittest.TestCase):
    def test_canned_answers_in_order_then_none(self):
        llm = FakeLlm({"intent": "list"}, None, {"intent": "help"})
        msgs = [{"role": "user", "content": "x"}]
        self.assertEqual(llm.complete_json(msgs, {"type": "object"}, "intent"), {"intent": "list"})
        self.assertIsNone(llm.complete_json(msgs, {}, "intent"))
        self.assertEqual(llm.complete_json(msgs, {}, "intent"), {"intent": "help"})
        self.assertIsNone(llm.complete_json(msgs, {}, "intent"))
        self.assertEqual(len(llm.calls), 4)
        self.assertEqual(llm.calls[0], (msgs, {"type": "object"}, "intent"))

    def test_add_and_callable(self):
        llm = FakeLlm()
        llm.add(lambda messages, schema, name: {"name": name})
        self.assertEqual(llm.complete_json([], {}, "layout"), {"name": "layout"})

    def test_answers_are_copies(self):
        answer = {"rules": [1]}
        llm = FakeLlm(answer)
        llm.complete_json([], {}, "n")["rules"].append(2)
        self.assertEqual(answer, {"rules": [1]})


if __name__ == "__main__":
    unittest.main()
