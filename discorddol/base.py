"""Core of discorddol: a Discord read backend and the ``Mapping`` stores over it.

The design has one hinge: **the backend**. Everything user-facing is a ``Mapping``
whose data comes from a backend object exposing five methods -- ``guilds``,
``channels``, ``threads``, ``archived_threads``, ``messages`` -- each returning plain
JSON-able dicts. The default backend (:class:`DiscordRest`) talks to the live Discord
API; swapping it for one that reads a Discord data export, or a dict of fixtures,
changes nothing above it.

The stores::

    Guilds()                       # Mapping: guild name/id -> Channels
    Channels(guild_id)             # Mapping: channel name/id -> list of message dicts
    Channels(guild_id).info        # Mapping: channel name/id -> channel metadata

so the common case reads like plain Python::

    from discorddol import Guilds

    msgs = Guilds()['Example Guild']['feedback']

``DiscordRest`` uses discord.py in REST-only mode -- it logs in over HTTP but never
opens a gateway connection. That makes every call a one-shot fetch that returns
promptly, instead of a bot process you have to keep alive and shut down.
"""

from __future__ import annotations

import asyncio
import contextlib
import operator
import os
import sys
import threading
import warnings
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Callable, Iterator, MutableMapping, Optional, Protocol, Union

__all__ = [
    "get_token",
    "message_to_dict",
    "channel_to_dict",
    "channel_kind",
    "CHANNEL_KINDS",
    "Forbidden",
    "NotFound",
    "DiscordRest",
    "DictBackend",
    "Channels",
    "Guilds",
    "as_text",
]

DFLT_TOKEN_KEY = "DISCORD_BOT_TOKEN"


# --------------------------------------------------------------------------------------
# Seam 1: where the token comes from
# --------------------------------------------------------------------------------------


def get_token(key: str = DFLT_TOKEN_KEY) -> str:
    """Resolve a Discord token: environment variable first, then the config2py store.

    Raises a :class:`RuntimeError` naming the exact fix rather than a bare ``KeyError``,
    because a missing token is the single most common first-run failure.
    """
    if value := os.environ.get(key):
        return value
    try:
        from config2py import simple_config_getter

        token = simple_config_getter()(key)
    except Exception as error:  # noqa: BLE001 -- the actionable message beats the trace
        raise RuntimeError(_missing_token_message(key)) from error
    if not token:
        raise RuntimeError(_missing_token_message(key))
    return token


def _missing_token_message(key: str) -> str:
    return (
        f"No Discord token found under {key!r}.\n"
        f"Fix it with either:\n"
        f"  export {key}=...\n"
        f'  printf %s "<token>" > ~/.config/config2py/configs/{key}\n'
        f"Get a token at https://discord.com/developers/applications "
        f"-> your app -> Bot -> Reset Token.\n"
        f'Remember to enable the "Message Content Intent" on that same Bot page, '
        f"or message bodies come back empty."
    )


# --------------------------------------------------------------------------------------
# Seam 3: the record schema
# --------------------------------------------------------------------------------------


def _iso(moment) -> Optional[str]:
    return moment.isoformat() if moment else None


def _attachment_to_dict(a) -> dict:
    return {"filename": a.filename, "url": a.url, "size": a.size, "id": str(a.id)}


def _sticker_to_dict(sticker) -> dict:
    return {
        "id": str(sticker.id),
        "name": sticker.name,
        "format": str(sticker.format),
        "url": sticker.url,
    }


def _poll_to_dict(poll) -> Optional[dict]:
    """A poll's question, answers (with vote counts) and settings; ``None`` if no poll."""
    if poll is None:
        return None
    return {
        "question": poll.question,
        "answers": [
            {
                "id": answer.id,
                "text": answer.text,
                "emoji": str(answer.emoji) if answer.emoji else None,
                "vote_count": answer.vote_count,
            }
            for answer in poll.answers
        ],
        "multiple": poll.multiple,
        "expires_at": _iso(poll.expires_at),
        "finalized": poll.is_finalized(),
        "total_votes": poll.total_votes,
    }


def _snapshot_to_dict(snapshot) -> dict:
    """What a forwarded message carried: the original's content, not the forwarder's."""
    return {
        "content": snapshot.content,
        "created_at": _iso(snapshot.created_at),
        "edited_at": _iso(snapshot.edited_at),
        "attachments": [_attachment_to_dict(a) for a in snapshot.attachments],
        "embeds": [e.to_dict() for e in snapshot.embeds],
        "stickers": [_sticker_to_dict(s) for s in snapshot.stickers],
        "type": str(snapshot.type),
    }


def _author_role_ids(author) -> list[str]:
    """Role ids of a guild ``Member`` author (the default role excluded); ``[]`` otherwise.

    ``roles`` only resolves roles discord.py has cached, which a REST-only client may not
    have; the member's raw role ids (``_roles``) are the fallback.
    """
    roles = getattr(author, "roles", None)
    if roles:
        return [
            str(r.id)
            for r in roles
            if not (hasattr(r, "is_default") and r.is_default())
        ]
    return [str(i) for i in getattr(author, "_roles", None) or ()]


