import asyncio
import logging
import os
import re
import tempfile
from typing import Any

import discord
import httpx
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("sigmaagent-bot")

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
INVESTIGATION_API_URL = os.getenv("INVESTIGATION_API_URL")
INVESTIGATION_API_KEY = os.getenv("INVESTIGATION_API_KEY", "")
API_TIMEOUT_SECONDS = float(os.getenv("API_TIMEOUT_SECONDS", "120"))
DISCORD_STREAM_URL = os.getenv(
    "DISCORD_STREAM_URL",
    INVESTIGATION_API_URL.replace("/investigate", "/discord/stream-message")
    if INVESTIGATION_API_URL
    else "",
)
# The same backend address, without the /investigate route
API_BASE_URL = (INVESTIGATION_API_URL or "").rstrip("/").removesuffix("/investigate")
# Off unless enabled: sends every message in the allowed channels to the language model
LLM_EXTRACTION_ENABLED = os.getenv("LLM_EXTRACTION_ENABLED", "").strip().lower() in ("true", "1", "yes")

if not DISCORD_TOKEN:
    raise RuntimeError("Missing DISCORD_TOKEN in your .env file.")
if not INVESTIGATION_API_URL:
    raise RuntimeError(
        "Missing INVESTIGATION_API_URL. Ask your backend teammate for the exact investigation endpoint."
    )

intents = discord.Intents.default()
intents.message_content = True
intents.members = False

# Replies repeat names, titles and message text, which must never ping anyone
client = discord.Client(intents=intents, allowed_mentions=discord.AllowedMentions.none())

_background_tasks: set[asyncio.Task] = set()


def run_in_background(coro) -> None:
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


def extract_answer(data: Any) -> str:
    """Handle common API response shapes without assuming a specific backend schema."""
    if isinstance(data, str):
        return data.strip()

    if isinstance(data, dict):
        for key in ("answer", "summary", "response", "result", "message", "analysis"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
            if isinstance(value, dict):
                nested = extract_answer(value)
                if nested:
                    return nested

        # Useful fallback while the backend response schema is being finalized.
        import json
        return "```json\n" + json.dumps(data, ensure_ascii=False, indent=2)[:1600] + "\n```"

    return str(data)


def api_headers() -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if INVESTIGATION_API_KEY:
        headers["Authorization"] = f"Bearer {INVESTIGATION_API_KEY}"
    return headers


class ProposalButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"sigma:(?P<decision>confirm|cancel):(?P<proposal_id>[0-9a-f]{32})",
):
    """Confirm or Cancel. The proposal ID is in the button itself, so it still works after a restart."""

    def __init__(self, decision: str, proposal_id: str):
        confirm = decision == "confirm"
        super().__init__(discord.ui.Button(
            label="Confirm" if confirm else "Cancel",
            style=discord.ButtonStyle.success if confirm else discord.ButtonStyle.secondary,
            custom_id=f"sigma:{decision}:{proposal_id}",
        ))
        self.decision = decision
        self.proposal_id = proposal_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["decision"], match["proposal_id"])

    async def callback(self, interaction: discord.Interaction) -> None:
        # Discord drops interactions that aren't acknowledged within 3 seconds
        await interaction.response.defer()
        if interaction.guild_id is None:
            return
        try:
            async with httpx.AsyncClient(timeout=API_TIMEOUT_SECONDS) as http:
                response = await http.post(
                    f"{API_BASE_URL}/proposals/{self.proposal_id}/decision",
                    json={
                        "guild_id": str(interaction.guild_id),
                        # From Discord, not from the button, so it can't be forged; the backend checks it
                        "actor_id": str(interaction.user.id),
                        "approve": self.decision == "confirm",
                    },
                    headers=api_headers(),
                )
                response.raise_for_status()
                result = response.json()
            status, answer = result["status"], str(result["answer"])
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            log.exception("Could not record the decision on proposal %s", self.proposal_id)
            # The request may have arrived even though the reply didn't. Trying again can't apply it twice.
            await interaction.followup.send(
                "I couldn't tell whether that worked. Press the button again to check; "
                "the changes can't be applied twice.", ephemeral=True)
            return
        if status in ("forbidden", "applying"):
            await interaction.followup.send(answer, ephemeral=True)
            return
        # Post the outcome first: if removing the buttons fails, a later click only repeats the outcome
        for chunk in split_message(answer):
            await interaction.followup.send(chunk)
        await interaction.edit_original_response(view=None)


