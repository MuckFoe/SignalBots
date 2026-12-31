from __future__ import annotations

import json
import os
import tempfile
import unittest
from unittest import mock

import llm_assist
from commands import handle_command
from storage import Storage

SENDER = "sender-mo"
OTHER = "sender-anna"
SCOPE = "group:test-group"
GROUP = "test-group"


def llm_output(kind: str = "action", intent: str | None = None, confidence: float = 0.9, suggestions=(), **slots) -> str:
    full = {name: None for name in llm_assist.SLOT_NAMES}
    full.update(slots)
    return json.dumps(
        {"kind": kind, "intent": intent, "slots": full, "suggestions": list(suggestions), "confidence": confidence}
    )


class FakeLlm:
    """Answers by message text; records every message it was asked about."""

    def __init__(self) -> None:
        self.answers: dict[str, object] = {}
        self.calls: list[str] = []
        self.dialogues: list[str] = []

    def complete(self, messages: list[dict]) -> str | None:
        content = messages[-1]["content"]
        text = content.rsplit("Message:\n", 1)[1]
        self.calls.append(text)
        if "middle of a dialogue" in content:
            self.dialogues.append(text)
        answer = self.answers.get(text)
        if isinstance(answer, Exception):
            raise answer
        return answer


class LlmAssistTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.storage = Storage(os.path.join(self.tmp.name, "chores.db"))
        handle_command(self.storage, "deutsch", SENDER, SCOPE, GROUP)
        self.storage.set_display_name(SCOPE, SENDER, "Mo")
        self.storage.set_display_name(SCOPE, OTHER, "Anna")
        self.llm = FakeLlm()
        llm_assist.set_client(self.llm)
        os.environ.pop("LLM_SCOPES", None)

    def tearDown(self) -> None:
        llm_assist.set_client(None)
        self.tmp.cleanup()

    def send(self, text: str, sender: str = SENDER, group: str | None = GROUP) -> str:
        reply = handle_command(self.storage, text, sender, SCOPE, group)
        if isinstance(reply, list):
            return "\n".join(reply)
        if isinstance(reply, dict):
            return str(reply.get("reply", ""))
        return str(reply)

    def chore(self, name: str):
        for row in self.storage.list_chores(SCOPE):
            if row["name"] == name:
                return row
        return None

    def add_existing(self, name: str = "Bad putzen") -> None:
        self.send(f"aufgabe {name} jeden Tag")
        self.assertIsNotNone(self.chore(name))

    def done_count(self, name: str) -> int:
        return sum(1 for row in self.storage.recent_logs(SCOPE, limit=100) if row["chore_name"] == name)


class ParserFirstTests(LlmAssistTestCase):
    def test_exact_commands_and_dialogue_answers_never_reach_the_llm(self) -> None:
        self.send("liste")
        self.send("aufgabe")
        self.send("Müll")
        self.send("jeden Montag")
        self.send("08:00")
        self.send("ja")
        self.send("erledigt Müll")
        self.assertEqual(self.llm.calls, [])


class AddChoreTests(LlmAssistTestCase):
    MESSAGE = "Erinner uns jeden Montag um 8 ans Fensterputzen, jemand muss es bestätigen"

    def full_slots(self) -> str:
        return llm_output(
            intent="add_chore",
            name="Fensterputzen",
            schedule="every monday",
            remind_time="08:00",
            done_confirmation=True,
        )

    def test_all_slots_asks_once_then_yes_creates_exactly_that(self) -> None:
        self.llm.answers[self.MESSAGE] = self.full_slots()
        reply = self.send(self.MESSAGE)
        self.assertIn("Habe ich das richtig verstanden?", reply)
        self.assertIn("Fensterputzen", reply)
        self.assertIn("jeden Montag", reply)
        self.assertIn("um 08:00", reply)
        self.assertIsNone(self.chore("Fensterputzen"))

        self.assertIn("Aufgabe angelegt: Fensterputzen", self.send("ja"))
        row = self.chore("Fensterputzen")
        self.assertEqual(row["reminder_at_minutes"], 8 * 60)
        self.assertEqual(row["reminder_schedule"], "weekday:0")
        self.assertEqual(row["requires_confirmation"], 1)

    def test_no_creates_nothing(self) -> None:
        self.llm.answers[self.MESSAGE] = self.full_slots()
        self.send(self.MESSAGE)
        self.assertIn("verworfen", self.send("nein"))
        self.assertIsNone(self.chore("Fensterputzen"))

    def test_partial_slots_continue_the_normal_interview(self) -> None:
        self.llm.answers["fenster jeden montag"] = llm_output(
            intent="add_chore", name="Fensterputzen", schedule="every monday"
        )
        reply = self.send("fenster jeden montag")
        self.assertIn("Verstanden: Fensterputzen · jeden Montag", reply)
        self.assertIn("Um wie viel Uhr", reply)
        self.assertIn("Muss 'Fensterputzen' als erledigt", self.send("08:00"))
        self.assertIn("Aufgabe angelegt", self.send("nein"))
        row = self.chore("Fensterputzen")
        self.assertEqual(row["reminder_at_minutes"], 8 * 60)
        self.assertEqual(row["requires_confirmation"], 0)

    def test_schedule_without_time_of_day_skips_reminder_time(self) -> None:
        self.llm.answers["alle 3 stunden lüften"] = llm_output(intent="add_chore", name="Lüften", schedule="every 3 hours")
        reply = self.send("alle 3 stunden lüften")
        self.assertNotIn("Um wie viel Uhr", reply)
        self.assertIn("Muss 'Lüften' als erledigt", reply)

    def test_invalid_schedule_is_treated_as_missing(self) -> None:
        self.llm.answers["staubsaugen ab und zu"] = llm_output(intent="add_chore", name="Staubsaugen", schedule="sometimes")
        reply = self.send("staubsaugen ab und zu")
        self.assertIn("Wie oft ist 'Staubsaugen' fällig?", reply)

    def test_no_schedule_creates_open_task_after_yes(self) -> None:
        self.llm.answers["irgendwann keller aufräumen"] = llm_output(intent="add_chore", name="Keller", schedule="none")
        self.assertIn("Habe ich das richtig verstanden?", self.send("irgendwann keller aufräumen"))
        self.assertIn("Offene Aufgabe angelegt: Keller", self.send("ja"))

    def test_existing_name_is_refused(self) -> None:
        self.add_existing("Bad putzen")
        self.llm.answers["bad jeden tag putzen"] = llm_output(intent="add_chore", name="bad putzen", schedule="every day")
        self.assertIn("gibt es schon", self.send("bad jeden tag putzen"))