def message_to_dict(message) -> dict:
    """Serialize a ``discord.Message`` to a plain, JSON-safe dict.

    A message that is only a sticker, a poll or a forward has no text, attachments or
    embeds of its own, so those live under ``stickers``, ``poll`` (``None`` when the
    message has none) and ``forwarded`` (one entry per forwarded message, which is how
    Discord holds a forward: a snapshot of the original).
    """
    return {
        "id": str(message.id),
        "channel_id": str(message.channel.id),
        "created_at": message.created_at.isoformat(),
        "edited_at": _iso(message.edited_at),
        "author": {
            "id": str(message.author.id),
            "name": message.author.name,
            "display_name": getattr(
                message.author, "display_name", message.author.name
            ),
            "bot": message.author.bot,
            # Only a guild ``Member`` has roles; a ``User`` (a DM, a webhook) has none.
            "role_ids": _author_role_ids(message.author),
        },
        "content": message.content,
        "clean_content": message.clean_content,
        "attachments": [_attachment_to_dict(a) for a in message.attachments],
        "embeds": [e.to_dict() for e in message.embeds],
        "stickers": [_sticker_to_dict(s) for s in message.stickers],
        "poll": _poll_to_dict(getattr(message, "poll", None)),
        # ``message_snapshots`` needs discord.py 2.5; older versions have no forwards.
        "forwarded": [
            _snapshot_to_dict(s)
            for s in getattr(message, "message_snapshots", None) or ()
        ],
        "reactions": [
            {"emoji": str(r.emoji), "count": r.count} for r in message.reactions
        ],
        "reply_to": (
            str(message.reference.message_id)
            if message.reference and message.reference.message_id
            else None
        ),
        "pinned": message.pinned,
        "type": str(message.type),
        "jump_url": message.jump_url,
    }


def channel_to_dict(channel) -> dict:
    """Serialize a channel or thread to a plain dict.

    A direct-message channel (a DM, or a group DM) also carries ``recipients``, the ids
    of the users in it other than the bot, and ``me_id``, the bot's own user id (when
    known), so its audience can be read off the record.
    """
    guild = getattr(channel, "guild", None)
    is_thread = type(channel).__name__ == "Thread"
    record = {
        "id": str(channel.id),
        "name": getattr(channel, "name", None),
        "type": str(getattr(channel, "type", type(channel).__name__)),
        # A thread's category is its parent's, which discord.py looks up in a cache
        # that REST-only mode never fills, and it raises rather than return None.
        "category": (
            None
            if is_thread
            else getattr(getattr(channel, "category", None), "name", None)
        ),
        "topic": getattr(channel, "topic", None),
        "created_at": (
            channel.created_at.isoformat()
            if getattr(channel, "created_at", None)
            else None
        ),
        "guild_id": str(guild.id) if guild else None,
        "guild_name": getattr(guild, "name", None),
        "parent_id": str(channel.parent_id)
        if getattr(channel, "parent_id", None)
        else None,
        "is_thread": is_thread,
        "archived": getattr(channel, "archived", None),
        "last_message_id": (
            str(channel.last_message_id)
            if getattr(channel, "last_message_id", None)
            else None
        ),
    }
    if channel_kind(record) in DIRECT_KINDS:
        record["recipients"] = [
            str(user.id) for user in getattr(channel, "recipients", None) or ()
        ]
        me = getattr(channel, "me", None)
        record["me_id"] = str(me.id) if getattr(me, "id", None) else None
    return record


#: Discord's channel type (``str(channel.type)``) -> the kind discorddol reports.
CHANNEL_KINDS = {
    "text": "text",
    "news": "announcement",
    "forum": "forum",
    "media": "media",
    "public_thread": "thread",
    "private_thread": "thread",
    "news_thread": "thread",
    "category": "category",
    "voice": "voice",
    "stage_voice": "stage",
    "private": "dm",
    "group": "group_dm",
}

#: Kinds of direct-message channel: no guild, and the people in them are listed.
DIRECT_KINDS = frozenset({"dm", "group_dm"})

#: Kinds with no message history of their own: a forum's messages are in its posts,
#: which are threads, and a category only groups other channels.
NO_HISTORY_KINDS = frozenset({"category", "forum", "media"})


def channel_kind(record: dict) -> str:
    """The kind of a channel record: ``'text'``, ``'announcement'``, ``'forum'``, ...

    A record without a type counts as a text channel, which is what a hand-written
    fixture usually means. An unknown type comes back as it is.

    >>> channel_kind({'type': 'news'})
    'announcement'
    >>> channel_kind({'type': 'ChannelType.stage_voice'})
    'stage'
    >>> channel_kind({'id': '10'})
    'text'
    >>> channel_kind({'type': 'ChannelType.private'})
    'dm'
    """
    raw = str(record.get("type") or "text").rsplit(".", 1)[-1]
    return CHANNEL_KINDS.get(raw, raw)


