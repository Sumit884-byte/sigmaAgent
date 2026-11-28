"""Temporary: find out which full-text index setups return results on the CI FalkorDB."""
import time
import uuid

import falkordb

db = falkordb.FalkorDB(host="127.0.0.1", port=6379)
ONE = "CREATE FULLTEXT INDEX FOR (n:D) ON (n.heading)"
BOTH = "CREATE FULLTEXT INDEX FOR (n:D) ON (n.heading, n.content)"
SEPARATE = [ONE, "CREATE FULLTEXT INDEX FOR (n:D) ON (n.content)"]
RANGE = "CREATE INDEX FOR (n:D) ON (n.id)"
for name, statements in {
    "one field": [ONE], "one field twice": [ONE, ONE], "two fields": [BOTH], "two fields twice": [BOTH, BOTH],
    "separate fields": SEPARATE, "separate fields twice": SEPARATE * 2,
    "range then two": [RANGE, BOTH], "range then two, twice": [RANGE, BOTH, RANGE, BOTH],
    "range then separate, twice": ([RANGE] + SEPARATE) * 2,
}.items():
    graph = db.select_graph(f"Diag{uuid.uuid4().hex[:8]}")
    errors = []
    for statement in statements:
        try:
            graph.query(statement)
        except Exception as exc:
            errors.append(str(exc)[:80])
    graph.query("CREATE (:D {id: '1', heading: 'Billing', content: 'Refund rules'})")
    time.sleep(2)
    out = {}
    for word in ("billing", "refund"):
        for label, tail in (("count", "YIELD node RETURN count(node)"), ("node", "YIELD node RETURN node.id"),
                            ("node+score", "YIELD node, score RETURN node.id, score"),
                            ("score,count", "YIELD node, score RETURN count(node)")):
            try:
                out[f"{word}/{label}"] = graph.ro_query(
                    f"CALL db.idx.fulltext.queryNodes('D', $q) {tail}", {"q": word}).result_set
            except Exception as exc:
                out[f"{word}/{label}"] = "ERR " + str(exc)[:80]
    print("DIAG", name, "| errors:", errors, "|", out, flush=True)
    try:
        print("DIAG   indexes:", graph.query("CALL db.indexes()").result_set, flush=True)
    except Exception as exc:
        print("DIAG   indexes ERR", str(exc)[:100], flush=True)
    graph.delete()
