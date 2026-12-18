"""Stress test: failing reconnects must not accumulate clients, tasks or UDP sockets.

Uses real slixmpp and real DNS (aiodns) against ``localhost``, where no XMPP server
listens, so every attempt fails. Before the fix each failed attempt left a slixmpp
client retrying DNS + connect forever; a scheduler process collected 15,000 UDP
endpoints this way and broke DNS for the whole machine.

Runs only with XMPP_BOT_INTEGRATION=1 (tools/run_integration_tests.bat): it takes
about a minute and needs the system DNS resolver.
"""

from __future__ import annotations

import asyncio
import gc
import os
import subprocess
import sys
from dataclasses import dataclass

import pytest
from slixmpp import ClientXMPP

import xmpp_bot.bot as bot_module
from xmpp_bot import Settings, XmppBot

pytestmark = pytest.mark.skipif(
    os.environ.get("XMPP_BOT_INTEGRATION") != "1",
    reason="set XMPP_BOT_INTEGRATION=1 to run the reconnect stress test",
)

SAMPLE_SECONDS = 5.0
SAMPLES = 12
WARMUP_SAMPLES = 2
# A client and its tasks may be mid-teardown when a sample is taken.
CLIENT_LIMIT = 2
TASK_SLACK = 5
UDP_SLACK = 5


@dataclass(frozen=True)
class Snapshot:
    clients: int
    tasks: int
    udp: int | None


def _udp_endpoints() -> int | None:
    """UDP endpoints owned by this process; None where the OS cannot report them."""
    if sys.platform != "win32":
        return None
    command = (
        f"(Get-NetUDPEndpoint -OwningProcess {os.getpid()} "
        "-ErrorAction SilentlyContinue | Measure-Object).Count"
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command", command],
        capture_output=True,
        text=True,
        check=False,
    )
    return int(result.stdout.strip() or 0)


def _snapshot() -> Snapshot:
    gc.collect()
    clients = sum(1 for obj in gc.get_objects() if isinstance(obj, ClientXMPP))
    return Snapshot(clients=clients, tasks=len(asyncio.all_tasks()), udp=_udp_endpoints())


async def test_failed_reconnects_keep_resources_bounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(bot_module, "MAX_RECONNECT_DELAY", 0.5)
    bot = XmppBot.get_instance()
    bot._settings = Settings(
        jid="stress@localhost",
        password="unused",
        default_receiver="nobody@localhost",
        connect_timeout=1,
        retry_delay=0.2,
    )
    bot._initialized = True
    # Start the reconnect loop exactly as a dropped session does.
    bot._on_disconnected({})

    samples: list[Snapshot] = []
    for _ in range(SAMPLES):
        await asyncio.sleep(SAMPLE_SECONDS)
        samples.append(_snapshot())

    bot.disconnect()
    await asyncio.sleep(3)
    after = _snapshot()

    report = "\n".join(str(sample) for sample in samples) + f"\nafter disconnect: {after}"
    baseline = samples[WARMUP_SAMPLES - 1]
    steady = samples[WARMUP_SAMPLES:]
    assert max(s.clients for s in steady) <= CLIENT_LIMIT, report
    assert max(s.tasks for s in steady) <= baseline.tasks + TASK_SLACK, report
    if baseline.udp is not None:
        assert max(s.udp or 0 for s in steady) <= baseline.udp + UDP_SLACK, report
    assert after.clients == 0, report