# --------------------------------------------------------------------------------------
# Seam 2: the backend
# --------------------------------------------------------------------------------------


class Forbidden(PermissionError):
    """Discord refused a request (HTTP 403): the bot's role lacks a permission for it."""


class NotFound(LookupError):
    """Discord has no such object (HTTP 404), or does not show it to the bot."""


class Backend(Protocol):
    """What a discorddol backend must provide. Six methods, all returning plain dicts.

    ``channels`` lists a guild's channels together with its active threads. A backend
    raises a :class:`PermissionError` (such as :class:`Forbidden`) when it is refused
    and :class:`NotFound` when the object is gone, so code above the backend can handle
    both without knowing which backend it has.
    """

    def guilds(self) -> list[dict]: ...
    def channels(self, guild_id: str) -> list[dict]: ...
    def channel(self, channel_id: str) -> dict: ...
    def threads(self, channel_id: str) -> list[dict]: ...
    def archived_threads(
        self, channel_id: str, *, private: bool = False
    ) -> list[dict]: ...
    def messages(self, channel_id: str, **kwargs) -> list[dict]: ...


#: Mentions allowed by default in :meth:`DiscordRest.send_message`: user mentions only.
DFLT_ALLOWED_MENTIONS = {"everyone": False, "roles": False}


def _mention_targets(value):
    """``True``/``False`` pass through; a list of ids becomes ``discord.Object`` s."""
    import discord

    if isinstance(value, bool):
        return value
    if isinstance(value, (str, bytes)):
        raise TypeError(f"expected True, False or a list of ids, got {value!r}")
    return [discord.Object(id=int(v)) for v in value]


def _allowed_mentions(spec):
    """A ``discord.AllowedMentions`` from one, or from a dict (``None`` = the safe default)."""
    import discord

    if isinstance(spec, discord.AllowedMentions):
        return spec
    # Merge over the safe default: naming ``users`` must not re-enable @everyone/roles.
    spec = {**DFLT_ALLOWED_MENTIONS, **(spec or {})}
    unknown = set(spec) - {"everyone", "roles", "users", "replied_user"}
    if unknown:
        raise ValueError(f"Unknown allowed_mentions keys: {sorted(unknown)}")
    resolved = {
        k: (_mention_targets(v) if k in ("users", "roles") else v)
        for k, v in spec.items()
    }
    return discord.AllowedMentions(**resolved)


def _send_kwargs(channel_id, *, allowed_mentions=None, reply_to=None) -> dict:
    """The keyword arguments ``channel.send`` gets for these options."""
    import discord

    kwargs = {"allowed_mentions": _allowed_mentions(allowed_mentions)}
    if reply_to is not None:
        kwargs["reference"] = discord.MessageReference(
            message_id=int(reply_to),
            channel_id=int(channel_id),
            fail_if_not_exists=False,
        )
    return kwargs


def _close_loop(loop) -> None:
    """Close ``loop`` the way ``asyncio.run`` does: cancel what is left, finish async
    generators and the default executor, then close."""
    try:
        pending = asyncio.all_tasks(loop)
        for task in pending:
            task.cancel()
        if pending:
            loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
        loop.run_until_complete(loop.shutdown_asyncgens())
        loop.run_until_complete(loop.shutdown_default_executor())
    finally:
        loop.close()


def _rest_only_client():
    import discord

    return discord.Client(intents=discord.Intents.none())


