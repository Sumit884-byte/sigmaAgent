<p align="center">
  <img src="https://capsule-render.vercel.app/api?type=waving&color=0:6C63FF,100:3B82F6&height=220&section=header&text=Sigma%20Agent&fontSize=80&fontColor=ffffff&fontAlignY=35&desc=AI-Powered%20Project%20Intelligence%20for%20Discord&descSize=20&descAlignY=55&animation=fadeIn" width="100%" />
</p>

<p align="center">
  <a href="#-quick-start"><img src="https://img.shields.io/badge/Get_Started-6C63FF?style=for-the-badge&logo=rocket&logoColor=white" alt="Get Started" /></a>
  <a href="#-features"><img src="https://img.shields.io/badge/Features-3B82F6?style=for-the-badge&logo=sparkles&logoColor=white" alt="Features" /></a>
  <a href="#-architecture"><img src="https://img.shields.io/badge/Architecture-10B981?style=for-the-badge&logo=diagram&logoColor=white" alt="Architecture" /></a>
  <a href="#-api-reference"><img src="https://img.shields.io/badge/API_Docs-F59E0B?style=for-the-badge&logo=swagger&logoColor=white" alt="API Docs" /></a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.11+-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI" />
  <img src="https://img.shields.io/badge/FalkorDB-FF6B35?style=flat-square&logo=graphql&logoColor=white" alt="FalkorDB" />
  <img src="https://img.shields.io/badge/Gemini_AI-8E75B2?style=flat-square&logo=google&logoColor=white" alt="Gemini AI" />
  <img src="https://img.shields.io/badge/Discord.py-5865F2?style=flat-square&logo=discord&logoColor=white" alt="Discord.py" />
  <img src="https://img.shields.io/badge/Docker-2496ED?style=flat-square&logo=docker&logoColor=white" alt="Docker" />
  <img src="https://img.shields.io/badge/license-MIT-22C55E?style=flat-square" alt="MIT License" />
</p>

<br />

<p align="center">
  <strong>SigmaAgent</strong> is an AI-powered Discord bot that acts as your team's <em>project brain</em>.<br/>
  It builds a live <b>knowledge graph</b> from your tasks, GitHub activity, documentation, and chat —<br/>
  then answers questions, tracks dependencies, identifies bottlenecks, and finds experts instantly.
</p>

<br />

---

<br />

## ✨ Features

<table>
<tr>
<td width="50%">

### 🧠 Knowledge Graph Brain

Every Discord server gets its own isolated FalkorDB graph. Tasks, developers, commits, issues, docs, and chat messages form an interconnected web of project knowledge.

```
(:Developer)-[:ASSIGNED_TO]->(:Task)
(:Commit)-[:TOUCHES]->(:File)
(:Issue)-[:MENTIONS]->(:Task)
(:DiscordMessage)-[:SUPPORTS]->(:ContextEvidence)
```

</td>
<td width="50%">

### 🤖 Natural Language Interface

Just mention `@SigmaAgent` in Discord. No slash commands needed — it understands plain language:

> *"What is blocked?"*
> *"Who knows about billing?"*
> *"Priya will do the frontend"*
> *"What's the critical path?"*

</td>
</tr>
<tr>
<td width="50%">

### 📊 Graph Analytics (Built-In)

FalkorDB runs PageRank and WCC; linear-time Python traversals handle paths and impact:

- **PageRank** — find bottleneck tasks and people
- **Critical Path** — longest chain of unfinished work, in working days once every open task has an estimate (otherwise by task count, with no time total)
- **Impact Analysis** — open tasks a delay could affect
- **WCC** — independent workstreams that can run in parallel

</td>
<td width="50%">

### 🔄 Real-Time Sync

Keeps the graph up to date:

- **GitHub Webhooks** — signed commit, issue and PR events, added as they arrive
- **Background Syncer** — regular pulls that slow down after errors (needs `GITHUB_TOKEN`)
- **Discord Streaming** — rules find blockers and decisions in allowed channels; optional Gemini suggestions need the author's confirmation
- **Garbage Collection** — removes orphaned and expired data when requested

</td>
</tr>
<tr>
<td width="50%">

### 👥 Expertise Discovery

> *"Who knows about authentication?"*

