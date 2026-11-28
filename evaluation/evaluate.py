"""Measure extraction and expertise against labels written by people. See evaluation/README.md.

    python evaluation/evaluate.py extraction labels.jsonl --live --save predictions.jsonl
    python evaluation/evaluate.py extraction labels.jsonl --predictions predictions.jsonl
    python evaluation/evaluate.py expertise experts.jsonl --guild 123456789012345678
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.append(str(ROOT / "context retrieval"))

import knowledge  # noqa: E402
from evidence import extract_evidence  # noqa: E402
from extraction import EXTRACTABLE_ACTIONS  # noqa: E402
from models import DiscordMessage  # noqa: E402
from proposals import SELF_REFERENCES  # noqa: E402
from task_graph import TaskGraph  # noqa: E402

# The fields that must match for a predicted change to count as correct
FIELDS = {
    "create": ("title", "developer"), "assign": ("task_id", "developer"), "block": ("task_id", "blocked_by"),
    "unblock": ("task_id", "blocked_by"), "set_status": ("task_id", "status"),
    "set_duration": ("task_id", "duration_days"),
}

COMMIT_BASELINE_QUERY = """
MATCH (u:GitHubUser)-[:AUTHORED]->(c:Commit)
WHERE NOT coalesce(c.is_merge, false) AND NOT u.login ENDS WITH '[bot]' AND NOT toLower(u.login) IN $bots
OPTIONAL MATCH (u)-[:SAME_AS]->(d:Developer)
WITH coalesce(d.name, '@' + u.login) AS person, count(DISTINCT c) AS commits
RETURN person ORDER BY commits DESC, person LIMIT 3
""".strip()


def read_jsonl(path: str | Path) -> list[dict]:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def normalize(change: dict, author: str) -> tuple:
    action = change["action"]
    if action not in FIELDS:
        raise ValueError(f"unknown action {action!r}; use one of {', '.join(sorted(FIELDS))}")
    values = []
    for name in FIELDS[action]:
        value = change.get(name)
        if name == "duration_days":
            values.append(None if value is None else float(value))
            continue
        value = " ".join(str(value or "").split()).casefold()
        values.append(author.casefold() if name == "developer" and value in SELF_REFERENCES else value)
    return (action, *values)


def scores(tp: int, fp: int, fn: int) -> dict:
    """Precision, recall and F1. None means there was nothing to measure, which isn't the same as 0."""
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else None
    return {"tp": tp, "fp": fp, "fn": fn, "precision": precision, "recall": recall, "f1": f1}


def regex_finds_blocker(message: str) -> bool:
    found = extract_evidence(DiscordMessage(id="1", channel_id="1", author_name="x", content=message))
    return any(item.kind == "blocker_candidate" for item in found)


def detection(expected: list[bool], predicted: list[bool]) -> dict:
    pairs = list(zip(expected, predicted, strict=True))
    return scores(sum(e and p for e, p in pairs), sum(p and not e for e, p in pairs),
                  sum(e and not p for e, p in pairs))


def evaluate_extraction(records: list[dict], predictions: dict[str, list[dict]] | None) -> dict:
    """Score the rules, and the model if given, on the same messages. Every message needs a prediction."""
    ids = [record["id"] for record in records]
    if len(set(ids)) != len(ids):
        raise ValueError("record IDs must be unique")
    expected = {r["id"]: {normalize(c, r["author"]) for c in r["expected"]} for r in records}
    has_blocker = [any(c[0] == "block" for c in expected[i]) for i in ids]
    report = {
        "messages": len(records),
        "messages_without_updates": sum(not changes for changes in expected.values()),
        # The rules only flag blockers, so finding one at all is the only fair comparison
        "blocker_detection": {"rules": detection(has_blocker, [regex_finds_blocker(r["message"]) for r in records])},
    }
    if predictions is None:
        return report
    missing = [i for i in ids if i not in predictions]
    if missing:
        raise ValueError(f"no prediction for {', '.join(missing[:5])}"
                         + (f" and {len(missing) - 5} more" if len(missing) > 5 else ""))
    predicted = {r["id"]: {normalize(c, r["author"]) for c in predictions[r["id"]]} for r in records}
    report["blocker_detection"]["llm"] = detection(
        has_blocker, [any(c[0] == "block" for c in predicted[i]) for i in ids])
    per_action, totals = {}, [0, 0, 0]
    for action in sorted(EXTRACTABLE_ACTIONS):
        counts = [0, 0, 0]
        for i in ids:
            want = {c for c in expected[i] if c[0] == action}
            got = {c for c in predicted[i] if c[0] == action}
            for position, size in enumerate((len(want & got), len(got - want), len(want - got))):
                counts[position] += size
                totals[position] += size
        per_action[action] = scores(*counts)
    negatives = [i for i in ids if not expected[i]]
    report["llm_exact_match"] = {"all": scores(*totals), **per_action}
    report["llm_false_alarm_rate"] = (
        sum(bool(predicted[i]) for i in negatives) / len(negatives) if negatives else None)
    return report