class DiscordRest:
    """Live Discord backend: discord.py in REST-only mode (login, no gateway).

    Each call logs in, runs and closes by default. Use the backend as a context
    manager to log in once and run every call on one event loop, which is what a
    large export wants (``export_guild`` does it for you):

    >>> with DiscordRest(token='fake') as backend:  # doctest: +SKIP
    ...     backend.guilds(); backend.channels('1')

    >>> backend = DiscordRest(token='fake')  # no network happens until a call is made
    >>> backend.token
    'fake'
    """

    def __init__(
        self,
        *,
        token: Optional[str] = None,
        message_to_dict: Callable[[Any], dict] = message_to_dict,
        client_factory: Optional[Callable[[], Any]] = None,
    ):
        self._token = token
        self.message_to_dict = message_to_dict
        self._client_factory = client_factory or _rest_only_client
        self._session = None  # (event loop, logged-in client) while open
        self._depth = 0  # how many ``with`` blocks (or open() calls) hold the session
        self._lock = threading.RLock()

    @property
    def token(self) -> str:
        """The token, resolved lazily so constructing a backend never needs credentials."""
        if self._token is None:
            self._token = get_token()
        return self._token

    # -- session: log in once, one event loop, close at the end -------------------

    def open(self) -> "DiscordRest":
        """Log in once and keep one client and event loop for every call until
        :meth:`close`. Nested ``open`` calls share the session; it closes when the
        last one does. Without a session each call logs in and closes by itself.
        The methods are synchronous: never call them from inside a running event loop."""
        with self._lock:
            if self._session is None:
                loop = asyncio.new_event_loop()
                client = self._client_factory()
                try:
                    loop.run_until_complete(client.login(self.token))
                except BaseException:
                    with contextlib.suppress(
                        Exception
                    ):  # the login error is the one to see
                        loop.run_until_complete(client.close())
                    loop.close()
                    raise
                self._session = (loop, client)
            self._depth += 1
        return self

    def close(self) -> None:
        """Release one hold on the session; the last release closes the client and loop."""
        with self._lock:
            if self._session is None:
                return
            self._depth -= 1
            if self._depth > 0:
                return
            loop, client = self._session
            self._session = None
            try:
                loop.run_until_complete(client.close())
            finally:
                _close_loop(loop)

    def __getstate__(self):
        state = dict(self.__dict__)
        state.update(_session=None, _depth=0, _lock=None)  # a session is not picklable
        return state

    def __setstate__(self, state):
        self.__dict__.update(state)
        self._lock = threading.RLock()

    def __enter__(self) -> "DiscordRest":
        return self.open()

    def __exit__(self, *exc_info) -> None:
        self.close()

    def _run(self, coro_factory):
        """Run one interaction: on the open session, else log in, run, close.

        No gateway connection is opened. Discord's 403 and 404 are re-raised as
        :class:`Forbidden` and :class:`NotFound`, so callers can handle them without
        importing discord.py.
        """
        import discord

        token = (
            self.token
        )  # read first, so a missing token fails outside the event loop

        async def one_shot():
            client = self._client_factory()
            async with client:
                await client.login(token)
                return await coro_factory(client)

        try:
            with self._lock:
                session = self._session
                if session is not None:
                    # One event loop: session calls run one at a time.
                    return session[0].run_until_complete(coro_factory(session[1]))
            return asyncio.run(one_shot())  # no session: independent calls, no lock
        except discord.Forbidden as error:
            raise Forbidden(
                f"Discord refused the request (403): {error.text}"
            ) from error
        except discord.NotFound as error:
            raise NotFound(
                f"Discord found nothing there (404): {error.text}"
            ) from error

    def guilds(self) -> list[dict]:
        """List servers the bot has been added to."""

        async def fetch(client):
            return [
                {"id": str(g.id), "name": g.name}
                async for g in client.fetch_guilds(limit=200)
            ]

        return self._run(fetch)

    def channels(self, guild_id: str) -> list[dict]:
        """List a guild's channels, including its currently active threads."""

        async def fetch(client):
            guild = await client.fetch_guild(int(guild_id))
            found = list(await guild.fetch_channels())
            found.extend(await guild.active_threads())
            return [channel_to_dict(c) for c in found]

        return self._run(fetch)

    def channel(self, channel_id: str) -> dict:
        """Look up one channel, thread or DM by id (see :func:`channel_to_dict`).

        Tells a DM (:func:`channel_kind` ``'dm'``, with its ``recipients``) from a
        server channel (with its ``guild_id``). A channel the bot cannot see raises
        :class:`NotFound` or :class:`Forbidden`.
        """

        async def fetch(client):
            return channel_to_dict(await client.fetch_channel(int(channel_id)))

        return self._run(fetch)

    def threads(self, channel_id: str) -> list[dict]:
        """List a channel's threads, archived ones included -- often where the content is."""

        async def fetch(client):
            channel = await client.fetch_channel(int(channel_id))
            found = []
            if hasattr(channel, "archived_threads"):
                found.extend([t async for t in channel.archived_threads(limit=None)])
            guild = getattr(channel, "guild", None)
            if guild is not None:
                found.extend(
                    [
                        t
                        for t in await guild.active_threads()
                        if t.parent_id == channel.id
                    ]
                )
            return [channel_to_dict(t) for t in found]

        return self._run(fetch)

    def archived_threads(self, channel_id: str, *, private: bool = False) -> list[dict]:
        """List a channel's archived threads: the public ones, or the private ones.

        Listing private archived threads needs the Manage Threads permission; without it
        Discord answers 403, raised as :class:`Forbidden`. Only text channels hold
        private threads, so ``private=True`` on any other channel returns an empty list.
        """
        import discord

        async def fetch(client):
            channel = await client.fetch_channel(int(channel_id))
            if not hasattr(channel, "archived_threads"):
                return []
            if not private:
                return [
                    channel_to_dict(t)
                    async for t in channel.archived_threads(limit=None)
                ]
            if getattr(channel, "type", None) != discord.ChannelType.text:
                return []
            return [
                channel_to_dict(t)
                async for t in channel.archived_threads(limit=None, private=True)
            ]

        return self._run(fetch)

    def messages(
        self,
        channel_id: str,
        *,
        limit: Optional[int] = None,
        after: Optional[Union[datetime, str, int]] = None,
        before: Optional[Union[datetime, str, int]] = None,
        oldest_first: bool = True,
    ) -> list[dict]:
        """Fetch a channel's message history. ``limit=None`` means the whole thing.

        ``after`` and ``before`` take a datetime or a message id, so the id of the last
        message already stored works as a cursor.
        """
        import discord

        def bound(value):
            if value is None or isinstance(value, datetime):
                return value
            return discord.Object(id=int(value))

        async def fetch(client):
            channel = await client.fetch_channel(int(channel_id))
            if not hasattr(channel, "history"):
                raise TypeError(
                    f"Channel {channel_id} is a {channel.type} channel, which has no "
                    f"message history of its own. A forum's messages are in its "
                    f"posts: list them with threads() or archived_threads()."
                )
            return [
                self.message_to_dict(m)
                async for m in channel.history(
                    limit=limit,
                    after=bound(after),
                    before=bound(before),
                    oldest_first=oldest_first,
                )
            ]

        return self._run(fetch)

    def send_message(
        self,
        channel_id: str,
        text: str,
        *,
        allowed_mentions: Any = None,
        reply_to: Optional[str] = None,
    ) -> dict:
        """Post a message to a channel. The one write operation; needs Send Messages.

        Read access is what discorddol is for -- this exists so that acting on what you
        read does not require a second library.

        Args:
            allowed_mentions: which mentions in ``text`` Discord may turn into pings: a
                ``discord.AllowedMentions`` or a dict such as
                ``{"everyone": False, "roles": False, "users": ["123"]}`` (``users`` and
                ``roles`` take ``True``/``False`` or a list of ids). The default,
                :data:`DFLT_ALLOWED_MENTIONS`, blocks ``@everyone``, ``@here`` and role
                mentions, so relaying quoted text cannot ping a whole server.
            reply_to: id of a message in this channel to answer (a Discord reply).
        """
        kwargs = _send_kwargs(
            channel_id, allowed_mentions=allowed_mentions, reply_to=reply_to
        )

        async def send(client):
            channel = await client.fetch_channel(int(channel_id))
            return self.message_to_dict(await channel.send(text, **kwargs))

        return self._run(send)


