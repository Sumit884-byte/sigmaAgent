"""The Discord bot with the real discord.py, but no connection to Discord or the API."""
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "discord-bot"))
with patch.dict(os.environ, {"DISCORD_TOKEN": "test", "INVESTIGATION_API_URL": "http://api:8000/investigate",
                             "INVESTIGATION_API_KEY": "key"}):
    import bot

PID = "a" * 32
BOT_USER = SimpleNamespace(id=999, name="SigmaAgent")


def fake_http(result=None, error=None):
    """Replaces httpx.AsyncClient; `.post` records the calls."""
    response = MagicMock()
    response.json.return_value = result
    response.text = "text"
    response.status_code = 200
    http = MagicMock()
    http.post = AsyncMock(return_value=response, side_effect=error)
    factory = MagicMock()
    factory.return_value.__aenter__ = AsyncMock(return_value=http)
    factory.return_value.__aexit__ = AsyncMock(return_value=False)
    return patch.object(bot.httpx, "AsyncClient", factory), http


def fake_interaction():
    return SimpleNamespace(guild_id=123, user=SimpleNamespace(id=456), edit_original_response=AsyncMock(),
                           response=SimpleNamespace(defer=AsyncMock()), followup=SimpleNamespace(send=AsyncMock()))


def fake_message(**changes):
    return SimpleNamespace(**{
        "id": 1, "content": "T1 is done", "guild": SimpleNamespace(id=123, name="g", self_role=None),
        "channel": SimpleNamespace(id=5, name="c", send=AsyncMock()), "mentions": [], "role_mentions": [],
        "author": SimpleNamespace(bot=False, id=456), "to_reference": MagicMock(return_value="ref"), **changes})


class ButtonTests(unittest.IsolatedAsyncioTestCase):
    async def click(self, decision="confirm", result=None, error=None, interaction=None):
        interaction = interaction or fake_interaction()
        patcher, http = fake_http(result, error)
        with patcher, patch.object(bot.log, "exception"):
            await bot.ProposalButton(decision, PID).callback(interaction)
        return interaction, http

    async def test_sends_the_discord_user_who_clicked(self):
        for decision, approve in (("confirm", True), ("cancel", False)):
            interaction, http = await self.click(decision, {"status": "applied", "answer": "ok"})
            self.assertEqual(http.post.call_args.args[0], f"http://api:8000/proposals/{PID}/decision")
            self.assertEqual(http.post.call_args.kwargs["json"],
                             {"guild_id": "123", "actor_id": "456", "approve": approve})
            self.assertEqual(http.post.call_args.kwargs["headers"]["Authorization"], "Bearer key")
            interaction.response.defer.assert_awaited_once()

    async def test_final_results_are_posted_and_remove_the_buttons(self):
        for status in ("applied", "partial", "failed", "cancelled", "stale", "expired", "withdrawn"):
            interaction, _ = await self.click(result={"status": status, "answer": "x" * 4000})
            self.assertGreater(interaction.followup.send.await_count, 1)
            self.assertTrue(all(len(c.args[0]) <= 2000 for c in interaction.followup.send.await_args_list))
            interaction.edit_original_response.assert_awaited_once_with(view=None)

    async def test_other_people_get_a_private_reply_and_buttons_stay(self):
        for status in ("forbidden", "applying"):
            interaction, _ = await self.click(result={"status": status, "answer": "no"})
            interaction.followup.send.assert_awaited_once_with("no", ephemeral=True)
            interaction.edit_original_response.assert_not_awaited()

    async def test_errors_and_bad_replies_keep_the_buttons(self):
        for options in ({"error": httpx.ConnectError("down")}, {"error": httpx.ReadTimeout("slow")},
                        {"result": {}}, {"result": None}):
            interaction, _ = await self.click(**options)
            self.assertTrue(interaction.followup.send.await_args.kwargs["ephemeral"])
            interaction.edit_original_response.assert_not_awaited()

    async def test_clicks_outside_a_server_are_ignored(self):
        interaction = fake_interaction()
        interaction.guild_id = None
        _, http = await self.click(interaction=interaction)
        http.post.assert_not_called()

    async def test_buttons_survive_a_restart(self):
        view = bot.proposal_view({"id": PID})
        self.assertIsNone(view.timeout)
        self.assertEqual([b.item.label for b in view.children], ["Confirm", "Cancel"])
        self.assertTrue(view.is_persistent())
        for child, decision in zip(view.children, ("confirm", "cancel")):
            match = bot.ProposalButton.__discord_ui_compiled_template__.fullmatch(child.item.custom_id)
            restored = await bot.ProposalButton.from_custom_id(None, child.item, match)
            self.assertEqual((restored.decision, restored.proposal_id), (decision, PID))
        self.assertIn(bot.ProposalButton.__discord_ui_compiled_template__,
                      bot.client._connection._view_store._dynamic_items)

    async def test_invalid_proposals_get_no_buttons(self):
        for value in (None, {}, "x", {"id": None}, {"id": "a" * 31}, {"id": PID + "\n"}, {"id": "../" + PID}):
            self.assertIsNone(bot.proposal_view(value), value)


