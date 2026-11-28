# Deploying SigmaAgent

This runs FalkorDB, both APIs and the Discord bot on one Linux server with Docker Compose. The website is separate.

## Before you start

You need a server with Docker Compose, a Discord bot token with **Message Content Intent** enabled, and a Gemini API key.
Run only one copy of the bot per token, or every mention gets two answers.

1. Copy `.env.example` to `.env`, then run `chmod 600 .env`.
2. Set `DISCORD_TOKEN`, `DISCORD_GUILD_ID` and `GEMINI_API_KEY`.
3. Run `openssl rand -hex 32` three times, once each for `FALKORDB_PASSWORD`, `INVESTIGATION_API_KEY` and
   `CONTEXT_API_KEY`. Use these hex values, because spaces or quotes in the database password break its startup command.
4. Set `DISCORD_ALLOWED_CHANNEL_IDS` to the channels the team has agreed to share. `*` means every channel the bot can
   see, and leaving it empty turns off message storage and history.
5. Set `FALKORDB_IMAGE` to a specific version, so an update can't change the database unexpectedly.

Compose sets the database, API and context service addresses itself, so it ignores those values in `.env`.

## Start

```bash
docker compose config --quiet   # checks that required settings are present
docker compose up -d --build
docker compose ps               # all four services should be running; all but the bot report healthy
curl --fail http://127.0.0.1:8000/ready
```

Then check it in a test channel:

1. Ask `@SigmaAgent help`, then `@SigmaAgent critical path`.
2. Send a plain-language change. Check that nothing changes until you press **Confirm**.
3. Have someone else press **Confirm**. It should be refused.
4. Run `docker compose restart bot`, then press **Confirm** or **Cancel** on a proposal from before the restart.

## GitHub webhooks

The API listens only on `127.0.0.1:8000`. To receive webhooks, put an HTTPS reverse proxy in front and forward **only**
`POST /webhooks/github`. Set `GITHUB_WEBHOOK_SECRET` to a random value and use the same one in GitHub. Never set
`ALLOW_INSECURE_WEBHOOKS` on a public server.

## Suggestions from ordinary messages

`LLM_EXTRACTION_ENABLED` is off by default. When it's on, new messages in the allowed channels are sent to Gemini unless
they mention the bot, are longer than 2,000 characters or are a single word. Tell the team before turning it on. It uses
the same Gemini quota as questions, and is skipped when Gemini or both extraction slots are busy. Suggestions must quote
the message, never include deletions, and only the message's author can confirm them. Edited messages are not checked
again. [Evaluate it](../evaluation/README.md) before relying on it.

## Backups and updates

Data is stored in the `falkordb-data` volume. **`docker compose down --volumes` permanently deletes it.**

Back up before every update, and practise restoring a backup on another machine:

```bash
mkdir -p backups && chmod 700 backups
docker compose stop bot api context falkordb
docker compose run --rm --no-deps -T --entrypoint tar falkordb -C /var/lib/falkordb/data -czf - . > "backups/falkordb-$(date +%F-%H%M%S).tar.gz"
docker compose up -d
```

Backups contain messages and task history, so keep them private. To update, back up, pull the new code and run
`docker compose up -d --build`. To roll back, check out the previous commit and run the same command. Existing tasks need
no migration. Pending proposals can be lost safely, because nothing in them has been applied.

Use `docker compose logs --tail 100 api` (or `bot`, `context` or `falkordb`) to investigate problems.

## Limits

This setup has one API process and no failover. Proposals are claimed in the database, so they are applied at most once.
But the lock that stops two new tasks getting the same ID works only within one process, so **don't run several API
workers or copies**.