class DictBackend:
    """In-memory backend over plain dicts. Real enough for tests, fixtures and exports.

    >>> backend = DictBackend(
    ...     guilds=[{'id': '1', 'name': 'Example Guild'}],
    ...     channels={'1': [{'id': '10', 'name': 'dev'}]},
    ...     messages={'10': [{'id': '100', 'content': 'hi'}]},
    ... )
    >>> backend.guilds()
    [{'id': '1', 'name': 'Example Guild'}]
    >>> backend.messages('10')
    [{'id': '100', 'content': 'hi'}]
    """

    def __init__(
        self,
        *,
        guilds: Optional[list[dict]] = None,
        channels: Optional[Mapping] = None,
        messages: Optional[Mapping] = None,
        threads: Optional[Mapping] = None,
    ):
        self._guilds = list(guilds or ())
        self._channels = dict(channels or {})
        self._messages = dict(messages or {})
        self._threads = dict(threads or {})

    def guilds(self) -> list[dict]:
        return list(self._guilds)

    def channels(self, guild_id: str) -> list[dict]:
        return list(self._channels.get(str(guild_id), ()))

    def channel(self, channel_id: str) -> dict:
        """The stored record of one channel or thread, wherever it is stored.

        DMs belong to no guild: store them under any key, ``'@me'`` by convention.

        >>> backend = DictBackend(channels={
        ...     '1': [{'id': '10', 'name': 'dev', 'guild_id': '1'}],
        ...     '@me': [{'id': '50', 'type': 'private', 'recipients': ['7']}],
        ... })
        >>> backend.channel('10')['name']
        'dev'
        >>> channel_kind(backend.channel(50))
        'dm'
        """
        wanted = str(channel_id)
        for records in (*self._channels.values(), *self._threads.values()):
            for record in records:
                if str(record.get("id")) == wanted:
                    return dict(record)
        raise NotFound(f"no channel {wanted} in this DictBackend")

    def threads(self, channel_id: str) -> list[dict]:
        return list(self._threads.get(str(channel_id), ()))

    def archived_threads(self, channel_id: str, *, private: bool = False) -> list[dict]:
        """The threads under ``channel_id`` marked ``archived``: public, or private ones.

        >>> backend = DictBackend(threads={'10': [
        ...     {'id': '20', 'type': 'public_thread', 'archived': True},
        ...     {'id': '21', 'type': 'private_thread', 'archived': True},
        ...     {'id': '22', 'type': 'public_thread'},
        ... ]})
        >>> [t['id'] for t in backend.archived_threads('10')]
        ['20']
        >>> [t['id'] for t in backend.archived_threads('10', private=True)]
        ['21']
        """
        return [
            thread
            for thread in self.threads(channel_id)
            if thread.get("archived")
            and str(thread.get("type", "")).endswith("private_thread") == private
        ]

    def messages(
        self,
        channel_id: str,
        *,
        limit: Optional[int] = None,
        after: Optional[Union[datetime, str, int]] = None,
        before: Optional[Union[datetime, str, int]] = None,
        oldest_first: bool = True,
        **kwargs,
    ) -> list[dict]:
        """Stored messages, filtered the way :meth:`DiscordRest.messages` filters them.

        Messages are stored oldest first. ``after`` and ``before`` take a message id,
        compared as a Discord snowflake (an integer), or a datetime, compared with each
        message's ``created_at``. Other keyword arguments are accepted and ignored.

        >>> backend = DictBackend(messages={'10': [{'id': '1'}, {'id': '2'}, {'id': '3'}]})
        >>> [m['id'] for m in backend.messages('10', after='1', limit=1)]
        ['2']
        >>> [m['id'] for m in backend.messages('10', oldest_first=False, limit=1)]
        ['3']
        """

        def position(message, bound):
            """Where a message sits, and the bound, in comparable terms.

            A naive datetime is taken as local time, as discord.py takes it.
            """
            if isinstance(bound, datetime):
                created = datetime.fromisoformat(message["created_at"])
                return created.astimezone(), bound.astimezone()
            return int(message["id"]), int(bound)

        found = list(self._messages.get(str(channel_id), ()))
        if after is not None:
            found = [m for m in found if operator.gt(*position(m, after))]
        if before is not None:
            found = [m for m in found if operator.lt(*position(m, before))]
        if not oldest_first:
            found.reverse()
        return found if limit is None else found[:limit]


