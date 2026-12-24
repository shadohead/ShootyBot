"""A local stand-in for Discord: enough REST and gateway to run the real bot.

discord.py talks to it over HTTP and a websocket exactly as it would to
Discord. The parts of Discord's contract that Components V2 messages can break
(flag, field, nesting, count and length rules, unique custom ids, one response
per interaction) are enforced here, so a card Discord would reject fails the
test instead of production.
"""

import asyncio
import itertools
import json
from collections import defaultdict

from aiohttp import WSMsgType, web

GUILD, CHANNEL, VOICE, ROLE, BOT = 100, 200, 300, 400, 999
FITNESS = 201           # a second text channel, listed first
V2_FLAG, EPHEMERAL = 1 << 15, 1 << 6
_CONTAINER_CHILDREN = {1, 9, 10, 12, 13, 14}
_ALL_PERMISSIONS = str((1 << 53) - 1)


def reply(data, status=200):
    # discord.py only parses a body whose content type is exactly this.
    return web.Response(body=json.dumps(data).encode(), status=status,
                        headers={'Content-Type': 'application/json'})


class Rejected(Exception):
    """Discord would answer this request with a 400."""


def walk(components):
    for c in components:
        yield c
        yield from walk(c.get('components', []))
        if c.get('accessory'):
            yield from walk([c['accessory']])
        if c.get('component'):
            yield from walk([c['component']])


def _check_button_or_select(c):
    if c['type'] == 2:
        if c['style'] == 5:
            assert c.get('url') and not c.get('custom_id'), "link button needs only a url"
        else:
            assert 1 <= len(c['custom_id']) <= 100, "custom_id length"
        assert c.get('label') or c.get('emoji'), "empty button"
        assert len(c.get('label') or '') <= 80, "button label too long"
    else:
        assert c['type'] in (3, 5, 6, 7, 8), f"type {c['type']} in an action row"
        assert 1 <= len(c['custom_id']) <= 100, "custom_id length"
        if c['type'] == 3:
            assert 1 <= len(c['options']) <= 25, "select needs 1 to 25 options"
            values = [o['value'] for o in c['options']]
            assert len(set(values)) == len(values), "duplicate option values"
            assert sum(bool(o.get('default')) for o in c['options']) <= c.get('max_values', 1)
            for o in c['options']:
                assert len(o['label']) <= 100 and len(o.get('description') or '') <= 100


def check_message(payload, was_v2=False):
    """Raise ``Rejected`` for a message body Discord refuses."""
    v2 = was_v2 or bool(payload.get('flags', 0) & V2_FLAG)
    components = payload.get('components') or []
    everything = list(walk(components))
    try:
        for key in ('custom_id', 'id'):
            ids = [c[key] for c in everything if c.get(key)]
            assert len(ids) == len(set(ids)), f"duplicate {key}"
        for c in everything:
            if c['type'] == 1:
                kids = c['components']
                assert 1 <= len(kids) <= 5, "action row size"
                assert all(k['type'] == 2 for k in kids) or len(kids) == 1, "select shares a row"
                for k in kids:
                    _check_button_or_select(k)
        if not v2:
            assert all(c['type'] == 1 for c in components), "V2 component without the flag"
            assert payload.get('content') or payload.get('embeds') or payload.get('attachments')\
                or 'content' not in payload, "empty message"
            assert len(payload.get('content') or '') <= 2000
            return
        assert not payload.get('content') and not payload.get('embeds'), "content or embeds with V2"
        assert components, "empty V2 message"
        assert len(everything) <= 40, f"{len(everything)} components"
        text = [c['content'] for c in everything if c['type'] == 10]
        assert all(t for t in text) and sum(map(len, text)) <= 4000, "text display length"
        for c in everything:
            if c['type'] == 17:
                assert c['components'] and all(k['type'] in _CONTAINER_CHILDREN
                                               for k in c['components']), "container children"
            if c['type'] == 9:
                assert 1 <= len(c['components']) <= 3 and c['accessory']['type'] in (2, 11)
                if c['accessory']['type'] == 2:
                    _check_button_or_select(c['accessory'])
    except (AssertionError, KeyError) as e:
        raise Rejected(f"{type(e).__name__}: {e}")