class MessageTests(unittest.IsolatedAsyncioTestCase):
    async def test_buttons_go_on_the_last_part_only(self):
        channel = SimpleNamespace(send=AsyncMock())
        await bot.send_long_message(channel, "line\n" * 1000, view="view", reference=fake_message())
        calls = channel.send.await_args_list
        self.assertGreater(len(calls), 2)
        self.assertEqual(["view" in call.kwargs for call in calls], [False] * (len(calls) - 1) + [True])
        self.assertEqual(["reference" in call.kwargs for call in calls], [True] + [False] * (len(calls) - 1))

    async def test_replies_never_ping(self):
        self.assertEqual(bot.client.allowed_mentions.to_dict(), {"parse": []})

    async def test_answers_include_the_proposal(self):
        message = fake_message(created_at=SimpleNamespace(isoformat=lambda: "now"), jump_url="url")
        for data, expected in (({"answer": "hi", "proposal": {"id": PID}}, ("hi", {"id": PID})),
                               ({"answer": "hi"}, ("hi", None)), ("plain", ("plain", None))):
            patcher, _ = fake_http(data)
            with patcher:
                self.assertEqual(await bot.investigate("q", message), expected)

    async def test_only_stored_ordinary_messages_are_checked(self):
        for stored, enabled, addressed, expected in [
            (True, True, False, 1), (False, True, False, 0), (True, False, False, 0), (True, True, True, 0),
        ]:
            with patch.object(bot, "stream_message_to_graph", AsyncMock(return_value=stored)), \
                 patch.object(bot, "LLM_EXTRACTION_ENABLED", enabled), \
                 patch.object(bot, "suggest_changes", AsyncMock()) as suggest:
                await bot.process_message(fake_message(), addressed_to_bot=addressed)
            self.assertEqual(suggest.await_count, expected)

    async def test_streaming_needs_an_allowed_channel(self):
        message = fake_message(created_at=SimpleNamespace(isoformat=lambda: "now"), jump_url="url")
        for allowed, expected in (("", False), ("6", False), ("5", True), ("*", True)):
            patcher, http = fake_http({})
            with patcher, patch.dict(os.environ, {"DISCORD_ALLOWED_CHANNEL_IDS": allowed}):
                self.assertEqual(await bot.stream_message_to_graph(message), expected, allowed)
            self.assertEqual(http.post.await_count, int(expected))

    async def test_suggestions_reply_only_when_there_is_something_to_confirm(self):
        for data, replies in (({"status": "none", "proposal": None}, 0),
                              ({"status": "suggested", "answer": "Proposed", "proposal": {"id": PID}}, 1)):
            message = fake_message()
            patcher, http = fake_http(data)
            with patcher:
                await bot.suggest_changes(message)
            self.assertEqual(message.channel.send.await_count, replies)
            # The API reads the text from its own copy of the message
            self.assertEqual(http.post.call_args.kwargs["json"], {"guild_id": "123", "message_id": "1"})

    async def receive(self, message, **investigate):
        """Run on_message; returns the mocks for storing and answering."""
        with patch.object(bot, "process_message", AsyncMock()) as process, \
             patch.object(bot, "investigate", AsyncMock(**investigate)) as ask, \
             patch.object(bot.client._connection, "user", BOT_USER), patch.object(bot.log, "exception"):
            await bot.on_message(message)
            for task in list(bot._background_tasks):
                await task
        return process, ask

    async def test_ordinary_messages_are_stored_but_not_answered(self):
        message = fake_message()
        process, ask = await self.receive(message)
        process.assert_awaited_once_with(message, addressed_to_bot=False)
        ask.assert_not_awaited()
        message.channel.send.assert_not_awaited()

    async def test_mentions_are_answered_with_buttons_and_never_mined(self):
        role = SimpleNamespace(id=77)
        for changes, question in (
            ({"content": "<@999> T1 is done", "mentions": [BOT_USER]}, "T1 is done"),
            ({"content": "<@&77> hi", "role_mentions": [role],
              "guild": SimpleNamespace(id=123, name="g", self_role=role)}, "hi"),
            ({"content": "<@999>", "mentions": [BOT_USER]}, "help"),
        ):
            message = fake_message(**changes)
            message.channel.typing = MagicMock(return_value=MagicMock(
                __aenter__=AsyncMock(), __aexit__=AsyncMock(return_value=False)))
            process, ask = await self.receive(message, return_value=("Proposed", {"id": PID}))
            process.assert_awaited_once_with(message, addressed_to_bot=True)
            self.assertEqual(ask.await_args.args[0], question)
            self.assertEqual(len(message.channel.send.await_args.kwargs["view"].children), 2)

    async def test_backend_errors_get_a_reply_without_details(self):
        for error in (httpx.ConnectError("secret-host"), httpx.ReadTimeout("secret-host"), RuntimeError("secret-host")):
            message = fake_message(content="<@999> hi", mentions=[BOT_USER], reply=AsyncMock())
            message.channel.typing = MagicMock(return_value=MagicMock(
                __aenter__=AsyncMock(), __aexit__=AsyncMock(return_value=False)))
            await self.receive(message, side_effect=error)
            self.assertNotIn("secret-host", message.reply.await_args.args[0])

    async def test_bots_are_ignored(self):
        process, ask = await self.receive(fake_message(author=SimpleNamespace(bot=True, id=1)))
        process.assert_not_called()
        ask.assert_not_called()

    async def test_suggestion_errors_stay_out_of_the_channel(self):
        message = fake_message()
        patcher, _ = fake_http(error=httpx.ConnectError("down"))
        with patcher, patch.object(bot.log, "warning"):
            await bot.suggest_changes(message)
        message.channel.send.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
