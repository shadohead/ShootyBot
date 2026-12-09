"""Add a player to the stats site's roster from an "Add a player" request.

The site's "Add a player" box opens a GitHub issue form. The roster workflow
(``.github/workflows/roster.yml``) passes the issue's body here, and this
checks the Riot ID with Henrik before it writes ``site/roster.json``:

    ISSUE_BODY="$(cat body.md)" python3 site_roster.py --roster site/roster.json \\
        --message-file message.md

Exit codes tell the workflow what to do next:

    0  added: commit the roster and rebuild the site
    1  the request cannot be added as written (the message says why)
    2  Henrik could not be asked; nothing changed, try again later
    3  already on the roster: nothing to commit
"""

import argparse
import asyncio
import json
import os
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional
from urllib.parse import quote

from site_export import parse_roster, slug

ADDED, REJECTED, UNAVAILABLE, ALREADY = 0, 1, 2, 3
MAX_MEMBERS = 40
MAX_NAME = 32

# The headings of .github/ISSUE_TEMPLATE/add-player.yml, as GitHub renders them.
RIOT_ID_FIELD = 'Riot ID'
NAME_FIELD = 'Name to show on the site'
_NO_RESPONSE = '_No response_'


class Outcome(NamedTuple):
    code: int
    message: str
    riot_id: Optional[str] = None


def issue_fields(body: str) -> Dict[str, str]:
    """The answers of an issue form, by heading. Unanswered fields are ''."""
    fields: Dict[str, str] = {}
    heading = None
    lines: List[str] = []
    for line in (body or '').replace('\r\n', '\n').split('\n'):
        match = re.match(r'^###\s+(.+?)\s*$', line)
        if match:
            if heading is not None:
                fields[heading] = '\n'.join(lines).strip()
            heading, lines = match.group(1), []
        elif heading is not None:
            lines.append(line)
    if heading is not None:
        fields[heading] = '\n'.join(lines).strip()
    return {k: ('' if v == _NO_RESPONSE else v) for k, v in fields.items()}


def _printable(text: str) -> bool:
    return all(unicodedata.category(c)[0] != 'C' for c in text)


def parse_riot_id(text: str) -> Optional[tuple]:
    """(name, tag) for a well-formed Riot ID, else None.

    Riot names are 3 to 16 characters and tags 3 to 5 letters or digits. The
    exact character rules are Riot's; Henrik has the final word on whether
    the account exists.
    """
    text = unicodedata.normalize('NFC', (text or '').strip())
    name, sep, tag = text.rpartition('#')
    name, tag = name.strip(), tag.strip()
    if not sep or '#' in name or not _printable(name):
        return None
    if not 3 <= len(name) <= 16 or not 3 <= len(tag) <= 5 or not tag.isalnum():
        return None
    return name, tag


def clean_name(text: str) -> Optional[str]:
    """A display name with its spacing tidied, or None if it is unusable."""
    name = ' '.join((text or '').split())
    if len(name) > MAX_NAME or not _printable(name):
        return None
    return name


def roster_text(entries: List[Any]) -> str:
    """The roster as a JSON list with one member per line, as it is committed."""
    lines = [json.dumps(entry, ensure_ascii=False) for entry in entries]
    return '[\n' + ',\n'.join(f'  {line}' for line in lines) + '\n]\n'


def plan_addition(entries: List[Any], riot_id_text: str, name_text: str) -> Outcome:
    """Check a request against the roster without asking Henrik.

    Returns ADDED with the parsed Riot ID when it may go ahead.
    """
    parsed = parse_riot_id(riot_id_text)
    if parsed is None:
        return Outcome(REJECTED, (
            f"`{riot_id_text.strip() or '(empty)'}` does not look like a Riot ID. "
            "It should be the in-game name, `#`, then the tag, for example `Player#NA1`."))
    name = clean_name(name_text)
    if name is None:
        return Outcome(REJECTED, f"The name to show must be at most {MAX_NAME} characters of plain text.")

    members = parse_roster(json.dumps(entries)) if entries else []
    wanted = (parsed[0].lower(), parsed[1].lower())
    for member in members:
        if any((u.lower(), t.lower()) == wanted for u, t in member.riot_ids):
            return Outcome(ALREADY, f"{parsed[0]}#{parsed[1]} is already on the site as {member.name}.",
                           f"{parsed[0]}#{parsed[1]}")
    if len(members) >= MAX_MEMBERS:
        return Outcome(REJECTED, f"The site already has {MAX_MEMBERS} players, its limit.")
    shown = name or parsed[0]
    for member in members:
        if member.name.lower() == shown.lower() or member.id == slug(shown):
            return Outcome(REJECTED, (
                f"The site already has a player called {member.name}. "
                "Open a new request with a different name to show."))
    return Outcome(ADDED, '', f"{parsed[0]}#{parsed[1]}")


async def look_up(name: str, tag: str) -> Optional[Dict[str, Any]]:
    """Henrik's account record, None when Riot has no such account.

    Raises RuntimeError when Henrik could not answer, so a request is never
    turned down because of an outage.
    """
    from valorant_client import close_valorant_client, valorant_client as client
    try:
        response = await client.get(f"v1/account/{quote(name, safe='')}/{quote(tag, safe='')}",
                                    use_cache=False)
    except Exception as e:
        raise RuntimeError(f"Henrik request failed: {e}") from e
    finally:
        await close_valorant_client()
    if response.status_code == 404:
        return None
    if not response.success:
        raise RuntimeError(f"Henrik answered {response.status_code}")
    data = client._unwrap(response)
    if not isinstance(data, dict) or not data.get('puuid'):
        raise RuntimeError("Henrik's answer had no account in it")
    return data


async def add_player(roster: Path, riot_id_text: str, name_text: str) -> Outcome:
    entries = json.loads(roster.read_text()) if roster.exists() else []
    plan = plan_addition(entries, riot_id_text, name_text)
    if plan.code != ADDED:
        return plan
    name, tag = plan.riot_id.rsplit('#', 1)
    try:
        account = await look_up(name, tag)
    except RuntimeError as e:
        return Outcome(UNAVAILABLE, f"Could not check {plan.riot_id} with Henrik ({e}). Nothing was changed.")
    if account is None:
        return Outcome(REJECTED, (
            f"Riot has no account called {plan.riot_id}. Check the spelling and the tag "
            "(they are in the game's top right corner and on tracker.gg), then open a new request."))

    # Riot's own spelling and capitalisation, which the request may not match.
    riot_id = f"{account.get('name') or name}#{account.get('tag') or tag}"
    shown = clean_name(name_text) or riot_id.rsplit('#', 1)[0]
    entries.append({'name': shown, 'accounts': [riot_id]})
    parse_roster(json.dumps(entries))       # the exporter must accept what is written
    roster.write_text(roster_text(entries))
    return Outcome(ADDED, f"Added {shown} ({riot_id}) to the stats site.", riot_id)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--roster', type=Path, default=Path('site/roster.json'))
    parser.add_argument('--message-file', type=Path, required=True,
                        help='Where to write the reply for the request')
    args = parser.parse_args(argv)

    fields = issue_fields(os.getenv('ISSUE_BODY', ''))
    outcome = asyncio.run(add_player(args.roster, fields.get(RIOT_ID_FIELD, ''),
                                     fields.get(NAME_FIELD, '')))
    args.message_file.write_text(outcome.message + '\n')
    print(outcome.message)
    return outcome.code


if __name__ == '__main__':
    sys.exit(main())
