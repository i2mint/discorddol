"""A name several channels or servers share does not pick one: the error names the ids."""

import pytest

from discorddol import Channels, DictBackend, Guilds


def _backend():
    return DictBackend(
        guilds=[{'id': '1', 'name': 'Twin'}, {'id': '2', 'name': 'Twin'}],
        channels={
            '1': [
                {'id': '10', 'name': 'general', 'type': 'text'},
                {'id': '11', 'name': 'general', 'type': 'forum'},
                {'id': '12', 'name': 'dev', 'type': 'text'},
            ],
            '2': [],
        },
        messages={'10': [], '11': [], '12': []},
    )


def test_a_shared_channel_name_raises_and_names_the_ids():
    channels = Channels('1', backend=_backend())
    with pytest.raises(KeyError, match=r"'10'.*'11'"):
        channels['general']
    with pytest.raises(KeyError, match=r"'10'.*'11'"):
        channels['#general']
    assert channels['10'] == [] and channels['12'] == [] and channels['dev'] == []


def test_a_shared_server_name_raises_and_names_the_ids():
    guilds = Guilds(backend=_backend())
    with pytest.raises(KeyError, match=r"'1'.*'2'"):
        guilds['Twin']
    assert guilds['2'].guild_id == '2'
