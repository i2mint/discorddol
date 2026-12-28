# discorddol

Read a Discord server the way you read a dict.

```python
from discorddol import Guilds, as_text

guilds = Guilds()  # servers your bot can see
channels = guilds["Example Guild"]  # Mapping: channel name -> messages
messages = channels["feedback"]  # list of plain dicts
print(as_text(messages))  # readable transcript
```

Or from the command line:

```bash
discorddol guilds
discorddol channels "Example Guild" --names-only
discorddol transcript "Example Guild" feedback
discorddol export-channel "Example Guild" feedback --out-dir ~/Downloads/discord
discorddol export-guild "Example Guild" --out-dir ~/discord/example-guild
```

## Install

```bash
pip install discorddol
```

## Setting up the bot (five minutes, once)

`discorddol` reads Discord through a bot account. You create it; someone with *Manage Server* on the target server invites it.

1. Go to the [Discord developer portal](https://discord.com/developers/applications) and click **New Application**.
2. **Bot** tab → *Reset Token* → copy the token.
3. **Bot** tab → *Privileged Gateway Intents* → enable **Message Content Intent**. Without this, every message body comes back empty. Leave Presence and Server Members off; `discorddol` does not use them.
4. **Bot** tab → turn **off** *Public Bot*, so only you can invite it.
5. **OAuth2 → URL Generator** → scope `bot`, permissions **View Channels** and **Read Message History** (add **Send Messages** if you want `post-message`, and **Manage Threads** if `export-guild` should include private archived threads; Manage Threads also lets the bot archive and delete threads). Adding a permission later means generating a new invite URL and getting it re-authorized, so pick them now.
6. Open the generated URL, or send it to whoever administers the server, and authorize it there.

Then store the token where `discorddol` looks for it — the `DISCORD_BOT_TOKEN` environment variable, or [config2py](https://github.com/i2mint/config2py)’s config store:

```bash
printf %s "<your token>" > ~/.config/config2py/configs/DISCORD_BOT_TOKEN
chmod 600 ~/.config/config2py/configs/DISCORD_BOT_TOKEN
```

Sanity check — if this returns an empty list, the bot exists but has not been invited anywhere yet:

```bash
discorddol guilds
```

A bot only sees channels its role grants access to. Private channels need an explicit permission overwrite, which the server’s admin has to add.

## The stores

Everything is a `collections.abc.Mapping`, so the usual idioms work: `in`, `len`, `.keys()`, `.items()`, dict comprehensions.

| Store                     | Keys                                                                                            | Values                             |
|---------------------------|-------------------------------------------------------------------------------------------------|------------------------------------|
| `Guilds()`                | guild name (id if ambiguous: looking up a shared name raises a `KeyError` that lists the ids)   | a `Channels` store                 |
| `Channels(guild_id)`      | channel name (id if ambiguous: looking up a shared name raises a `KeyError` that lists the ids) | list of message dicts              |
| `Channels(guild_id).info` | same keys                                                                                       | channel metadata dict              |
| `ChannelLogs(folder)`     | channel id                                                                                      | messages written by `export-guild` |
| `CachedAttachments()`     | channel id                                                                                      | locally cached attachment records  |

Channel lookup accepts a name, a `#name`, or an id, so all three of these are the same channel:

```python
channels["feedback"]
channels["#feedback"]
channels["123456789012345678"]
```

Threads are where a lot of real discussion ends up. They are not merged in by default, because it changes what “the channel” means:

```python
# messages and thread replies, in time order
Channels(guild_id, include_threads=True)["feedback"]
```

A forum has no messages of its own, only posts, which are threads; so a forum maps to an empty list, and with `include_threads=True` to the messages of its posts.

Fetching a busy channel is slow and rate-limited, so pass any `MutableMapping` as a cache and repeat reads come from it. A `dict` works; so does anything from [dol](https://github.com/i2mint/dol), which is how you get a persistent one:

```python
from dol import JsonFiles, mk_dirs_if_missing

channels = Channels(
    guild_id, cache_store=mk_dirs_if_missing(JsonFiles("~/.cache/discord"))
)
```

Use `JsonFiles` rather than `Files` — cached values are lists of dicts, not bytes — and `mk_dirs_if_missing`, since a dol file store does not make its folder. If the cache cannot be written or read, the fetched messages are still returned, with a warning (Python shows a repeated warning, the same text from the same line, only once by default: re-reading one channel with the same failure warns once; run with `-W always`, or `warnings.simplefilter('always')`, to see each). The cache is keyed by channel id (with `+threads` when `include_threads=True`) and survives across processes: a later read fetches only the messages posted since the newest cached one, so a second run of a long export starts from what the first one already fetched. Reads limited by `limit`, `after` or `before` are not cached. That top-up costs a few requests per channel, more when many messages are new (with `include_threads`, also the thread listing and a few per thread), edits and deletions of cached messages are not picked up, and if it fails the cached messages are returned with a warning. Clear a cache written by discorddol 0.0.8 or earlier once: it may hold partial reads.

## Exporting a whole server

`export-guild` writes every channel the bot can read to disk, one JSONL file per channel, and is safe to run again:

```bash
discorddol export-guild "Example Guild" --out-dir ~/discord/example-guild
```

```default
~/discord/example-guild/
    manifest.json                what was exported, what was skipped, and why
    messages/<channel_id>.jsonl  one message per line, oldest first
```

- **Exported:** text and announcement channels, forum posts, and threads: active ones, archived ones, and private archived ones when the bot has *Manage Threads*. Without that permission, the manifest lists the private archived threads it could not fetch under `not_fetched`, and the export carries on.
- **Skipped:** categories, voice and stage channels, and any channel whose history Discord will not let the bot read. Each is listed under `skipped` with its reason.
- **Running it again** fetches only messages newer than the last line of each file, and does not fetch a channel whose latest message is already there. An interrupted export picks up where it stopped. Only one export at a time can write to a folder.
- **Content check:** before writing anything, it samples recent messages written by people, a few from each channel, and refuses to go on if most of them are blank, which is what a missing *Message Content Intent* looks like. A few blank messages, such as stickers or polls, do not stop it. If that first sample is small, the export keeps judging what it fetches and stops as soon as the messages turn out blank. An export made without the intent stays blank, because running it again does not refetch messages it already has: delete it and export again. If the messages really are blank, pass `--skip-preflight`.

Each entry under `channels` in the manifest gives the channel’s id, name, kind (`text`, `announcement`, `forum` or `thread`), parent, file, message count, the dates of its first and last messages, the channel record as Discord described it, and a `status`: `exported`; `skipped`, when Discord refused its history this time (its file keeps what earlier runs got); or `not in last run`, for a channel deleted or hidden from the bot since an earlier run. Every page of history and every thread listing is its own API call, so a large server takes a while; progress goes to stderr unless you pass `--quiet`.

Without `--out-dir`, the export goes to `exports/<guild id>` in discorddol’s data folder: `$DISCORDDOL_DATA_DIR` if that is set, else `~/.local/share/discorddol`.

The same from Python, where the guild is given by id, and reading an export back:

```python
from discorddol import ChannelLogs, export_guild

manifest = export_guild("123456789012345678", "~/discord/example-guild")
messages = ChannelLogs("~/discord/example-guild/messages")
messages["234567890123456789"]  # one channel's messages, oldest first
```

## Recovering a deleted channel

**Discord has no undelete.** Deleting a channel destroys its messages server-side. No bot, no API call, and no amount of owner permission brings them back, so this package cannot recover the text of a deleted channel and neither can anything else.

What *is* recoverable is attachments, because the desktop client is an Electron app and every image it displayed passed through Chromium’s on-disk cache. Those URLs embed the channel id, so:

```bash
discorddol find-deleted-channels "Example Guild"   # cached channel ids the server no longer lists
discorddol recover-attachments <channel_id> --out-dir ~/Downloads/recovered
```

`find-deleted-channels` returns *candidates*, not a verdict: an id shows up as an orphan if this machine cached attachments from it and the server does not currently list it, which also covers other servers and channels the bot cannot see. Confirm before concluding.

This matters because Discord attachment URLs are signed and expire — knowing the URL is not enough to re-download it. The cache holds the payload itself. `recover-attachments` needs no token and no network.

For message **text** from a deleted channel, the only route is a [Discord data export](https://support.discord.com/hc/en-us/articles/360004027692) (Settings → Data & Privacy → *Request all of my Data*). It contains your own sent messages filed by channel id, including channels that no longer exist — which is exactly what the channel id from `find-deleted-channels` is for. It covers only your own messages, so each participant has to request their own.

The cache reader is read-only and never writes to, moves, or deletes anything in the live cache directory that the running Discord client owns.

## Swapping the pieces

Four seams, each one keyword argument:

| Seam              | Default                       | Swap it for                                              |
|-------------------|-------------------------------|----------------------------------------------------------|
| `token`           | env var, then config2py store | any string you resolve yourself                          |
| `backend`         | `DiscordRest` (live API)      | `DictBackend` for tests and fixtures, or your own reader |
| `message_to_dict` | full JSON-safe record         | a slimmer schema for LLM context                         |
| `cache_store`     | `None` (always fetch)         | any `MutableMapping`, e.g. a `dol` store                 |

`export_guild` takes the same `token` and `backend`.

Each `DiscordRest` call logs in, runs and closes on its own. To log in once and run many calls on one event loop, use the backend as a context manager (`with DiscordRest(token=...) as backend: ...`); `export_guild` does this for a `DiscordRest` backend, the default included.

`DictBackend` is a real backend, not a mock, which is what makes the test suite runnable without credentials:

```python
from discorddol import Channels, DictBackend

backend = DictBackend(
    channels={"1": [{"id": "10", "name": "dev"}]},
    messages={"10": [{"id": "100", "clean_content": "hi"}]},
)
Channels("1", backend=backend)["dev"]
```

## Other surfaces

`discorddol.tools` is the single list of verbs, written as plain functions taking and returning JSON-able values, knowing nothing about MCP, HTTP or argparse. The CLI dispatches over that list, and an MCP server needs no change to the core:

```python
from py2mcp import mk_mcp_from_refs

mk_mcp_from_refs(["discorddol.tools:transcript", "discorddol.tools:channels"])
```