def check_uploads(payload, files, kept=()):
    """Raise ``Rejected`` for files Discord refuses, or a picture that isn't there."""
    try:
        assert len(files) <= 10, f"{len(files)} files"
        assert all(len(data) <= 10 * 1024 * 1024 for data in files.values()), "file too large"
        for c in walk(payload.get('components') or []):
            for item in c.get('items', []):
                kind, _, name = item['media']['url'].partition('://')
                assert kind != 'attachment' or name in files or name in kept, f"no file {name}"
    except AssertionError as e:
        raise Rejected(f"AssertionError: {e}")


def as_stored(components, channel, uploads):
    """Components the way Discord hands them out: each with an id, and pictures
    that were uploaded as links that stop working after a day."""
    components = json.loads(json.dumps(components))
    everything = list(walk(components))
    taken = {c['id'] for c in everything if c.get('id')}
    free = (n for n in itertools.count(1) if n not in taken)
    for c in everything:
        c['id'] = c.get('id') or next(free)
        for item in c.get('items', []):
            kind, _, name = item['media']['url'].partition('://')
            if kind == 'attachment':
                item['media'] = {'url': f"https://cdn.discordapp.com/attachments/{channel}/"
                                        f"{7000 + list(uploads).index(name)}/{name}?ex=1&is=2&hm=3",
                                 'attachment_id': str(7000 + list(uploads).index(name))}
    return components


def check_modal(data):
    try:
        assert 1 <= len(data['title']) <= 45 and 1 <= len(data['custom_id']) <= 100
        assert 1 <= len(data['components']) <= 5, "modal size"
        for label in data['components']:
            assert label['type'] == 18, "modal child must be a label"
            assert len(label['label']) <= 45 and len(label.get('description') or '') <= 100
            inner = label['component']
            assert inner['type'] in (3, 4, 5, 6, 7, 8, 19, 21, 22, 23)
            if inner['type'] == 21:
                assert 2 <= len(inner['options']) <= 10
    except (AssertionError, KeyError) as e:
        raise Rejected(f"{type(e).__name__}: {e}")


def user(uid, name, bot=False):
    return {'id': str(uid), 'username': name.lower(), 'global_name': name, 'discriminator': '0',
            'avatar': None, 'bot': bot}