SigmaAgent walks six types of evidence — task ownership, commits, issues, docs, chat mentions, and team membership — to rank developers by topic expertise. Answers show the top evidence, with links where available, plus the query and scoring rules. The weights are set by hand and haven't been tested against real team data.

</td>
<td width="50%">

### ✅ You Approve AI Changes

> *"Sam will build billing, and it's blocked by auth"*

Changes suggested by the language model wait for **Confirm** or **Cancel**. Only the message's author can decide. Proposals expire, and are rejected if an affected task has changed. Exact commands such as `assign T2 to Sam` apply right away.

</td>
</tr>
</table>

<br />

---

<br />

## 🏗 Architecture

Requests try built-in commands first: **clients → command router → direct answer, or Gemini for everything else → the server's own graph**. Built-in commands don't use an LLM. Task changes suggested by Gemini are saved only after the author confirms them.

<p align="center">
  <img src="docs/architecture.svg" alt="SigmaAgent Architecture" width="100%" />
</p>

| Layer | What it does |
|:---|:---|
| **Clients & Ingress** | Discord Bot (`@SigmaAgent`), GitHub Webhooks (`push`, `issues`, `PRs`), FastAPI REST on `:8000`, and Next.js Web on `:3000` |
| **Route (Zero-Token)** | Pattern matching handles exact task commands, `explain`, `impact`, `critical path`, `bottlenecks`, expertise, teams, and common GitHub questions with **0 LLM tokens** |
| **Decide & Reason** | **Direct Graph Engine** (FalkorDB Cypher, PageRank, WCC, linear-time dependency traversals) or **Gemini** for other questions and plain-language changes. Gemini gets full details for up to 40 relevant tasks |
| **Company Brain** | Multi-tenant isolated FalkorDB graph per Discord server (`Sigma_<guild_id>`) storing tasks, code commits, issues, docs & chat evidence |
| **Lifecycle & Sync** | GitHub webhooks, optional background sync, proposal confirmation and expiry, change history, on-request garbage collection & expertise ranking |


<br />

---

<br />

## 🚀 Quick Start

### Prerequisites

<table>
<tr>
<td><img src="https://img.shields.io/badge/Python-3.11+-3776AB?style=flat-square&logo=python&logoColor=white" /></td>
<td>Python 3.11 or higher</td>
</tr>
<tr>
<td><img src="https://img.shields.io/badge/FalkorDB-Cloud_or_Local-FF6B35?style=flat-square&logo=graphql&logoColor=white" /></td>
<td>FalkorDB instance (cloud or local)</td>
</tr>
<tr>
<td><img src="https://img.shields.io/badge/Discord-Bot_Token-5865F2?style=flat-square&logo=discord&logoColor=white" /></td>
<td>Discord bot application token</td>
</tr>
<tr>
<td><img src="https://img.shields.io/badge/Gemini-API_Key-8E75B2?style=flat-square&logo=google&logoColor=white" /></td>
<td>Google Gemini API key</td>
</tr>
</table>

### 1️⃣ Clone & Install

```bash
git clone https://github.com/Sumit884-byte/sigmaAgent.git
cd sigmaAgent

# Create virtual environment
python -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt
pip install -r "context retrieval/requirements.txt"
pip install -r discord-bot/requirements.txt
```

### 2️⃣ Configure Environment

```bash
cp .env.example .env
```

Edit `.env` with your credentials. A local FalkorDB uses port `6379`. A FalkorDB Cloud instance uses the host and port from the cloud dashboard (often not `6379`). If your local FalkorDB has no login, leave the username and password blank.

```env
# FalkorDB — local defaults shown; replace host and port for cloud
FALKORDB_HOST=127.0.0.1
FALKORDB_PORT=6379
FALKORDB_USERNAME=
FALKORDB_PASSWORD=
FALKORDB_GRAPH=SigmaCompanyBrain
FALKORDB_GRAPH_PREFIX=Sigma_

# Discord
DISCORD_TOKEN=your-bot-token
DISCORD_GUILD_ID=your-server-id
# Lets the context API read channel history; use the same bot token
DISCORD_BOT_TOKEN=your-bot-token
# Comma-separated channels the team agreed to share. Empty turns off message storage and history.
DISCORD_ALLOWED_CHANNEL_IDS=

# Gemini AI
GEMINI_API_KEY=your-gemini-key
# Sends ordinary messages from the allowed channels to Gemini. Get the team's agreement first.
LLM_EXTRACTION_ENABLED=false

# Internal API Security
INVESTIGATION_API_KEY=generate-a-strong-random-key
INVESTIGATION_API_URL=http://localhost:8000/investigate
CONTEXT_API_URL=http://127.0.0.1:8001
CONTEXT_API_KEY=generate-a-strong-random-key

# GitHub (optional): the token enables background sync, the secret enables webhooks
GITHUB_TOKEN=
GITHUB_WEBHOOK_SECRET=
```

