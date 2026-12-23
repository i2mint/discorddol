"""A cache_store holds whole reads, and a cached read picks up what is newer."""

from discorddol import Channels
from discorddol.tests.test_smoke import backend  # noqa: F401  (fixture)


def _message(id_, day):
    return {
        'id': id_,
        'created_at': f'2026-09-{day:02d}T12:00:00',
        'author': {'display_name': 'cy', 'name': 'cy', 'bot': False},
        'clean_content': f'message {id_}',
        'attachments': [],
    }


def test_a_partial_read_does_not_fill_the_cache(backend):  # noqa: F811
    cache = {}
    assert len(Channels('1', backend=backend, cache_store=cache, limit=1)['feedback']) == 1
    full = Channels('1', backend=backend, cache_store=cache)['feedback']
    assert len(full) == 2


def test_a_cached_read_adds_the_newer_messages(backend):  # noqa: F811
    cache = {}
    channels = Channels('1', backend=backend, cache_store=cache)
    assert [m['id'] for m in channels['feedback']] == ['100', '101']
    backend._messages['10'].append(_message('102', 3))
    assert [m['id'] for m in channels['feedback']] == ['100', '101', '102']
    assert [m['id'] for m in cache['10']] == ['100', '101', '102']


def test_with_and_without_threads_are_cached_apart(backend):  # noqa: F811
    cache = {}
    without = Channels('1', backend=backend, cache_store=cache)['feedback']
    with_threads = Channels(
        '1', backend=backend, cache_store=cache, include_threads=True
    )['feedback']
    assert len(with_threads) == len(without) + 1


def test_the_cache_holds_one_order_whatever_order_reads_ask_for(backend):  # noqa: F811
    cache = {}
    newest = Channels('1', backend=backend, cache_store=cache, oldest_first=False)
    assert [m['id'] for m in newest['feedback']] == ['101', '100']
    backend._messages['10'].append(_message('102', 3))
    oldest = Channels('1', backend=backend, cache_store=cache)
    assert [m['id'] for m in oldest['feedback']] == ['100', '101', '102']
    assert [m['id'] for m in newest['feedback']] == ['102', '101', '100']


def test_a_failed_renewal_serves_the_cache(backend):  # noqa: F811
    import pytest

    cache = {}
    channels = Channels('1', backend=backend, cache_store=cache)
    first = channels['feedback']

    def offline(*args, **kwargs):
        raise ConnectionError('offline')

    backend.messages = offline
    with pytest.warns(UserWarning, match='cached'):
        assert channels['feedback'] == first


def test_changing_a_returned_list_leaves_the_cache_alone(backend):  # noqa: F811
    cache = {}
    channels = Channels('1', backend=backend, cache_store=cache)
    channels['feedback'].append('not a message')
    backend._messages['10'].append(_message('102', 3))
    channels['feedback'].append('nor this')
    assert [m['id'] for m in cache['10']] == ['100', '101', '102']
    assert [m['id'] for m in channels['feedback']] == ['100', '101', '102']