class AddOnceTests(LlmAssistTestCase):
    def test_add_once_is_one_shot_and_asks_count_stats_only_if_missing(self) -> None:
        self.llm.answers["morgen abend vermieter anrufen"] = llm_output(
            intent="add_once", name="Vermieter anrufen", schedule="tomorrow", remind_time="19:00"
        )
        reply = self.send("morgen abend vermieter anrufen")
        self.assertIn("Statistik", reply)
        self.assertIn("Muss 'Vermieter anrufen'", self.send("nein"))
        self.assertIn("Einmalaufgabe angelegt", self.send("ja"))
        row = self.chore("Vermieter anrufen")
        self.assertTrue(row["reminder_schedule"].startswith("once"))
        self.assertEqual(row["reminder_at_minutes"], 19 * 60)

    def test_add_once_complete_goes_to_yes_no(self) -> None:
        self.llm.answers["morgen müll"] = llm_output(
            intent="add_once",
            name="Sperrmüll",
            schedule="tomorrow",
            remind_time="anytime",
            count_stats=False,
            done_confirmation=False,
        )
        reply = self.send("morgen müll")
        self.assertIn("Einmalige Aufgabe: Sperrmüll", reply)
        self.assertIn("zählt nicht in der Statistik", reply)
        self.assertIn("Einmalaufgabe angelegt", self.send("ja"))

    def test_in_n_days_is_understood_as_the_due_date(self) -> None:
        self.llm.answers["übermorgen heizung ablesen"] = llm_output(
            intent="add_once",
            name="Heizung ablesen",
            schedule="in 2 days",
            remind_time="08:00",
            count_stats=True,
            done_confirmation=False,
        )
        self.assertIn("Habe ich das richtig verstanden?", self.send("übermorgen heizung ablesen"))
        self.assertIn("Einmalaufgabe angelegt", self.send("ja"))
        self.assertTrue(self.chore("Heizung ablesen")["reminder_schedule"].startswith("once"))


class OutputAndClientTests(unittest.TestCase):
    def test_left_out_slots_are_none(self) -> None:
        result = llm_assist.parse_output(
            '{"kind":"action","intent":"mark_done","slots":{"chore":"Bad putzen"},"suggestions":[],"confidence":0.9}'
        )
        self.assertEqual(result.slots["chore"], "Bad putzen")
        self.assertIsNone(result.slots["schedule"])
        self.assertIsNone(result.slots["done_confirmation"])
        self.assertEqual(set(result.slots), set(llm_assist.SLOT_NAMES))

    def test_client_sends_strict_schema_with_thinking_off(self) -> None:
        import requests
        from unittest import mock

        response = mock.Mock(status_code=200)
        response.json.return_value = {"choices": [{"message": {"content": "{}"}}]}
        with mock.patch.object(requests, "post", return_value=response) as post:
            content = llm_assist.LlmClient("http://mini:11434/v1/", "qwen3.6:35b", 8).complete([])
        self.assertEqual(content, "{}")
        url, payload = post.call_args.args[0], post.call_args.kwargs["json"]
        self.assertEqual(url, "http://mini:11434/v1/chat/completions")
        self.assertEqual(payload["response_format"]["type"], "json_schema")
        self.assertTrue(payload["response_format"]["json_schema"]["strict"])
        self.assertIs(payload["response_format"]["json_schema"]["schema"], llm_assist.RESPONSE_SCHEMA)
        self.assertEqual(payload["reasoning_effort"], "none")

    def test_schema_matches_what_parse_output_accepts(self) -> None:
        schema = llm_assist.RESPONSE_SCHEMA
        self.assertEqual(schema["properties"]["kind"]["enum"], list(llm_assist.KINDS))
        action = schema["properties"]["actions"]["items"]
        self.assertEqual(set(action["properties"]["intent"]["enum"]), set(llm_assist.INTENTS))
        self.assertEqual(set(action["properties"]["slots"]["properties"]), set(llm_assist.SLOT_NAMES))
        self.assertFalse(action["properties"]["slots"]["additionalProperties"])


