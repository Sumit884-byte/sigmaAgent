"""Task changes suggested by the language model, held until the person who wrote the message confirms.

A proposal stores exactly what will be applied: task references are resolved to IDs when it is made,
and the tasks it touches are recorded so a confirmation can't overwrite newer work. It is claimed in
one write query, so repeated clicks and redelivered requests apply it at most once.
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from pydantic import BaseModel

from task_graph import TaskGraph, parse_duration, reachable

COMMAND, EXTRACTED = "command", "extracted"
LIFETIME_SECONDS = {COMMAND: 15 * 60, EXTRACTED: 24 * 60 * 60}
# Finished proposals are kept briefly so late clicks get a useful answer; TaskChange is the lasting audit trail
RETENTION_SECONDS = 24 * 60 * 60
MAX_CHANGES = 25
MAX_TITLE_LENGTH = 200
NEW_TASK = "new:"  # "new:0" is the first task this proposal creates; it gets its real ID when applied
STATUSES = {"todo", "in_progress", "done"}
SELF_REFERENCES = {"me", "myself", "i", "i'll", "im", "i'm"}


class TaskChange(BaseModel):
    # create | assign | unassign | block | unblock | set_status | set_duration | rename | delete
    # | join_team | leave_team | link_github
    action: str
    task_id: str | None = None  # existing task ID; leave empty for create
    title: str | None = None  # for create / rename
    developer: str | None = None  # for create / assign
    blocked_by: str | None = None  # ID of the blocking task, for create / block / unblock
    status: str | None = None  # todo | in_progress | done, for set_status
    duration_days: float | None = None  # working days of work left, for create / set_duration
    inferred: bool | None = None  # block only: dependency guessed from the kind of work, not stated
    team: str | None = None  # for join_team / leave_team
    github_login: str | None = None  # for link_github


@dataclass
class Prepared:
    changes: list[TaskChange] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)  # what each change will do
    skipped: list[str] = field(default_factory=list)  # why anything was left out
    snapshot: dict[str, list] = field(default_factory=dict)


def _key(text: str | None) -> str:
    return " ".join((text or "").split()).casefold()


def task_state(plan: TaskGraph, task_id: str) -> list | None:
    """Everything a confirmation relies on about a task, in a form that survives JSON."""
    task = plan.tasks.get(task_id)
    if task is None:
        return None
    return [task.title, task.status, sorted(task.owners), task.duration_days, sorted(plan.blockers[task_id])]


class _Preparer:
    """Checks changes in order against a copy of the graph, so later ones can build on earlier ones."""

    def __init__(self, plan: TaskGraph, author: str, resolve: Callable[..., str | None], next_id: str):
        self.plan, self.author, self.resolve = plan, author, resolve
        self.first_new = int(next_id[1:])
        self.titles = {task_id: task.title for task_id, task in plan.tasks.items()}
        self.status = {task_id: task.status for task_id, task in plan.tasks.items()}
        self.owners = {task_id: list(task.owners) for task_id, task in plan.tasks.items()}
        self.days = {task_id: task.duration_days for task_id, task in plan.tasks.items()}
        self.blockers = {task_id: list(blockers) for task_id, blockers in plan.blockers.items()}
        self.new: list[str] = []
        self.touched: set[str] = set()
        self.out = Prepared()

    def label(self, ref: str) -> str:
        return f"new task **{self.titles[ref]}**" if ref.startswith(NEW_TASK) else f"**{ref}: {self.titles[ref]}**"

    def task(self, ref: str | None, *, exact: bool = False) -> str:
        # The model may call a task it is creating by its title, or by the ID it expects it to get
        for position, title in enumerate(self.new):
            if _key(ref) in (_key(title), f"t{self.first_new + position}"):
                return f"{NEW_TASK}{position}"
        task_id = self.resolve(ref, exact=exact) if ref else None
        if not task_id or task_id not in self.titles:
            raise ValueError(f"I couldn't find a task matching **{ref or '(none given)'}**")
        self.touched.add(task_id)
        return task_id

    def person(self, name: str | None) -> str:
        name = " ".join((name or "").split())
        if not name:
            raise ValueError("no person was given")
        if name.casefold() not in SELF_REFERENCES:
            return name
        if not self.author or self.author == "someone":
            raise ValueError("I can't tell who 'me' is without a Discord author")
        return self.author

    def title(self, title: str | None) -> str:
        title = " ".join((title or "").split())
        if not title:
            raise ValueError("no task title was given")
        if len(title) > MAX_TITLE_LENGTH:
            raise ValueError(f"task titles can be at most {MAX_TITLE_LENGTH} characters")
        return title

    def add(self, line: str, **fields: Any) -> None:
        if len(self.out.changes) >= MAX_CHANGES:
            raise ValueError(f"one proposal can hold at most {MAX_CHANGES} changes")
        self.out.changes.append(TaskChange(**fields))
        self.out.lines.append(line)

    def attempt(self, change: TaskChange) -> None:
        try:
            handler = getattr(self, f"do_{change.action}", None)
            if handler is None:
                raise ValueError(f"I don't support the change **{change.action}**")
            handler(change)
        except ValueError as exc:
            self.out.skipped.append(str(exc))

    def do_create(self, change: TaskChange) -> None:
        title = self.title(change.title)
        duplicate = next((t for t, existing in self.titles.items()
                          if _key(existing) == _key(title) and self.status[t] != "done"), None)
        if duplicate:
            raise ValueError(f"{self.label(duplicate)} already exists")
        if change.duration_days is not None:
            parse_duration(change.duration_days)
        self.add(f"Create task **{title}**", action="create", title=title)
        ref = f"{NEW_TASK}{len(self.new)}"
        self.new.append(title)
        self.titles[ref], self.status[ref], self.owners[ref] = title, "todo", []
        self.days[ref], self.blockers[ref] = None, []
        # Separate steps, so each one is shown, checked and audited on its own
        if change.developer:
            self.attempt(TaskChange(action="assign", task_id=title, developer=change.developer))
        if change.blocked_by:
            self.attempt(TaskChange(action="block", task_id=title, blocked_by=change.blocked_by))
        if change.duration_days is not None:
            self.attempt(TaskChange(action="set_duration", task_id=title, duration_days=change.duration_days))

    def do_assign(self, change: TaskChange) -> None:
        ref, person = self.task(change.task_id), self.person(change.developer)
        if [_key(owner) for owner in self.owners[ref]] == [_key(person)]:
            raise ValueError(f"{self.label(ref)} is already assigned to **{person}**")
        replaced = f" (replacing {', '.join(self.owners[ref])})" if self.owners[ref] else ""
        self.add(f"Assign {self.label(ref)} to **{person}**{replaced}", action="assign", task_id=ref, developer=person)
        self.owners[ref] = [person]

    def do_unassign(self, change: TaskChange) -> None:
        ref = self.task(change.task_id)
        if not self.owners[ref]:
            raise ValueError(f"{self.label(ref)} is already unassigned")
        self.add(f"Unassign {self.label(ref)} (currently {', '.join(self.owners[ref])})",
                 action="unassign", task_id=ref)
        self.owners[ref] = []

    def do_block(self, change: TaskChange) -> None:
        ref, blocker = self.task(change.task_id), self.task(change.blocked_by)
        if ref == blocker:
            raise ValueError(f"{self.label(ref)} can't depend on itself")
        confirms_inferred = (ref, blocker) in self.plan.inferred and not change.inferred
        if blocker in self.blockers[ref] and not confirms_inferred:
            raise ValueError(f"{self.label(ref)} already depends on {self.label(blocker)}")
        if ref in reachable(self.blockers, blocker):
            raise ValueError(f"{self.label(blocker)} already depends on {self.label(ref)}, so that would be a loop")
        self.add(f"Make {self.label(ref)} depend on {self.label(blocker)}" + (" (inferred)" if change.inferred else ""),
                 action="block", task_id=ref, blocked_by=blocker, inferred=change.inferred)
        if blocker not in self.blockers[ref]:
            self.blockers[ref].append(blocker)

    def do_unblock(self, change: TaskChange) -> None:
        ref = self.task(change.task_id)
        blocker = self.task(change.blocked_by) if change.blocked_by else None
        if blocker and blocker not in self.blockers[ref]:
            raise ValueError(f"{self.label(ref)} doesn't depend on {self.label(blocker)}")
        if not self.blockers[ref]:
            raise ValueError(f"{self.label(ref)} doesn't depend on anything")
        removed = [blocker] if blocker else list(self.blockers[ref])
        self.add(f"Stop {self.label(ref)} depending on {', '.join(self.label(b) for b in removed)}",
                 action="unblock", task_id=ref, blocked_by=blocker)
        self.blockers[ref] = [b for b in self.blockers[ref] if b not in removed]

    def do_set_status(self, change: TaskChange) -> None:
        ref, status = self.task(change.task_id), _key(change.status).replace(" ", "_")
        if status not in STATUSES:
            raise ValueError(f"**{change.status}** isn't a status I know")
        if self.status[ref] == status:
            raise ValueError(f"{self.label(ref)} is already {status.replace('_', ' ')}")
        self.add(f"Mark {self.label(ref)} as **{status.replace('_', ' ')}**",
                 action="set_status", task_id=ref, status=status)
        self.status[ref] = status

    def do_set_duration(self, change: TaskChange) -> None:
        ref, days = self.task(change.task_id), parse_duration(change.duration_days)
        if self.days[ref] == days:
            raise ValueError(f"{self.label(ref)} already has that estimate")
        self.add(f"Estimate {self.label(ref)} at **{days:g} working day{'' if days == 1 else 's'}** left",
                 action="set_duration", task_id=ref, duration_days=days)
        self.days[ref] = days

    def do_rename(self, change: TaskChange) -> None:
        ref, title = self.task(change.task_id), self.title(change.title)
        if self.titles[ref] == title:
            raise ValueError(f"{self.label(ref)} already has that name")
        self.add(f"Rename {self.label(ref)} to **{title}**", action="rename", task_id=ref, title=title)
        if ref.startswith(NEW_TASK):
            self.new[int(ref[len(NEW_TASK):])] = title
        self.titles[ref] = title

    def do_delete(self, change: TaskChange) -> None:
        ref = self.task(change.task_id, exact=True)
        if ref.startswith(NEW_TASK):
            raise ValueError(f"{self.label(ref)} doesn't exist yet, so it can't be deleted")
        self.add(f"⚠️ **Permanently delete** {self.label(ref)}", action="delete", task_id=ref)
        for state in (self.titles, self.status, self.owners, self.days, self.blockers):
            state.pop(ref)
        for blockers in self.blockers.values():
            if ref in blockers:
                blockers.remove(ref)

    def _team(self, change: TaskChange, verb: str) -> None:
        person, team = self.person(change.developer), " ".join((change.team or "").split())
        if not team:
            raise ValueError("no team was given")
        self.add(f"Record that **{person}** {verb} the **{team}** team",
                 action=change.action, developer=person, team=team)

    def do_join_team(self, change: TaskChange) -> None:
        self._team(change, "joined")

    def do_leave_team(self, change: TaskChange) -> None:
        self._team(change, "left")

    def do_link_github(self, change: TaskChange) -> None:
        person, login = self.person(change.developer), (change.github_login or "").strip().lstrip("@")
        if not login:
            raise ValueError("no GitHub username was given")
        self.add(f"Link GitHub **@{login}** to **{person}**",
                 action="link_github", developer=person, github_login=login)


def prepare(plan: TaskGraph, changes: list[TaskChange], *, author: str,
            resolve: Callable[..., str | None], next_id: str) -> Prepared:
    """Turn the model's changes into the exact ones to show and apply, leaving out any that can't work."""
    preparer = _Preparer(plan, author, resolve, next_id)
    for change in changes:
        preparer.attempt(change)
    preparer.out.snapshot = {task_id: task_state(plan, task_id) for task_id in sorted(preparer.touched)}
    return preparer.out


def stale_reason(changes: list[TaskChange], snapshot: dict[str, list], plan: TaskGraph) -> str | None:
    """Why these changes no longer match the graph they were proposed against, if they don't."""
    changed = [task_id for task_id, before in snapshot.items() if task_state(plan, task_id) != before]
    if changed:
        return f"{', '.join(f'**{task_id}**' for task_id in changed)} changed after this was proposed"
    open_titles = {_key(task.title): task_id for task_id, task in plan.tasks.items() if task.is_open}
    for change in changes:
        if change.action == "create" and _key(change.title) in open_titles:
            return f"**{open_titles[_key(change.title)]}: {change.title}** was created after this was proposed"
    return None


