import os
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from unittest import mock

os.environ.setdefault("SIGNAL_BOT_NUMBER", "+10000000000")
with mock.patch("dotenv.load_dotenv"), tempfile.TemporaryDirectory() as _folder:
    with mock.patch.dict(os.environ, {"DATABASE_PATH": os.path.join(_folder, "import.db")}):
        import app as expense_app
import scope_guard
from commands import handle_command
from storage import Storage
from test_scope_backup import A, ANNA, B, BEN, CARLA, GROUP_A, GROUP_B, GROUP_NEW, NEW, fill


class GuardTestCase(unittest.TestCase):
    def setUp(self) -> None:
        for scope_id in scope_guard.blocked():
            scope_guard.unblock(scope_id)


class ScopeGuardTests(GuardTestCase):
    def test_long_work_can_tell_that_its_chat_was_deleted(self) -> None:
        before = scope_guard.deletions(A)
        with self.assertRaises(ValueError), scope_guard.deleting(A):
            raise ValueError
        self.assertEqual(scope_guard.deletions(A), before)
        with scope_guard.deleting(A):
            pass
        with scope_guard.reopening(A):
            pass
        self.assertFalse(scope_guard.is_blocked(A))
        self.assertEqual(scope_guard.deletions(A), before + 1)

    def test_block_and_unblock(self) -> None:
        scope_guard.block(B)
        scope_guard.block(A)
        self.assertEqual(scope_guard.blocked(), sorted([A, B]))
        self.assertTrue(scope_guard.is_blocked(A))
        scope_guard.unblock(A)
        scope_guard.unblock(A)
        self.assertFalse(scope_guard.is_blocked(A))
        self.assertEqual(scope_guard.blocked(), [B])

    def test_a_failed_delete_does_not_leave_the_chat_blocked(self) -> None:
        with self.assertRaises(ValueError), scope_guard.deleting(A) as already_deleted:
            self.assertFalse(already_deleted)
            raise ValueError
        self.assertFalse(scope_guard.is_blocked(A))

    def test_a_failed_repeat_keeps_a_deleted_chat_blocked(self) -> None:
        scope_guard.block(A)
        with self.assertRaises(ValueError), scope_guard.deleting(A) as already_deleted:
            self.assertTrue(already_deleted)
            raise ValueError
        self.assertTrue(scope_guard.is_blocked(A))

    def test_reopening_lifts_the_block_only_on_success(self) -> None:
        scope_guard.block(A)
        with self.assertRaises(ValueError), scope_guard.reopening(A):
            raise ValueError
        self.assertTrue(scope_guard.is_blocked(A))
        with scope_guard.reopening(A):
            pass
        self.assertFalse(scope_guard.is_blocked(A))

    def test_sweep_deletes_blocked_chats_only(self) -> None:
        scope_guard.block(A)
        scope_guard.block(f"dm:{ANNA}")
        delete = mock.Mock()
        scope_guard.sweep(delete)
        self.assertEqual(delete.mock_calls, [mock.call(f"dm:{ANNA}", None, None), mock.call(A, GROUP_A, None)])

    def test_sweep_waits_for_a_running_delete(self) -> None:
        # Otherwise it could delete rows that the delete is about to refuse.
        delete = mock.Mock()
        sweeper = threading.Thread(target=scope_guard.sweep, args=(delete,))
        with self.assertRaises(ValueError), scope_guard.deleting(A):
            sweeper.start()
            sweeper.join(0.1)
            self.assertTrue(sweeper.is_alive())
            raise ValueError
        sweeper.join(5)
        delete.assert_not_called()