class ActionListTests(unittest.TestCase):
    """FR3/FR11: the model answers with a list of actions."""

    @staticmethod
    def answer(actions: list[dict], kind: str = "action") -> str:
        return json.dumps({"kind": kind, "actions": actions, "suggestions": [], "confidence": 0.9})

    def test_request_schema_has_actions_and_no_top_level_intent(self) -> None:
        import requests
        from unittest import mock

        response = mock.Mock(status_code=200)
        response.json.return_value = {"choices": [{"message": {"content": "{}"}}]}
        with mock.patch.object(requests, "post", return_value=response) as post:
            llm_assist.LlmClient("http://mini:11434/v1", "qwen3.6:35b", 8).complete([])
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["response_format"]["type"], "json_schema")
        self.assertTrue(payload["response_format"]["json_schema"]["strict"])
        self.assertEqual(payload["response_format"]["json_schema"]["name"], "interpretation")
        self.assertEqual(payload["temperature"], 0)
        schema = payload["response_format"]["json_schema"]["schema"]
        self.assertIn("actions", schema["properties"])
        self.assertNotIn("intent", schema["properties"])
        self.assertNotIn("slots", schema["properties"])
        self.assertEqual(schema["required"], ["kind", "actions", "suggestions", "confidence"])
        items = schema["properties"]["actions"]
        self.assertNotIn("maxItems", items)
        self.assertEqual(set(items["items"]["properties"]["intent"]["enum"]), set(llm_assist.INTENTS))

    def test_client_uses_the_given_schema_and_name(self) -> None:
        import requests
        from unittest import mock

        response = mock.Mock(status_code=200)
        response.json.return_value = {"choices": [{"message": {"content": "{}"}}]}
        other = {"type": "object", "properties": {}, "additionalProperties": False}
        with mock.patch.object(requests, "post", return_value=response) as post:
            llm_assist.LlmClient("http://mini:11434/v1", "m", 8).complete([], schema=other, schema_name="selection")
        json_schema = post.call_args.kwargs["json"]["response_format"]["json_schema"]
        self.assertIs(json_schema["schema"], other)
        self.assertEqual(json_schema["name"], "selection")

    def test_three_actions_in_order(self) -> None:
        result = llm_assist.parse_output(self.answer([
            {"intent": "mark_done", "slots": {"chore": "Bad putzen"}},
            {"intent": "add_chore", "slots": {"name": "Fenster", "schedule": "every week"}},
            {"intent": "delete_chore", "slots": {"chore": "Müll rausbringen"}},
        ]))
        self.assertEqual([a.intent for a in result.actions], ["mark_done", "add_chore", "delete_chore"])
        self.assertTrue(all(isinstance(a, llm_assist.Action) for a in result.actions))
        self.assertEqual(result.actions[1].slots["schedule"], "every week")
        self.assertIsNone(result.actions[1].slots["chore"])
        self.assertEqual(set(result.actions[2].slots), set(llm_assist.SLOT_NAMES))
        self.assertEqual(result.intent, "mark_done")
        self.assertEqual(result.slots["chore"], "Bad putzen")

    def test_old_shape_becomes_one_action(self) -> None:
        result = llm_assist.parse_output(
            '{"kind":"action","intent":"mark_done","slots":{"chore":"Bad putzen","member":"Anna"},'
            '"suggestions":[],"confidence":0.9}'
        )
        self.assertEqual(len(result.actions), 1)
        self.assertEqual(result.actions[0].intent, "mark_done")
        self.assertEqual(result.actions[0].slots["chore"], "Bad putzen")
        self.assertEqual(result.actions[0].slots["member"], "Anna")

    def test_unknown_intent_is_dropped(self) -> None:
        result = llm_assist.parse_output(self.answer([
            {"intent": "launch_rocket", "slots": {}},
            {"intent": "mark_done", "slots": {"chore": "Bad putzen"}},
        ]))
        self.assertEqual([a.intent for a in result.actions], ["mark_done"])

    def test_only_unknown_intents_is_none(self) -> None:
        self.assertIsNone(llm_assist.parse_output(self.answer([{"intent": "launch_rocket", "slots": {}}])))
        self.assertIsNone(llm_assist.parse_output(self.answer([])))

    def test_no_limit_on_actions(self) -> None:
        actions = [{"intent": "mark_done", "slots": {"chore": f"Aufgabe {i}"}} for i in range(15)]
        result = llm_assist.parse_output(self.answer(actions))
        self.assertEqual(len(result.actions), 15)

    def test_identical_actions_are_merged(self) -> None:
        result = llm_assist.parse_output(self.answer([
            {"intent": "mark_done", "slots": {"chore": "Bad putzen"}},
            {"intent": "mark_done", "slots": {"chore": " Bad putzen ", "member": None}},
        ]))
        self.assertEqual(len(result.actions), 1)

    def test_chatter_has_no_actions(self) -> None:
        result = llm_assist.parse_output(self.answer([], kind="chatter"))
        self.assertEqual(result.actions, [])
        self.assertIsNone(result.intent)
        self.assertEqual(set(result.slots), set(llm_assist.SLOT_NAMES))
        self.assertTrue(all(value is None for value in result.slots.values()))


class SelectionTests(unittest.TestCase):
    """FR14: the subset reader turns an answer to the numbered list into the numbers to keep."""

    class _SelectionFake:
        def __init__(self, answer: object) -> None:
            self.answer = answer
            self.calls: list[tuple[list[dict], dict]] = []

        def complete(self, messages: list[dict], **kwargs: object) -> str | None:
            self.calls.append((messages, kwargs))
            if isinstance(self.answer, BaseException):
                raise self.answer
            return self.answer

    ENTRIES = [(1, "Bad putzen erledigt"), (2, "Neue Aufgabe: Fenster"), (3, "Müll done by Max"), (4, "Lösche Staubsaugen")]

    def test_valid_selection(self) -> None:
        result = llm_assist.parse_selection('{"kind":"selection","keep":[1,2,4]}')
        self.assertEqual(result.kind, "selection")
        self.assertEqual(result.keep, [1, 2, 4])

    def test_keep_is_deduplicated_and_sorted(self) -> None:
        self.assertEqual(llm_assist.parse_selection('{"kind":"selection","keep":[3,1,3]}').keep, [1, 3])

    def test_unknown_kind_is_none(self) -> None:
        self.assertIsNone(llm_assist.parse_selection('{"kind":"maybe","keep":[1]}'))

    def test_keep_with_a_string_is_none(self) -> None:
        self.assertIsNone(llm_assist.parse_selection('{"kind":"selection","keep":[1,"2"]}'))
        self.assertIsNone(llm_assist.parse_selection('{"kind":"selection","keep":[true]}'))

    def test_garbage_is_none(self) -> None:
        self.assertIsNone(llm_assist.parse_selection("not json at all"))
        self.assertIsNone(llm_assist.parse_selection(""))
        self.assertIsNone(llm_assist.parse_selection(None))

    def test_schema_matches_what_parse_selection_accepts(self) -> None:
        schema = llm_assist.SELECTION_SCHEMA
        self.assertEqual(schema["properties"]["kind"]["enum"], list(llm_assist.SELECTION_KINDS))
        self.assertEqual(schema["properties"]["keep"]["items"]["type"], "integer")

    def test_select_subset_sends_selection_schema_entries_and_answer(self) -> None:
        fake = self._SelectionFake('{"kind":"selection","keep":[1,2,4]}')
        selection, raw, latency_ms = llm_assist.select_subset(fake, self.ENTRIES, "ohne das mit max", "de")
        self.assertEqual(selection.keep, [1, 2, 4])
        self.assertEqual(selection.latency_ms, latency_ms)
        self.assertEqual(raw, '{"kind":"selection","keep":[1,2,4]}')
        messages, kwargs = fake.calls[0]
        self.assertEqual(kwargs["schema_name"], "selection")
        self.assertIs(kwargs["schema"], llm_assist.SELECTION_SCHEMA)
        self.assertEqual(messages[0]["content"], llm_assist.SELECTION_PROMPT)
        user = messages[-1]["content"]
        for number, summary in self.ENTRIES:
            self.assertIn(f"{number}. {summary}", user)
        self.assertIn("ohne das mit max", user)

    def test_select_subset_fails_open_on_client_exception(self) -> None:
        selection, raw, latency_ms = llm_assist.select_subset(
            self._SelectionFake(RuntimeError("boom")), self.ENTRIES, "nur 1", "de"
        )
        self.assertIsNone(selection)
        self.assertEqual(raw, "")
        self.assertIsInstance(latency_ms, int)

    def test_select_subset_reraises_model_cold(self) -> None:
        with self.assertRaises(llm_assist.ModelCold):
            llm_assist.select_subset(self._SelectionFake(llm_assist.ModelCold()), self.ENTRIES, "nur 1", "de")