def with_created_ids(change: TaskChange, created: dict[str, str]) -> TaskChange:
    """Replace "new:0" style references with the IDs those tasks were given."""
    update = {}
    for name in ("task_id", "blocked_by"):
        ref = getattr(change, name)
        if ref and ref.startswith(NEW_TASK):
            if ref not in created:
                raise ValueError("the new task it needs wasn't created")
            update[name] = created[ref]
    return change.model_copy(update=update)


# --- Storage ---------------------------------------------------------------------------------------

@dataclass
class Proposal:
    id: str
    status: str  # pending | applying | applied | partial | failed | stale | cancelled | withdrawn
    actor_id: str
    actor_name: str
    expires_at: float
    summary: str
    changes: list[TaskChange]
    snapshot: dict[str, list]
    provenance: dict[str, Any]
    result: str

    def is_expired(self, now: float) -> bool:
        return self.status == "pending" and self.expires_at <= now


RETURN_FIELDS = ("RETURN p.id, p.status, p.actor_id, p.actor_name, p.expires_at, p.summary, p.changes, "
                 "p.snapshot, p.provenance, p.result")

LOAD_QUERY = f"MATCH (p:ChangeProposal {{id: $id, guild_id: $g}}) {RETURN_FIELDS}"

SAVE_QUERY = f"""
MERGE (p:ChangeProposal {{id: $id}})
ON CREATE SET p.guild_id = $g, p.kind = $kind, p.status = 'pending', p.message_id = $message_id,
    p.content = $content, p.actor_id = $actor_id, p.actor_name = $actor_name,
    p.created_at = $now, p.expires_at = $expires_at, p.summary = $summary, p.changes = $changes,
    p.snapshot = $snapshot, p.provenance = $provenance, p.result = ''
{RETURN_FIELDS}
""".strip()

