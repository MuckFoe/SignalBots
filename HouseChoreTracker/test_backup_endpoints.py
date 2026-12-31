import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import timezone
from unittest import mock

os.environ.setdefault("SIGNAL_BOT_NUMBER", "+10000000000")
# Other test files use the storage the app was first imported with, so it stays.
_TMP = tempfile.TemporaryDirectory()
with mock.patch("dotenv.load_dotenv"), mock.patch.dict(os.environ, {"DATABASE_PATH": os.path.join(_TMP.name, "c.db")}):
    import app as chore_app
import llm_assist
import scope_guard
from commands import handle_command
from storage import Storage
from test_llm_assist import llm_output
from test_scope_backup import A, ANNA, B, BEN, CARLA, GROUP_A, GROUP_B, GROUP_NEW, HERE, NEW, WEEKLY, fill


class GuardTestCase(unittest.TestCase):
    def setUp(self) -> None:
        for scope_id in scope_guard.blocked():
            scope_guard.unblock(scope_id)
        for messages in (chore_app.outbound_messages, chore_app.deferred_messages):
            while not messages.empty():
                messages.get()
                messages.task_done()


class ScopeGuardTests(unittest.TestCase):
    def test_the_guard_is_identical_to_the_expense_bots(self) -> None:
        other = os.path.join(HERE, "..", "HouseExpenseTracker", "scope_guard.py")
        if not os.path.exists(other):
            self.skipTest("only this bot's folder is here")
        with open(os.path.join(HERE, "scope_guard.py"), "rb") as mine, open(other, "rb") as theirs:
            self.assertEqual(mine.read(), theirs.read())


class EndpointTestCase(GuardTestCase):
    def setUp(self) -> None:
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.storage = Storage(os.path.join(folder.name, "c.db"))
        patcher = mock.patch.object(chore_app, "storage", self.storage)
        patcher.start()
        self.addCleanup(patcher.stop)

    def post(self, path: str, **body) -> tuple[int, dict]:
        response = chore_app.app.test_client().post(f"/internal/{path}", json=body)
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

    def set_up_chat(self) -> None:
        """A chat without open questions, so that free text reaches the LLM."""
        self.say("deutsch")
        self.storage.set_display_name(A, ANNA, "Anna")
        self.storage.add_chore(A, "Müll", WEEKLY)

    def use_llm(self, complete) -> mock.Mock:
        client = mock.Mock()
        client.complete.side_effect = complete
        llm_assist.set_client(client)
        self.addCleanup(llm_assist.set_client, None)
        self.addCleanup(llm_assist.warming.clear)
        return client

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
        self.assertEqual(answer["summary"], ["2 members", "2 chores", "3 completions", "1 vacations", "1 stored messages"])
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
        self.storage.mark_done(A, "Müll", ANNA)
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

        with mock.patch.object(chore_app, "handle_command", handle):
            return self.say(message)

    def test_a_message_overtaken_by_the_deletion_leaves_nothing(self) -> None:
        fill(self.storage, A, GROUP_A, ANNA, BEN)
        digest = self.export()["digest"]
        written = []

        def delete() -> None:
            self.assertEqual(self.delete(digest=digest)[0], 200)

        def handle(*args, **kwargs):
            delete()
            # A write that was under way when the deletion came.
            self.storage.log_llm(A, ANNA, "deutsch", "{}", "ok", 1)
            reply = "late"
            written.append(self.dump())
            return reply

        with mock.patch.object(chore_app, "handle_command", handle):
            answer = self.say("deutsch")
        self.assertTrue(written[0], "the late message must write something for this test to mean anything")
        self.assertEqual(answer, (200, {"status": "processed", "reply": ""}))
        self.assertEqual(self.dump(), {})
        self.assertTrue(scope_guard.is_blocked(A))

    def test_the_rest_of_an_overtaken_message_is_not_carried_out(self) -> None:
        self.set_up_chat()

        def delete_and_reopen() -> None:
            self.delete()
            self.assertTrue(self.say("deutsch")[1]["reply"])

        def answer(*args, **kwargs) -> str:
            delete_and_reopen()
            self.reopened = self.dump()
            return llm_output(intent="add_chore", chore="Keller")

        self.use_llm(answer)
        with self.assertNoLogs(chore_app.app.logger, "ERROR"):
            status, reply = self.say("könnte sich wer um den keller kümmern")
        self.assertEqual((status, reply), (200, {"status": "processed", "reply": ""}))
        self.assertEqual(self.dump(), self.reopened, "nothing of the old message in the chat in use again")
        self.assertFalse(scope_guard.is_blocked(A))

    def test_a_refused_deletion_costs_a_message_nothing(self) -> None:
        fill(self.storage, A, GROUP_A, ANNA, BEN)
        before = self.dump()
        status, answer = self.say_while(lambda: self.delete(digest="outdated"), "help")
        self.assertTrue(answer["reply"])
        self.assertEqual(self.dump().keys(), before.keys())
        self.assertEqual(self.dump()["chores"], before["chores"])

    def test_a_failed_clean_up_still_gives_no_reply(self) -> None:
        def delete_then_break() -> None:
            self.delete()
            patcher = mock.patch.object(self.storage, "backup_delete", side_effect=sqlite3.OperationalError("locked"))
            patcher.start()
            self.addCleanup(patcher.stop)

        with self.assertLogs(chore_app.app.logger, "ERROR"):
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
            patcher = mock.patch.object(chore_app, name, client)
            patcher.start()
            self.addCleanup(patcher.stop)

    def send(self, *messages: tuple[str | None, str]) -> None:
        for group_id, recipient in messages:
            chore_app._queue_signal_reply(group_id, recipient, "hi")
        while not chore_app.outbound_messages.empty():
            chore_app._send_next()

    def test_queued_messages_to_deleted_chats_are_dropped(self) -> None:
        for scope, group in ((A, GROUP_A), (NEW, GROUP_NEW), (f"dm:{ANNA}", None)):
            self.delete(scope, group)
        self.send((GROUP_A, ""), (GROUP_NEW, ""), (None, ANNA), (GROUP_B, ""), (None, BEN))
        self.signal.send_group_message.assert_called_once_with(GROUP_B, "hi")
        self.signal.send_message.assert_called_once_with(BEN, "hi")
        self.whatsapp.send_message.assert_not_called()
        self.assertEqual(chore_app.outbound_messages.unfinished_tasks, 0)

    def test_message_queued_before_the_deletion_stays_dropped_when_the_chat_is_used_again(self) -> None:
        chore_app._queue_signal_reply(GROUP_A, "", "old")
        self.delete()
        self.say("deutsch")
        self.send()
        self.signal.send_group_message.assert_not_called()

    def test_after_the_next_message_replies_are_sent_again(self) -> None:
        self.delete()
        self.say("deutsch")
        self.send((GROUP_A, ""))
        self.signal.send_group_message.assert_called_once_with(GROUP_A, "hi")