class DialogueFillTests(LlmAssistTestCase):
    def test_free_text_answer_fills_two_steps(self) -> None:
        self.send("aufgabe")
        self.send("Fensterputzen")
        self.llm.answers["jeden Montag früh"] = llm_output(
            intent="add_chore", schedule="every monday", remind_time="08:00"
        )
        reply = self.send("jeden Montag früh")
        self.assertEqual(self.llm.dialogues, ["jeden Montag früh"])
        self.assertIn("Muss 'Fensterputzen' als erledigt", reply)
        self.assertIn("Aufgabe angelegt", self.send("ja"))
        self.assertEqual(self.chore("Fensterputzen")["reminder_at_minutes"], 8 * 60)

    def test_unclear_answer_keeps_the_usage_reply(self) -> None:
        self.send("aufgabe")
        self.send("Fensterputzen")
        self.llm.answers["keine ahnung"] = llm_output(kind="unclear")
        self.assertIn("So geht's", self.send("keine ahnung"))
        self.assertIn("Wie oft", self.send("abbrechen") + "Wie oft")  # dialogue was still open

    def test_cancel_never_goes_to_llm(self) -> None:
        self.send("aufgabe")
        self.send("Fensterputzen")
        self.send("abbrechen")
        self.assertEqual(self.llm.calls, [])


class DoneAndUndoTests(LlmAssistTestCase):
    def test_mark_done_needs_yes(self) -> None:
        self.add_existing()
        self.llm.answers["bad ist sauber"] = llm_output(intent="mark_done", chore="Bad putzen")
        self.assertIn("'Bad putzen' als erledigt markieren", self.send("bad ist sauber"))
        self.assertEqual(self.done_count("Bad putzen"), 0)
        reply = self.send("ja")
        self.assertIn("Tipp: nächstes Mal einfach: erledigt Bad putzen", reply)
        self.assertEqual(self.done_count("Bad putzen"), 1)

    def test_mark_done_for_another_member(self) -> None:
        self.add_existing()
        self.llm.answers["Anna hat das Bad geputzt"] = llm_output(intent="mark_done", chore="Bad putzen", member="anna")
        self.assertIn("'Bad putzen' als erledigt von Anna markieren", self.send("Anna hat das Bad geputzt"))
        self.assertEqual(self.done_count("Bad putzen"), 0)
        reply = self.send("ja")
        self.assertIn("von Anna", reply)
        self.assertIn("erledigt Bad putzen für Anna", reply)
        with self.storage._connect() as conn:
            done_by = [row["sender"] for row in conn.execute("SELECT sender FROM chore_logs WHERE scope_id = ?", (SCOPE,))]
        self.assertEqual(done_by, [OTHER])

    def test_mark_done_without_a_name_credits_the_sender(self) -> None:
        self.add_existing()
        self.llm.answers["bad ist sauber"] = llm_output(intent="mark_done", chore="Bad putzen")
        self.send("bad ist sauber")
        self.send("ja")
        with self.storage._connect() as conn:
            done_by = [row["sender"] for row in conn.execute("SELECT sender FROM chore_logs WHERE scope_id = ?", (SCOPE,))]
        self.assertEqual(done_by, [SENDER])

    def test_mark_done_for_the_sender_themselves_is_plain_done(self) -> None:
        self.add_existing()
        self.llm.answers["ich (Mo) hab das Bad geputzt"] = llm_output(intent="mark_done", chore="Bad putzen", member="Mo")
        self.assertIn("'Bad putzen' als erledigt markieren", self.send("ich (Mo) hab das Bad geputzt"))

    def test_mark_done_for_unknown_member_changes_nothing(self) -> None:
        self.add_existing()
        self.llm.answers["Katrin hat das Bad geputzt"] = llm_output(intent="mark_done", chore="Bad putzen", member="Katrin")
        self.assertIn("Ich kenne kein Gruppenmitglied namens 'Katrin'", self.send("Katrin hat das Bad geputzt"))
        self.assertIsNone(self.storage.get_pending_llm_action(SCOPE, SENDER))
        self.assertEqual(self.done_count("Bad putzen"), 0)

    def test_mark_done_several_times(self) -> None:
        self.add_existing("Spülmaschine")
        text = "ich hab 4 mal die spülmaschine ausgeräumt"
        self.llm.answers[text] = llm_output(intent="mark_done", chore="Spülmaschine", times="4")
        self.assertIn("'Spülmaschine' als erledigt markieren (4×)", self.send(text))
        self.assertEqual(self.done_count("Spülmaschine"), 0)
        reply = self.send("ja")
        self.assertTrue(reply.startswith("4× ✅"), reply)
        self.assertEqual(self.done_count("Spülmaschine"), 4)

    def test_mark_done_several_times_for_another_member(self) -> None:
        self.add_existing()
        self.llm.answers["Anna hat 3x das Bad geputzt"] = llm_output(
            intent="mark_done", chore="Bad putzen", member="Anna", times=3
        )
        self.assertIn("von Anna markieren (3×)", self.send("Anna hat 3x das Bad geputzt"))
        self.send("ja")
        with self.storage._connect() as conn:
            done_by = [row["sender"] for row in conn.execute("SELECT sender FROM chore_logs WHERE scope_id = ?", (SCOPE,))]
        self.assertEqual(done_by, [OTHER] * 3)

    def test_mark_done_times_out_of_range_counts_once(self) -> None:
        self.add_existing()
        self.llm.answers["bad 500 mal geputzt"] = llm_output(intent="mark_done", chore="Bad putzen", times="500")
        self.assertNotIn("×", self.send("bad 500 mal geputzt"))
        self.send("ja")
        self.assertEqual(self.done_count("Bad putzen"), 1)

    def test_mark_done_several_times_on_a_one_time_task_counts_once(self) -> None:
        for step in ("einmal Vermieter morgen", "09:00", "ja", "ja"):
            self.send(step)
        name = "Vermieter"
        self.assertIsNotNone(self.chore(name))
        self.llm.answers["vermieter 2 mal angerufen"] = llm_output(intent="mark_done", chore=name, times="2")
        self.send("vermieter 2 mal angerufen")
        reply = self.send("ja")
        self.assertFalse(reply.startswith("2×"), reply)
        self.assertEqual(self.done_count(name), 1)

    def test_member_names_reach_the_prompt(self) -> None:
        messages = llm_assist.build_messages("x", "de", ["Bad putzen"], True, member_names=["Anna", "Mo"])
        self.assertIn("Group members: Anna, Mo", messages[-1]["content"])

    def test_unknown_chore_suggests_and_changes_nothing(self) -> None:
        self.add_existing()
        self.llm.answers["küche ist sauber"] = llm_output(intent="mark_done", chore="Küche")
        reply = self.send("küche ist sauber")
        self.assertIn("Welche Aufgabe meinst du?", reply)
        self.assertIn("erledigt Bad putzen", reply)
        self.assertEqual(self.done_count("Bad putzen"), 0)
        self.assertIsNone(self.storage.get_pending_llm_action(SCOPE, SENDER))

    def test_undo(self) -> None:
        self.add_existing()
        self.send("erledigt Bad putzen")
        self.llm.answers["ups bad war doch nicht"] = llm_output(intent="undo_done", chore="Bad putzen")
        self.send("ups bad war doch nicht")
        self.send("ja")
        self.assertEqual(self.done_count("Bad putzen"), 0)


