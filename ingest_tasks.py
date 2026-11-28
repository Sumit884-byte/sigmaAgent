import json
import os

from dotenv import load_dotenv
from falkordb import FalkorDB

from task_graph import parse_duration

load_dotenv()

# 1. Database Credentials
CLOUD_HOST = os.getenv("FALKORDB_HOST", "localhost")
CLOUD_PORT = int(os.getenv("FALKORDB_PORT", "6379"))
CLOUD_USERNAME = os.getenv("FALKORDB_USERNAME", "")
CLOUD_PASSWORD = os.getenv("FALKORDB_PASSWORD", "")

# 2. Connect to database
db = FalkorDB(host=CLOUD_HOST, port=CLOUD_PORT, username=CLOUD_USERNAME, password=CLOUD_PASSWORD)

# Each Discord server has its own graph (same naming as api.py)
GRAPH_PREFIX = os.getenv("FALKORDB_GRAPH_PREFIX", "Sigma_")


def server_graph(guild_id):
    return db.select_graph(f"{GRAPH_PREFIX}{guild_id}")

# Tasks belong to a Discord server; tasks.json entries without guild_id use DISCORD_GUILD_ID
DEFAULT_GUILD_ID = os.getenv("DISCORD_GUILD_ID")

# 3. Load the JSON data
with open('tasks.json', 'r') as file:
    tasks_data = json.load(file)

for task in tasks_data:
    task['guild_id'] = task.get('guild_id') or DEFAULT_GUILD_ID
    if not task['guild_id']:
        raise SystemExit(f"Task {task['task_id']} has no guild_id and DISCORD_GUILD_ID is not set")
    # Optional: estimated working days left
    if task.get('duration_days') is not None:
        try:
            task['duration_days'] = parse_duration(task['duration_days'])
        except ValueError as exc:
            raise SystemExit(f"Task {task['task_id']} has an invalid duration_days: {exc}")

# 4. Ingest data into the graph (task IDs are unique per server, not globally)
for task in tasks_data:
    # Create Task and Developer nodes, and ASSIGNED_TO relationship
    query = """
    MERGE (t:Task {id: $task_id, guild_id: $guild_id})
    SET t.title = $title, t.duration_days = coalesce($duration_days, t.duration_days)
    MERGE (d:Developer {name: $developer})
    MERGE (d)-[:ASSIGNED_TO]->(t)
    """
    server_graph(task['guild_id']).query(query, {'task_id': task['task_id'], 'guild_id': task['guild_id'],
                        'title': task['title'], 'developer': task['developer'],
                        'duration_days': task.get('duration_days')})

# 5. Create BLOCKED_BY relationships within the same server
for task in tasks_data:
    if task['blocked_by']:
        query = """
        MATCH (t1:Task {id: $task_id, guild_id: $guild_id})
        MATCH (t2:Task {id: $blocked_by, guild_id: $guild_id})
        MERGE (t1)-[:BLOCKED_BY]->(t2)
        """
        server_graph(task['guild_id']).query(query, {'task_id': task['task_id'], 'blocked_by': task['blocked_by'],
                            'guild_id': task['guild_id']})

print("Graph ingestion complete!")
