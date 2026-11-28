"""Dependency analysis over a server's tasks, without listing every path between them.

The number of paths can grow exponentially with the size of a backlog, so FalkorDB returns plain
task and BLOCKED_BY rows and the traversals here visit each task and dependency at most once:
breadth-first search for what a task affects, topological order for longest chains.
"""
from __future__ import annotations

import math
import re
from collections import deque
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from knowledge import search_terms

MAX_DURATION_DAYS = 3650

TASKS_QUERY = """
MATCH (t:Task)
OPTIONAL MATCH (d:Developer)-[:ASSIGNED_TO]->(t)
WITH t, collect(DISTINCT d.name) AS owners
RETURN t.id, t.title, coalesce(t.status, 'todo'), owners, t.duration_days
ORDER BY t.id
""".strip()

DEPENDENCIES_QUERY = """
MATCH (t:Task)-[r:BLOCKED_BY]->(b:Task)
RETURN t.id, b.id, coalesce(r.inferred, false)
ORDER BY t.id, b.id
""".strip()


def parse_duration(value: Any) -> float:
    """Working days left on a task, or ValueError if that isn't a usable estimate."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("an estimate must be a number of working days")
    if not math.isfinite(value) or not 0 < value <= MAX_DURATION_DAYS:
        raise ValueError(f"an estimate must be more than 0 and at most {MAX_DURATION_DAYS} working days")
    return float(value)


def reachable(edges: Mapping[str, Iterable[str]], start: str) -> dict[str, int]:
    """Everything reachable from `start` (excluding itself), with the fewest hops to each."""
    hops = {start: 0}
    queue = deque([start])
    while queue:
        current = queue.popleft()
        for neighbour in edges.get(current, ()):
            if neighbour not in hops:
                hops[neighbour] = hops[current] + 1
                queue.append(neighbour)
    del hops[start]
    return hops


class LongestChains:
    """The heaviest blocker chain behind every task; each task weighs 1 unless `weights` is given.

    Tasks in a dependency loop, or waiting on one, have no longest chain and are left out of
    `totals`. `loop` is one such loop (first ID repeated at the end), or empty. Ties go to the
    lowest IDs.
    """

    def __init__(self, blockers: Mapping[str, Iterable[str]], weights: Mapping[str, float] | None = None):
        self.totals: dict[str, float] = {}
        self._next: dict[str, str | None] = {}
        dependents: dict[str, list[str]] = {}
        pending = {}
        for task_id, task_blockers in blockers.items():
            unique = set(task_blockers)
            pending[task_id] = len(unique)
            for blocker in unique:
                dependents.setdefault(blocker, []).append(task_id)
        ready = deque(task_id for task_id, count in pending.items() if not count)
        while ready:
            task_id = ready.popleft()
            best = min(blockers[task_id], key=lambda b: (-self.totals[b], b), default=None)
            self._next[task_id] = best
            self.totals[task_id] = (weights[task_id] if weights else 1) + (self.totals[best] if best else 0)
            for dependent in dependents.get(task_id, ()):
                pending[dependent] -= 1
                if not pending[dependent]:
                    ready.append(dependent)
        self.loop = self._find_loop(blockers)

    def _find_loop(self, blockers: Mapping[str, Iterable[str]]) -> list[str]:
        # Every unordered task has an unordered blocker, so following them must come back around
        current = min((t for t in blockers if t not in self.totals), default=None)
        position: dict[str, int] = {}
        walk: list[str] = []
        while current is not None and current not in position:
            position[current] = len(walk)
            walk.append(current)
            current = min(b for b in blockers[current] if b not in self.totals)
        return walk[position[current]:] + [current] if current is not None else []

    def chain(self, task_id: str) -> list[str]:
        """`task_id` followed by its chain of blockers; empty if a loop makes that undefined."""
        path: list[str] = []
        current = task_id if task_id in self.totals else None
        while current is not None:
            path.append(current)
            current = self._next[current]
        return path


@dataclass
class Task:
    id: str
    title: str
    status: str
    owners: list[str]
    duration_days: float | None  # estimated working days left

    @property
    def is_open(self) -> bool:
        return self.status != "done"


@dataclass
class CriticalPath:
    chain: list[str]  # last task first, each followed by the task it waits on
    days: float | None  # None unless every open task has an estimate
    unestimated: list[str]
    loop: list[str]  # when set, unfinished tasks depend on each other and there is no path


class TaskGraph:
    def __init__(self, task_rows: Iterable, dependency_rows: Iterable):
        self.tasks: dict[str, Task] = {}
        for task_id, title, status, owners, duration in task_rows:
            try:
                days = parse_duration(duration)
            except ValueError:
                days = None  # missing or unusable: never counted as zero days
            self.tasks[task_id] = Task(task_id, title or "", status, owners, days)
        self.blockers: dict[str, list[str]] = {task_id: [] for task_id in self.tasks}
        self.dependents: dict[str, list[str]] = {task_id: [] for task_id in self.tasks}
        self.inferred: set[tuple[str, str]] = set()
        for task_id, blocker, inferred in dependency_rows:
            # The two queries aren't one snapshot, so a task may have appeared or gone in between
            if task_id not in self.tasks or blocker not in self.tasks:
                continue
            if blocker not in self.blockers[task_id]:
                self.blockers[task_id].append(blocker)
                self.dependents[blocker].append(task_id)
            if inferred:
                self.inferred.add((task_id, blocker))

    @classmethod
    def load(cls, graph: Any) -> TaskGraph:
        return cls(graph.ro_query(TASKS_QUERY).result_set, graph.ro_query(DEPENDENCIES_QUERY).result_set)

    def open_dependents(self, task_id: str) -> dict[str, int]:
        """Unfinished tasks that depend on this one, directly or not, with the hops to each."""
        return {t: hops for t, hops in reachable(self.dependents, task_id).items() if self.tasks[t].is_open}

    def _mention_scores(self, text: str) -> dict[str, int]:
        """How strongly `text` refers to each task: by ID, then title, owner, and shared words."""
        tokens = set(re.findall(r"[\w-]+", text.casefold()))
        words = " ".join(re.findall(r"\w+", text.casefold()))
        terms = set(search_terms(text))
        padded = f" {words} "
        scores = {}
        for task_id, task in self.tasks.items():
            title = " ".join(re.findall(r"\w+", task.title.casefold()))
            owners = (" ".join(re.findall(r"\w+", owner.casefold())) for owner in task.owners)
            score = (1000 * (task_id.casefold() in tokens) + 300 * bool(title and f" {title} " in padded)
                     + 100 * any(owner and f" {owner} " in padded for owner in owners)
                     + 20 * len(terms & set(search_terms(task.title))))
            if score:
                scores[task_id] = score
        return scores

    def relevant(self, text: str, limit: int, background: str = "") -> list[str]:
        """Up to `limit` task IDs, in graph order: what `text` refers to, what those tasks touch, then
        what `background` refers to and the work that matters most now."""
        if len(self.tasks) <= limit:
            return list(self.tasks)
        mentioned = self._mention_scores(text)
        scores = {task_id: 100 * score for task_id, score in mentioned.items()}
        for task_id in sorted(mentioned, key=lambda t: (-mentioned[t], t))[:10]:
            for neighbour in self.blockers[task_id] + self.dependents[task_id]:
                scores[neighbour] = scores.get(neighbour, 0) + 1500
        for task_id, score in (self._mention_scores(background) if background else {}).items():
            scores[task_id] = scores.get(task_id, 0) + score
        for task_id in self.critical_path().chain:
            scores[task_id] = scores.get(task_id, 0) + 10
        for task_id, task in self.tasks.items():
            scores[task_id] = scores.get(task_id, 0) + {"in_progress": 3, "done": 0}.get(task.status, 1)
        chosen = set(sorted(self.tasks, key=lambda t: (-scores[t], t))[:limit])
        return [task_id for task_id in self.tasks if task_id in chosen]

    def critical_path(self) -> CriticalPath:
        """The longest chain of unfinished work: by days if every open task is estimated, else by task count."""
        open_tasks = {task_id: task for task_id, task in self.tasks.items() if task.is_open}
        blockers = {task_id: [b for b in self.blockers[task_id] if b in open_tasks] for task_id in open_tasks}
        unestimated = [task_id for task_id, task in open_tasks.items() if task.duration_days is None]
        weights = None if unestimated else {task_id: task.duration_days for task_id, task in open_tasks.items()}
        chains = LongestChains(blockers, weights)
        if chains.loop or not open_tasks:
            return CriticalPath([], None, unestimated, chains.loop)
        end = min(chains.totals, key=lambda t: (-chains.totals[t], t))
        return CriticalPath(chains.chain(end), None if unestimated else chains.totals[end], unestimated, [])