client.add_dynamic_items(ProposalButton)


def proposal_view(proposal: Any) -> discord.ui.View | None:
    """Confirm and Cancel buttons for the API's `proposal`, if there is a valid one."""
    proposal_id = proposal.get("id") if isinstance(proposal, dict) else None
    if not isinstance(proposal_id, str) or not re.fullmatch(r"[0-9a-f]{32}", proposal_id):
        return None
    view = discord.ui.View(timeout=None)
    view.add_item(ProposalButton("confirm", proposal_id))
    view.add_item(ProposalButton("cancel", proposal_id))
    return view


async def investigate(question: str, message: discord.Message) -> tuple[str, Any]:
    """The answer, and any proposed changes waiting for confirmation."""
    payload = {
        "question": question,
        "query": question,
        "source": "discord",
        "discord": {
            "guild_id": str(message.guild.id) if message.guild else None,
            "channel_id": str(message.channel.id),
            "message_id": str(message.id),
            "author_id": str(message.author.id),
            "author_name": str(message.author),
            "timestamp": message.created_at.isoformat(),
            "message_content": message.content,
            "message_url": message.jump_url,
            "bot_name": client.user.name if client.user else None,
        },
    }
    async with httpx.AsyncClient(timeout=API_TIMEOUT_SECONDS) as http:
        response = await http.post(
            INVESTIGATION_API_URL,
            json=payload,
            headers=api_headers(),
        )
        response.raise_for_status()
        try:
            data = response.json()
        except ValueError:
            return response.text.strip() or "The investigation API returned an empty response.", None
        return extract_answer(data), data.get("proposal") if isinstance(data, dict) else None


def is_channel_allowed(channel_id: str | int | None) -> bool:
    """Respect the channel allowlist configured in context retrieval to honor hackathon data rules."""
    if not channel_id:
        return False
    raw = os.getenv("DISCORD_ALLOWED_CHANNEL_IDS", "").strip()
    if not raw:
        return False
    if raw == "*":
        return True
    allowed = {x.strip() for x in raw.split(",") if x.strip()}
    return str(channel_id).strip() in allowed


async def stream_message_to_graph(message: discord.Message) -> bool:
    """Stream a Discord message to the company brain graph in real time. True once it is stored."""
    if not DISCORD_STREAM_URL or message.author.bot or message.guild is None:
        return False
    if not is_channel_allowed(message.channel.id):
        log.debug("Channel %s is not allowlisted; skipping real-time message streaming.", message.channel.id)
        return False
    payload = {
        "guild_id": str(message.guild.id) if message.guild else None,
        "guild_name": message.guild.name if message.guild else "",
        "channel_id": str(message.channel.id),
        "channel_name": getattr(message.channel, "name", "direct"),
        "message_id": str(message.id),
        "author_id": str(message.author.id),
        "author_name": str(message.author),
        "content": message.content,
        "timestamp": message.created_at.isoformat(),
        "source_url": message.jump_url,
    }
    headers = api_headers()
    try:
        async with httpx.AsyncClient(timeout=5.0) as http:
            resp = await http.post(DISCORD_STREAM_URL, json=payload, headers=headers)
            if resp.status_code >= 400:
                log.warning(
                    "Real-time stream rejected for message %s: HTTP %s %s",
                    message.id, resp.status_code, resp.text[:200],
                )
            return resp.status_code < 400
    except Exception as exc:
        log.warning("Real-time stream failed for message %s: %s", message.id, exc)
        return False