class EndpointTestCase(GuardTestCase):
    def setUp(self) -> None:
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.storage = Storage(os.path.join(folder.name, "e.db"))
        patcher = mock.patch.object(expense_app, "storage", self.storage)
        patcher.start()
        self.addCleanup(patcher.stop)

    def post(self, path: str, **body) -> tuple[int, dict]:
        response = expense_app.app.test_client().post(f"/internal/{path}", json=body)
        return response.status_code, response.get_json()

    def export(self, scope: str = A, group: str | None = GROUP_A) -> dict:
        status, part = self.post("backup/export", scope_id=scope, group_id=group)
        self.assertEqual(status, 200)
        return part

    def delete(self, scope: str = A, group: str | None = GROUP_A, **body) -> tuple[int, dict]:
        return self.post("backup/delete", scope_id=scope, group_id=group, **body)

    def restore(self, part: object, scope: str = A, group: str | None = GROUP_A, **body) -> tuple[int, dict]:
        return self.post("backup/import", part=part, from_scope=A, to_scope=scope, to_group_id=group, **body)

    def say(self, message: str, sender: str = ANNA) -> tuple[int, dict]:
        return self.post("handle", scope_id=A, group_id=GROUP_A, sender=sender, message=message)

    def dump(self) -> dict[str, list[tuple]]:
        with closing(sqlite3.connect(self.storage.db_path)) as conn:
            tables = conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name != 'sqlite_sequence'"
            ).fetchall()
            found = {table: sorted(conn.execute(f"SELECT * FROM {table}").fetchall(), key=repr) for (table,) in tables}
        return {table: rows for table, rows in found.items() if rows}


class CountTests(EndpointTestCase):
    def test_amounts_and_summary_in_the_requested_language(self) -> None:
        fill(self.storage, A, GROUP_A, ANNA, BEN)
        before = self.dump()
        status, answer = self.post("backup/count", scope_id=A, group_id=GROUP_A, language="en")
        self.assertEqual(status, 200)
        self.assertEqual(set(answer), {"counts", "total", "summary", "language"})
        self.assertEqual(answer["summary"], ["2 members", "2 expenses", "1 settlements"])
        self.assertEqual(answer["language"], "en")
        shared = sum(answer["counts"].get(table, 0) for table in ("chat_groups", "bot_state", "contacts"))
        self.assertGreater(shared, 0)
        self.assertEqual(answer["total"], sum(answer["counts"].values()) - shared)
        self.assertEqual(self.dump(), before)

    def test_without_a_language_the_chats_own_is_used(self) -> None:
        fill(self.storage, A, GROUP_A, ANNA, BEN)
        answer = self.post("backup/count", scope_id=A, group_id=GROUP_A)[1]
        self.assertEqual((answer["language"], answer["summary"][0]), ("de", "2 Mitglieder"))

    def test_a_merely_registered_chat_is_empty(self) -> None:
        self.storage.register_group(GROUP_A)
        answer = self.post("backup/count", scope_id=A, group_id=GROUP_A, language="de")[1]
        self.assertEqual((answer["total"], answer["summary"]), (0, []))


class DeleteTests(EndpointTestCase):
    def test_export_then_delete_leaves_only_the_other_chat(self) -> None:
        fill(self.storage, B, GROUP_B, BEN, CARLA)
        before = self.dump()
        fill(self.storage, A, GROUP_A, ANNA, BEN)
        part = self.export()
        self.assertEqual(set(part), {"version", "tables", "counts", "digest"})
        self.assertEqual(self.delete(digest=part["digest"]), (200, {"status": "deleted"}))
        self.assertEqual(self.dump(), before)
        self.assertEqual(scope_guard.blocked(), [A])

    def test_a_changed_digest_deletes_nothing(self) -> None:
        fill(self.storage, A, GROUP_A, ANNA, BEN)
        digest = self.export()["digest"]
        self.storage.add_settlement(A, BEN, ANNA, 500, "CHF", BEN, "")
        before = self.dump()
        self.assertEqual(self.delete(digest=digest), (409, {"error": "changed"}))
        self.assertEqual(self.dump(), before)
        self.assertFalse(scope_guard.is_blocked(A), "the chat still has its data")

    def test_a_chat_without_data(self) -> None:
        self.assertEqual(self.delete(digest=self.export()["digest"]), (200, {"status": "deleted"}))
        self.assertEqual(self.delete(), (200, {"status": "deleted"}))

    def test_a_repeated_delete_is_not_reported_as_changed(self) -> None:
        # The first answer can get lost. "changed" would make the router
        # replace the good backup with an export of the emptied chat.
        fill(self.storage, A, GROUP_A, ANNA, BEN)
        digest = self.export()["digest"]
        self.delete(digest=digest)
        self.assertEqual(self.delete(digest=digest), (200, {"status": "deleted"}))
        scope_guard.unblock(A)  # as after a restart of the bot
        self.assertEqual(self.delete(digest=digest), (200, {"status": "deleted"}))

    def test_scope_is_required(self) -> None:
        for path in ("count", "export", "delete"):
            self.assertEqual(self.post(f"backup/{path}", scope_id=None), (400, {"error": "scope_id required"}))


