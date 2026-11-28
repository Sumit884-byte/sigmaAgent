"""Critical path, estimates and dependency traversal (no database or network)."""
import itertools
import math
import os
import random
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import falkordb
from fastapi.testclient import TestClient

import task_graph
from task_graph import LongestChains, TaskGraph, parse_duration, reachable

with patch.object(falkordb, "FalkorDB", return_value=SimpleNamespace(select_graph=lambda _name: None)):
    import api

GUILD = "123456789012345678"
DISCORD = {"guild_id": GUILD, "channel_id": "234567890123456789", "message_id": "345678901234567890",
           "author_id": "456789012345678901", "author_name": "Sumit", "timestamp": "2026-10-16T12:34:56+00:00"}


def plan(tasks, dependencies=()):
    """tasks: {id: days} or {id: (days, status)}; dependencies: (task, blocker) pairs."""
    rows = []
    for task_id, value in tasks.items():
        days, status = value if isinstance(value, tuple) else (value, "todo")
        rows.append([task_id, f"Task {task_id}", status, [], days])
    return TaskGraph(rows, [[task, blocker, False] for task, blocker in dependencies])


def layered(layers, width):
    """Every task waits on every task in the layer before it: width**layers paths."""
    names = [[f"L{layer:03}-{i}" for i in range(width)] for layer in range(layers)]
    tasks = {name: 1 for layer in names for name in layer}
    edges = [edge for before, after in zip(names, names[1:]) for edge in itertools.product(after, before)]
    return tasks, edges


class FakeGraph:
    def __init__(self, tasks=(), dependencies=()):
        self.tasks, self.dependencies, self.queries = list(tasks), list(dependencies), []

    def query(self, query, params=None):
        self.queries.append((query, params))
        rows = []
        if query == task_graph.TASKS_QUERY:
            rows = self.tasks
        elif query == task_graph.DEPENDENCIES_QUERY:
            rows = self.dependencies
        elif "MATCH (t:Task {id: $id, guild_id: $g}) RETURN t.id" in query:
            rows = [[row[0]] for row in self.tasks if row[0] == params["id"]]
        return SimpleNamespace(result_set=rows)

    ro_query = query

    def writes(self):
        return [(q, p) for q, p in self.queries if "SET " in q or "CREATE " in q or "MERGE " in q]