class ReminderTests(EndpointTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.signal = mock.Mock()
        patcher = mock.patch.object(chore_app, "signal", self.signal)
        patcher.start()
        self.addCleanup(patcher.stop)
        for scope, group in ((A, GROUP_A), (B, GROUP_B)):
            self.storage.register_group(group)
            self.storage.add_chore(scope, "Müll", WEEKLY)
        self.sql("UPDATE chores SET created_at = datetime('now', '-30 days')")

    def sql(self, statement: str) -> None:
        with closing(sqlite3.connect(self.storage.db_path)) as conn:
            conn.execute(statement)
            conn.commit()

    def send_all(self) -> list[str]:
        while not chore_app.outbound_messages.empty():
            chore_app._send_next()
        return [call.args[0] for call in self.signal.send_group_message.call_args_list]

    def test_without_a_deletion_both_groups_are_reminded(self) -> None:
        chore_app._reminder_pass()
        self.assertEqual(self.send_all(), [GROUP_A, GROUP_B])

    def test_a_deleted_group_gets_no_reminder(self) -> None:
        self.delete()
        chore_app._reminder_pass()
        self.assertEqual(self.send_all(), [GROUP_B])

    def test_a_reminder_already_in_the_queue_is_dropped(self) -> None:
        chore_app._reminder_pass()
        self.delete()
        self.assertEqual(self.send_all(), [GROUP_B])

    def overtaken_pass(self, error: Exception | None = None) -> None:
        """The deletion comes after the pass has read its list of groups."""
        due = self.storage.auth_reminder_due
        written = []

        def auth_reminder_due(scope_id: str) -> bool:
            if scope_id == A:
                self.delete()
            answer = due(scope_id)
            if scope_id == A:
                written.append(self.storage.backup_count(A, GROUP_A))
                if error:
                    raise error
            return answer

        self.storage.set_auth_reminder_enabled(B, True)
        with mock.patch.object(self.storage, "auth_reminder_due", auth_reminder_due), mock.patch.object(
            self.storage, "get_auth_reminder_enabled", return_value=True
        ):
            chore_app._reminder_pass()
        self.assertEqual(written, [{"bot_state": 1}], "the pass must write late for this test to mean anything")

    def test_an_overtaken_pass_leaves_nothing(self) -> None:
        self.overtaken_pass()
        self.assertEqual(self.storage.backup_count(A, GROUP_A), {})
        self.assertTrue(scope_guard.is_blocked(A))
        self.assertEqual(self.send_all(), [GROUP_B])

    def test_a_failed_pass_leaves_nothing_either(self) -> None:
        with self.assertLogs(chore_app.app.logger, "ERROR"):
            self.overtaken_pass(sqlite3.OperationalError("locked"))
        self.assertEqual(self.storage.backup_count(A, GROUP_A), {})


class DeferredMessageTests(EndpointTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.set_up_chat()
        self.cold = True
        self.meanwhile = lambda: None
        self.llm = self.use_llm(self.complete)

    def complete(self, *args, **kwargs) -> str:
        if self.cold:
            raise llm_assist.ModelCold()
        self.meanwhile()
        return llm_output(intent="show", what="list")

    def defer(self) -> None:
        self.assertTrue(self.say("was steht denn so an bei uns")[1]["reply"])
        self.assertEqual(chore_app.deferred_messages.qsize(), 1)
        self.llm.complete.reset_mock()
        self.cold = False

    def work(self) -> list[dict]:
        while not chore_app.deferred_messages.empty():
            chore_app._answer_next_deferred()
        self.assertEqual(chore_app.deferred_messages.unfinished_tasks, 0)
        self.assertFalse(llm_assist.warming.is_set())
        found = []
        while not chore_app.outbound_messages.empty():
            found.append(chore_app.outbound_messages.get())
            chore_app.outbound_messages.task_done()
        return found

    def test_without_a_deletion_it_is_answered_and_logged(self) -> None:
        self.defer()
        self.assertEqual([item["target"] for item in self.work()], [GROUP_A])
        self.assertEqual(self.storage.backup_count(A, GROUP_A)["llm_log"], 1)

    def test_deleted_while_waiting_the_model_is_not_asked(self) -> None:
        self.defer()
        self.delete()
        self.assertEqual(self.work(), [])
        self.llm.complete.assert_not_called()
        self.assertEqual(self.dump(), {})

    def test_deleted_while_waiting_and_in_use_again(self) -> None:
        self.defer()
        self.delete()
        self.say("deutsch")
        before = self.dump()
        self.assertEqual(self.work(), [])
        self.llm.complete.assert_not_called()
        self.assertEqual(self.dump(), before)

    def test_deleted_while_the_model_answers(self) -> None:
        self.defer()
        self.meanwhile = self.delete
        self.assertEqual(self.work(), [])
        self.llm.complete.assert_called_once()
        self.assertEqual(self.dump(), {})
        self.assertTrue(scope_guard.is_blocked(A))

    def test_deleted_and_in_use_again_while_the_model_answers(self) -> None:
        self.defer()

        def delete_and_reopen() -> None:
            self.delete()
            self.say("deutsch")
            self.reopened = self.dump()

        self.meanwhile = delete_and_reopen
        self.assertEqual(self.work(), [])
        self.assertEqual(self.dump(), self.reopened)
        self.assertNotIn("llm_log", self.reopened)

    def test_a_write_under_way_is_cleaned_up_even_after_an_error(self) -> None:
        self.defer()

        def handle(*args, **kwargs):
            self.delete()
            self.storage.log_llm(A, ANNA, "late", "{}", "ok", 1)
            raise ValueError

        with mock.patch.object(chore_app, "handle_command", handle):
            self.assertEqual(self.work(), [])
        self.assertEqual(self.dump(), {})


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
        self.assertEqual(preview["counts"]["chores"], 2)
        self.assertEqual(self.dump(), {})
        self.assertTrue(scope_guard.is_blocked(A))
        self.assertEqual(self.restore(self.part), (200, preview))

    def test_import_brings_the_data_back_and_lifts_the_guard(self) -> None:
        self.assertEqual(self.restore(self.part)[0], 200)
        self.assertEqual(self.export()["tables"]["chore_logs"], self.part["tables"]["chore_logs"])
        self.assertFalse(scope_guard.is_blocked(A))

    def test_the_time_of_the_import_has_a_timezone(self) -> None:
        with mock.patch.object(self.storage, "backup_import", return_value={}) as backup_import:
            self.restore(self.part)
        self.assertEqual(backup_import.call_args.args[4].tzinfo, timezone.utc)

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
        cut_off = {**self.part, "tables": {**self.part["tables"], "chores": self.part["tables"]["chores"][:1]}}
        for part, reason in (
            (cut_off, "wrong number of rows for chores"),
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
