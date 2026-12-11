"""Bounded inbound TikTok media staging; never returns keys or signed URLs.

Wire evidence (public asset URLs and hashes in PROTOCOL.md):
41466.c15504c7.js decryptMedia/tX/tZ:
photo cipher = 12-byte IV followed by AES-256-GCM ciphertext and 16-byte tag.
5202.85cbc98e.js BaseImage.decrypt_key=6, MediaInfo.decrypt_key=3;
MediaInfo.url_info_list=20, MediaURLStruct.url_list=2, duration=22 (ms).
Only the photo cipher has a verified receive contract; encrypted audio and
stickers fail before I/O. BaseImage's shared decrypt_key field does not prove
that the photo decryptor applies to StickerCard.
"""
from __future__ import annotations

import hashlib
import http.client
import ipaddress
import os
from pathlib import Path
import re
import socket
import ssl
import tempfile
import urllib.parse

from . import dm_media as media
from .dm_http import DMError
from .local_files import reject_links

MAX_ATTACHMENTS = 10
MAX_BYTES = 10 * 1024 * 1024


class _PinnedHTTPS(http.client.HTTPSConnection):
    """TLS verifies the original host while TCP uses a validated public IP."""
    def __init__(self, host, address, timeout):
        super().__init__(host, timeout=timeout, context=ssl.create_default_context())
        self.address = address

    def connect(self):
        sock = socket.create_connection(self.address, self.timeout)
        try:
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except BaseException:
            sock.close()
            raise


def fetch_media(url, *, max_bytes, own_id=None, image=False, timeout=10):
    """Single cookie-free HTTPS GET, no proxies/redirects/retries or DNS rebinding."""
    valid = media._urls([url])
    if len(valid) != 1:
        raise DMError('Inbound media URL is invalid')
    parsed = urllib.parse.urlsplit(valid[0])
    host = parsed.hostname.lower()
    if not any(host == suffix or host.endswith('.' + suffix) for suffix in media._CDN_SUFFIXES):
        raise DMError('Inbound media URL is outside supported CDN hosts')
    try:
        addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
            raise DMError('Inbound media destination is not public')
        address = addresses[0][4][:2]
        connection = _PinnedHTTPS(host, address, timeout)
        try:
            headers = {'User-Agent': 'Mozilla/5.0', 'Referer': 'https://www.tiktok.com/',
                       'Accept': 'image/*' if image else 'audio/*'}
            # Public web MultimediaPlugin requires these photo CDN headers. The
            # user hash is scoped to the validated TikTok CDN and never returned.
            if image and own_id is not None:
                if not isinstance(own_id, str) or not re.fullmatch(r'[0-9]{1,40}', own_id):
                    raise DMError('Inbound media account identity is invalid')
                headers['mint-token'] = '8a8a1162ec959995aa156772a5ce52b3'
                headers['X-User'] = hashlib.md5(own_id.encode(), usedforsecurity=False).hexdigest()
            target = urllib.parse.urlunsplit(('', '', parsed.path or '/', parsed.query, ''))
            connection.request('GET', target, headers=headers)
            response = connection.getresponse()
            if response.status != 200:
                raise DMError('Inbound media HTTP request was rejected')
            raw_length = response.getheader('Content-Length')
            if raw_length is not None and (not raw_length.isdecimal() or int(raw_length) > max_bytes):
                raise DMError('Inbound media exceeds size limit')
            data = response.read(max_bytes + 1)
            if not data or len(data) > max_bytes:
                raise DMError('Inbound media is empty or exceeds size limit')
            return data
        finally:
            connection.close()
    except DMError:
        raise
    except (OSError, ValueError, http.client.HTTPException):
        raise DMError('Inbound media download failed') from None


