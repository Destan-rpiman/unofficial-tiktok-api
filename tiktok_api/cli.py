"""Standalone cookie-authenticated DM CLI with bounded media receive/send."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import urllib.parse
import uuid

from .dm_http import DMClient, DMError
from .local_files import read_local, reject_links

MAX_COOKIE_BYTES = 1024 * 1024


def load_cookies(path):
    """Accept Cookie-Editor JSON arrays or a name/value object, never print values."""
    try:
        data = json.loads(read_local(path, MAX_COOKIE_BYTES).decode('utf-8-sig'))
    except (OSError, ValueError):
        raise DMError('Cookie JSON could not be read; export TikTok cookies using Cookie-Editor') from None
    if isinstance(data, list):
        cookies = {}
        for item in data:
            if not isinstance(item, dict):
                raise DMError('Invalid Cookie-Editor JSON entry')
            domain = str(item.get('domain', '.tiktok.com')).lower().lstrip('.')
            if domain != 'tiktok.com' and not domain.endswith('.tiktok.com'):
                continue
            name, value = item.get('name'), item.get('value')
            if not isinstance(name, str) or not isinstance(value, str):
                raise DMError('Cookie names and values must be strings')
            if name in cookies and cookies[name] != value:
                raise DMError('Conflicting cookie values; export only the current TikTok site')
            cookies[name] = value
    elif isinstance(data, dict):
        cookies = data.get('cookies', data)
        if not isinstance(cookies, dict):
            raise DMError('Expected a Cookie-Editor array or a cookie name/value object')
    else:
        raise DMError('Expected a Cookie-Editor array or a cookie name/value object')
    if not cookies.get('sessionid') or 'PASTE_' in str(cookies.get('sessionid')):
        raise DMError('Replace the example placeholders with your own logged-in TikTok cookies')
    if any(not isinstance(k, str) or not isinstance(v, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', k)
           or any(c in v for c in '\r\n;') for k, v in cookies.items()):
        raise DMError('Invalid cookie name or value')
    return cookies


def resolve(client, username):
    """Resolve only a unique participant of an existing authenticated private chat."""
    username = username.removeprefix('@')
    if not re.fullmatch(r'[A-Za-z0-9_.]{1,32}', username):
        raise DMError('Invalid TikTok username')
    account = client.account()
    own = str(account.get('user_id_str') or account.get('user_id') or account.get('uid') or '')
    conversations = [c for c in client.conversations() if c.type == 1 and c.short_id
                     and re.fullmatch(r'0:1:[0-9]+:[0-9]+', c.id)
                     and own in c.id.split(':')[2:]]
    peers = sorted({p for c in conversations for p in c.id.split(':')[2:] if p != own})
    if not own or not peers:
        raise DMError('No existing private TikTok conversation found')
    matches = set()
    # Keep URL length bounded even for accounts with many existing chats.
    for start in range(0, len(peers), 50):
        subset = peers[start:start + 50]
        url = 'https://www.tiktok.com/tiktok/v1/im/user/profile/?aid=1988&user_ids=' + urllib.parse.quote(json.dumps(subset))
        data = json.loads(client.request(url))
        if data.get('status_code') != 0:
            raise DMError('Participant profile lookup failed')
        for user in data.get('users', []):
            profile = user.get('im_user_profile') or {}
            peer = str(profile.get('user_id_str') or profile.get('user_id') or '')
            if peer in subset and str(profile.get('unique_id', '')).casefold() == username.casefold():
                matches.add(peer)
    if len(matches) != 1:
        raise DMError('Username was not uniquely found among existing private chats')
    target = matches.pop()
    chats = [c for c in conversations if set(c.id.split(':')[2:]) == {own, target}]
    if len(chats) != 1:
        raise DMError('Private conversation could not be uniquely verified')
    return own, target, chats[0]


def send_once(client, *, username, message=None, image=None, voice=None, sticker=None, request_id, state_dir):
    if sum(x is not None for x in (message, image, voice, sticker)) != 1:
        raise DMError('Choose exactly one of message text, --img, --voice or --sticker')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', request_id):
        raise DMError('Request ID must contain 1–100 letters, digits, underscores or hyphens')
    own, target, conversation = resolve(client, username)
    sender = None
    if sticker is not None:
        from .sticker_message import send_sticker
        if not isinstance(sticker, str) or not re.fullmatch(r'[0-9]{1,100}', sticker):
            raise DMError('Sticker ID must contain 1–100 digits')
        content_hash = hashlib.sha256(sticker.encode()).hexdigest()
        sender = lambda cid, snapshot: send_sticker(client, conversation, sticker, client_id=cid)
    elif image:
        from .image_message import image_input, send_image
        data, _, _, _ = image_input(image)
        content_hash = hashlib.sha256(data).hexdigest()
        sender = lambda cid, snapshot: send_image(client, conversation, path=snapshot, client_id=cid)
    elif voice:
        from .voice_message import audio_input, send_voice
        data, _ = audio_input(voice)
        content_hash = hashlib.sha256(data).hexdigest()
        sender = lambda cid, snapshot: send_voice(client, conversation, path=snapshot, client_id=cid)
    else:
        if not isinstance(message, str) or not message.strip() or len(message) > 6000:
            raise DMError('Message must contain 1–6000 characters')
        content_hash = hashlib.sha256(message.encode()).hexdigest()
        sender = lambda cid, snapshot: client.send(conversation, message, cid)
    try:
        root = reject_links(state_dir)
    except OSError:
        raise DMError('State directory cannot contain symbolic links or junctions') from None
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    root.chmod(0o700)
    ledger = root / (hashlib.sha256((own + ':' + request_id).encode()).hexdigest() + '.json')
    kind = 'sticker' if sticker is not None else 'image' if image else 'voice' if voice else 'text'
    fingerprint = hashlib.sha256(json.dumps([target, kind, content_hash]).encode()).hexdigest()
    if ledger.exists() or ledger.is_symlink():
        if ledger.is_symlink():
            raise DMError('Invalid send record')
        previous = json.loads(read_local(ledger, 64 * 1024))
        if previous.get('fingerprint') != fingerprint:
            raise DMError('Request ID was already used for different content')
        if previous.get('state') == 'accepted':
            return {**previous['receipt'], 'deduplicated': True}
        raise DMError('An earlier attempt exists; delivery may be uncertain. Do not automatically resend')
    record = {'state': 'attempt_started', 'fingerprint': fingerprint}
    fd = os.open(ledger, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as handle:
        json.dump(record, handle); handle.flush(); os.fsync(handle.fileno())
    client_id = str(uuid.uuid4())
    if image or voice:
        # Bind the effect to the exact bytes hashed above. An editor changing
        # the original path during recipient/network work cannot alter upload.
        with tempfile.TemporaryDirectory(prefix='tiktok-send-') as snapshot_dir:
            snapshot = Path(snapshot_dir) / 'media'
            snapshot.write_bytes(data)
            snapshot.chmod(0o600)
            result = sender(client_id, snapshot)
    else:
        result = sender(client_id, None)
    receipt = {'state': 'accepted', 'messageId': result['server_message_id'], 'requestId': request_id}
    record.update(state='accepted', receipt=receipt)
    # If the process stops here, the earlier reservation still prevents replay.
    with ledger.open('w') as handle:
        json.dump(record, handle); handle.flush(); os.fsync(handle.fileno())
    return receipt


def receive(client, *, username, limit=20, download_dir=None):
    """Read only the verified peer's messages from one bounded history page.

    Keep raw protobuf, CDN signatures and encryption keys inside this function.
    Each media failure is explicit and does not hide other received messages.
    This is a history read, not a cursor-draining realtime subscription.
    """
    from .dm_media import extract_media, UnsupportedMediaError
    from .sticker_message import extract_sticker
    from .media_receive import materialize_message
    if type(limit) is not int or not 1 <= limit <= 50:
        raise DMError('Receive limit must be between 1 and 50')
    own, peer, chat = resolve(client, username)
    output = []
    for message in client.history(chat, limit=limit):
        if (message.get('conversationId') != chat.id
                or str(message.get('senderId')) != peer):
            continue
        content, proto = message.get('content', {}), message.get('_proto')
        descriptors = extract_media(content, proto) + extract_sticker(content, proto)
        item = {'messageId': str(message['id']), 'timestamp': message.get('timestamp'),
                'text': message.get('text', ''), 'messageType': message.get('messageType'),
                'media': [{'kind': d['type'], 'isSticker': bool(d.get('isSticker')),
                           'encrypted': bool(d['encrypted']),
                           'urlAvailable': bool(d['urls'])} for d in descriptors]}
        if download_dir is not None and descriptors:
            try:
                item['attachments'] = materialize_message(message, download_dir, own_id=own)
                item['downloadState'] = 'downloaded'
            except Exception as exc:
                item['downloadState'] = 'unsupported' if isinstance(exc, UnsupportedMediaError) else 'failed'
                item['error'] = str(exc) if isinstance(exc, DMError) else 'Media download failed'
        output.append(item)
    incomplete = any(item.get('downloadState') in ('failed', 'unsupported') for item in output)
    return {'state': 'partial' if incomplete else 'received', 'messages': output,
            'scope': 'recent_history', 'limit': limit, 'realtime': False}


def main(argv=None):
    parser = argparse.ArgumentParser(prog='tiktok.py', description='Unofficial TikTok DMs using your Cookie-Editor JSON export.')
    parser.add_argument('--cookies', default='cookies.json', help='Cookie-Editor JSON export (default: cookies.json)')
    parser.add_argument('--state-dir', default='.state', help='Private send receipts directory (default: .state)')
    sub = parser.add_subparsers(dest='command')
    sub.add_parser('tui', help='Open the Textual terminal; wait for Firefox Cookie-Editor JSON')
    send = sub.add_parser('sendto', help='Send to an existing private chat by @username')
    send.add_argument('username')
    send.add_argument('message', nargs='?')
    media = send.add_mutually_exclusive_group()
    media.add_argument('--img', metavar='PATH', help='Send a PNG/JPEG photo (up to 10 MiB)')
    media.add_argument('--voice', metavar='PATH', help='Experimental native voice upload; not live-proven')
    media.add_argument('--sticker', metavar='ID', help='Native sticker send (fails explicitly if protocol is unsupported)')
    send.add_argument('--request-id', help='Reuse this ID to inspect/deduplicate an attempt; no automatic retry')
    send.add_argument('--dry-run', action='store_true', help='Verify recipient only; send nothing')
    incoming = sub.add_parser('receive', help='Read the latest messages from one existing private chat')
    incoming.add_argument('username')
    incoming.add_argument('--limit', type=int, choices=range(1, 51), default=20, metavar='1..50')
    incoming.add_argument('--download-dir', metavar='PATH', help='Download supported photos, stickers and voice attachments privately')
    args = parser.parse_args(argv)
    if args.command in (None, 'tui'):
        from .tui import TikTokTerminal
        TikTokTerminal(cookie_path=args.cookies, state_dir=args.state_dir).run()
        return 0
    if args.command == 'sendto' and sum(x is not None for x in (args.message, args.img, args.voice, args.sticker)) != 1:
        parser.error('Choose exactly one message, --img PATH, --voice PATH or --sticker ID')
    os.umask(0o077)
    request_id = getattr(args, 'request_id', None) or uuid.uuid4().hex
    try:
        client = DMClient(load_cookies(args.cookies))
        if args.command == 'receive':
            result = receive(client, username=args.username, limit=args.limit, download_dir=args.download_dir)
        elif args.dry_run:
            resolve(client, args.username)
            result = {'state': 'recipient_verified', 'sent': False}
        else:
            # Print the ID before any effect so an interrupted call can be inspected.
            print(json.dumps({'state': 'preparing', 'requestId': request_id}), flush=True)
            result = send_once(client, username=args.username, message=args.message, image=args.img,
                               voice=args.voice, sticker=args.sticker, request_id=request_id, state_dir=args.state_dir)
        print(json.dumps(result, ensure_ascii=False))
        return 1 if result['state'] == 'partial' else 0
    except Exception as exc:
        # Raw HTTP exceptions and URLs can contain private values. Only our
        # explicit local/protocol validation errors may be rendered.
        detail = str(exc) if isinstance(exc, DMError) else 'Operation failed; automatic retry is disabled'
        print(json.dumps({'state': 'failed_or_uncertain', 'requestId': request_id,
                          'error': detail, 'automaticRetry': False}, ensure_ascii=False))
        return 1