class OvertakenHandleTests(EndpointTestCase):
    def say_while(self, meanwhile, message: str = "deutsch") -> tuple[int, dict]:
        def handle(*args, **kwargs):
            meanwhile()
            return handle_command(*args, **kwargs)

        with mock.patch.object(expense_app, "handle_command", handle):
            return self.say(message)

    def test_a_message_overtaken_by_the_deletion_leaves_nothing(self) -> None:
        fill(self.storage, A, GROUP_A, ANNA, BEN)
        digest = self.export()["digest"]
        written = []

        def delete() -> None:
            self.assertEqual(self.delete(digest=digest)[0], 200)

        def handle(*args, **kwargs):
            delete()
            reply = handle_command(*args, **kwargs)
            written.append(self.dump())
            return reply

        with mock.patch.object(expense_app, "handle_command", handle):
            answer = self.say("deutsch")
        self.assertTrue(written[0], "the late message must write something for this test to mean anything")
        self.assertEqual(answer, (200, {"status": "processed", "reply": ""}))
        self.assertEqual(self.dump(), {})
        self.assertTrue(scope_guard.is_blocked(A))

    def test_a_refused_deletion_costs_a_message_nothing(self) -> None:
        fill(self.storage, A, GROUP_A, ANNA, BEN)
        before = self.dump()
        status, answer = self.say_while(lambda: self.delete(digest="outdated"), "help")
        self.assertTrue(answer["reply"])
        self.assertEqual(self.dump().keys(), before.keys())
        self.assertEqual(self.dump()["expenses"], before["expenses"])

    def test_a_failed_clean_up_still_gives_no_reply(self) -> None:
        def delete_then_break() -> None:
            self.delete()
            patcher = mock.patch.object(self.storage, "backup_delete", side_effect=sqlite3.OperationalError("locked"))
            patcher.start()
            self.addCleanup(patcher.stop)

        with self.assertLogs(expense_app.app.logger, "ERROR"):
            self.assertEqual(self.say_while(delete_then_break), (200, {"status": "processed", "reply": ""}))

    def test_the_next_message_lifts_the_guard(self) -> None:
        self.delete()
        status, answer = self.say("deutsch")
        self.assertTrue(answer["reply"])
        self.assertFalse(scope_guard.is_blocked(A))
        self.assertEqual(self.storage.get_language(A), "de")
        self.assertTrue(self.storage.has_language(A))