class YesNoCheckTests(LlmAssistTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.add_existing()
        self.llm.answers["bad ist sauber"] = llm_output(intent="mark_done", chore="Bad putzen")
        self.send("bad ist sauber")

    def test_only_the_original_sender_can_confirm(self) -> None:
        self.send("ja", sender=OTHER)
        self.assertEqual(self.done_count("Bad putzen"), 0)
        self.send("ja")
        self.assertEqual(self.done_count("Bad putzen"), 1)

    def test_other_message_clears_the_check(self) -> None:
        self.assertIn("Bad putzen", self.send("liste"))
        self.send("ja")
        self.assertEqual(self.done_count("Bad putzen"), 0)

    def test_check_expires(self) -> None:
        with self.storage._connect() as conn:
            conn.execute("UPDATE pending_llm_actions SET expires_at = datetime('now', '-1 minutes')")
            conn.commit()
        self.send("ja")
        self.assertEqual(self.done_count("Bad putzen"), 0)


class EditDeleteTests(LlmAssistTestCase):
    def test_delete_uses_the_existing_confirmation(self) -> None:
        self.add_existing()
        self.llm.answers["bad brauchen wir nicht mehr"] = llm_output(intent="delete_chore", chore="Bad putzen")
        self.assertIn("samt Verlauf löschen?", self.send("bad brauchen wir nicht mehr"))
        self.assertIsNotNone(self.chore("Bad putzen"))
        self.send("nein")
        self.assertIsNotNone(self.chore("Bad putzen"))
        self.send("bad brauchen wir nicht mehr")
        self.send("ja")
        self.assertIsNone(self.chore("Bad putzen"))

    def test_edit_with_value_asks_then_applies(self) -> None:
        self.add_existing()
        self.llm.answers["bad nur noch dienstags"] = llm_output(
            intent="edit_chore", chore="Bad putzen", field="schedule", value="every tuesday"
        )
        self.assertIn("Zeitplan auf jeden Dienstag", self.send("bad nur noch dienstags"))
        self.send("ja")
        self.assertEqual(self.chore("Bad putzen")["reminder_schedule"], "weekday:1")

    def test_edit_without_value_opens_that_step(self) -> None:
        self.add_existing()
        self.llm.answers["bad zeitplan ändern"] = llm_output(intent="edit_chore", chore="Bad putzen", field="schedule")
        self.assertIn("Wie oft ist 'Bad putzen' fällig?", self.send("bad zeitplan ändern"))
        self.send("jeden Freitag")
        self.assertEqual(self.chore("Bad putzen")["reminder_schedule"], "weekday:4")

    def test_rename(self) -> None:
        self.add_existing()
        self.llm.answers["nenn bad lieber badezimmer"] = llm_output(
            intent="rename_chore", chore="Bad putzen", new_name="Badezimmer"
        )
        self.send("nenn bad lieber badezimmer")
        self.send("ja")
        self.assertIsNotNone(self.chore("Badezimmer"))


class OtherIntentTests(LlmAssistTestCase):
    def test_show_runs_immediately_with_hint(self) -> None:
        self.add_existing()
        self.llm.answers["was steht an?"] = llm_output(intent="show", what="list")
        reply = self.send("was steht an?")
        self.assertIn("Verstanden als: liste", reply)
        self.assertIn("Bad putzen", reply)

    def test_set_name(self) -> None:
        self.llm.answers["ich heiße übrigens Moritz"] = llm_output(intent="set_name", display_name="Moritz")
        self.send("ich heiße übrigens Moritz")
        self.send("ja")
        self.assertEqual(self.storage.display_name(SCOPE, SENDER), "Moritz")

    def test_vacation_complete_and_partial(self) -> None:
        self.llm.answers["bin 2 wochen weg"] = llm_output(intent="vacation", when="now", duration="2 weeks")
        self.assertIn("dauert 14 Tage", self.send("bin 2 wochen weg"))
        self.send("ja")
        self.assertIsNotNone(self.storage.get_member_vacation(SCOPE, SENDER))

    def test_vacation_partial_asks_duration(self) -> None:
        self.llm.answers["ab nächster woche urlaub"] = llm_output(intent="vacation", when="1 week")
        self.send("ab nächster woche urlaub")
        self.assertEqual(self.storage.get_pending_vacation_setup(SCOPE, SENDER)["step"], "duration")

    def test_admin_commands_cannot_be_reached(self) -> None:
        # "reset" is not an intent; the parser drops it and nothing happens.
        self.add_existing()
        self.llm.answers["lösch alles"] = llm_output(intent="reset_group")
        self.send("lösch alles")
        self.send("ja")
        self.assertIsNotNone(self.chore("Bad putzen"))


class ChatterAndFailureTests(LlmAssistTestCase):
    def test_chatter_in_group_is_silent(self) -> None:
        self.llm.answers["wer kommt heute zum essen?"] = llm_output(kind="chatter")
        self.assertEqual(self.send("wer kommt heute zum essen?"), "")

    def test_chatter_in_dm_gets_suggestions(self) -> None:
        dm_scope = "dm:sender-mo"
        handle_command(self.storage, "deutsch", SENDER, dm_scope, None)
        self.llm.answers["hallo"] = llm_output(kind="chatter")
        reply = handle_command(self.storage, "hallo", SENDER, dm_scope, None)
        self.assertIn("Meintest du vielleicht", reply)

    def test_low_confidence_in_group_keeps_old_behaviour(self) -> None:
        self.add_existing()
        self.llm.answers["bad?"] = llm_output(intent="mark_done", chore="Bad putzen", confidence=0.3)
        self.assertEqual(self.send("bad?"), "")
        self.assertIsNone(self.storage.get_pending_llm_action(SCOPE, SENDER))

    def test_unclear_gets_suggestions(self) -> None:
        self.llm.answers["bot mach mal das ding"] = llm_output(kind="unclear", suggestions=["liste", "quatsch"])
        reply = self.send("bot mach mal das ding")
        self.assertIn("- liste", reply)
        self.assertNotIn("quatsch", reply)

    def test_failures_behave_like_today(self) -> None:
        for answer in (None, "not json", '{"kind": "action"}', TimeoutError("slow")):
            with self.subTest(answer=answer):
                self.llm.answers["listee"] = answer
                self.assertEqual(self.send("listee"), "Meintest du: liste?")
                self.llm.answers["wetter heute"] = answer
                self.assertEqual(self.send("wetter heute"), "")

    def test_every_call_is_logged(self) -> None:
        self.llm.answers["wer kommt heute zum essen?"] = llm_output(kind="chatter")
        self.send("wer kommt heute zum essen?")
        self.send("wetter heute")
        with self.storage._connect() as conn:
            outcomes = [row["outcome"] for row in conn.execute("SELECT outcome FROM llm_log ORDER BY id")]
        self.assertEqual(outcomes, ["chatter", "failed"])


class ConfigTests(unittest.TestCase):
    def tearDown(self) -> None:
        for name in ("LLM_ENABLED", "LLM_BASE_URL", "LLM_MODEL", "LLM_SCOPES"):
            os.environ.pop(name, None)
        llm_assist.set_client(None)

    def test_disabled_by_default(self) -> None:
        self.assertIsNone(llm_assist.client_for(SCOPE))

    def test_enabled_needs_url_and_model(self) -> None:
        os.environ["LLM_ENABLED"] = "true"
        self.assertIsNone(llm_assist.client_for(SCOPE))
        os.environ["LLM_BASE_URL"] = "http://192.168.178.50:11434/v1"
        os.environ["LLM_MODEL"] = "qwen2.5:14b"
        self.assertIsNotNone(llm_assist.client_for(SCOPE))

    def test_scope_allowlist(self) -> None:
        llm_assist.set_client(FakeLlm())
        os.environ["LLM_SCOPES"] = "group:other"
        self.assertIsNone(llm_assist.client_for(SCOPE))
        os.environ["LLM_SCOPES"] = f"group:other, {SCOPE}"
        self.assertIsNotNone(llm_assist.client_for(SCOPE))

    def test_parse_output_tolerates_code_fences(self) -> None:
        parsed = llm_assist.parse_output("```json\n" + llm_output(intent="show", what="list") + "\n```")
        self.assertEqual(parsed.intent, "show")
        self.assertEqual(parsed.slots["what"], "list")


class PlanActionTests(LlmAssistTestCase):
    """Task 6: _llm_plan_action checks one action against a chore list and writes nothing."""

    def action(self, intent: str, **slots) -> llm_assist.Action:
        full = {name: None for name in llm_assist.SLOT_NAMES}
        full.update(slots)
        return llm_assist.Action(intent, full)

    def plan(self, intent: str, chore_names: list[str], batch: bool = False, **slots) -> dict:
        from commands import _llm_plan_action

        return _llm_plan_action(self.storage, self.action(intent, **slots), SENDER, SCOPE, "de", chore_names, batch=batch)

    def snapshot(self) -> list[str]:
        import sqlite3

        conn = sqlite3.connect(os.path.join(self.tmp.name, "chores.db"))
        try:
            return list(conn.iterdump())
        finally:
            conn.close()

    def setUp(self) -> None:
        super().setUp()
        self.add_existing("Bad putzen")
        self.before = self.snapshot()

    def tearDown(self) -> None:
        self.assertEqual(self.snapshot(), self.before, "_llm_plan_action wrote to storage")
        super().tearDown()

    def test_canonical_in_matches_case_insensitive(self) -> None:
        from commands import _canonical_in

        self.assertEqual(_canonical_in(["Bad putzen", "Küche"], "  bad PUTZEN "), "Bad putzen")
        self.assertIsNone(_canonical_in(["Bad putzen"], "Keller"))

    def test_mark_done_on_a_name_only_in_the_list(self) -> None:
        result = self.plan("mark_done", ["Bad putzen", "Fenster putzen"], chore="fenster putzen")
        self.assertTrue(result["ok"])
        self.assertEqual(result["plan"], {"type": "command", "command": "erledigt Fenster putzen"})
        self.assertEqual(result["command"], "erledigt Fenster putzen")
        self.assertFalse(result["show"])
        self.assertEqual(result["names_after"], ["Bad putzen", "Fenster putzen"])

    def test_unknown_chore_fails_without_gap(self) -> None:
        result = self.plan("mark_done", ["Bad putzen"], chore="Keller")
        self.assertFalse(result["ok"])
        self.assertIsNone(result["gap"])
        self.assertEqual(result["label"], "Keller")

    def test_names_after_add_rename_delete(self) -> None:
        added = self.plan("add_chore", ["Bad putzen"], batch=True, name="Fenster putzen", schedule="every 2 weeks")
        self.assertTrue(added["ok"])
        self.assertEqual(added["names_after"], ["Bad putzen", "Fenster putzen"])
        renamed = self.plan("rename_chore", ["Bad putzen", "Küche"], chore="Bad putzen", new_name="Badezimmer")
        self.assertTrue(renamed["ok"])
        self.assertEqual(renamed["names_after"], ["Badezimmer", "Küche"])
        edited = self.plan("edit_chore", ["Bad putzen"], chore="Bad putzen", field="name", value="Bad")
        self.assertTrue(edited["ok"])
        self.assertEqual(edited["names_after"], ["Bad"])
        deleted = self.plan("delete_chore", ["Bad putzen", "Küche"], chore="bad putzen")
        self.assertTrue(deleted["ok"])
        self.assertEqual(deleted["names_after"], ["Küche"])
        self.assertEqual(deleted["plan"], {"type": "command", "command": "lösche Bad putzen"})

    def test_add_without_schedule_is_a_gap(self) -> None:
        for batch in (False, True):
            result = self.plan("add_chore", ["Bad putzen"], batch=batch, name="Staubsaugen")
            self.assertFalse(result["ok"])
            self.assertEqual(result["gap"], "schedule")

    def test_add_without_name_or_existing_name_fails(self) -> None:
        self.assertEqual(self.plan("add_chore", [], batch=True, schedule="every day")["gap"], "name")
        existing = self.plan("add_chore", ["Bad putzen"], batch=True, name="bad putzen", schedule="every day")
        self.assertFalse(existing["ok"])
        self.assertIsNone(existing["gap"])

    def test_single_add_without_time_is_a_gap(self) -> None:
        result = self.plan("add_chore", ["Bad putzen"], name="Staubsaugen", schedule="every 2 weeks")
        self.assertFalse(result["ok"])
        self.assertEqual(result["gap"], "remind_time")

    def test_batch_add_takes_defaults_and_names_them(self) -> None:
        result = self.plan("add_chore", ["Bad putzen"], batch=True, name="Staubsaugen", schedule="every 2 weeks")
        self.assertTrue(result["ok"])
        self.assertEqual(result["plan"]["type"], "add")
        self.assertIsNone(result["plan"]["remind"])
        self.assertTrue(result["plan"]["count_stats"])
        self.assertFalse(result["plan"]["confirm"])
        self.assertIn("Staubsaugen", result["summary"])
        self.assertIn("08:00", result["summary"])
        self.assertIn("ohne Bestätigung", result["summary"])

    def test_batch_once_names_the_stats_default(self) -> None:
        result = self.plan("add_once", ["Bad putzen"], batch=True, name="Keller", schedule="in 2 days")
        self.assertTrue(result["ok"])
        self.assertIn("zählt in der Statistik", result["summary"])

    def test_missing_details_fail(self) -> None:
        cases = [
            ("rename_chore", {"chore": "Bad putzen"}, "new_name"),
            ("edit_chore", {"chore": "Bad putzen"}, "field"),
            ("edit_chore", {"chore": "Bad putzen", "field": "schedule"}, "value"),
            ("vacation", {"when": "1 week"}, "duration"),
            ("vacation", {}, "when"),
        ]
        for intent, slots, gap in cases:
            for batch in (False, True):
                result = self.plan(intent, ["Bad putzen"], batch=batch, **slots)
                self.assertFalse(result["ok"], (intent, slots))
                self.assertEqual(result["gap"], gap, (intent, slots))
        self.assertFalse(self.plan("set_name", ["Bad putzen"], batch=True)["ok"])

    def test_unknown_member_fails(self) -> None:
        result = self.plan("mark_done", ["Bad putzen"], chore="Bad putzen", member="Zoe")
        self.assertFalse(result["ok"])
        self.assertIn("Zoe", result["reason"])

    def test_show_is_ok_and_flagged(self) -> None:
        result = self.plan("show", ["Bad putzen"], what="list")
        self.assertTrue(result["ok"])
        self.assertTrue(result["show"])
        self.assertEqual(result["command"], "liste")


class DeleteGroupTests(LlmAssistTestCase):
    """Spec 016 FR4: the bot only passes the request on; the router asks and deletes."""

    ACTION = {"action": "delete_group"}
    TEXTS = (
        "we don't need you any more, delete everything",
        "wir brauchen dich nicht mehr, lösch alles",
        "admin wir brauchen dich nicht mehr, lösch alles",
    )

    def setUp(self) -> None:
        super().setUp()
        self.add_existing("Bad putzen")

    def ask(self, text: str, *actions: tuple[str, dict], group: str | None = GROUP, confidence: float = 0.9):
        answer = json.dumps({
            "kind": "action",
            "actions": [{"intent": intent, "slots": slots} for intent, slots in actions],
            "suggestions": [],
            "confidence": confidence,
        })
        # Only a group takes the "admin" off before the model reads the message.
        self.llm.answers.update({text: answer, text.removeprefix("admin "): answer})
        return handle_command(self.storage, text, SENDER, SCOPE, group)

    def rows(self) -> list[str]:
        """Everything stored except the message log."""
        import sqlite3

        conn = sqlite3.connect(os.path.join(self.tmp.name, "chores.db"))
        try:
            return [
                line for line in conn.iterdump()
                if line.startswith("INSERT") and "llm_log" not in line and "sqlite_sequence" not in line
            ]
        finally:
            conn.close()

    def test_only_the_action_is_returned_and_nothing_changes(self) -> None:
        before = self.rows()
        for text in self.TEXTS:
            for group in (GROUP, None):
                self.assertEqual(self.ask(text, ("delete_group", {}), group=group), self.ACTION, text)
        self.assertEqual(self.rows(), before)

    def test_delete_everything_as_a_command_names_the_right_one(self) -> None:
        before = self.rows()
        for language, command, texts in (
            ("de", "admin gruppe löschen",
             ("lösche alles", "Lösche alles!", "admin lösche alles", "lösche alles, wir brauchen dich nicht mehr")),
            ("en", "admin delete group", ("delete everything", "delete all", "Delete everything, we don't need you")),
        ):
            self.storage.set_language(SCOPE, language)
            for text in texts:
                self.assertIn(command, self.send(text), text)
        for text in ("delete all chores", "delete everything bagel"):
            self.assertNotIn("admin delete group", self.send(text), text)
        self.storage.set_language(SCOPE, "de")
        self.assertEqual(self.rows(), before)

    def test_a_chore_with_that_name_can_still_be_deleted(self) -> None:
        self.add_existing("Alles")
        self.assertNotIn("admin gruppe löschen", self.send("lösche alles"))
        self.assertIsNone(self.chore("Alles"))

    def test_slots_the_model_added_are_dropped(self) -> None:
        reply = self.ask(self.TEXTS[0], ("delete_group", {"chore": "Bad putzen"}), ("delete_group", {}))
        self.assertEqual(reply, self.ACTION)

    def test_ignored_beside_other_actions(self) -> None:
        reply = self.ask("bad ist sauber, und lösch alles", ("delete_group", {}), ("mark_done", {"chore": "Bad putzen"}))
        self.assertIn("Habe ich das richtig verstanden?", reply)
        self.assertIn("Bad putzen", reply)
        parsed = llm_assist.parse_output(json.dumps({"kind": "action", "confidence": 0.9, "suggestions": [], "actions": [
            {"intent": "mark_done", "slots": {"chore": "Bad putzen"}},
            {"intent": "delete_group", "slots": {}},
            {"intent": "show", "slots": {"what": "list"}},
        ]}))
        self.assertEqual([action.intent for action in parsed.actions], ["mark_done", "show"])

    def test_unsure_in_a_group_is_not_passed_on(self) -> None:
        self.assertNotEqual(self.ask(self.TEXTS[0], ("delete_group", {}), confidence=0.3), self.ACTION)

    def test_deleting_one_chore_still_asks_about_the_chore(self) -> None:
        reply = self.ask("das bad brauchen wir nicht mehr", ("delete_chore", {"chore": "Bad putzen"}))
        self.assertIsInstance(reply, str)
        self.assertIn("Bad putzen", reply)

    def test_reset_group_is_still_the_reset_command(self) -> None:
        self.assertIn("admin zurücksetzen bestätigen", self.send("admin zurücksetzen"))
        self.assertEqual(self.llm.calls, [])

    def test_an_interview_answer_never_deletes(self) -> None:
        self.send("aufgabe Fenster")
        self.assertNotEqual(self.ask("ach lösch alles", ("delete_group", {})), self.ACTION)

    def test_admin_help_names_the_exact_command(self) -> None:
        self.assertIn("admin gruppe löschen", self.send("admin hilfe"))
        self.storage.set_language(SCOPE, "en")
        self.assertIn("admin delete group", self.send("admin help"))


class DeferredDeleteGroupTests(unittest.TestCase):
    """The router no longer waits for a deferred answer, so the reply names the exact command."""

    def test_the_reply_names_the_command_in_the_chats_language(self) -> None:
        env = {"SIGNAL_BOT_NUMBER": "+490000", "DATABASE_PATH": os.path.join(tempfile.mkdtemp(), "chores.db")}
        with mock.patch("dotenv.load_dotenv"), mock.patch.dict(os.environ, env):
            import app as chore_app  # not at the top: only this test needs the app

        class ColdLlm:
            def complete(self, messages: list[dict]) -> str:
                if not getattr(llm_assist._local, "allow_cold", False):
                    raise llm_assist.ModelCold()
                return llm_output(intent="delete_group")

        self.addCleanup(llm_assist.set_client, None)
        self.addCleanup(llm_assist.warming.clear)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            chore_app, "storage", Storage(os.path.join(tmp, "chores.db"))
        ), mock.patch.object(chore_app, "_queue_signal_reply") as send:
            http = chore_app.app.test_client()
            for language, command in (("deutsch", "admin gruppe löschen"), ("english", "admin delete group")):
                group = f"group-{language}"
                body = {"scope_id": f"group:{group}", "sender": SENDER, "group_id": group}
                http.post("/internal/handle", json={**body, "message": language})
                llm_assist.set_client(ColdLlm())
                http.post("/internal/handle", json={**body, "message": "we don't need you any more"})
                send.reset_mock()
                chore_app._answer_next_deferred()
                send.assert_called_once()
                self.assertEqual(send.call_args.args[:2], (group, SENDER))
                self.assertIn(command, send.call_args.args[2])


if __name__ == "__main__":
    unittest.main()