# The message may be edited or deleted while the model reads it, so check it in the same write
SAVE_EXTRACTED_QUERY = f"""
MATCH (m:DiscordMessage {{id: $message_id}})
WHERE m.content = $content AND coalesce(m.is_deleted, false) = false
{SAVE_QUERY}
""".strip()

# FalkorDB runs one write query at a time per graph, so only one caller can move a proposal out of pending
CLAIM_QUERY = f"""
MATCH (p:ChangeProposal {{id: $id, guild_id: $g}})
WHERE p.status = 'pending' AND p.actor_id = $actor_id AND p.expires_at > $now
SET p.status = $status, p.decided_at = $now
{RETURN_FIELDS}
""".strip()

FINISH_QUERY = """
MATCH (p:ChangeProposal {id: $id, guild_id: $g})
WHERE p.status = 'applying'
SET p.status = $status, p.result = $result
""".strip()

WITHDRAW_EDITED_QUERY = """
MATCH (p:ChangeProposal {message_id: $message_id})
WHERE p.status = 'pending' AND p.content <> $content
SET p.status = 'withdrawn'
""".strip()

FORGET_MESSAGE_QUERY = "MATCH (p:ChangeProposal {message_id: $message_id}) DELETE p"

PRUNE_QUERY = """
MATCH (p:ChangeProposal)
WHERE p.expires_at < $cutoff
WITH collect(p) AS xs FOREACH (x IN xs | DELETE x) RETURN size(xs)
""".strip()