async def suggest_changes(message: discord.Message) -> None:
    """Offer any task updates found in a stored message to its author. Problems stay in the log."""
    try:
        async with httpx.AsyncClient(timeout=API_TIMEOUT_SECONDS) as http:
            response = await http.post(
                f"{API_BASE_URL}/discord/suggest-changes",
                json={"guild_id": str(message.guild.id), "message_id": str(message.id)},
                headers=api_headers(),
            )
            response.raise_for_status()
            data = response.json()
        view = proposal_view(data.get("proposal"))
        if view is not None:
            await send_long_message(message.channel, str(data["answer"]), view=view, reference=message)
    except Exception as exc:
        log.warning("Could not suggest changes for message %s: %s", message.id, exc)


async def process_message(message: discord.Message, *, addressed_to_bot: bool) -> None:
    """Store a message, then look for updates in it unless it is already being answered."""
    stored = await stream_message_to_graph(message)
    if stored and LLM_EXTRACTION_ENABLED and not addressed_to_bot:
        await suggest_changes(message)


async def stream_message_edit_to_graph(message_id: str, content: str, guild_id: str | None = None) -> None:
    """Stream a message edit to the company brain graph."""
    if not DISCORD_STREAM_URL:
        return
    edit_url = f"{DISCORD_STREAM_URL.rstrip('/')}/{message_id}"
    payload = {"content": content, "guild_id": guild_id}
    headers = api_headers()
    try:
        async with httpx.AsyncClient(timeout=5.0) as http:
            resp = await http.put(edit_url, json=payload, headers=headers)
            if resp.status_code >= 400:
                log.warning(
                    "Real-time stream edit rejected for message %s: HTTP %s %s",
                    message_id, resp.status_code, resp.text[:200],
                )
    except Exception as exc:
        log.warning("Real-time stream edit failed for message %s: %s", message_id, exc)


async def stream_message_delete_to_graph(message_id: str, guild_id: str | None = None) -> None:
    """Stream a message deletion to the company brain graph."""
    if not DISCORD_STREAM_URL:
        return
    delete_url = f"{DISCORD_STREAM_URL.rstrip('/')}/{message_id}"
    headers = api_headers()
    try:
        async with httpx.AsyncClient(timeout=5.0) as http:
            resp = await http.delete(delete_url, params={"guild_id": guild_id} if guild_id else None, headers=headers)
            if resp.status_code >= 400:
                log.warning(
                    "Real-time stream delete rejected for message %s: HTTP %s %s",
                    message_id, resp.status_code, resp.text[:200],
                )
    except Exception as exc:
        log.warning("Real-time stream delete failed for message %s: %s", message_id, exc)


def split_message(text: str, limit: int = 1900) -> list[str]:
    """Split for Discord's 2,000-character limit at line breaks, closing and reopening ``` blocks."""
    chunks, current, in_code = [], "", False
    for line in text.splitlines(keepends=True):
        while len(line) > limit:  # a single overlong line: hard-split it
            line_head, line = line[:limit], line[limit:]
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line_head)
        if len(current) + len(line) > limit - 8:  # room for a closing fence
            chunks.append(current + ("\n```" if in_code else ""))
            current = "```\n" if in_code else ""
        current += line
        if line.lstrip().startswith("```"):
            in_code = not in_code
    if current.strip():
        chunks.append(current)
    return [chunk for chunk in chunks if chunk.strip()]


async def send_long_message(
    channel: discord.abc.Messageable,
    text: str,
    view: discord.ui.View | None = None,
    reference: discord.Message | None = None,
) -> None:
    # Discord messages have a 2,000-character limit. Buttons go last, below everything they confirm.
    text = text.strip() or "The investigation API returned no answer."
    chunks = split_message(text)
    for position, chunk in enumerate(chunks):
        options: dict[str, Any] = {}
        if reference is not None and position == 0:
            options["reference"] = reference.to_reference(fail_if_not_exists=False)
        if view is not None and position == len(chunks) - 1:
            options["view"] = view
        await channel.send(chunk, **options)


@client.event
async def on_ready():
    log.info("Logged in as %s (id=%s)", client.user, client.user.id if client.user else "unknown")


