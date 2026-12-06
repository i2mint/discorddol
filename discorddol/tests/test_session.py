"""``DiscordRest`` as a session: log in once, one event loop, close at the end. No network."""

import asyncio

import discord
import pytest

from discorddol.base import DiscordRest, Forbidden, NotFound


class _Client:
    """Stands in for ``discord.Client``: records logins, closes and the loop each call ran on."""

    instances = []

    def __init__(self):
        self.logins = self.closes = 0
        self.loops = []
        self.instances.append(self)

    async def login(self, token):
        self.logins += 1
        self.loops.append(asyncio.get_running_loop())

    async def close(self):
        self.closes += 1

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.close()

    async def fetch_guilds(self, limit=None):
        self.loops.append(asyncio.get_running_loop())
        for i in (1, 2):
            yield type("G", (), {"id": i, "name": f"g{i}"})()


@pytest.fixture
def backend():
    _Client.instances.clear()
    return DiscordRest(token="t", client_factory=_Client)


def test_without_a_session_every_call_logs_in_and_closes(backend):
    backend.guilds()
    backend.guilds()
    assert [(c.logins, c.closes) for c in _Client.instances] == [(1, 1), (1, 1)]


def test_a_session_logs_in_once_on_one_loop_and_closes_at_the_end(backend):
    with backend:
        assert backend.guilds() == [{"id": "1", "name": "g1"}, {"id": "2", "name": "g2"}]
        backend.guilds()
        backend.guilds()
    (client,) = _Client.instances
    assert (client.logins, client.closes) == (1, 1)
    assert len({id(loop) for loop in client.loops}) == 1
    assert backend._session is None


def test_sessions_nest_and_close_with_the_last_one(backend):
    with backend:
        with backend:
            backend.guilds()
        assert _Client.instances[0].closes == 0  # the outer block still holds it
        backend.guilds()
    assert _Client.instances[0].closes == 1
    assert len(_Client.instances) == 1


def test_a_failed_login_leaves_no_session(backend):
    class _Bad(_Client):
        async def login(self, token):
            raise RuntimeError("bad token")

    bad = DiscordRest(token="t", client_factory=_Bad)
    with pytest.raises(RuntimeError, match="bad token"):
        bad.open()
    assert bad._session is None and _Client.instances[-1].closes == 1


def test_the_session_closes_when_the_block_raises(backend):
    with pytest.raises(ValueError):
        with backend:
            raise ValueError("boom")
    assert _Client.instances[0].closes == 1 and backend._session is None


def _response(status):
    return type("R", (), {"status": status, "reason": "x"})()


@pytest.mark.parametrize(
    "error, translated",
    [(discord.Forbidden, Forbidden), (discord.NotFound, NotFound)],
)
def test_errors_are_translated_inside_a_session(backend, error, translated):
    async def refuse(client):
        raise error(_response(403), "nope")

    with backend:
        with pytest.raises(translated):
            backend._run(refuse)
        assert backend.guilds()  # the session survives a refused call


def test_calls_without_a_session_run_in_parallel_across_threads():
    import threading
    import time

    class _Slow(_Client):
        async def fetch_guilds(self, limit=None):
            await asyncio.sleep(0.3)
            return
            yield

    backend = DiscordRest(token="t", client_factory=_Slow)
    threads = [threading.Thread(target=backend.guilds) for _ in range(4)]
    start = time.monotonic()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert time.monotonic() - start < 0.9  # four 0.3 s calls overlap


def test_close_cancels_what_a_call_left_behind(backend):
    leftovers = []

    async def leave_a_task(client):
        leftovers.append(asyncio.ensure_future(asyncio.sleep(60)))

    with backend:
        backend._run(leave_a_task)
    assert leftovers[0].cancelled()


def test_a_failed_login_error_is_not_masked_by_a_failed_close():
    class _Bad(_Client):
        async def login(self, token):
            raise RuntimeError("bad token")

        async def close(self):
            raise OSError("close boom")

    with pytest.raises(RuntimeError, match="bad token"):
        DiscordRest(token="t", client_factory=_Bad).open()


def test_a_backend_survives_pickling_without_its_session(backend):
    import pickle

    with backend:
        clone = pickle.loads(pickle.dumps(backend))
    assert clone._session is None and clone.token == "t"


def test_export_guild_opens_only_a_discordrest_backend(tmp_path, monkeypatch):
    from discorddol import export_guild

    opened = []

    class _Backend(DiscordRest):
        def open(self):
            opened.append("in")
            return self

        def close(self):
            opened.append("out")

        def _run(self, factory):  # never reaches Discord
            raise AssertionError

        def channels(self, guild_id):
            return self._channels

        def messages(self, channel_id, **kw):
            return [{"id": "100", "content": "hi", "created_at": "2026-01-01"}]

        def threads(self, channel_id):
            return []

        def archived_threads(self, channel_id, *, private=False):
            return []

        def channel(self, channel_id):
            return {"id": channel_id}

    backend = _Backend(token="t")
    backend._channels = [{"id": "10", "name": "general", "type": "text"}]
    export_guild("1", tmp_path, backend=backend, preflight=False)
    assert opened == ["in", "out"]


def test_export_guild_leaves_a_users_own_backend_alone(tmp_path):
    from discorddol import export_guild
    from discorddol.base import DictBackend

    class _Mine(DictBackend):
        def __enter__(self):
            raise AssertionError("export_guild must not open a backend it did not make")

    export_guild(
        "1", tmp_path, backend=_Mine(channels={"1": []}), preflight=False
    )