def _last_message_id(messages) -> Optional[str]:
    """The id of the newest of ``messages`` (ids are snowflakes: they grow with time).

    >>> _last_message_id([{'id': '9'}, {'id': '12'}, {'id': '10'}])
    '12'
    >>> _last_message_id([{'id': 'x'}]) is None
    True
    """
    ids = [m.get("id") for m in messages]
    ids = [str(i) for i in ids if str(i).isdigit()]
    return max(ids, key=int) if ids else None


def _dflt_backend(backend, token):
    return DiscordRest(token=token) if backend is None else backend


# --------------------------------------------------------------------------------------
# The stores
# --------------------------------------------------------------------------------------


class _PlainKeyError(KeyError):
    """A ``KeyError`` that prints its message as it is, without the quotes of a key."""

    def __str__(self) -> str:
        return str(self.args[0]) if len(self.args) == 1 else super().__str__()


def _resolve_key(records: Mapping, key: str, *, kind: str) -> Optional[str]:
    """The store key of ``key``: a store key, an id, or a name only one record has.

    A name several records share (two channels, a forum post titled as a channel)
    raises ``KeyError`` naming their ids, rather than picking one of them.
    Returns ``None`` when nothing matches.
    """
    if key in records:
        return key
    for store_key, record in records.items():
        if record["id"] == key:
            return store_key
    named = [k for k, record in records.items() if record.get("name") == key]
    if len(named) > 1:
        ids = sorted(records[k]["id"] for k in named)
        raise _PlainKeyError(
            f"Several {kind}s are named {key!r}; use one of the ids {ids}"
        )
    return named[0] if named else None


def _fetch_errors() -> tuple:
    """The errors of a fetch that has merely failed (network, HTTP, permissions).

    Anything else, such as a ``TypeError`` from a backend that does not take ``after``,
    or the ``RuntimeError`` of a missing token, is not a failed fetch and is raised.
    """
    errors: tuple = (OSError, asyncio.TimeoutError, NotFound)  # Forbidden is an OSError
    try:
        import aiohttp
        import discord
    except ImportError:
        return errors
    return errors + (discord.DiscordException, aiohttp.ClientError)


def _warn_at_caller(message: str) -> None:
    """Warn, pointing at the first frame outside this module and ``collections.abc``.

    A fixed ``stacklevel`` points at the caller for ``channels[key]`` but inside
    ``collections.abc`` for ``.get()``, ``.values()`` and ``.items()``.
    """
    own = {__name__, "_collections_abc", "collections.abc"}
    level, frame = 1, sys._getframe(1)
    while frame is not None and frame.f_globals.get("__name__") in own:
        level, frame = level + 1, frame.f_back
    warnings.warn(message, stacklevel=level + 1)


class _ChannelInfo(Mapping):
    """Mapping: channel name (or id) -> channel metadata dict."""

    def __init__(self, channels: "Channels"):
        self._channels = channels

    def __getitem__(self, key) -> dict:
        return self._channels._records()[self._channels._resolve(key)]

    def __iter__(self) -> Iterator[str]:
        return iter(self._channels)

    def __len__(self) -> int:
        return len(self._channels)