@client.event
async def on_message(message: discord.Message):
    if message.author.bot:
        return

    # Only respond when mentioned; avoids replying to every channel message.
    # Discord's autocomplete offers both the bot user and its same-named managed role,
    # so a mention of the bot's role counts too.
    bot_role = message.guild.self_role if message.guild else None
    mentioned_role = bot_role is not None and bot_role in message.role_mentions
    addressed_to_bot = client.user in message.mentions or mentioned_role

    # Real-time message streaming: keep the company brain graph continuously current
    run_in_background(process_message(message, addressed_to_bot=addressed_to_bot))
    if not addressed_to_bot:
        return

    question = message.content
    # Remove the bot mention(s) from the question.
    if client.user:
        question = question.replace(f"<@{client.user.id}>", "")
        question = question.replace(f"<@!{client.user.id}>", "")
    if bot_role:
        question = question.replace(f"<@&{bot_role.id}>", "")
    question = question.strip()

    if not question:
        # A bare mention shows what the bot can do; the backend owns that list
        question = "help"

    try:
        async with message.channel.typing():
            answer, proposal = await investigate(question, message)
        await send_long_message(message.channel, f"**SigmaAgent investigation**\n{answer}", proposal_view(proposal))
    except discord.Forbidden:
        log.warning("Missing permission to type or reply in channel %s", message.channel.id)
    except httpx.HTTPStatusError as exc:
        log.exception("Investigation API returned HTTP %s", exc.response.status_code)
        await message.reply(
            f"The investigation API returned HTTP {exc.response.status_code}. "
            "Please check the configured endpoint and backend logs.",
            mention_author=False,
        )
    except httpx.TimeoutException:
        log.exception("Investigation API timed out after %ss", API_TIMEOUT_SECONDS)
        await message.reply(
            "That took longer than I can wait (the language model is probably slow or rate-limited). "
            "Please try again in a minute.",
            mention_author=False,
        )
    except httpx.RequestError:
        log.exception("Could not reach investigation API")
        await message.reply(
            "I couldn't reach the investigation API. Check that the backend is running "
            "and `INVESTIGATION_API_URL` is correct.",
            mention_author=False,
        )
    except Exception:
        log.exception("Unexpected error while handling a mention")
        await message.reply(
            "Something went wrong while investigating. Check the bot logs for details.",
            mention_author=False,
        )


@client.event
async def on_raw_message_edit(payload: discord.RawMessageUpdateEvent):
    """Keep the graph current when a user edits their Discord message."""
    if payload.guild_id is None or not is_channel_allowed(payload.channel_id):
        return
    data = payload.data or {}
    new_content = data.get("content")
    if new_content and payload.message_id:
        guild_id = str(payload.guild_id) if payload.guild_id else None
        run_in_background(stream_message_edit_to_graph(str(payload.message_id), new_content, guild_id))


@client.event
async def on_raw_message_delete(payload: discord.RawMessageDeleteEvent):
    """Keep the graph current when a user deletes their Discord message."""
    if payload.guild_id is None or not is_channel_allowed(payload.channel_id):
        return
    if payload.message_id:
        guild_id = str(payload.guild_id) if payload.guild_id else None
        run_in_background(stream_message_delete_to_graph(str(payload.message_id), guild_id))


def _acquire_single_instance_lock() -> None:
    """Refuse a second local instance: every live bot session answers each mention."""
    lock_path = os.path.join(tempfile.gettempdir(), "sigmaagent-bot.lock")
    lock = os.open(lock_path, os.O_CREAT | os.O_RDWR)
    try:
        try:
            import msvcrt

            msvcrt.locking(lock, msvcrt.LK_NBLCK, 1)
        except ImportError:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise SystemExit(
            "SigmaAgent bot is already running (single-instance lock held); "
            "two live instances answer every mention twice."
        )
    os.write(lock, str(os.getpid()).encode())


if __name__ == "__main__":
    _acquire_single_instance_lock()
    client.run(DISCORD_TOKEN)