Use a different random value for each API key, such as the output of `openssl rand -hex 32`.

### 3️⃣ Start the Backend

```bash
uvicorn api:app --host 127.0.0.1 --port 8000
```

In a second terminal, start the context retrieval API:

```bash
uvicorn api:app --host 127.0.0.1 --port 8001 --app-dir "context retrieval"
```

### 4️⃣ Start the Discord Bot

```bash
cd discord-bot
python bot.py
```

### 5️⃣ Start the Website (optional)

```bash
cd website
npm install
npm run dev
```

The Next.js app listens on [http://localhost:3000](http://localhost:3000).

### 🐳 Docker (Alternative)

```bash
docker build -t sigma-agent .
docker run -p 127.0.0.1:8000:8000 --env-file .env sigma-agent
```

This starts only the API. Inside the container, `127.0.0.1` means the container itself, so set `FALKORDB_HOST` and `CONTEXT_API_URL` to addresses it can reach. To run everything, including FalkorDB and the bot, follow the [deployment guide](docs/DEPLOYMENT.md). There is no public live deployment yet.

<br />

---

<br />

## 💬 Usage Examples

### Task Management

Exact commands apply right away. Other changes go through Gemini and wait for **Confirm**.

| You say | SigmaAgent does |
|---------|-----------------|
| `Priya will do the frontend` | Proposes the change, then waits for **Confirm** |
| `T3 is blocked by T1` | Proposes the dependency, then waits for **Confirm** |
| `create task Login for Priya` | Creates and assigns the task right away |
| `assign T2 to Sam` | Assigns the task right away |
| `mark T2 as done` | Updates the status right away |
| `estimate T2 3 days` | Sets the working days left right away (update it as work progresses) |
| `critical path` | Longest chain of unfinished work; assumes independent tasks run in parallel and doesn't predict dates |
| `impact T3` | Lists open tasks a delay could affect |
| `what is blocked?` | Shows blocked tasks and what they're waiting on |
| `explain T5` | Longest dependency chain, with owners and sources |

### GitHub Intelligence

| You say | SigmaAgent does |
|---------|-----------------|
| `who are the contributors?` | Commit counts, ranked |
| `what bugs are open?` | Filtered issue list with labels |
| `summarize issue #6` | Summary + latest discussion |
| `sync github owner/repo` | Pulls commits, issues, docs into graph |

### Expertise & Teams

| You say | SigmaAgent does |
|---------|-----------------|
| `who knows about billing?` | Ranks people by 6 types of evidence, and shows the evidence and query |
| `experts` | All topics and their top people |
| `Priya joined the payments team` | Proposes the team change, then waits for **Confirm** |
| `bottlenecks` | PageRank over dependency graph |

<br />

---

<br />

## 📡 API Reference

Most endpoints need `INVESTIGATION_API_KEY`. The exceptions are:

- **`/webhooks/github`**: checks GitHub's signature instead.
- **`/health` and `/ready`**: need no key.
- **`GET /github/*`**: need no key. If `GITHUB_TOKEN` is set, anyone who can reach the API can use these to read repositories that token can access, including private ones. Keep the API private, and let only `POST /webhooks/github` through from the internet.

<details>
<summary><b>🔍 Investigation</b></summary>

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/investigate` | Ask a question — returns the answer, sources, Cypher, and any proposal waiting for confirmation |

</details>

<details>
<summary><b>✅ Proposals & health</b></summary>

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/proposals/{id}/decision` | Confirm or cancel proposed changes (used by the bot) |
| `POST` | `/discord/suggest-changes` | Propose updates found in a stored message (off by default) |
| `GET` | `/health` | The API is running (no key needed) |
| `GET` | `/ready` | The API can reach FalkorDB (no key needed) |

</details>

<details>
<summary><b>🐙 GitHub</b></summary>

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/github/contributors` | Contributors with commit counts |
| `GET` | `/github/issues` | Issues filtered by state/label/author/assignee |
| `GET` | `/github/issue/{number}` | Single issue with body + comments |
| `GET` | `/github/compare?users=a,b` | Compare contributors' GitHub activity |
| `POST` | `/webhooks/github` | Receive GitHub webhook events |

</details>

<details>
<summary><b>📊 Knowledge Sync</b></summary>

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/knowledge/sync` | Pull repo into server graph |
| `GET` | `/knowledge/sync/status` | Background syncer health |
| `POST` | `/knowledge/sync/run-now` | Trigger immediate sync |
| `POST` | `/knowledge/gc` | Run garbage collection |
| `GET` | `/knowledge/gc/status` | Latest GC metrics |

</details>

<details>
<summary><b>💬 Discord Streaming</b></summary>

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/discord/stream-message` | Ingest live message |
| `PUT` | `/discord/stream-message/{id}` | Update edited message |
| `DELETE` | `/discord/stream-message/{id}` | Soft-delete message |

</details>

<details>
<summary><b>📋 Dependencies</b></summary>

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/dependencies` | All blocking relationships |

</details>

<br />

---

<br />

## 📁 Project Structure

```
sigmaAgent/
├── api.py                    # 🚀 FastAPI backend — investigation, tasks, GitHub, streaming
├── knowledge.py              # 🧠 Knowledge graph: sync, expertise, teams, search
├── github_analysis.py        # 🐙 Live GitHub REST API: contributors, issues, compare
├── task_graph.py             # 🧭 Critical path, estimates, and dependency traversal
├── proposals.py              # ✅ Changes waiting for confirmation
├── extraction.py             # 🔎 Optional task updates from chat messages
├── docker-compose.yml        # 🚢 Full stack (see docs/DEPLOYMENT.md)
├── evaluation/               # 📏 Accuracy checks against human labels
├── continuous_sync.py        # 🔄 Webhooks, background sync, garbage collection
├── ingest_tasks.py           # 📥 Seed tasks from tasks.json into the graph
├── migrate_to_server_graphs.py # 🔀 Split shared graph into per-server graphs
├── test_connection.py        # 🔌 Verify FalkorDB connectivity
├── tasks.json                # 📋 Initial task data (optional duration_days: working days left)
├── Dockerfile                # 🐳 Container build
├── requirements.txt          # 📦 Python dependencies
│
├── discord-bot/
│   └── bot.py                # 🤖 Discord bot — messages, API calls, Confirm/Cancel buttons
│
├── context retrieval/        # 🔍 Evidence extraction pipeline
│   ├── api.py                # Context retrieval API (port 8001)
│   ├── models.py             # Data models (DiscordMessage, etc.)
│   ├── evidence.py           # Evidence extraction from messages
│   ├── graph_store.py        # Graph storage for context data
│   └── import_history.py     # Historical Discord import
│
├── docs/
│   ├── architecture.svg      # Architecture diagram
│   └── DEPLOYMENT.md         # Setup, backups, updates, and limits
│
├── website/                  # 🌐 Next.js dashboard
│   ├── app/
│   │   ├── page.tsx
│   │   ├── layout.tsx
│   │   └── discord/          # Discord OAuth setup flow
│   └── package.json
│
└── tests/                    # ✅ Test suite
    ├── test_github_analysis.py
    ├── test_knowledge.py
    ├── test_continuous_sync.py
    ├── test_task_graph.py    # Critical path and estimates
    ├── test_proposals.py     # Confirmation, extraction, and prompt size
    ├── test_bot.py           # Discord buttons and messages
    ├── test_evaluation.py    # Accuracy scoring
    └── ...
```

<br />

---

<br />

## 🧪 Running Tests

```bash
pip install pytest

# Run the full test suite
python -m pytest tests/ -v
(cd "context retrieval" && python -m unittest discover -s tests -v)

# Run a specific test file
python -m pytest tests/test_github_analysis.py -v

# Verify database connection
python test_connection.py
```

Some tests need a real FalkorDB and are skipped by default. CI has a job that runs them. To run them yourself, use a **local or test database, never production**:

```bash
export FALKORDB_HOST=127.0.0.1 FALKORDB_PORT=6379
export RUN_PROVENANCE_INTEGRATION=1 RUN_FALKORDB_INTEGRATION=1
python -m unittest discover -s tests -v
(cd "context retrieval" && python -m unittest discover -s tests -v)
```

If your test database needs a login, also set `FALKORDB_USERNAME` and `FALKORDB_PASSWORD`.

<br />

---

<br />

## 📏 Evaluation

No accuracy results from a real server exist yet. The [evaluation guide](evaluation/README.md) explains how to label real messages with the team's consent. It compares Gemini's blocker detection with the regex rules, and expertise rankings with commit counts. The sample messages are made up and only check that the script runs:

```bash
python evaluation/evaluate.py extraction evaluation/sample_extraction.jsonl
```

This scores only the regex rules and doesn't call Gemini.

<br />

---

<br />

## ⚠️ Current Limits

- **Time estimates:** the critical path shows a total only when every open task has an estimate. It assumes independent tasks can run in parallel with enough people, and doesn't predict dates.
- **Large backlogs:** Gemini sees full details for only some tasks, plus totals and short lists for the whole backlog. Use `impact T3` for every open task a delay to T3 could affect.
- **Suggestions from ordinary messages:** these are off by default, and their accuracy hasn't been measured. Edited messages aren't checked again.
- **Running it:** use one API process. The lock that prevents duplicate task IDs doesn't work across several.

<br />

---

<br />

## 🔒 Security

<table>
<tr>
<td>🔑</td>
<td><strong>API Authentication</strong></td>
<td>Task, knowledge and Discord endpoints require <code>INVESTIGATION_API_KEY</code> via the <code>Authorization: Bearer</code> or <code>X-API-Key</code> header. See the <a href="#-api-reference">API reference</a> for exceptions</td>
</tr>
<tr>
<td>✅</td>
<td><strong>Confirmation</strong></td>
<td>Gemini can't change tasks directly. Only the message's author can confirm, and each proposal can be confirmed only once. Expired or outdated proposals are rejected</td>
</tr>
<tr>
<td>💬</td>
<td><strong>Message Privacy</strong></td>
<td>Message storage and channel history are limited to <code>DISCORD_ALLOWED_CHANNEL_IDS</code>. Messages that mention the bot can be sent to Gemini, along with related history. Suggestions from other messages are off by default</td>
</tr>
<tr>
<td>🛡️</td>
<td><strong>Webhook Verification</strong></td>
<td>GitHub webhooks verified with HMAC-SHA256 (<code>GITHUB_WEBHOOK_SECRET</code>)</td>
</tr>
<tr>
<td>🏠</td>
<td><strong>Multi-Tenant Isolation</strong></td>
<td>Each Discord server has its own FalkorDB graph, and proposals can be confirmed only in the server they came from</td>
</tr>
<tr>
<td>🧹</td>
<td><strong>Input Validation</strong></td>
<td>Server, message, user and proposal IDs are checked where they're used to propose or confirm changes. Every proposed change is checked before it's shown, and affected tasks are checked again on confirmation</td>
</tr>
<tr>
<td>⏱️</td>
<td><strong>Rate Limit Handling</strong></td>
<td>GitHub API responses are cached (120s TTL) with automatic backoff on rate limits</td>
</tr>
</table>

<br />

---

<br />

## 🤝 Contributing

Contributions are welcome! Here's how to get started:

1. **Fork** the repository
2. **Create** a feature branch (`git checkout -b feature/amazing-feature`)
3. **Commit** your changes (`git commit -m 'Add amazing feature'`)
4. **Push** to the branch (`git push origin feature/amazing-feature`)
5. **Open** a Pull Request

<br />

---
<br />

## AI Disclosure

The team understood, reviewed, and owned every line of code, architectural choice, graph schema design, and the overall system concept.
AI tools were used to accelerate development, not to replace engineering judgment. All team members can explain what was built and why.

<br />

---
<br />

## 📄 License

This project is licensed under the **MIT License** — see the [LICENSE](LICENSE) file for details.

<br />

---

<p align="center">
  <img src="https://capsule-render.vercel.app/api?type=waving&color=0:6C63FF,100:3B82F6&height=120&section=footer" width="100%" />
</p>

<p align="center">
  <sub>Powered by <b>FalkorDB</b> · <b>Gemini AI</b> · <b>FastAPI</b> · <b>Discord.py</b></sub>
</p>