class Channels(Mapping):
    """Mapping of one guild's channels: key -> list of message dicts.

    Keys are channel names when unambiguous, and channel ids otherwise. Lookup accepts
    either form, plus a leading ``#``, so ``channels['#dev']`` and ``channels['dev']``
    and ``channels['10']`` all work.

    With a ``cache_store``, a read returns a new list, but its message dicts are the
    cache's own when the store keeps objects in memory (a ``dict``): copy a message
    before changing it. A store that serializes (``JsonFiles``) hands out fresh ones.

    A forum or a category has no messages of its own, so it maps to an empty list; with
    ``include_threads=True`` a forum maps to the messages of its posts.

    >>> backend = DictBackend(
    ...     channels={'1': [{'id': '10', 'name': 'dev'}, {'id': '11', 'name': 'feedback'}]},
    ...     messages={'10': [{'id': '100', 'content': 'hi'}]},
    ... )
    >>> channels = Channels('1', backend=backend)
    >>> sorted(channels)
    ['dev', 'feedback']
    >>> channels['dev']
    [{'id': '100', 'content': 'hi'}]
    >>> channels.info['dev']['id']
    '10'
    """

    def __init__(
        self,
        guild_id: str,
        *,
        backend: Optional[Backend] = None,
        token: Optional[str] = None,
        cache_store: Optional[MutableMapping] = None,
        include_threads: bool = False,
        **message_kwargs,
    ):
        self.guild_id = str(guild_id)
        self.backend = _dflt_backend(backend, token)
        self.cache_store = cache_store
        self.include_threads = include_threads
        self.message_kwargs = message_kwargs
        self._records_cache: Optional[dict] = None
        self.info = _ChannelInfo(self)

    def _records(self) -> dict:
        """key -> channel record. Fetched once per instance; call ``refresh`` to redo."""
        if self._records_cache is None:
            records = self.backend.channels(self.guild_id)
            by_name: dict[str, list] = {}
            for record in records:
                by_name.setdefault(record.get("name") or record["id"], []).append(
                    record
                )
            self._records_cache = {
                (name if len(group) == 1 else group[i]["id"]): group[i]
                for name, group in by_name.items()
                for i in range(len(group))
            }
        return self._records_cache

    def refresh(self) -> "Channels":
        """Drop the cached channel listing so the next access refetches it."""
        self._records_cache = None
        return self

    def _resolve(self, key) -> str:
        """Map a user-supplied key (name, '#name', or id) onto a store key."""
        key = str(key).lstrip("#")
        records = self._records()
        store_key = _resolve_key(records, key, kind="channel")
        if store_key is not None:
            return store_key
        raise _PlainKeyError(
            f"No channel {key!r} in guild {self.guild_id}. "
            f"Available: {sorted(records)[:20]}" + ("..." if len(records) > 20 else "")
        )

    def __getitem__(self, key) -> list[dict]:
        record = self._records()[self._resolve(key)]
        if self.cache_store is None or not self._reads_whole_channels():
            return self._fetch(record)  # a part of a channel is not cached
        # the cache holds a channel oldest first, whatever order reads ask for
        newest_first = not self.include_threads and not self.message_kwargs.get(
            "oldest_first", True
        )

        def in_read_order(messages):  # (a new list: the cache's is never handed out)
            return messages[::-1] if newest_first else list(messages)

        cache_key = record["id"] + ("+threads" if self.include_threads else "")
        try:
            cached = self.cache_store.get(cache_key)
        except KeyError:  # a store whose get() raises for a missing key
            cached = None
        except Exception as error:  # an unreadable store: fetch as if it were empty
            _warn_at_caller(
                f"Could not read channel {record['id']} from the cache ({error!r}); "
                "fetching it."
            )
            cached = None
        last_id = _last_message_id(cached) if cached else None
        if last_id is None:
            messages = in_read_order(self._fetch(record))
        else:  # the cached read, and what was posted since
            try:
                newer = in_read_order(self._fetch(record, after=last_id))
            except (
                _fetch_errors()
            ) as error:  # offline, forbidden...: the cache still serves
                _warn_at_caller(
                    f"Could not fetch the newer messages of channel {record['id']} "
                    f"({error!r}); returning the cached ones."
                )
                return in_read_order(cached)
            if not newer:
                return in_read_order(cached)
            messages = list(cached) + newer
            if self.include_threads:
                messages.sort(key=lambda m: m.get("created_at") or "")
        try:
            self.cache_store[cache_key] = messages
        except Exception as error:  # a missing folder, a full disk...: keep the fetch
            _warn_at_caller(
                f"Could not write channel {record['id']} to the cache ({error!r}); "
                "returning the fetched messages."
            )
        return in_read_order(messages)

    def _reads_whole_channels(self) -> bool:
        """Whether reads take whole channels (no ``limit``, ``after`` or ``before``)."""
        return all(
            self.message_kwargs.get(bound) is None
            for bound in ("limit", "after", "before")
        )

    def _fetch(self, record: dict, *, after=None) -> list[dict]:
        """The channel's messages (and its threads', if asked), after ``after`` if given."""
        channel_id = record["id"]
        kwargs = dict(self.message_kwargs)
        if after is not None:
            kwargs["after"] = after
        if channel_kind(record) in NO_HISTORY_KINDS:
            messages = []
        else:
            messages = list(self.backend.messages(channel_id, **kwargs))
        if self.include_threads:
            for thread in self.backend.threads(channel_id):
                messages.extend(self.backend.messages(thread["id"], **kwargs))
            messages.sort(key=lambda m: m.get("created_at") or "")
        return messages

    def __iter__(self) -> Iterator[str]:
        return iter(self._records())

    def __len__(self) -> int:
        return len(self._records())

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.guild_id!r})"