class CriticalPathTests(unittest.TestCase):
    def test_days_decide_the_path_not_the_number_of_tasks(self):
        critical = plan({"A": 1, "B": 1, "C": 1, "X": 5, "Y": 4},
                        [("A", "B"), ("B", "C"), ("X", "Y")]).critical_path()
        self.assertEqual((critical.chain, critical.days), (["X", "Y"], 9))

    def test_one_long_independent_task_can_be_the_whole_path(self):
        critical = plan({"A": 1, "B": 1, "X": 30}, [("A", "B")]).critical_path()
        self.assertEqual((critical.chain, critical.days), (["X"], 30))

    def test_any_missing_estimate_means_no_total(self):
        graph = plan({"A": 1, "B": 1, "C": 1, "X": 99, "Y": None}, [("A", "B"), ("B", "C"), ("X", "Y")])
        critical = graph.critical_path()
        self.assertEqual((critical.chain, critical.days, critical.unestimated), (["A", "B", "C"], None, ["Y"]))
        text = api._critical_path_text(graph)
        self.assertIn("by number of tasks, not time", text)
        self.assertIn("no time estimate: 1 of 5", text)

    def test_finished_tasks_are_left_out_and_need_no_estimate(self):
        critical = plan({"A": 2, "B": (None, "done"), "C": 3}, [("A", "B"), ("B", "C")]).critical_path()
        self.assertEqual((critical.chain, critical.days), (["C"], 3))

    def test_open_loop_is_reported_but_a_finished_one_is_not(self):
        edges = [("A", "B"), ("B", "A"), ("C", "A")]
        looped = plan({"A": 1, "B": 1, "C": 1}, edges)
        self.assertEqual(looped.critical_path().loop, ["A", "B", "A"])
        self.assertIsNone(looped.critical_path().days)
        self.assertIn("A ← B ← A", api._critical_path_text(looped))
        self.assertEqual(plan({"A": 1, "B": (1, "done"), "C": 1}, edges).critical_path().chain, ["C", "A"])

    def test_empty_and_finished_backlogs(self):
        for graph in (plan({}), plan({"A": (1, "done")})):
            self.assertIn("no unfinished work", api._critical_path_text(graph))

    def test_matches_brute_force_on_random_graphs(self):
        rng = random.Random(7)
        for _ in range(200):
            names = [f"N{i}" for i in range(rng.randint(1, 8))]
            tasks = {name: rng.randint(1, 9) for name in names}
            edges = [(names[j], names[i]) for i in range(len(names)) for j in range(i + 1, len(names))
                     if rng.random() < 0.4]
            graph = plan(tasks, edges)

            def heaviest(task):
                return tasks[task] + max((heaviest(b) for b in graph.blockers[task]), default=0)

            critical = graph.critical_path()
            self.assertEqual(critical.days, max(heaviest(name) for name in names))
            self.assertEqual(sum(tasks[name] for name in critical.chain), critical.days)
            self.assertTrue(all(pair in edges for pair in zip(critical.chain, critical.chain[1:])))

    def test_dense_backlog_with_too_many_paths_to_list(self):
        graph = plan(*layered(100, 5))  # 5**100 paths, and chains far past the old 20-hop cap
        self.assertEqual(graph.critical_path().days, 100)
        self.assertEqual(len(graph.open_dependents("L000-0")), 99 * 5)
        self.assertEqual(max(graph.open_dependents("L000-0").values()), 99)

    def test_very_long_chain_does_not_hit_the_recursion_limit(self):
        chains = LongestChains({f"{i:05}": [f"{i - 1:05}"] if i else [] for i in range(5000)})
        self.assertEqual(len(chains.chain("04999")), 5000)


class TraversalTests(unittest.TestCase):
    def test_reachable_uses_fewest_hops_and_survives_loops(self):
        self.assertEqual(reachable({"A": ["B", "C"], "B": ["C"], "C": ["A"]}, "A"), {"B": 1, "C": 1})

    def test_loop_elsewhere_does_not_affect_a_chain(self):
        chains = LongestChains({"A": ["B"], "B": [], "X": ["Y"], "Y": ["X"], "Z": ["X"]})
        self.assertEqual(chains.chain("A"), ["A", "B"])
        self.assertEqual(chains.chain("Z"), [])
        self.assertEqual(chains.loop, ["X", "Y", "X"])


class EstimateTests(unittest.TestCase):
    def setUp(self):
        self.graph = FakeGraph([["T1", "Auth", "todo", [], None], ["T2", "API", "todo", [], 2]], [["T2", "T1", False]])
        patcher = patch.object(api, "tenant_graph", return_value=self.graph)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.provenance = api._discord_provenance(DISCORD, GUILD, "text")

    def test_unusable_estimates_are_rejected(self):
        for value in (None, True, "3", 0, -1, math.nan, math.inf, task_graph.MAX_DURATION_DAYS + 1):
            with self.assertRaises(ValueError, msg=repr(value)):
                parse_duration(value)
        self.assertEqual(parse_duration(0.5), 0.5)
        self.assertIsNone(plan({"A": "soon"}).tasks["A"].duration_days)

    def test_direct_command_saves_an_audited_estimate(self):
        answer = api._direct_task_command_answer("estimate T1 at 2.5 days", GUILD, DISCORD)
        self.assertEqual(answer, "- Estimated **T1** at **2.5 working days** left")
        query, params = self.graph.writes()[0]
        self.assertIn("SET t.duration_days = $duration_days", query)
        self.assertIn("MERGE (event:TaskChange", query)
        self.assertEqual((params["duration_days"], params["event_action"]), (2.5, "set_duration"))

    def test_zero_days_is_explained_and_not_saved(self):
        self.assertIn("more than 0", api._direct_task_command_answer("estimate T1 0 days", GUILD, DISCORD))
        self.assertEqual(self.graph.writes(), [])

    def test_bad_estimate_stops_a_create_before_anything_is_saved(self):
        with self.assertRaises(ValueError):
            api._apply_change(GUILD, api.TaskChange(action="create", title="Docs", duration_days=-1),
                              "Sumit", self.provenance)
        self.assertEqual(self.graph.writes(), [])

    def test_dependency_that_would_make_a_loop_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "would be a loop"):
            api._apply_change(GUILD, api.TaskChange(action="block", task_id="T1", blocked_by="T2"),
                              "Sumit", self.provenance)
        self.assertEqual(self.graph.writes(), [])