def proposal_id(guild_id: str, kind: str, provenance: dict[str, Any]) -> str:
    """One proposal per version of a message, so a redelivered message can't create a second one."""
    seed = json.dumps([str(guild_id), kind, provenance["message_id"], provenance["content"]])
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:32]


def _proposal(rows: list) -> Proposal | None:
    if not rows:
        return None
    (pid, status, actor_id, actor_name, expires_at, summary, changes, snapshot, provenance, result) = rows[0]
    return Proposal(pid, status, actor_id, actor_name, expires_at, summary,
                    [TaskChange(**change) for change in json.loads(changes)],
                    json.loads(snapshot), json.loads(provenance), result or "")


def load(graph: Any, guild_id: str, pid: str) -> Proposal | None:
    return _proposal(graph.ro_query(LOAD_QUERY, {"id": pid, "g": str(guild_id)}).result_set)


def save(graph: Any, guild_id: str, kind: str, prepared: Prepared, summary: str,
         provenance: dict[str, Any], *, now: float | None = None) -> Proposal | None:
    """Store a pending proposal; None if its source message was edited or deleted in the meantime."""
    now = time.time() if now is None else now
    prune(graph, now=now)
    return _proposal(graph.query(SAVE_EXTRACTED_QUERY if kind == EXTRACTED else SAVE_QUERY, {
        "id": proposal_id(guild_id, kind, provenance), "g": str(guild_id), "kind": kind,
        "message_id": provenance["message_id"], "content": provenance["content"],
        "actor_id": provenance["actor_id"], "actor_name": provenance["actor_name"],
        "now": now, "expires_at": now + LIFETIME_SECONDS[kind], "summary": summary,
        "changes": json.dumps([change.model_dump(exclude_none=True) for change in prepared.changes]),
        "snapshot": json.dumps(prepared.snapshot), "provenance": json.dumps(provenance),
    }).result_set)


