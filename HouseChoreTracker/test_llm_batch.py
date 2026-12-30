"""Several actions in one message (spec 006 FR11–FR16)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest

import llm_assist
from commands import handle_command
from storage import Storage

SENDER = "sender-mo"
OTHER = "sender-anna"
SCOPE = "group:test-group"
GROUP = "test-group"


def action(intent: str, **slots) -> dict:
    full = {name: None for name in llm_assist.SLOT_NAMES}
    full.update(slots)
    return {"intent": intent, "slots": full}


def answer(*actions: dict, kind: str = "action", confidence: float = 0.9, suggestions=()) -> str:
    return json.dumps(
        {"kind": kind, "actions": list(actions), "suggestions": list(suggestions), "confidence": confidence}
    )


class ScriptedLlm:
    """Answers from a queue, in order; records the schema name of every call."""

    def __init__(self) -> None:
        self.queue: list[object] = []
        self.schema_names: list[str] = []

    def complete(self, messages: list[dict], schema: dict | None = None, schema_name: str = "interpretation") -> str | None:
        self.schema_names.append(schema_name)
        if not self.queue:
            return None
        item = self.queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class BatchTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.storage = Storage(os.path.join(self.tmp.name, "chores.db"))
        handle_command(self.storage, "deutsch", SENDER, SCOPE, GROUP)
        self.storage.set_display_name(SCOPE, SENDER, "Mo")
        self.storage.set_display_name(SCOPE, OTHER, "Anna")
        self.llm = ScriptedLlm()
        llm_assist.set_client(self.llm)
        os.environ.pop("LLM_SCOPES", None)

    def tearDown(self) -> None:
        llm_assist.set_client(None)
        self.tmp.cleanup()

    def send(self, text: str, sender: str = SENDER, group: str | None = GROUP) -> str:
        reply = handle_command(self.storage, text, sender, SCOPE, group)
        if isinstance(reply, list):
            return "\n".join(str(item) for item in reply)
        if isinstance(reply, dict):
            return str(reply.get("reply", ""))
        return str(reply)

    def add_existing(self, *names: str) -> None:
        for name in names:
            self.send(f"aufgabe {name} jeden Tag")
            self.assertIn(name, self.chore_names())

    def chore_names(self) -> list[str]:
        return [row["name"] for row in self.storage.list_chores(SCOPE)]

    def done_count(self) -> int:
        return len(self.storage.recent_logs(SCOPE, limit=100))

    def pending_plan(self) -> dict | None:
        row = self.storage.get_pending_llm_action(SCOPE, SENDER)
        return None if row is None else {"intent": row["intent"], **json.loads(row["plan_json"])}

    def outcomes(self) -> list[str]:
        with self.storage._connect() as conn:
            return [row["outcome"] for row in conn.execute("SELECT outcome FROM llm_log ORDER BY id")]


class BatchListTests(BatchTestCase):
    def test_fr11_three_actions_one_list_one_question_nothing_changed(self) -> None:
        self.add_existing("Bad", "Küche")
        message = "bad und küche sind sauber, neue aufgabe staubsaugen alle 2 wochen"
        self.llm.queue.append(
            answer(
                action("mark_done", chore="Bad"),
                action("mark_done", chore="Küche"),
                action("add_chore", name="Staubsaugen", schedule="every 2 weeks"),
            )
        )
        reply = self.send(message)
        self.assertIn("1. 'Bad' als erledigt markieren", reply)
        self.assertIn("2. 'Küche' als erledigt markieren", reply)
        self.assertIn("3. Neue Aufgabe: Staubsaugen · alle 2 Wochen", reply)
        self.assertEqual(reply.count("Antworte ja oder nein"), 1, reply)
        self.assertNotIn("Nicht übernommen", reply)
        self.assertEqual(self.chore_names(), ["Bad", "Küche"])
        self.assertEqual(self.done_count(), 0)
        plan = self.pending_plan()
        self.assertEqual(plan["intent"], "batch")
        self.assertEqual(plan["type"], "batch")
        self.assertEqual(plan["retries"], 0)
        self.assertEqual([item["n"] for item in plan["items"]], [1, 2, 3])
        self.assertEqual(plan["items"][0]["intent"], "mark_done")
        self.assertEqual(plan["items"][0]["slots"]["chore"], "Bad")
        self.assertEqual(plan["items"][0]["command"], "erledigt Bad")
        self.assertEqual(plan["items"][2]["plan"]["type"], "add")
        self.assertEqual(plan["skipped"], [])
        self.assertEqual(self.llm.schema_names, ["interpretation"])

    def test_fr17_repeated_done_in_a_list(self) -> None:
        self.add_existing("Bad", "Spülmaschine")
        self.llm.queue.append(answer(action("mark_done", chore="Spülmaschine", times="4"), action("mark_done", chore="Bad")))
        reply = self.send("4 mal spülmaschine ausgeräumt und bad geputzt")
        self.assertIn("1. 'Spülmaschine' als erledigt markieren (4×)", reply)
        self.assertIn("2. 'Bad' als erledigt markieren", reply)
        reply = self.send("ja")
        self.assertIn("1. 4× ✅", reply)
        self.assertEqual(self.done_count(), 5)

    def test_fr12_add_then_done_of_the_same_new_chore(self) -> None:
        self.llm.queue.append(
            answer(
                action("add_chore", name="Fenster putzen", schedule="every month"),
                action("mark_done", chore="Fenster putzen"),
            )
        )
        # FR12 wording (spec 006): "neue aufgabe …" at the start would be taken by the add parser before the LLM.
        reply = self.send("fenster putzen jeden monat als neue aufgabe, fenster putzen ist erledigt")
        self.assertIn("1. Neue Aufgabe: Fenster putzen", reply)
        self.assertIn("2. 'Fenster putzen' als erledigt markieren", reply)
        self.assertEqual(len(self.pending_plan()["items"]), 2)
        self.assertEqual(self.chore_names(), [])

    def test_fr13_unknown_chore_not_taken_and_delete_listed(self) -> None:
        self.add_existing("Bad")
        message = "bad ist sauber, keller ist sauber, lösch die aufgabe bad"
        self.llm.queue.append(
            answer(
                action("mark_done", chore="Bad"),
                action("mark_done", chore="Keller"),
                action("delete_chore", chore="Bad"),
            )
        )
        reply = self.send(message)
        self.assertIn("1. 'Bad' als erledigt markieren", reply)
        self.assertIn("2. 'Bad' samt Verlauf löschen", reply)
        self.assertIn("Nicht übernommen", reply)
        self.assertIn("Keller", reply)
        self.assertIn("liste", reply.split("Nicht übernommen", 1)[1])
        self.assertEqual(reply.count("Antworte ja oder nein"), 1, reply)
        self.assertIsNone(self.storage.get_pending_chore_setup(SCOPE, SENDER))
        self.assertIsNone(self.storage.get_pending_chore_edit(SCOPE, SENDER))
        plan = self.pending_plan()
        self.assertEqual([item["n"] for item in plan["items"]], [1, 2])
        self.assertEqual(plan["items"][1]["command"], "lösche Bad")
        self.assertEqual(len(plan["skipped"]), 1)
        self.assertEqual(plan["skipped"][0]["label"], "Keller")
        self.assertEqual(plan["skipped"][0]["hint"], "liste")
        self.assertIn("Bad", self.chore_names())
        # FR10: one log row for the message, outcome batch:<listed>/<not taken>
        self.assertEqual(self.outcomes(), ["batch:2/1"])

    def test_fr13_add_defaults_shown_and_add_without_schedule_not_taken(self) -> None:
        self.add_existing("Bad")
        self.llm.queue.append(
            answer(
                action("add_chore", name="Blumen gießen", schedule="every sunday"),
                action("add_chore", name="Keller aufräumen"),
                action("mark_done", chore="Bad"),
            )
        )
        reply = self.send("blumen gießen jeden sonntag, keller aufräumen, bad ist sauber")
        listed, skipped = reply.split("Nicht übernommen", 1)
        self.assertIn("1. Neue Aufgabe: Blumen gießen", listed)
        self.assertIn("08:00", listed)
        self.assertIn("ohne Bestätigung", listed)
        self.assertIn("2. 'Bad' als erledigt markieren", listed)
        self.assertIn("Keller aufräumen", skipped)
        self.assertIn("aufgabe Keller aufräumen", skipped)
        self.assertIsNone(self.storage.get_pending_chore_setup(SCOPE, SENDER))
        plan = self.pending_plan()
        self.assertEqual(plan["items"][0]["plan"]["remind"], None)
        self.assertEqual(plan["items"][0]["plan"]["confirm"], False)
        self.assertEqual(plan["items"][0]["plan"]["count_stats"], True)
        self.assertEqual(self.outcomes(), ["batch:2/1"])

    def test_no_valid_entry_gives_not_taken_block_only(self) -> None:
        self.llm.queue.append(
            answer(action("mark_done", chore="Keller"), action("mark_done", chore="Dachboden"))
        )
        reply = self.send("keller und dachboden sind sauber")
        self.assertIn("Nicht übernommen", reply)
        self.assertIn("Keller", reply)
        self.assertIn("Dachboden", reply)
        self.assertNotIn("Antworte ja oder nein", reply)
        self.assertNotIn("1.", reply)
        self.assertIsNone(self.pending_plan())
        self.assertEqual(self.outcomes(), ["batch:0/2"])

    def test_only_show_actions_run_at_once(self) -> None:
        self.add_existing("Bad")
        self.llm.queue.append(answer(action("show", what="list"), action("show", what="history")))
        reply = self.send("zeig mir die liste und den verlauf")
        self.assertIn("Verstanden als: liste", reply)
        self.assertIn("Verstanden als: verlauf", reply)
        self.assertIn("Bad", reply)
        self.assertIsNone(self.pending_plan())

    def test_show_mixed_with_done_is_numbered(self) -> None:
        self.add_existing("Bad")
        self.llm.queue.append(answer(action("mark_done", chore="Bad"), action("show", what="list")))
        reply = self.send("bad ist sauber, zeig die liste")
        self.assertIn("1. 'Bad' als erledigt markieren", reply)
        self.assertIn("2. liste", reply)
        plan = self.pending_plan()
        self.assertEqual([item["show"] for item in plan["items"]], [False, True])
        self.assertEqual(self.done_count(), 0)

    def test_chatter_mixed_in_yields_no_entry(self) -> None:
        self.add_existing("Bad", "Küche")
        self.llm.queue.append(answer(action("mark_done", chore="Bad"), action("mark_done", chore="Küche")))
        reply = self.send("haha endlich 😂 bad und küche sind sauber, wer kocht heute?")
        self.assertIn("1. 'Bad'", reply)
        self.assertIn("2. 'Küche'", reply)
        self.assertNotIn("3.", reply)
        self.assertEqual(len(self.pending_plan()["items"]), 2)

    def test_low_confidence_in_group_keeps_old_behaviour(self) -> None:
        self.add_existing("Bad", "Küche")
        self.llm.queue.append(
            answer(action("mark_done", chore="Bad"), action("mark_done", chore="Küche"), confidence=0.3)
        )
        self.assertEqual(self.send("bad und küche?"), "")
        self.assertIsNone(self.pending_plan())
        self.assertEqual(self.outcomes(), ["low_confidence"])

    def test_one_action_keeps_the_single_path(self) -> None:
        self.add_existing("Bad")
        self.llm.queue.append(answer(action("mark_done", chore="Bad")))
        reply = self.send("bad ist sauber")
        self.assertIn("Habe ich das richtig verstanden?", reply)
        self.assertEqual(self.pending_plan()["intent"], "mark_done")
        self.assertNotEqual(self.pending_plan().get("type"), "batch")

    def test_english_texts(self) -> None:
        self.storage.set_language(SCOPE, "en")
        self.add_existing_en("Bath")
        self.llm.queue.append(
            answer(action("mark_done", chore="Bath"), action("mark_done", chore="Cellar"))
        )
        reply = self.send("bath and cellar are clean")
        self.assertIn("1. Mark 'Bath' as done", reply)
        self.assertIn("Not taken", reply)
        self.assertIn("Cellar", reply)
        self.assertIn("yes", reply)

    def add_existing_en(self, name: str) -> None:
        self.send(f"add {name} every day")
        self.assertIn(name, self.chore_names())



class BatchAnswerTests(BatchTestCase):
    def start_three_done(self) -> None:
        self.add_existing("Bad", "Küche", "Flur")
        self.llm.queue.append(
            answer(
                action("mark_done", chore="Bad"),
                action("mark_done", chore="Küche"),
                action("mark_done", chore="Flur"),
            )
        )
        self.send("bad, küche und flur sind sauber")
        self.assertEqual(self.pending_plan()["type"], "batch")

    def test_fr12_yes_creates_the_chore_and_marks_it_done(self) -> None:
        self.llm.queue.append(
            answer(
                action("add_chore", name="Fenster putzen", schedule="every month"),
                action("mark_done", chore="Fenster putzen"),
            )
        )
        self.send("fenster putzen jeden monat als neue aufgabe, fenster putzen ist erledigt")
        reply = self.send("ja")
        self.assertEqual(self.chore_names(), ["Fenster putzen"])
        self.assertEqual(self.done_count(), 1)
        self.assertIn("1. ", reply)
        self.assertIn("2. ", reply)
        self.assertNotIn("❌", reply)
        self.assertIsNone(self.pending_plan())

    def test_fr13_yes_deletes_without_further_question(self) -> None:
        self.add_existing("Bad")
        self.llm.queue.append(
            answer(
                action("mark_done", chore="Bad"),
                action("mark_done", chore="Keller"),
                action("delete_chore", chore="Bad"),
            )
        )
        self.send("bad ist sauber, keller ist sauber, lösch die aufgabe bad")
        self.send("ja")
        self.assertEqual(self.chore_names(), [])
        self.assertIsNone(self.pending_plan())
        self.assertIsNone(self.storage.get_pending_chore_edit(SCOPE, SENDER))
        self.assertIsNone(self.storage.get_pending_llm_action(SCOPE, SENDER))

    def test_fr6_no_discards_the_batch(self) -> None:
        self.start_three_done()
        reply = self.send("nein")
        self.assertIn("verworfen", reply)
        self.assertEqual(self.done_count(), 0)
        self.assertEqual(sorted(self.chore_names()), ["Bad", "Flur", "Küche"])
        self.assertIsNone(self.pending_plan())

    def test_fr16_failed_entry_marked_others_run(self) -> None:
        self.start_three_done()
        self.storage.delete_chore(SCOPE, "Küche")
        reply = self.send("ja")
        self.assertIn("❌ 2. Die Aufgabe 'Küche' wurde nicht gefunden.", reply)
        self.assertIn("1. ", reply)
        self.assertIn("3. ", reply)
        logged = [row["chore_name"] for row in self.storage.recent_logs(SCOPE, limit=100)]
        self.assertEqual(sorted(logged), ["Bad", "Flur"])
        self.assertIsNone(self.pending_plan())

    def test_fr16_order_show_last_and_tip_with_three_commands(self) -> None:
        self.add_existing("Bad", "Küche", "Flur", "Keller")
        self.llm.queue.append(
            answer(
                action("show", what="list"),
                action("mark_done", chore="Bad"),
                action("mark_done", chore="Küche"),
                action("mark_done", chore="Flur"),
                action("mark_done", chore="Keller"),
            )
        )
        self.send("liste zeigen, bad küche flur keller sauber")
        reply = self.send("ja")
        positions = [reply.index(f"{n}. ") for n in (2, 3, 4, 5, 1)]
        self.assertEqual(positions, sorted(positions), reply)
        self.assertIn("Tipp: nächstes Mal einfach: erledigt Bad · erledigt Küche · erledigt Flur …", reply)
        self.assertNotIn("erledigt Keller", reply.split("Tipp:", 1)[1])
        self.assertEqual(self.done_count(), 4)

    def test_fr16_tip_without_ellipsis_for_few_commands(self) -> None:
        self.add_existing("Bad", "Küche")
        self.llm.queue.append(answer(action("mark_done", chore="Bad"), action("mark_done", chore="Küche")))
        self.send("bad und küche sind sauber")
        reply = self.send("ja")
        self.assertIn("Tipp: nächstes Mal einfach: erledigt Bad · erledigt Küche", reply)
        self.assertNotIn("…", reply)

    def test_fr14_yes_from_another_sender_leaves_the_batch(self) -> None:
        self.start_three_done()
        before = self.pending_plan()
        self.send("ja", sender=OTHER)
        self.assertEqual(self.pending_plan(), before)
        self.assertEqual(self.done_count(), 0)

    def test_english_yes_runs_the_batch(self) -> None:
        self.storage.set_language(SCOPE, "en")
        self.add_existing_en("Bath")
        self.add_existing_en("Hall")
        self.llm.queue.append(answer(action("mark_done", chore="Bath"), action("mark_done", chore="Hall")))
        self.send("bath and hall are clean")
        self.storage.delete_chore(SCOPE, "Hall")
        reply = self.send("yes")
        self.assertIn("❌ 2. The chore 'Hall' was not found.", reply)
        self.assertIn("Tip: next time just type: done Bath", reply)
        self.assertEqual(self.done_count(), 1)

    def add_existing_en(self, name: str) -> None:
        self.send(f"add {name} every day")
        self.assertIn(name, self.chore_names())


def selection(kind: str = "selection", keep=()) -> str:
    return json.dumps({"kind": kind, "keep": list(keep)})


class BatchSubsetTests(BatchTestCase):
    def start_four_with_max(self) -> None:
        self.add_existing("Bad", "Küche", "Müll", "Flur")
        self.storage.set_display_name(SCOPE, "sender-max", "Max")
        self.llm.queue.append(
            answer(
                action("mark_done", chore="Bad"),
                action("mark_done", chore="Küche"),
                action("mark_done", chore="Müll", member="Max"),
                action("mark_done", chore="Flur"),
            )
        )
        reply = self.send("bad, küche, flur sauber, müll hat max gemacht")
        self.assertIn("4. ", reply)

    def start_three_done(self) -> None:
        self.add_existing("Bad", "Küche", "Flur")
        self.llm.queue.append(
            answer(
                action("mark_done", chore="Bad"),
                action("mark_done", chore="Küche"),
                action("mark_done", chore="Flur"),
            )
        )
        self.send("bad, küche und flur sind sauber")
        self.assertEqual(self.pending_plan()["type"], "batch")

    def test_fr14_without_max_shows_short_list_with_numbers_then_yes_runs_those(self) -> None:
        self.start_four_with_max()
        self.llm.queue.append(selection(keep=[1, 2, 4]))
        reply = self.send("ohne das mit max")
        self.assertEqual(self.llm.schema_names[-1], "selection")
        self.assertIn("Dann diese 3", reply)
        self.assertIn("1. 'Bad' als erledigt markieren", reply)
        self.assertIn("2. 'Küche' als erledigt markieren", reply)
        self.assertIn("4. 'Flur' als erledigt markieren", reply)
        self.assertNotIn("3. ", reply)
        self.assertIn("ja oder nein", reply)
        self.assertEqual(self.done_count(), 0)
        self.assertEqual([item["n"] for item in self.pending_plan()["items"]], [1, 2, 4])
        reply = self.send("ja")
        logged = sorted(row["chore_name"] for row in self.storage.recent_logs(SCOPE, limit=100))
        self.assertEqual(logged, ["Bad", "Flur", "Küche"])
        self.assertIn("4. ", reply)
        self.assertIsNone(self.pending_plan())
        # FR10: one row for the message, one for the subset answer
        self.assertEqual(self.outcomes(), ["batch:4/0", "select:subset"])
        with self.storage._connect() as conn:
            contexts = [row["context"] for row in conn.execute("SELECT context FROM llm_log ORDER BY id")]
        self.assertEqual(contexts[-1], "batch_select")

    def test_fr14_keep_all_shows_the_same_list_again(self) -> None:
        self.start_three_done()
        before = self.pending_plan()
        self.llm.queue.append(selection(keep=[1, 2, 3]))
        reply = self.send("passt alles so")
        self.assertIn("1. 'Bad'", reply)
        self.assertIn("2. 'Küche'", reply)
        self.assertIn("3. 'Flur'", reply)
        self.assertIn("ja oder nein", reply)
        self.assertEqual(self.done_count(), 0)
        self.assertEqual(self.pending_plan()["items"], before["items"])
        self.assertEqual(self.pending_plan()["retries"], 0)
        self.assertEqual(self.outcomes()[-1], "select:all")

    def test_fr14_keep_none_discards(self) -> None:
        self.start_three_done()
        self.llm.queue.append(selection(keep=[]))
        reply = self.send("doch keins davon")
        self.assertIn("verworfen", reply)
        self.assertIsNone(self.pending_plan())
        self.assertEqual(self.done_count(), 0)
        self.assertEqual(self.outcomes()[-1], "select:none")

    def test_fr14_leaving_out_the_add_moves_its_done_to_not_taken(self) -> None:
        self.add_existing("Bad")
        self.llm.queue.append(
            answer(
                action("add_chore", name="Fenster putzen", schedule="every month"),
                action("mark_done", chore="Fenster putzen"),
                action("mark_done", chore="Bad"),
            )
        )
        self.send("fenster putzen jeden monat als neue aufgabe, fenster putzen ist erledigt, bad ist sauber")
        self.llm.queue.append(selection(keep=[2, 3]))
        reply = self.send("ohne die neue aufgabe")
        listed, skipped = reply.split("Nicht übernommen", 1)
        self.assertIn("3. 'Bad' als erledigt markieren", listed)
        self.assertNotIn("2. ", listed)
        self.assertIn("2. 'Fenster putzen' als erledigt markieren", skipped)
        self.assertIn("braucht Nr. 1", skipped)
        plan = self.pending_plan()
        self.assertEqual([item["n"] for item in plan["items"]], [3])
        self.send("ja")
        self.assertEqual(self.chore_names(), ["Bad"])
        self.assertEqual(self.done_count(), 1)

    def test_fr14_all_kept_entries_fail_gives_not_taken_and_clears(self) -> None:
        self.llm.queue.append(
            answer(
                action("add_chore", name="Fenster putzen", schedule="every month"),
                action("mark_done", chore="Fenster putzen"),
            )
        )
        self.send("fenster putzen jeden monat als neue aufgabe, fenster putzen ist erledigt")
        self.llm.queue.append(selection(keep=[2]))
        reply = self.send("nur das erledigt")
        self.assertIn("Nicht übernommen", reply)
        self.assertIn("braucht Nr. 1", reply)
        self.assertNotIn("ja oder nein", reply)
        self.assertIsNone(self.pending_plan())
        self.assertEqual(self.chore_names(), [])

    def test_fr14_second_round_narrows_further_and_keeps_numbers(self) -> None:
        self.start_four_with_max()
        self.llm.queue.append(selection(keep=[1, 2, 4]))
        self.send("ohne das mit max")
        self.llm.queue.append(selection(keep=[2, 4]))
        reply = self.send("bad auch nicht")
        self.assertIn("Dann diese 2", reply)
        self.assertIn("2. 'Küche'", reply)
        self.assertIn("4. 'Flur'", reply)
        self.assertNotIn("1. ", reply)
        self.assertEqual([item["n"] for item in self.pending_plan()["items"]], [2, 4])
        self.send("ja")
        logged = sorted(row["chore_name"] for row in self.storage.recent_logs(SCOPE, limit=100))
        self.assertEqual(logged, ["Flur", "Küche"])

    def test_fr14_number_left_out_in_an_earlier_round_counts_as_unknown(self) -> None:
        self.start_four_with_max()
        self.llm.queue.append(selection(keep=[1, 2, 4]))
        self.send("ohne das mit max")
        self.llm.queue.append(selection(keep=[3]))
        reply = self.send("doch nur 3")
        self.assertIn("nicht verstanden", reply)
        self.assertEqual([item["n"] for item in self.pending_plan()["items"]], [1, 2, 4])

    def test_fr15_unknown_number_retries_then_drops(self) -> None:
        self.start_three_done()
        before = self.pending_plan()
        self.llm.queue.append(selection(keep=[7]))
        reply = self.send("ohne 7")
        self.assertIn("nicht verstanden", reply)
        plan = self.pending_plan()
        self.assertEqual(plan["retries"], 1)
        self.assertEqual(plan["items"], before["items"])
        self.llm.queue.append(selection(kind="unclear"))
        reply = self.send("hä, die eine halt")
        self.assertIn("verworfen", reply)
        self.assertIsNone(self.pending_plan())
        self.assertEqual(self.done_count(), 0)
        self.assertEqual(sorted(self.chore_names()), ["Bad", "Flur", "Küche"])
        self.assertEqual(self.outcomes()[-2:], ["select:unclear", "select:unclear"])

    def test_fr15_not_an_answer_drops_the_list_and_handles_the_message(self) -> None:
        self.start_three_done()
        self.llm.queue.append(selection(kind="not_an_answer"))
        self.llm.queue.append(answer(kind="chatter"))
        reply = self.send("wer kommt heute zum essen?")
        self.assertEqual(reply, "")
        self.assertIsNone(self.pending_plan())
        self.assertEqual(self.llm.schema_names[-2:], ["selection", "interpretation"])
        self.assertEqual(self.outcomes()[-2:], ["select:not_an_answer", "chatter"])
        self.assertEqual(self.done_count(), 0)

    def test_fr15_llm_failing_during_selection_retries_then_drops(self) -> None:
        self.start_three_done()
        # empty queue: the client returns None
        reply = self.send("ohne bad")
        self.assertIn("nicht verstanden", reply)
        self.assertEqual(self.pending_plan()["retries"], 1)
        reply = self.send("ohne bad")
        self.assertIn("verworfen", reply)
        self.assertIsNone(self.pending_plan())
        self.assertEqual(self.outcomes()[-2:], ["select:failed", "select:failed"])

    def test_fr15_llm_off_during_selection_retries_then_drops(self) -> None:
        self.start_three_done()
        llm_assist.set_client(None)
        reply = self.send("ohne bad")
        self.assertIn("nicht verstanden", reply)
        self.assertEqual(self.pending_plan()["retries"], 1)
        reply = self.send("ohne bad")
        self.assertIn("verworfen", reply)
        self.assertIsNone(self.pending_plan())
        self.assertEqual(self.done_count(), 0)

    def set_expiry(self, modifier: str) -> None:
        with self.storage._connect() as conn:
            conn.execute(
                "UPDATE pending_llm_actions SET expires_at = datetime('now', ?) WHERE scope_id = ? AND requested_by = ?",
                (modifier, SCOPE, SENDER),
            )
            conn.commit()

    def expires_in_minutes(self) -> float:
        with self.storage._connect() as conn:
            row = conn.execute(
                "SELECT (julianday(expires_at) - julianday('now')) * 1440 AS left FROM pending_llm_actions"
                " WHERE scope_id = ? AND requested_by = ?",
                (SCOPE, SENDER),
            ).fetchone()
        return row["left"]

    def test_fr15_rewrite_renews_the_expiry_and_an_expired_list_is_gone(self) -> None:
        self.start_three_done()
        self.set_expiry("+1 minutes")
        self.llm.queue.append(selection(kind="unclear"))
        self.send("hm?")
        self.assertGreater(self.expires_in_minutes(), 4)
        self.set_expiry("-1 minutes")
        self.assertIsNone(self.pending_plan())
        self.send("ja")
        self.assertEqual(self.done_count(), 0)

    def test_english_subset_texts(self) -> None:
        self.storage.set_language(SCOPE, "en")
        for name in ("Bath", "Hall"):
            self.send(f"add {name} every day")
        self.llm.queue.append(answer(action("mark_done", chore="Bath"), action("mark_done", chore="Hall")))
        self.send("bath and hall are clean")
        self.llm.queue.append(selection(keep=[2]))
        reply = self.send("without bath")
        self.assertIn("Then these 1", reply)
        self.assertIn("2. Mark 'Hall' as done", reply)
        self.llm.queue.append(selection(kind="unclear"))
        self.assertIn("did not get", self.send("eh"))
        self.llm.queue.append(selection(kind="unclear"))
        self.assertIn("dropped", self.send("eh"))



if __name__ == "__main__":
    unittest.main()