class FakeDiscord:
    def __init__(self, people):
        self.people = {uid: user(uid, name) for uid, name in people.items()}
        self.people[BOT] = user(BOT, 'ShootyBot', bot=True)
        self.channel_name = 'valorant'
        self.messages = {}            # id -> message payload, as Discord stores it
        self.uploads = {}             # message id -> {file name: bytes}
        self.threads = {}             # id, the same as its first message's -> thread
        self.denied = 0               # permission bits nobody has
        self.reactors = defaultdict(list)   # (message id, emoji) -> user ids
        self.interactions = {}        # token -> {'responses', 'original', 'message', ...}
        self.requests = []            # (method, path) in order
        self.rejections = []
        self.commands = {}
        self.pings = []               # what each new message notified: set of ids
        self.presences = []
        self.shown = {}                     # what everybody's Discord shows
        self.fail_next = []           # (method, status) to answer once with an error
        self.lose_next = 0                  # answers to posts that get lost on the way
        self.once = {}                      # nonce -> the message that has it
        self.edit_delay = 0
        self.may_manage = True              # whether the bot may remove other people's reactions
        self._ids = itertools.count(discord_now_snowflake(), 1 << 22)
        self._ws = None
        self._seq = 0
        self.changed = asyncio.Event()
        self.connected = asyncio.Event()

    # --- lifecycle ---------------------------------------------------------

    async def start(self):
        app = web.Application(client_max_size=10 * 1024 * 1024)     # Discord's upload limit
        app.router.add_get('/gateway/', self._gateway)
        app.router.add_route('*', '/api/{path:.*}', self._rest)
        self._runner = web.AppRunner(app, shutdown_timeout=0.2)
        await self._runner.setup()
        site = web.TCPSite(self._runner, '127.0.0.1', 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]
        return self

    async def stop(self):
        await self._runner.cleanup()

    def member(self, uid):
        return {'user': self.people[uid], 'roles': [], 'joined_at': '2024-01-01T00:00:00+00:00',
                'deaf': False, 'mute': False, 'flags': 0, 'nick': None}

    # --- gateway -----------------------------------------------------------

    async def _gateway(self, request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self._ws = ws
        await ws.send_json({'op': 10, 'd': {'heartbeat_interval': 45000}, 's': None, 't': None})
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            data = json.loads(msg.data)
            if data['op'] == 1:
                await ws.send_json({'op': 11, 'd': None, 's': None, 't': None})
            elif data['op'] == 2:
                await self._ready()
            elif data['op'] == 3:
                self.presences.append(data['d']['activities'][0]['name'])
            elif data['op'] == 8:
                await self.dispatch('GUILD_MEMBERS_CHUNK', {
                    'guild_id': str(GUILD), 'chunk_index': 0, 'chunk_count': 1,
                    'members': [self.member(u) for u in self.people],
                    'nonce': data['d'].get('nonce')})
        return ws

    async def dispatch(self, name, data):
        self._seq += 1
        await self._ws.send_json({'op': 0, 't': name, 's': self._seq, 'd': data})

    async def _ready(self):
        await self.dispatch('READY', {
            'v': 10, 'user': self.people[BOT], 'session_id': 's', 'guilds': [{'id': str(GUILD), 'unavailable': True}],
            'resume_gateway_url': f'ws://127.0.0.1:{self.port}/gateway/',
            'application': {'id': str(BOT), 'flags': 0}})
        may = str(int(_ALL_PERMISSIONS) & ~(self.denied | (8 if self.denied else 0)))    # 8: admin
        role = {'id': str(GUILD), 'name': '@everyone', 'permissions': may, 'position': 0,
                'color': 0, 'colors': {'primary_color': 0}, 'hoist': False, 'managed': False,
                'mentionable': False, 'flags': 0}
        await self.dispatch('GUILD_CREATE', {
            'id': str(GUILD), 'name': 'The Boys', 'owner_id': '1', 'unavailable': False,
            'member_count': len(self.people), 'large': False, 'features': [], 'emojis': [], 'stickers': [],
            'roles': [role, {**role, 'id': str(ROLE), 'name': 'shooty', 'position': 1, 'mentionable': True}],
            'members': [self.member(u) for u in self.people], 'threads': [],
            'presences': list(self.shown.values()), 'voice_states': [],
            'channels': [
                {'id': str(FITNESS), 'type': 0, 'name': 'fitness', 'position': 0, 'permission_overwrites': []},
                {'id': str(CHANNEL), 'type': 0, 'name': self.channel_name, 'position': 1, 'permission_overwrites': []},
                {'id': str(VOICE), 'type': 2, 'name': 'Shooty Room', 'position': 1, 'bitrate': 64000,
                 'user_limit': 0, 'permission_overwrites': []}],
            'verification_level': 0, 'default_message_notifications': 0, 'explicit_content_filter': 0,
            'mfa_level': 0, 'premium_tier': 0, 'nsfw_level': 0, 'preferred_locale': 'en-US',
            'afk_timeout': 0, 'system_channel_flags': 0, 'stage_instances': [], 'guild_scheduled_events': []})
        self.connected.set()

    # --- REST --------------------------------------------------------------

    async def _rest(self, request):
        path = '/' + request.match_info['path'].split('/', 1)[1]
        self.requests.append((request.method, path))
        body, files = await self._body(request)
        for i, (method, status) in enumerate(self.fail_next):
            if method == request.method:
                del self.fail_next[i]
                return reply({'code': 0, 'message': 'injected'}, status=status)
        try:
            status, data = await self._route(request.method, path.strip('/').split('/'), body, files)
        except Rejected as e:
            self.rejections.append((request.method, path, str(e)))
            status, data = 400, {'code': 50035, 'message': f'Invalid Form Body: {e}'}
        self.changed.set()
        if self.lose_next and request.method == 'POST' and status == 200:
            self.lose_next -= 1
            return reply({'code': 0, 'message': 'lost'}, status=503)
        return reply(data, status=status) if data is not None else web.Response(status=status)

    @staticmethod
    async def _body(request):
        if request.content_type.startswith('multipart'):
            form = await request.post()
            return json.loads(form['payload_json']), {
                f.filename: f.file.read() for name, f in form.items() if name.startswith('files[')}
        return await request.json() if request.can_read_body else dict(request.query), {}

    async def _route(self, method, parts, body, files):
        key = (method, parts[0])
        if parts[:2] == ['users', '@me']:
            return 200, self.people[BOT]
        if key == ('GET', 'users'):
            return 200, self.people[int(parts[1])]
        if parts[:2] == ['oauth2', 'applications']:
            return 200, {'id': str(BOT), 'name': 'ShootyBot', 'icon': None, 'description': '', 'bot_public': True,
                         'bot_require_code_grant': False, 'verify_key': '', 'flags': 0,
                         'owner': self.people[1], 'team': None}
        if parts[0] == 'gateway':
            return 200, {'url': f'ws://127.0.0.1:{self.port}/gateway/', 'shards': 1,
                         'session_start_limit': {'remaining': 1, 'max_concurrency': 1, 'total': 1, 'reset_after': 0}}
        if parts[0] == 'applications':
            self.commands['guild' if 'guilds' in parts else 'global'] = body
            return 200, [dict(c, id=str(next(self._ids)), application_id=str(BOT), version='1',
                              description=c.get('description', ''), default_member_permissions=None)
                         for c in body]
        if key == ('GET', 'channels') and len(parts) == 2:
            thread = self.threads.get(int(parts[1]))
            return (200, thread) if thread else (404, {'code': 10003, 'message': 'Unknown Channel'})
        if parts[0] == 'channels' and parts[2] == 'messages':
            return await self._channel_messages(method, parts, body, files)
        if parts[0] == 'interactions':
            return await self._callback(parts[2], body)
        if parts[0] == 'webhooks':
            return await self._webhook(method, parts, body, files)
        raise Rejected(f"unhandled route {method} {'/'.join(parts)}")

    async def _channel_messages(self, method, parts, body, files):
        if parts[-1] == 'threads':
            if int(parts[3]) in self.threads:
                return 400, {'code': 160004,
                             'message': 'A thread has already been created for this message'}
            return 201, self.open_thread(int(parts[1]), int(parts[3]), body)
        if method == 'POST':
            return 200, self._create(body, files=files, channel=int(parts[1]))
        if len(parts) == 3:          # the ones after a message, the newest first
            there = [m for mid, m in sorted(self.messages.items(), reverse=True)
                     if mid > int(body['after']) and int(m['channel_id']) == int(parts[1])
                     and not m['flags'] & EPHEMERAL]
            return 200, there[-int(body['limit']):]
        message = self.messages.get(int(parts[3]))
        if message is None:
            return 404, {'code': 10008, 'message': 'Unknown Message'}
        if len(parts) == 5:          # reactions, all of them
            if not self.may_manage:
                return 403, {'code': 50013, 'message': 'Missing Permissions'}
            for at in [at for at in self.reactors if at[0] == message['id']]:
                del self.reactors[at]
            return 204, None
        if len(parts) > 5:           # reactions/{emoji}[/@me]
            reactors = self.reactors[(message['id'], parts[5])]
            if method == 'PUT':
                reactors.append(BOT)
                return 204, None
            if method == 'DELETE':
                reactors.remove(BOT)
                return 204, None
            return 200, [self.people[uid] for uid in reactors]
        if method == 'PATCH':
            await asyncio.sleep(self.edit_delay)
            return 200, self._edit(message, body, files)
        if method == 'DELETE':
            del self.messages[int(parts[3])]
            return 204, None
        return 200, {**message, 'reactions': [
            {'emoji': {'id': None, 'name': emoji}, 'count': len(uids), 'me': BOT in uids,
             'count_details': {'normal': len(uids), 'burst': 0}, 'me_burst': False, 'burst_colors': []}
            for (mid, emoji), uids in self.reactors.items() if mid == message['id'] and uids]}

    def open_thread(self, channel, message, body, owner=BOT):
        try:
            assert 1 <= len(body['name']) <= 100, "thread name length"
            assert body.get('auto_archive_duration', 60) in (60, 1440, 4320, 10080)
            assert message in self.messages
        except AssertionError as e:
            raise Rejected(f"AssertionError: {e}")
        self.threads[message] = {
            'id': str(message), 'type': 11, 'guild_id': str(GUILD), 'parent_id': str(channel),
            'owner_id': str(owner), 'name': body['name'], 'message_count': 0, 'member_count': 1,
            'last_message_id': None, 'rate_limit_per_user': 0, 'flags': 0,
            'thread_metadata': {'archived': False, 'locked': False,
                                'auto_archive_duration': body.get('auto_archive_duration', 1440),
                                'archive_timestamp': '2026-12-21T00:00:00+00:00'}}
        return self.threads[message]

    def _create(self, body, ephemeral=False, metadata=None, files=None, channel=CHANNEL):
        check_message(body)
        check_uploads(body, files or {})
        nonce = body.get('nonce') if body.get('enforce_nonce') else None
        assert len(nonce or '') <= 25, "nonce length"
        if nonce in self.once:
            return self.messages[self.once[nonce]]
        mid = next(self._ids)
        if nonce:
            self.once[nonce] = mid
        self.uploads[mid] = files or {}
        message = {
            'id': str(mid), 'channel_id': str(channel), 'author': self.people[BOT],
            'content': body.get('content') or '', 'embeds': body.get('embeds') or [],
            'components': as_stored(body.get('components') or [], channel, files or {}),
            'attachments': [], 'type': 0, 'pinned': False,
            'flags': body.get('flags', 0) | (EPHEMERAL if ephemeral else 0), 'mentions': [],
            'mention_roles': [], 'mention_everyone': False, 'tts': False, 'edited_timestamp': None,
            'timestamp': '2026-12-21T00:00:00+00:00', 'reactions': []}
        if metadata:
            message['interaction_metadata'] = metadata
        if body.get('message_reference'):
            message['message_reference'] = body['message_reference']
        self.messages[mid] = message
        if channel in self.threads:
            self.threads[channel]['message_count'] += 1
        self.pings.append(self._pinged(body))
        return message

    def _kept(self, message, body, files):
        """The uploads an edit leaves on a message: all of them, or with new files or a
        list only those it names, as Discord does it."""
        there = self.uploads.get(int(message['id']), {})
        if 'attachments' not in body:
            return {} if files else there
        listed = {int(a['id']): a.get('filename') for a in body['attachments']}
        kept = {7000 + n: name for n, name in enumerate(there)}
        for number, name in listed.items():
            if number >= len(files):                    # the others are the new files
                if number not in kept:
                    raise Rejected("ATTACHMENT_NOT_FOUND")
                if name != kept[number]:                # or attachment:// doesn't find it
                    raise Rejected("UNFURLED_MEDIA_ITEM_REFERENCED_ATTACHMENT_NOT_FOUND")
        return {name: there[name] for number, name in kept.items() if number in listed}

    def _edit(self, message, body, files=None):
        kept = self._kept(message, body, files or {})
        check_uploads(body, files or {}, kept)
        self.uploads[int(message['id'])] = {**kept, **(files or {})}
        was_v2 = bool(message['flags'] & V2_FLAG)
        if was_v2 or body.get('flags', 0) & V2_FLAG:
            # Fields left out keep their value, so an old text post only
            # becomes a V2 card if the edit clears its content and embeds.
            merged = {'content': body.get('content', message['content']),
                      'embeds': body.get('embeds', message['embeds']),
                      'components': body.get('components', message['components']),
                      'flags': body.get('flags', 0)}
            check_message(merged, was_v2)
        else:
            check_message(body)
        for field in ('content', 'embeds', 'components'):
            if field in body:
                message[field] = body[field] or ('' if field == 'content' else [])
        message['components'] = as_stored(message['components'], message['channel_id'],
                                          self.uploads[int(message['id'])])
        message['flags'] |= body.get('flags', 0)
        return message

    def _pinged(self, body):
        text = (body.get('content') or '') + ' '.join(
            c['content'] for c in walk(body.get('components') or []) if c['type'] == 10)
        allowed = body.get('allowed_mentions') or {'parse': ['users', 'roles', 'everyone']}
        parse = allowed.get('parse', [])
        hit = {uid for uid in self.people if 'users' in parse and f'<@{uid}>' in text}
        if 'roles' in parse and f'<@&{ROLE}>' in text:
            hit.add(ROLE)
        if 'everyone' in parse and '@everyone' in text:
            hit.add('everyone')
        return hit

    async def _callback(self, token, body):
        state = self.interactions[token]
        if state['responses']:
            return 400, {'code': 40060, 'message': 'Interaction has already been acknowledged.'}
        kind, data = body['type'], body.get('data') or {}
        if kind == 9:
            check_modal(data)
        message = None
        if kind == 4:
            message = self._create(data, bool(data.get('flags', 0) & EPHEMERAL), state['metadata'])
            state['original'] = message
        elif kind == 5:
            state['deferred_ephemeral'] = bool(data.get('flags', 0) & EPHEMERAL)
            state['original'] = None      # the reply to come, not the message clicked
        elif kind == 7:
            message = self._edit(state['original'], data)
        state['responses'].append((kind, data))
        state['done'].set()
        response = {'interaction': {'id': state['id'], 'type': 2, 'response_message_id': None}}
        if message:
            response['resource'] = {'type': kind, 'message': message}
        return 200, response

    async def _webhook(self, method, parts, body, files):
        state = self.interactions[parts[2]]
        if method == 'POST':
            if not state['responses']:
                return 404, {'code': 10015, 'message': 'Unknown Webhook'}
            # The first followup to a deferred reply fills that reply in.
            first = (state['responses'][0][0] == 5 and state['original'] is None
                     and not state['deleted'])
            ephemeral = state.get('deferred_ephemeral') if first else bool(body.get('flags', 0) & EPHEMERAL)
            message = self._create(body, ephemeral, state['metadata'], files)
            state['followups'].append(message)
            if first:
                state['original'] = message
            return 200, message
        if method == 'PATCH':
            message = (state['original'] if parts[4] == '@original' else
                       self.messages[int(parts[4])])
            return 200, self._edit(message, body, files)
        if method == 'DELETE':          # also takes back a "thinking" nobody has filled in
            state['deleted'] = True
            if state['original']:
                self.messages.pop(int(state['original']['id']), None)
            return 204, None
        return 200, state['original']

    # --- what a person does ------------------------------------------------

    def _new_interaction(self, uid, message=None):
        token = f"tok{next(self._ids)}"
        metadata = {'id': str(next(self._ids)), 'type': 2, 'user': self.people[uid],
                    'authorizing_integration_owners': {}}
        self.interactions[token] = {'id': str(next(self._ids)), 'responses': [], 'followups': [],
                                    'original': message, 'metadata': metadata, 'done': asyncio.Event(),
                                    'deleted': False}
        return token, {
            'id': self.interactions[token]['id'], 'application_id': str(BOT), 'token': token, 'version': 1,
            'guild_id': str(GUILD), 'channel_id': str(CHANNEL), 'locale': 'en-US', 'guild_locale': 'en-US',
            'channel': {'id': str(CHANNEL), 'type': 0, 'name': 'valorant', 'guild_id': str(GUILD), 'position': 0},
            'member': {**self.member(uid), 'permissions': _ALL_PERMISSIONS},
            'app_permissions': _ALL_PERMISSIONS, 'entitlements': [], 'attachment_size_limit': 1 << 24,
            'authorizing_integration_owners': {}, 'context': 0}

    async def _send(self, token, payload, timeout):
        await self.dispatch('INTERACTION_CREATE', payload)
        # Discord gives a bot three seconds; expecting much less keeps a slow
        # answer from passing just because this machine is quick.
        await asyncio.wait_for(self.interactions[token]['done'].wait(), timeout)
        return self.interactions[token]

    def _resolved(self, *uids):
        """The people picked in a command, as Discord sends them along."""
        return {'users': {str(uid): self.people[uid] for uid in uids},
                'members': {str(uid): {**{k: v for k, v in self.member(uid).items() if k != 'user'},
                                       'permissions': '0'} for uid in uids}}

    async def slash(self, uid, name, timeout=2.5, **options):
        """Send a command. An option for a person takes their id."""
        token, payload = self._new_interaction(uid)
        command = next(c for c in self.commands['global'] if c['name'] == name)
        types = {o['name']: o['type'] for o in command.get('options', [])}
        payload.update(type=2, data={
            'id': '1', 'name': name, 'type': 1,
            'resolved': self._resolved(*(v for k, v in options.items() if types[k] == 6)),
            'options': [{'name': k, 'type': types[k], 'value': str(v) if types[k] == 6 else v}
                        for k, v in options.items()]})
        return await self._send(token, payload, timeout)

    async def user_menu(self, uid, name, target, timeout=2.5):
        token, payload = self._new_interaction(uid)
        payload.update(type=2, data={'id': '1', 'name': name, 'type': 2, 'target_id': str(target),
                                     'resolved': self._resolved(target)})
        return await self._send(token, payload, timeout)

    async def autocomplete(self, uid, name, option, text):
        token, payload = self._new_interaction(uid)
        payload.update(type=4, data={'id': '1', 'name': name, 'type': 1, 'options': [
            {'name': option, 'type': 3, 'value': text, 'focused': True}]})
        state = await self._send(token, payload, 2.5)
        return state['responses'][0][1]['choices']

    async def click(self, uid, message, custom_id, values=None, resolved=None, timeout=2.5):
        """Use the control whose custom id contains ``custom_id``."""
        found = [c for c in walk(message['components']) if custom_id in (c.get('custom_id') or '')]
        assert len(found) == 1, f"{custom_id!r} matches {len(found)} controls"
        assert not found[0].get('disabled'), f"{custom_id!r} is disabled"
        token, payload = self._new_interaction(uid, message)
        data = {'component_type': found[0]['type'], 'custom_id': found[0]['custom_id'], 'id': 1}
        if values is not None:
            data['values'] = values
        if resolved:
            data['resolved'] = resolved
        payload.update(type=3, message=json.loads(json.dumps(message)), data=data)
        return await self._send(token, payload, timeout)

    async def submit(self, uid, modal, answers, message=None):
        """Send a modal back with ``answers`` in the order of its fields."""
        token, payload = self._new_interaction(uid, message)
        labels = []
        for label, answer in zip(modal['components'], answers):
            inner = label['component']
            field = {'type': inner['type'], 'custom_id': inner['custom_id'], 'id': 1, 'value': answer}
            labels.append({'type': 18, 'id': 1, 'component': field})
        payload.update(type=5, data={'custom_id': modal['custom_id'], 'components': labels})
        if message:
            payload['message'] = json.loads(json.dumps(message))
        return await self._send(token, payload, 2.5)

    async def typed(self, uid, text):
        await self.dispatch('MESSAGE_CREATE', {
            'id': str(next(self._ids)), 'channel_id': str(CHANNEL), 'guild_id': str(GUILD),
            'author': self.people[uid], 'member': {k: v for k, v in self.member(uid).items() if k != 'user'},
            'content': text, 'embeds': [], 'components': [], 'attachments': [], 'type': 0, 'pinned': False,
            'flags': 0, 'mentions': [], 'mention_roles': [], 'mention_everyone': False, 'tts': False,
            'edited_timestamp': None, 'timestamp': '2026-12-21T00:00:00+00:00'})

    async def shows(self, uid, *activities):
        """Somebody's Discord shows these activities from now on, and nothing else."""
        self.shown[uid] = {
            'user': {'id': str(uid)}, 'guild_id': str(GUILD), 'status': 'online',
            'activities': [{'type': 0, 'name': 'VALORANT', 'created_at': 1, 'id': 'x', **activity}
                           for activity in activities],
            'client_status': {'desktop': 'online'}}
        if self._ws is not None and not self._ws.closed:        # else the bot isn't there
            await self.dispatch('PRESENCE_UPDATE', self.shown[uid])

    async def react(self, uid, message, emoji, added=True):
        data = {'user_id': str(uid), 'channel_id': str(CHANNEL), 'message_id': message['id'],
                'guild_id': str(GUILD), 'emoji': {'id': None, 'name': emoji}, 'type': 0, 'burst': False}
        reactors = self.reactors[(message['id'], emoji)]
        if added:
            data['member'] = self.member(uid)
            reactors.append(uid)
        else:
            reactors.remove(uid)
        await self.dispatch(f"MESSAGE_REACTION_{'ADD' if added else 'REMOVE'}", data)

    def emojis(self, message):
        """The reactions on a post, in the order they were added."""
        return [emoji for (mid, emoji), uids in self.reactors.items() if mid == message['id'] and uids]

    async def delete(self, message):
        """Somebody deletes a post."""
        del self.messages[int(message['id'])]
        await self.dispatch('MESSAGE_DELETE', {
            'id': message['id'], 'channel_id': message['channel_id'], 'guild_id': str(GUILD)})

    async def join_voice(self, uid, channel=VOICE):
        await self.dispatch('VOICE_STATE_UPDATE', {
            'guild_id': str(GUILD), 'channel_id': str(channel) if channel else None, 'user_id': str(uid),
            'member': self.member(uid), 'session_id': f'v{uid}', 'deaf': False, 'mute': False,
            'self_deaf': False, 'self_mute': False, 'self_video': False, 'suppress': False,
            'request_to_speak_timestamp': None})

    async def plays(self, uid, *games):
        """What Discord shows somebody playing from now on."""
        await self.dispatch('PRESENCE_UPDATE', {
            'guild_id': str(GUILD), 'user': {'id': str(uid)}, 'status': 'online',
            'client_status': {'desktop': 'online'},
            'activities': [{'name': game, 'type': 0, 'created_at': 1} for game in games]})

    async def until(self, condition, what, timeout=30):
        """Wait for a request to make ``condition()`` true. A busy computer can take
        long to make a video, so only something that never happens runs into the limit."""
        async def wait():
            while not condition():
                self.changed.clear()
                if condition():
                    return
                try:
                    await asyncio.wait_for(self.changed.wait(), 0.2)
                except asyncio.TimeoutError:
                    pass
        try:
            await asyncio.wait_for(wait(), timeout)
        except asyncio.TimeoutError:
            raise AssertionError(f"never happened: {what}; rejected: {self.rejections}")

    # --- reading the channel -------------------------------------------------

    def visible(self):
        """Channel posts everyone sees, oldest first."""
        return [m for _, m in sorted(self.messages.items())
                if not m['flags'] & EPHEMERAL and int(m['channel_id']) not in self.threads]

    def in_thread(self, message):
        """What was posted in the thread on ``message``, oldest first."""
        return [m for _, m in sorted(self.messages.items()) if m['channel_id'] == message['id']]

    def count(self, since=0):
        tally = defaultdict(int)
        for method, _ in self.requests[since:]:
            tally[method] += 1
        return dict(tally)


def text_of(message):
    parts = [message.get('content') or '']
    parts += [c['content'] for c in walk(message.get('components') or []) if c['type'] == 10]
    for e in message.get('embeds') or []:
        parts += [e.get('title') or '', e.get('description') or '']
        parts += [f"{f['name']}\n{f['value']}" for f in e.get('fields', [])]
    return '\n'.join(p for p in parts if p)


def discord_now_snowflake():
    import time
    return int(time.time() * 1000 - 1420070400000) << 22