class AnswerTests(unittest.TestCase):
    def setUp(self):
        self.graph = FakeGraph(
            [["T1", "Auth", "in_progress", ["Priya"], 1], ["T2", "API", "todo", ["Sam"], 2]], [["T2", "T1", False]])
        patcher = patch.object(api, "tenant_graph", return_value=self.graph)
        patcher.start()
        self.addCleanup(patcher.stop)

    def assert_shows_what_ran(self, answer):
        _, shown = api._extract_sources_and_cypher(answer)
        for query in (task_graph.TASKS_QUERY, task_graph.DEPENDENCIES_QUERY):
            self.assertIn(query, shown)
            self.assertIn(query, [executed for executed, _ in self.graph.queries])

    def test_critical_path_command(self):
        for question in ("critical path", "What's the critical path?", "show me our critical path"):
            answer = api._critical_path_answer(question, GUILD)
            self.assertIn("3 working days of estimated work left", answer)
            self.assertIn("T2 API (todo, 2 working days left) [Sam] ← T1 Auth (in_progress, 1 working day left) [Priya]",
                          answer)
            self.assertIn("not a calendar date", answer)
            self.assert_shows_what_ran(answer)
        self.assertIsNone(api._critical_path_answer("why is T2 on the critical path?", GUILD))

    def test_impact_lists_possible_delays_without_promising_them(self):
        answer = api._impact_answer("impact T1", GUILD)
        self.assertIn("could delay 1 open task(s), affecting **Sam**", answer)
        self.assertIn("**T2: API** (Sam), directly", answer)
        self.assert_shows_what_ran(answer)

    def test_new_commands_are_routed_without_gemini(self):
        with patch.dict(os.environ, {"INVESTIGATION_API_KEY": "test-key"}), \
             patch.object(api, "_ask_gemini", side_effect=AssertionError("should not reach Gemini")):
            client = TestClient(api.app, headers={"Authorization": "Bearer test-key"})
            for question, expected in (("critical path", "3 working days"),
                                       ("estimate T1 2 days", "Estimated **T1** at **2 working days** left")):
                response = client.post("/investigate", json={"question": question, "discord": DISCORD})
                self.assertIn(expected, response.json()["answer"])

    def test_read_only_requests_cannot_save_estimates(self):
        with patch.dict(os.environ, {"INVESTIGATION_API_KEY": "test-key"}), \
             patch.object(api, "_gemini_client", return_value=None):
            client = TestClient(api.app, headers={"Authorization": "Bearer test-key"})
            client.post("/investigate", json={"question": "estimate T1 2 days", "discord": DISCORD, "read_only": True})
        self.assertEqual(self.graph.writes(), [])

    def test_report_for_a_large_backlog_stays_bounded(self):
        tasks, edges = layered(60, 5)
        self.graph.tasks = [[task_id, "Work", "todo", [], days] for task_id, days in tasks.items()]
        self.graph.dependencies = [[task, blocker, False] for task, blocker in edges]
        report = api._dependency_report(GUILD)
        self.assertIn("more not shown", report)
        self.assertIn("Critical path (60 working days", report)
        self.assertLess(len(report) / len(tasks), 2500)


if __name__ == "__main__":
    unittest.main()
