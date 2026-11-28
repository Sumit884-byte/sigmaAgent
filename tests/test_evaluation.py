"""The evaluation tools must not produce flattering numbers by mistake."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evaluation"))
import evaluate  # noqa: E402


def record(record_id, message, *expected):
    return {"id": record_id, "author": "Alex", "message": message, "tasks": [], "expected": list(expected)}


DONE = {"action": "set_status", "task_id": "T1", "status": "done"}
BLOCK = {"action": "block", "task_id": "T2", "blocked_by": "T1"}


class ExtractionScoreTests(unittest.TestCase):
    def test_scores(self):
        records = [record("1", "T1 is done", DONE), record("2", "T2 is blocked by T1", BLOCK),
                   record("3", "hello"), record("4", "waiting for lunch")]
        report = evaluate.evaluate_extraction(records, {
            "1": [{**DONE, "task_id": "t1"}], "2": [{**BLOCK, "blocked_by": "T9"}], "3": [DONE], "4": []})
        exact = report["llm_exact_match"]
        self.assertEqual([exact["all"][k] for k in ("tp", "fp", "fn")], [1, 2, 1])
        self.assertEqual([exact["block"][k] for k in ("tp", "fp", "fn")], [0, 1, 1])
        self.assertEqual(exact["set_status"]["precision"], 0.5)
        self.assertIsNone(exact["create"]["f1"])
        self.assertEqual(report["llm_false_alarm_rate"], 0.5)
        self.assertEqual(report["blocker_detection"]["llm"]["f1"], 1)
        self.assertEqual(report["blocker_detection"]["rules"]["precision"], 0.5)

    def test_self_references_and_numbers_are_normalized(self):
        self.assertEqual(evaluate.normalize({"action": "assign", "task_id": "T1", "developer": "me"}, "Alex"),
                         evaluate.normalize({"action": "assign", "task_id": "t1", "developer": "ALEX"}, "Alex"))
        self.assertEqual(evaluate.normalize({"action": "set_duration", "task_id": "T1", "duration_days": 3}, "A"),
                         evaluate.normalize({"action": "set_duration", "task_id": "T1", "duration_days": 3.0}, "A"))

    def test_bad_data_is_an_error_not_a_score(self):
        with self.assertRaisesRegex(ValueError, "no prediction"):
            evaluate.evaluate_extraction([record("1", "x")], {})
        with self.assertRaisesRegex(ValueError, "unique"):
            evaluate.evaluate_extraction([record("1", "x"), record("1", "y")], None)
        with self.assertRaisesRegex(ValueError, "unknown action"):
            evaluate.evaluate_extraction([record("1", "x", {"action": "stauts"})], None)

    def test_labels_cover_every_action_the_model_may_suggest(self):
        self.assertEqual(set(evaluate.FIELDS), evaluate.EXTRACTABLE_ACTIONS)

    def test_sample_file_is_valid(self):
        records = evaluate.read_jsonl(ROOT / "evaluation" / "sample_extraction.jsonl")
        report = evaluate.evaluate_extraction(records, {r["id"]: r["expected"] for r in records})
        self.assertEqual((report["messages"], report["messages_without_updates"]), (16, 8))
        self.assertEqual(report["llm_exact_match"]["all"]["f1"], 1)
        self.assertEqual(report["llm_false_alarm_rate"], 0)


class ExpertiseScoreTests(unittest.TestCase):
    def test_splits_and_baseline_are_scored_separately(self):
        records = [{"topic": "billing", "experts": ["priya"], "split": "tune"},
                   {"topic": "auth", "experts": ["Sam"], "split": "test"}]
        report = evaluate.evaluate_expertise(
            records, {"billing": ["Priya", "Sam"], "auth": ["Alex", "Sam"]}, ["Sam"])
        self.assertEqual(report["tune"]["sigma"], {"top1": 1, "top3": 1})
        self.assertEqual(report["test"]["sigma"], {"top1": 0, "top3": 1})
        self.assertEqual(report["test"]["most_commits"], {"top1": 1, "top3": 1})

    def test_leaks_and_missing_labels_are_rejected(self):
        topic = {"topic": "billing", "experts": ["Priya"], "split": "tune"}
        for records in ([topic, {**topic, "split": "test"}], [{**topic, "split": "train"}], [{**topic, "experts": []}]):
            with self.assertRaises(ValueError):
                evaluate.evaluate_expertise(records, {"billing": []}, [])

    def test_empty_split_has_no_score(self):
        report = evaluate.evaluate_expertise([{"topic": "a", "experts": ["X"], "split": "tune"}], {"a": []}, [])
        self.assertIsNone(report["test"]["sigma"]["top1"])


class CommandTests(unittest.TestCase):
    def run_command(self, *args):
        output = io.StringIO()
        with patch.object(sys, "argv", ["evaluate.py", *map(str, args)]), contextlib.redirect_stdout(output), \
             contextlib.redirect_stderr(io.StringIO()):
            evaluate.main()
        return json.loads(output.getvalue())

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.labels, self.saved = Path(folder.name, "labels.jsonl"), Path(folder.name, "saved.jsonl")

    def write(self, *records):
        self.labels.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")

    def test_live_predictions_can_be_saved_and_scored_again(self):
        import api
        from extraction import ExtractedChange, ExtractionReply

        self.write({**record("1", "T1 is done", DONE), "tasks": [{"id": "T1", "title": "Auth"}]})
        reply = SimpleNamespace(parsed=ExtractionReply(changes=[ExtractedChange(quote="T1 is done", **DONE)]))
        with patch.object(api, "_gemini_client", return_value=object()), \
             patch.object(api, "_generate_with_fallback", return_value=reply):
            live = self.run_command("extraction", self.labels, "--live", "--save", self.saved)
        self.assertEqual(live["llm_exact_match"]["all"]["f1"], 1)
        self.assertEqual(self.run_command("extraction", self.labels, "--predictions", self.saved), live)

    def test_a_failed_model_call_stops_the_run(self):
        import api

        self.write(record("1", "T1 is done", DONE))
        with patch.object(api, "_gemini_client", return_value=object()), \
             patch.object(api, "_generate_with_fallback", side_effect=api.GeminiUnavailable("quota")), \
             self.assertRaises(api.GeminiUnavailable):
            self.run_command("extraction", self.labels, "--live", "--save", self.saved)
        self.assertFalse(self.saved.exists())

    def test_expertise_only_reads(self):
        import api

        self.write({"topic": "billing", "experts": ["Priya"], "split": "test"})
        graph = SimpleNamespace(ro_query=lambda query, params=None: SimpleNamespace(
            result_set=[["Sam"]] if query == evaluate.COMMIT_BASELINE_QUERY
            else [[1, "Priya", "owns task", "T2", "", 3]]))  # has no query(), so any write would fail
        with patch.object(api, "get_db", return_value=SimpleNamespace(select_graph=lambda _name: graph)):
            report = self.run_command("expertise", self.labels, "--guild", "123456789012345678")
        self.assertEqual(report["test"]["sigma"]["top1"], 1)
        self.assertEqual(report["test"]["most_commits"]["top3"], 0)

    def test_conflicting_options_are_rejected(self):
        self.write(record("1", "x"))
        for args in (("--save", self.saved), ("--live", "--predictions", self.saved)):
            with self.assertRaises(SystemExit):
                self.run_command("extraction", self.labels, *args)


if __name__ == "__main__":
    unittest.main()
