"""Tests that discarded slixmpp clients stop all of their network activity.

slixmpp's ``disconnect()`` does not cancel a running connection attempt when no
transport exists. A client dropped that way keeps its own reconnect loop alive,
with a fresh DNS resolver on every pass, for as long as the process runs.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from slixmpp import ClientXMPP

from xmpp_bot import Settings, XmppBot
from xmpp_bot.exceptions import AuthenticationError, ConnectionError


def _spec_client() -> MagicMock:
    """Create a ClientXMPP mock that rejects attributes the real class lacks."""
    client = MagicMock(spec=ClientXMPP)
    client.__getitem__ = MagicMock(return_value=MagicMock())
    return client


def _handler_events(client: MagicMock) -> list[str]:
    return [call.args[0] for call in client.del_event_handler.call_args_list]


class TestCleanupClient:
    """_cleanup_client must end the client's connection attempt, not only disconnect it."""

    async def test_cancels_connection_attempt(self, bot_instance: XmppBot) -> None:
        client = _spec_client()

        bot_instance._cleanup_client(client)

        client.cancel_connection_attempt.assert_called_once()
        client.disconnect.assert_called_once()
        assert "disconnected" in _handler_events(client)

    async def test_cancels_scheduled_events(self, bot_instance: XmppBot) -> None:
        """Repeating timers (keepalive) reference the client and keep it alive forever."""
        client = _spec_client()
        client.scheduled_events = {"Ping keepalive": MagicMock(), "Whitespace Keepalive": None}

        bot_instance._cleanup_client(client)

        cancelled = [call.args[0] for call in client.cancel_schedule.call_args_list]
        assert sorted(cancelled) == ["Ping keepalive", "Whitespace Keepalive"]

    async def test_keeps_disconnect_requested_flag(self, bot_instance: XmppBot) -> None:
        bot_instance._disconnect_requested = False

        bot_instance._cleanup_client(_spec_client())

        assert bot_instance._disconnect_requested is False


class TestConnectFailureCleanup:
    """A failed first connect must not leave a client retrying in the background."""

    async def _run_connect(self, bot: XmppBot, client: MagicMock, sleep: Any) -> None:
        with (
            patch("xmpp_bot.bot.ClientXMPP", return_value=client),
            patch("xmpp_bot.bot.asyncio.sleep", new_callable=AsyncMock, side_effect=sleep),
        ):
            await bot._connect()

    async def test_timeout_cleans_up_client(self, valid_settings: Settings) -> None:
        bot = XmppBot.get_instance()
        bot._settings = valid_settings
        client = _spec_client()
        clock = iter([0, valid_settings.connect_timeout + 1])

        async def no_session(_delay: float) -> None:
            return None

        with (
            patch("xmpp_bot.bot.asyncio.get_event_loop") as mock_loop,
            pytest.raises(ConnectionError),
        ):
            mock_loop.return_value.time.side_effect = lambda: next(clock)
            await self._run_connect(bot, client, no_session)

        client.cancel_connection_attempt.assert_called_once()
        assert "disconnected" in _handler_events(client)
        assert bot._reconnect_task is None

    async def test_auth_failure_cleans_up_client(self, valid_settings: Settings) -> None:
        bot = XmppBot.get_instance()
        bot._settings = valid_settings
        client = _spec_client()

        async def fail_auth(_delay: float) -> None:
            bot._auth_error = "Authentication failed"

        with pytest.raises(AuthenticationError):
            await self._run_connect(bot, client, fail_auth)

        client.cancel_connection_attempt.assert_called_once()
        assert bot._reconnect_task is None


class TestDisconnectCleanup:
    """disconnect() must release the client whether or not a session is up."""

    async def test_disconnect_while_connecting_cancels_attempt(
        self, mock_slixmpp_modules: dict[str, Any], valid_settings: Settings
    ) -> None:
        bot = XmppBot.get_instance()
        bot._settings = valid_settings
        client = _spec_client()
        bot._client = client
        bot._initialized = True
        bot._connected = False

        bot.disconnect()

        client.cancel_connection_attempt.assert_called_once()
        assert bot._client is None

    async def test_disconnect_after_failed_initialize_stops_reconnect(
        self, mock_slixmpp_modules: dict[str, Any], valid_settings: Settings
    ) -> None:
        bot = XmppBot.get_instance()
        bot._settings = valid_settings
        client = _spec_client()
        bot._client = client
        bot._initialized = False
        reconnect_task = MagicMock()
        bot._reconnect_task = reconnect_task

        bot.disconnect()

        reconnect_task.cancel.assert_called_once()
        client.cancel_connection_attempt.assert_called_once()
        assert bot._client is None
        assert bot._reconnect_task is None