class Guilds(Mapping):
    """Mapping of the servers the bot can see: key -> :class:`Channels`.

    Keys are guild names when unambiguous, ids otherwise; lookup accepts either.

    >>> backend = DictBackend(
    ...     guilds=[{'id': '1', 'name': 'Example Guild'}],
    ...     channels={'1': [{'id': '10', 'name': 'dev'}]},
    ...     messages={'10': [{'id': '100', 'content': 'hi'}]},
    ... )
    >>> guilds = Guilds(backend=backend)
    >>> list(guilds)
    ['Example Guild']
    >>> guilds['Example Guild']['dev']
    [{'id': '100', 'content': 'hi'}]
    """

    def __init__(
        self,
        *,
        backend: Optional[Backend] = None,
        token: Optional[str] = None,
        cache_store: Optional[MutableMapping] = None,
        **channels_kwargs,
    ):
        self.backend = _dflt_backend(backend, token)
        self.cache_store = cache_store
        self.channels_kwargs = channels_kwargs
        self._records_cache: Optional[dict] = None

    def _records(self) -> dict:
        if self._records_cache is None:
            records = self.backend.guilds()
            by_name: dict[str, list] = {}
            for record in records:
                by_name.setdefault(record.get("name") or record["id"], []).append(
                    record
                )
            self._records_cache = {
                (name if len(group) == 1 else group[i]["id"]): group[i]
                for name, group in by_name.items()
                for i in range(len(group))
            }
        return self._records_cache

    def _resolve(self, key) -> str:
        key = str(key)
        records = self._records()
        store_key = _resolve_key(records, key, kind="guild")
        if store_key is not None:
            return store_key
        raise _PlainKeyError(f"No guild {key!r}. Available: {sorted(records)}")

    def __getitem__(self, key) -> Channels:
        record = self._records()[self._resolve(key)]
        return Channels(
            record["id"],
            backend=self.backend,
            cache_store=self.cache_store,
            **self.channels_kwargs,
        )

    def __iter__(self) -> Iterator[str]:
        return iter(self._records())

    def __len__(self) -> int:
        return len(self._records())


# --------------------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------------------


def _extras_lines(m) -> list[str]:
    """One-line forms of what a message carries beyond text: attachments, stickers, poll, forwards."""
    lines = [f"[attachment: {a['filename']}]" for a in m.get("attachments") or ()]
    lines += [f"[sticker: {s['name']}]" for s in m.get("stickers") or ()]
    if poll := m.get("poll"):
        answers = " | ".join(a["text"] for a in poll.get("answers") or ())
        lines.append(f"[poll: {poll['question']} -- {answers}]")
    for fwd in m.get("forwarded") or ():
        content = " ".join((fwd.get("content") or "").split())
        extras = " ".join(_extras_lines(fwd))
        lines.append(f"[forwarded: {' '.join(filter(None, (content, extras)))}]")
    return lines


def as_text(messages, *, with_timestamps: bool = True) -> str:
    """Render message dicts as a readable transcript -- the form you feed to an LLM.

    >>> print(as_text([{'created_at': '2026-09-04T10:00:00',
    ...                 'author': {'display_name': 'ada'},
    ...                 'clean_content': 'hello'}]))
    [2026-09-04T10:00] ada: hello

    Stickers, polls and forwards each get a one-line form, so a message made only of
    one of them is not blank:

    >>> print(as_text([{'author': {'display_name': 'ada'}, 'stickers': [{'name': 'wave'}],
    ...                 'poll': {'question': 'Lunch?', 'answers': [{'text': 'yes'}, {'text': 'no'}]},
    ...                 'forwarded': [{'content': 'original text'}]}],
    ...               with_timestamps=False))
    ada:
        [sticker: wave]
        [poll: Lunch? -- yes | no]
        [forwarded: original text]
    """

    def line(m):
        who = (m.get("author") or {}).get("display_name", "?")
        body = m.get("clean_content") or m.get("content") or ""
        for extra in _extras_lines(m):
            body += f"\n    {extra}"
        stamp = f"[{(m.get('created_at') or '')[:16]}] " if with_timestamps else ""
        return f"{stamp}{who}:{'' if body.startswith(chr(10)) else ' '}{body}"

    return "\n".join(map(line, messages))
