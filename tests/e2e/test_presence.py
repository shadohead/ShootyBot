"""What the bot does with the way Discord shows who plays."""

import logging

import presence_notes
from tests.e2e.fake_discord import GUILD
from tests.e2e.test_queue import ALEX, MING, SAM, launch, server       # noqa: F401

LINKED, DETECTED = ({'application_id': str(app)} for app in (
    presence_notes.LINKED, presence_notes.DETECTED))


def in_match(where, score='0 - 0', **more):
    return {**LINKED, 'details': f'Competitive ({where}) {score}', **more}


async def test_every_kind_of_presence_is_noted_once(server, launch, caplog, monkeypatch):    # noqa: F811
    caplog.set_level(logging.INFO)

    def logged():
        return [r.getMessage() for r in caplog.records if 'presence:' in r.getMessage()]

    async with launch() as client:
        guild = client.get_guild(GUILD)
        await server.shows(MING, DETECTED, in_match('Sunset'))
        await server.until(lambda: len(presence_notes.load(client.db)) == 2, "the first two")
        await server.shows(MING, DETECTED, in_match('Sunset', '1 - 0'))
        await server.shows(ALEX, DETECTED)
        await server.shows(SAM, {'name': 'League of Legends'})
        await server.until(lambda: guild.get_member(SAM).activities, "Sam plays")
        await server.until(lambda: sorted(presence_notes.load(client.db).values()) == [1, 2], "saved")
        assert logged() == [
            'New kind of Valorant presence: app: detected | name: VALORANT',
            'New kind of Valorant presence: app: linked | name: VALORANT | '
            'details: Competitive (Sunset) 0 - 0']
    async with launch() as client:
        guild = client.get_guild(GUILD)
        monkeypatch.setattr(presence_notes, 'MAX_NOTES', 3)
        await server.shows(MING, in_match('Sunset', '5 - 3'))
        await server.shows(MING, in_match('Haven'))
        await server.until(lambda: len(presence_notes.load(client.db)) == 3, "one more is saved")
        await server.shows(MING, in_match('Bind'))
        await server.shows(MING)
        await server.until(lambda: not guild.get_member(MING).activities, "Ming stops")
        assert len(presence_notes.load(client.db)) == 3
        assert len(logged()) == 3 and 'Haven' in logged()[-1]