def decrypt_photo(data, key):
    if not isinstance(key, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', key) or len(data) <= 28:
        raise DMError('Inbound photo encryption metadata is invalid')
    try:
        from Crypto.Cipher import AES
    except ImportError:
        raise media.UnsupportedMediaError('Photo decryption requires installed pycryptodome') from None
    try:
        cipher = AES.new(bytes.fromhex(key), AES.MODE_GCM, nonce=data[:12])
        return cipher.decrypt_and_verify(data[12:-16], data[-16:])
    except (ValueError, KeyError):
        raise DMError('Inbound photo authentication failed') from None


def _key_map(message):
    """Keys stay ephemeral; public extract_media() deliberately remains redacted."""
    body = media._mapping(message.get('_proto'))
    cards = media._mapping(media._one(body, 'content_pb', 20, {})) or message.get('content', {})
    picture = media._mapping(media._one(cards, 'picture_card', 4, {}))
    keys = {}
    for name, number in (('image', 1), ('image_mint', 6)):
        image = media._mapping(media._one(picture, name, number, {}))
        keys[('picture_card.' + name, media._string(media._one(image, 'image_id', 1, '')))] = media._string(media._one(image, 'decrypt_key', 6, ''))
    for raw in media._values(body, 'media_info_list', 24):
        item = media._mapping(raw)
        keys[('media_info_list', media._string(media._one(item, 'id', 1, '')))] = media._string(media._one(item, 'decrypt_key', 3, ''))
    return keys


def _format(data, kind):
    """Check bytes, never trust provider Content-Type, filename or URL suffix."""
    if kind == 'image':
        if data.startswith(b'\x89PNG\r\n\x1a\n'): return 'image/png', '.png'
        if data.startswith(b'\xff\xd8\xff'): return 'image/jpeg', '.jpg'
        if data.startswith((b'GIF87a', b'GIF89a')): return 'image/gif', '.gif'
        if data[:4] == b'RIFF' and data[8:12] == b'WEBP': return 'image/webp', '.webp'
    if kind == 'audio':
        if data.startswith(b'OggS'): return 'audio/ogg', '.ogg'
        if data[:4] == b'RIFF' and data[8:12] == b'WAVE': return 'audio/wav', '.wav'
        if data.startswith(b'#!AMR\n'): return 'audio/amr', '.amr'
        if data.startswith(b'ID3') or (len(data) > 2 and data[0] == 255 and data[1] & 0xE6 == 0xE2): return 'audio/mpeg', '.mp3'
        if len(data) > 2 and data[0] == 255 and data[1] & 0xF6 == 0xF0: return 'audio/aac', '.aac'
        if len(data) >= 16 and data[4:8] == b'ftyp' and data[8:12] in (b'M4A ', b'M4B '): return 'audio/mp4', '.m4a'
    raise media.UnsupportedMediaError('Inbound media bytes do not match supported image/audio formats')


def _private_directory(root):
    try:
        root = reject_links(root)
    except OSError:
        raise DMError('Inbound download directory cannot contain symbolic links or junctions') from None
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not root.is_dir() or (hasattr(os, 'getuid') and root.stat().st_uid != os.getuid()):
        raise DMError('Inbound download directory is not privately owned')
    root.chmod(0o700)
    return root


def materialize_message(message, download_root, *, max_bytes=MAX_BYTES, own_id=None):
    """Return local {kind,path,mimeType,durationMs?}; caller checks sender first.

    max_bytes bounds the total downloaded bytes across this message, including
    encryption overhead. No unrelated messages are fetched or inspected.
    """
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or not 1024 <= max_bytes <= 25 * 1024 * 1024:
        raise ValueError('Inbound media size limit must be 1 KiB to 25 MiB')
    from .sticker_message import extract_sticker
    descriptors = (media.extract_media(message.get('content', {}), message.get('_proto'))
                   + extract_sticker(message.get('content', {}), message.get('_proto')))
    if len(descriptors) > MAX_ATTACHMENTS:
        raise DMError('Inbound message has too many media variants')
    if not descriptors:
        return []
    # A MediaInfo entry can repeat the sticker's image ID. Check this boundary
    # before deduplication so that a generic image entry cannot accidentally
    # route an encrypted sticker through the verified photo-only decryptor.
    if any(item.get('isSticker') and item['encrypted'] for item in descriptors):
        raise media.UnsupportedMediaError('Encrypted sticker receive cipher is unverified')
    keys = _key_map(message)
    selected, identities = [], set()
    # PictureCard and MediaInfo often describe the same full-size photo. Prefer
    # the first usable URL, never substitute thumbnails or return duplicate files.
    for item in descriptors:
        identity = (item['type'], item['id']) if item['id'] else (item['type'], tuple(item['urls']))
        if identity in identities or not item['urls']:
            continue
        identities.add(identity)
        selected.append(item)
    if not selected:
        raise media.UnsupportedMediaError('Inbound media has no resolved CDN URL')
    for item in selected:
        if item['encrypted'] and item['type'] != 'image':
            raise media.UnsupportedMediaError('Encrypted audio receive cipher is unverified')
        if item['encrypted'] and not re.fullmatch(r'[0-9a-fA-F]{64}', keys.get((item['source'], item['id']), '')):
            raise DMError('Inbound photo encryption metadata is invalid')
    root = _private_directory(download_root)
    output, created, remaining = [], [], max_bytes
    try:
        for item in selected:
            data = fetch_media(item['urls'][0], max_bytes=remaining, own_id=own_id, image=item['type'] == 'image')
            remaining -= len(data)
            if item['encrypted']:
                data = decrypt_photo(data, keys[(item['source'], item['id'])])
            mime, suffix = _format(data, item['type'])
            fd, path = tempfile.mkstemp(prefix='tiktok-', suffix=suffix, dir=root)
            created.append(Path(path))
            with os.fdopen(fd, 'wb') as handle:
                handle.write(data)
            result = {'kind': item['type'], 'path': str(Path(path).absolute()), 'mimeType': mime}
            duration = item.get('duration')
            if item['type'] == 'audio' and isinstance(duration, int) and 0 < duration <= 24 * 60 * 60 * 1000:
                result['durationMs'] = duration
            output.append(result)
        return output
    except BaseException:
        for path in created:
            path.unlink(missing_ok=True)
        raise