def claim(graph: Any, guild_id: str, pid: str, actor_id: str, status: str, *,
          now: float | None = None) -> Proposal | None:
    """Move a pending proposal to `status`; None unless this call is the one that did it."""
    return _proposal(graph.query(CLAIM_QUERY, {
        "id": pid, "g": str(guild_id), "actor_id": str(actor_id), "status": status,
        "now": time.time() if now is None else now,
    }).result_set)


def finish(graph: Any, guild_id: str, pid: str, status: str, result: str = "") -> None:
    graph.query(FINISH_QUERY, {"id": pid, "g": str(guild_id), "status": status, "result": result})


def withdraw_edited(graph: Any, message_id: str, content: str) -> None:
    """An edited message may no longer say what was proposed. Edits that keep the text don't count."""
    graph.query(WITHDRAW_EDITED_QUERY, {"message_id": str(message_id), "content": content})


def forget_message(graph: Any, message_id: str) -> None:
    """Proposals quote their message, so they go when it is deleted."""
    graph.query(FORGET_MESSAGE_QUERY, {"message_id": str(message_id)})


def prune(graph: Any, *, now: float | None = None) -> int:
    cutoff = (time.time() if now is None else now) - RETENTION_SECONDS
    rows = graph.query(PRUNE_QUERY, {"cutoff": cutoff}).result_set
    return rows[0][0] if rows else 0
