"""Temporary: reproduce the failing full-text search with the bot's real indexes."""
import sys
import time
import uuid
from pathlib import Path

import falkordb

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import knowledge

db = falkordb.FalkorDB(host="127.0.0.1", port=6379)
TENANT = (("Task", "id"), ("Developer", "name"), ("TaskChange", "id"), ("DiscordMessage", "id"),
          ("ChangeProposal", "id"), ("ChangeProposal", "message_id"))
SEC = "(:DocSection {heading: 'Billing', content: 'Refund rules', url: 'u', path: 'p'})"
SEC_ID = "(:DocSection {id: 's1', heading: 'Billing', content: 'Refund rules', url: 'u', path: 'p'})"
REST = "(:Commit {message: 'Fix invoices', url: 'u'}), (:Issue {number: 1, title: 'Checkout bug', url: 'u'})"


def tenant(graph):
    for label, prop in TENANT:
        knowledge._create_index(graph, f"CREATE INDEX FOR (n:{label}) ON (n.{prop})")
    knowledge.ensure_indexes(graph)


def statuses(graph):
    return {row[0]: row[7] for row in graph.query("CALL db.indexes()").result_set
            if row[0] in ("DocSection", "Commit", "Issue")}


def run(name, setups, wait, creates):
    graph = db.select_graph(f"Diag{uuid.uuid4().hex[:8]}")
    for _ in range(setups):
        tenant(graph)
    before = statuses(graph)
    time.sleep(wait)
    for create in creates:
        graph.query("CREATE " + create)
    out = {}
    for delay in (0, 3):
        time.sleep(delay)
        for label, word in (("DocSection", "billing"), ("DocSection", "refund"), ("Commit", "invoices"),
                            ("Issue", "checkout")):
            out[f"{delay}s {word}"] = graph.ro_query(
                f"CALL db.idx.fulltext.queryNodes('{label}', $q) YIELD node RETURN count(node)",
                {"q": word}).result_set[0][0]
    print("DIAG", name, "|", before, "->", statuses(graph), "|", out, flush=True)
    graph.delete()


for attempt in range(2):
    run("twice, at once, together (as in the test)", 2, 0, [SEC + ", " + REST])
    run("once, at once, together", 1, 0, [SEC + ", " + REST])
    run("twice, wait 2s, together", 2, 2, [SEC + ", " + REST])
    run("twice, at once, separately", 2, 0, [SEC, REST])
    run("twice, wait 2s, separately", 2, 2, [SEC, REST])
    run("twice, at once, together, section has an id", 2, 0, [SEC_ID + ", " + REST])
    run("twice, wait 2s, only section", 2, 2, [SEC])
    run("twice, wait 2s, only section, with id", 2, 2, [SEC_ID])