def hit_rate(records: list[dict], ranked: dict[str, list[str]], k: int) -> float | None:
    hits = [bool({p.casefold() for p in r["experts"]} & {p.casefold() for p in ranked[r["topic"]][:k]})
            for r in records]
    return sum(hits) / len(hits) if hits else None


def evaluate_expertise(records: list[dict], ranked: dict[str, list[str]], baseline: list[str]) -> dict:
    """How often a person named by teammates is ranked first, or in the top three, for each split."""
    topics = [r["topic"] for r in records]
    if len(set(topics)) != len(topics):
        raise ValueError("each topic may appear once, so it can't be in both splits")
    if any(r["split"] not in ("tune", "test") or not r["experts"] for r in records):
        raise ValueError("every topic needs at least one expert and a split of 'tune' or 'test'")
    report = {}
    for split in ("tune", "test"):
        rows = [r for r in records if r["split"] == split]
        same_for_all = {r["topic"]: baseline for r in rows}
        report[split] = {
            "topics": len(rows),
            "sigma": {"top1": hit_rate(rows, ranked, 1), "top3": hit_rate(rows, ranked, 3)},
            "most_commits": {"top1": hit_rate(rows, same_for_all, 1), "top3": hit_rate(rows, same_for_all, 3)},
        }
    return report


def live_predictions(records: list[dict]) -> dict[str, list[dict]]:
    """Run the same extraction the API uses. Sends every labelled message to Gemini."""
    import api

    gemini = api._gemini_client()
    if not gemini:
        raise SystemExit("--live needs GEMINI_API_KEY")
    predictions = {}
    for record in records:
        plan = TaskGraph(
            [[t["id"], t["title"], t.get("status", "todo"), t.get("owners", []), t.get("duration_days")]
             for t in record["tasks"]],
            [[t["id"], blocker, False] for t in record["tasks"] for blocker in t.get("depends_on", [])])
        # Stop on an error: counting a failed call as "found nothing" would distort the scores
        found = api._extract_changes(gemini, record["message"], record["author"], plan)
        predictions[record["id"]] = [change.model_dump(exclude_none=True) for change in found]
    return predictions


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    extraction_parser = commands.add_parser("extraction")
    extraction_parser.add_argument("labels")
    source = extraction_parser.add_mutually_exclusive_group()
    source.add_argument("--live", action="store_true", help="send the labelled messages to Gemini")
    source.add_argument("--predictions", help="score predictions saved earlier")
    extraction_parser.add_argument("--save", help="save --live predictions to this file")
    expertise_parser = commands.add_parser("expertise")
    expertise_parser.add_argument("labels")
    expertise_parser.add_argument("--guild", required=True, help="server to read; nothing is written")
    args = parser.parse_args()

    records = read_jsonl(args.labels)
    if args.command == "extraction":
        if args.save and not args.live:
            parser.error("--save needs --live")
        predictions = None
        if args.live:
            predictions = live_predictions(records)
            if args.save:
                Path(args.save).write_text(
                    "".join(json.dumps({"id": i, "changes": c}, ensure_ascii=False) + "\n"
                            for i, c in predictions.items()), encoding="utf-8")
        elif args.predictions:
            predictions = {row["id"]: row["changes"] for row in read_jsonl(args.predictions)}
        report = evaluate_extraction(records, predictions)
    else:
        import api

        if not args.guild.isdigit():
            parser.error("--guild must be a Discord server ID")
        # Not tenant_graph(), which creates indexes: this only reads
        graph = api.get_db().select_graph(f"{api.GRAPH_PREFIX}{args.guild}")
        ranked = {r["topic"]: [p["person"] for p in knowledge.expertise(graph, r["topic"], limit=3)] for r in records}
        baseline = [row[0] for row in
                    graph.ro_query(COMMIT_BASELINE_QUERY, {"bots": knowledge.BOT_LOGINS}).result_set]
        report = evaluate_expertise(records, ranked, baseline)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
