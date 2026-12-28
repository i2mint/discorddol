"""A cache that cannot be written still returns what was fetched; the README's
persistent cache works on first use."""

import pytest

from discorddol import Channels
from discorddol.tests.test_smoke import backend  # noqa: F401  (fixture)


class _ReadOnly(dict):
    def __setitem__(self, key, value):
        raise OSError("read-only cache")


def test_a_failed_cache_write_still_returns_the_messages(backend):  # noqa: F811
    channels = Channels('1', backend=backend, cache_store=_ReadOnly())
    with pytest.warns(UserWarning, match='cache'):
        assert [m['id'] for m in channels['feedback']] == ['100', '101']


def test_the_readme_persistent_cache_works_on_first_use(backend, tmp_path):  # noqa: F811
    from dol import JsonFiles, mk_dirs_if_missing

    cache = mk_dirs_if_missing(JsonFiles(str(tmp_path / 'not-yet' / 'discord')))
    channels = Channels('1', backend=backend, cache_store=cache)
    assert [m['id'] for m in channels['feedback']] == ['100', '101']
    assert [m['id'] for m in cache['10']] == ['100', '101']


class _UnreadableCache(dict):
    def get(self, key, default=None):
        raise OSError("unreadable cache")


def test_a_failed_cache_read_warns_and_fetches(backend):  # noqa: F811
    channels = Channels('1', backend=backend, cache_store=_UnreadableCache())
    with pytest.warns(UserWarning, match='Could not read'):
        assert [m['id'] for m in channels['feedback']] == ['100', '101']


class _RaisingGetCache(dict):
    def get(self, key, default=None):
        return self[key]  # a KeyError for a missing key


def test_a_store_whose_get_raises_for_a_missing_key_is_a_cold_cache(backend):  # noqa: F811
    import warnings

    cache = _RaisingGetCache()
    channels = Channels('1', backend=backend, cache_store=cache)
    with warnings.catch_warnings():
        warnings.simplefilter('error')
        assert [m['id'] for m in channels['feedback']] == ['100', '101']
    assert [m['id'] for m in cache['10']] == ['100', '101']


def test_a_lookup_error_reads_plain_when_printed(backend):  # noqa: F811
    channels = Channels('1', backend=backend)
    with pytest.raises(KeyError) as missing:
        channels['no-such-channel']
    assert str(missing.value).startswith('No channel')
