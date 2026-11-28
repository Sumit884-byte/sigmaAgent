# SigmaAgent Discord bot

A small Discord bot that responds when directly mentioned and forwards the question to the team's existing investigation API. It does not query FalkorDB directly and does not modify Jira/Linear tasks.

## 1. Requirements

- Python 3.10+
- A Discord application/bot token
- The backend investigation endpoint URL from the backend teammate

## 2. Install

Windows PowerShell:
```powershell
cd discord-bot
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Open `.env` and set `DISCORD_TOKEN` and the **real** `INVESTIGATION_API_URL`. The example `/investigate` path is only a placeholder until the team confirms the endpoint.

## 3. Configure Discord

1. Open https://discord.com/developers/applications and select/create the SigmaAgent application.
2. Under **Bot**, reset/copy the bot token and put it only in `.env`.
3. Under **Bot → Privileged Gateway Intents**, enable **Message Content Intent**.
4. Under **OAuth2 → URL Generator**, select scopes `bot` and `applications.commands` (the bot currently uses mention messages; `applications.commands` is optional).
5. Give it View Channels, Send Messages, Read Message History permissions, then use the generated URL to invite it to the test server.
6. Do not commit `.env` or paste the token into Discord/GitHub.

## 4. Run

```powershell
python bot.py
```

In a server channel, try:
`@SigmaAgent Why is checkout delayed?`

The bot POSTs JSON with `question`, `query`, and Discord message metadata to `INVESTIGATION_API_URL`. Confirm the backend contract with the API owner and adjust `investigate()` in `bot.py` if their route or request schema differs.

## Confirming changes

When the language model suggests task changes, the bot lists them with **Confirm** and **Cancel** buttons. Nothing is saved until the author of the original message confirms. The API checks who clicked, and applies each proposal at most once. If an affected task has changed since, it rejects the whole proposal. Proposals from mentions expire after 15 minutes, and suggestions from other messages after 24 hours. The buttons still work after the bot restarts. Exact commands such as `assign T2 to Sam` apply right away.

Set `LLM_EXTRACTION_ENABLED=true` for both the bot and the API to get suggestions from messages that don't mention the bot. It's off by default because it sends messages from the allowed channels to Gemini.

## Task change provenance

For task changes, the bot also sends the original message content and Discord message timestamp. The API requires valid guild, channel, message, and author IDs before applying a change. Each applied create, assignment, dependency, status, rename, unassignment, unblock, or delete action is recorded as a `TaskChange` in the same graph query as the mutation. The record links to the triggering `DiscordMessage`, the speaking `DiscordAuthor`, and the affected task (and assigned developer or blocker when applicable). Repeated delivery of the same message and change is idempotent.

For dependency questions, the task graph context includes an ordered blocker path and the owner of each task. In Discord, use `@SigmaAgent explain T5` (replace `T5` with a task ID or exact title) to get that task's longest recorded blocker path and the read-only Cypher query with its parameters. Explain mode does not call the language model or modify graph data.

When asked why a task has its current owner, the API answers from the recorded assignment and includes the speaker, date, and clickable Discord source. If no source-backed assignment exists, it says so instead of guessing.

## 5. Request/response contract to confirm with backend teammate

Request currently sent:
```json
{
  "question": "Why is checkout delayed?",
  "query": "Why is checkout delayed?",
  "source": "discord",
  "discord": {
    "guild_id": "…",
    "channel_id": "…",
    "message_id": "…",
    "author_id": "…",
    "author_name": "…",
    "timestamp": "…",
    "message_content": "…",
    "message_url": "…"
  }
}
```

The bot understands a plain-text response or common JSON keys: `answer`, `summary`, `response`, `result`, `message`, or `analysis`. When changes are waiting for confirmation, `proposal` contains the proposal's `id`. If your API uses another shape, add that key in `extract_answer()`.

## GitHub repository questions

SigmaAgent also answers questions about the GitHub repository (default `Sumit884-byte/sigmaAgent`, override with `GITHUB_REPO` in the backend `.env`) from live GitHub data, with links to every source: `who are the contributors?` / `who committed how much?`, `what are the open issues?`, `what bugs are open?`, and `summarize issue #6`. The backend exposes the same data as `GET /github/contributors`, `GET /github/issues` (optional `state` and `label`), and `GET /github/issue/{number}`. Private repositories need `GITHUB_TOKEN` in the backend `.env`.

## Troubleshooting

- **Bot answers every mention twice:** more than one bot instance is live with this token — `bot.py` started twice on this machine, or the same token also running on another machine or host. The single-instance lock stops local duplicates at startup; if replies are still doubled, another machine is running the token: stop it there, or reset the token in the Discord Developer Portal (resetting signs out every session, then update `.env` everywhere).
- **Bot online but ignores messages:** enable Message Content Intent in the Discord Developer Portal and check that the bot has channel permissions.
- **401/403:** check backend authentication and `INVESTIGATION_API_KEY`.
- **404:** the endpoint path is wrong; ask the API owner for the exact route.
- **Connection refused:** start the backend or use its reachable URL. `localhost` works only when bot and API run on the same machine.