class SendLoopTests(EndpointTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.signal, self.whatsapp = mock.Mock(), mock.Mock()
        for name, client in (("signal", self.signal), ("whatsapp", self.whatsapp)):
            patcher = mock.patch.object(expense_app, name, client)
            patcher.start()
            self.addCleanup(patcher.stop)

    def send(self, *messages: tuple[str | None, str]) -> None:
        for group_id, recipient in messages:
            expense_app._queue_signal_reply(group_id, recipient, "hi")
        while not expense_app.outbound_messages.empty():
            expense_app._send_next()

    def test_queued_messages_to_deleted_chats_are_dropped(self) -> None:
        for scope, group in ((A, GROUP_A), (NEW, GROUP_NEW), (f"dm:{ANNA}", None)):
            self.delete(scope, group)
        self.send((GROUP_A, ""), (GROUP_NEW, ""), (None, ANNA), (GROUP_B, ""), (None, BEN))
        self.signal.send_group_message.assert_called_once_with(GROUP_B, "hi")
        self.signal.send_message.assert_called_once_with(BEN, "hi")
        self.whatsapp.send_message.assert_not_called()
        self.assertEqual(expense_app.outbound_messages.unfinished_tasks, 0)

    def test_message_queued_before_the_deletion_stays_dropped_when_the_chat_is_used_again(self) -> None:
        expense_app._queue_signal_reply(GROUP_A, "", "old")
        self.delete()
        self.say("deutsch")
        self.send()
        self.signal.send_group_message.assert_not_called()

    def test_after_the_next_message_replies_are_sent_again(self) -> None:
        self.delete()
        self.say("deutsch")
        self.send((GROUP_A, ""))
        self.signal.send_group_message.assert_called_once_with(GROUP_A, "hi")


class ImportTests(EndpointTestCase):
    def setUp(self) -> None:
        super().setUp()
        fill(self.storage, A, GROUP_A, ANNA, BEN)
        self.part = self.export()
        self.delete(digest=self.part["digest"])

    def test_dry_run_gives_the_amounts_and_changes_nothing(self) -> None:
        status, preview = self.restore(self.part, dry_run=True)
        self.assertEqual(status, 200)
        self.assertEqual(set(preview), {"counts", "members"})
        self.assertEqual(preview["counts"]["expenses"], 2)
        self.assertEqual(self.dump(), {})
        self.assertTrue(scope_guard.is_blocked(A))
        self.assertEqual(self.restore(self.part), (200, preview))

    def test_import_brings_the_data_back_and_lifts_the_guard(self) -> None:
        self.assertEqual(self.restore(self.part)[0], 200)
        self.assertEqual(self.export()["tables"]["expenses"], self.part["tables"]["expenses"])
        self.assertFalse(scope_guard.is_blocked(A))

    def test_undo_of_an_import(self) -> None:
        self.restore(self.part, NEW, GROUP_NEW)
        self.assertEqual(self.delete(NEW, GROUP_NEW), (200, {"status": "deleted"}))
        self.assertEqual(self.dump(), {})
        self.assertEqual(self.restore(self.part, NEW, GROUP_NEW)[0], 200)
        self.assertFalse(scope_guard.is_blocked(NEW))

    def test_a_target_in_use_is_refused(self) -> None:
        fill(self.storage, B, GROUP_B, BEN, CARLA)
        before = self.dump()
        for dry_run in (True, False):
            self.assertEqual(self.restore(self.part, B, GROUP_B, dry_run=dry_run), (409, {"error": "in_use"}))
        self.assertEqual(self.dump(), before)

    def test_an_unreadable_part_is_refused_with_the_reason(self) -> None:
        cut_off = {**self.part, "tables": {**self.part["tables"], "expenses": self.part["tables"]["expenses"][:1]}}
        for part, reason in (
            (cut_off, "wrong number of rows for expenses"),
            ({**self.part, "version": 99}, "unknown version 99"),
            (None, "damaged"),
        ):
            status, answer = self.restore(part)
            self.assertEqual((status, answer["error"], set(answer)), (422, "refused", {"error", "reason"}))
            self.assertIn(reason, answer["reason"])
        self.assertEqual(self.dump(), {})
        self.assertTrue(scope_guard.is_blocked(A))

    def test_scopes_are_required(self) -> None:
        answer = self.post("backup/import", part=self.part, from_scope=A)
        self.assertEqual(answer, (400, {"error": "from_scope and to_scope required"}))


class MigrateTests(EndpointTestCase):
    def test_moving_into_a_deleted_chat_lifts_the_guard(self) -> None:
        # Otherwise the next clean-up would delete what was moved.
        fill(self.storage, B, GROUP_B, BEN, CARLA)
        self.delete()
        status, _ = self.post(
            "migrate", from_scope=B, to_scope=A, sender=BEN, from_group_id=GROUP_B, to_group_id=GROUP_A
        )
        self.assertEqual(status, 200)
        self.assertFalse(scope_guard.is_blocked(A))


if __name__ == "__main__":
    unittest.main()
