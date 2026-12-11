"""Encrypted photo messages following TikTok's public web MultimediaPlugin.

Source: public assets {41466.c15504c7,5202.85cbc98e}.js, 2026-12-11.
See PROTOCOL.md for their URLs and verification boundaries.
The uploader commits cipher_v2 server encryption; only its encrypted URI/key
are included in the picture card and send_media_list. No caption fallback.
"""
from __future__ import annotations

import re
import struct
from pathlib import Path

from .dm_http import DMError, blob, fields, first, integer, text
from .local_files import read_local

MAX_IMAGE_BYTES = 10 * 1024 * 1024


def image_input(path):
    source = Path(path)
    try:
        data = read_local(source, MAX_IMAGE_BYTES)
    except OSError:
        raise DMError('Image must be a bounded regular local file') from None
    if not data or len(data) > MAX_IMAGE_BYTES:
        raise DMError('Image exceeds size limit or is empty')
    if data.startswith(b'\x89PNG\r\n\x1a\n') and len(data) >= 33 and data[12:16] == b'IHDR':
        width, height = struct.unpack('>II', data[16:24])
        filename = 'photo.png'
    elif data.startswith(b'\xff\xd8'):
        width = height = 0
        pos = 2
        while pos < len(data):
            if data[pos] != 255:
                break
            while pos < len(data) and data[pos] == 255:
                pos += 1
            if pos >= len(data):
                break
            marker = data[pos]
            pos += 1
            if marker in (0xD9, 0xDA):
                break
            if marker == 1 or 0xD0 <= marker <= 0xD8:
                continue
            if pos + 2 > len(data):
                break
            length = int.from_bytes(data[pos:pos + 2], 'big')
            if length < 2 or pos + length > len(data):
                break
            if marker in (0xC0, 0xC1, 0xC2) and length >= 8:
                height, width = struct.unpack('>HH', data[pos + 3:pos + 7])
                break
            pos += length
        filename = 'photo.jpg'
    else:
        raise DMError('Only PNG and JPEG photos are supported')
    if not 1 <= width <= 16384 or not 1 <= height <= 16384 or width * height > 40_000_000:
        raise DMError('Image dimensions are invalid or exceed limits')
    return data, filename, width, height


def upload_config(client):
    """Current SDK GetUploadConfig: command 2059, not obsolete JSON 2003."""
    result = client.call('/v1/media/upload_config', 2059, b'')
    response = fields(first(result, 2059, b''))
    configs = [fields(raw) for raw in response.get(1, [])]
    images = [item for item in configs if first(item, 1, 1) == 1]
    if len(images) != 1:
        raise DMError('Photo upload configuration unavailable')
    item = images[0]
    config = {'service_id': text(item, 2), 'host': text(item, 3), 'auth_token': {
        'access_key_id': text(item, 6), 'session_token': text(item, 7),
        'secret_access_key': text(item, 8), 'expire_time': str(first(item, 4)),
        'current_time': str(first(item, 5))}}
    if not all((config['service_id'], config['host'], config['auth_token']['access_key_id'],
                config['auth_token']['session_token'], config['auth_token']['secret_access_key'])):
        raise DMError('Photo upload configuration incomplete')
    return config


def photo_payload(conversation, result, *, size, filename, width, height, client_id):
    if (conversation.type != 1 or not conversation.short_id or
            not re.fullmatch(r'0:1:[0-9]+:[0-9]+', conversation.id)):
        raise DMError('Validated direct conversation required')
    encryption = result.get('Encryption') or {}
    uri, key = encryption.get('Uri'), encryption.get('SecretKey')
    if (not isinstance(uri, str) or not uri or len(uri) > 4096 or
            not isinstance(key, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', key)):
        raise DMError('Upload did not return an encrypted photo URI and key')
    if encryption.get('Algorithm') != 'aes-256-gcm':
        raise DMError('Unsupported photo encryption algorithm')
    for name, expected in [('ImageWidth', width), ('ImageHeight', height)]:
        actual = result.get(name)
        if actual is not None and int(actual) != expected:
            raise DMError('Upload photo dimensions changed unexpectedly')
    resolution = integer(1, width) + integer(2, height)
    image = blob(1, uri) + blob(5, resolution) + blob(6, key) + integer(7, 0)
    extra = {'image_width': str(width), 'image_height': str(height),
             'decrypt_key': key, 'quote_preview': 'dm_cam_preview_photo',
             'sender_preview': 'sender_preview'}
    query = blob(1, uri) + b''.join(blob(2, blob(1, k) + blob(2, v)) for k, v in extra.items())
    preview = (blob(1, blob(1, 'You sent a 📷')) + blob(2, blob(1, 'sent a 📷'))
               + blob(3, blob(1, '[Photo]')))
    card = blob(1, image) + blob(3, preview) + blob(200, blob(1, query))
    content = blob(4, card)
    metadata = (integer(1, width) + integer(2, height) + integer(4, size)
                + blob(5, filename))
    media = integer(1, 1) + blob(2, uri) + blob(3, key) + blob(10, metadata)
    ext = {'s:client_message_id': client_id, 'a:entrance_type': '1', 's:mode': '0'}
    return (blob(1, conversation.id) + integer(2, 1) + integer(3, conversation.short_id)
            + blob(4, '{"hack":"1"}')
            + b''.join(blob(5, blob(1, k) + blob(2, v)) for k, v in ext.items())
            + integer(6, 1802) + blob(7, conversation.ticket) + blob(8, client_id)
            + blob(13, content) + blob(14, 'private_image') + blob(17, media))


def send_image(client, conversation, *, path, client_id):
    from .image_upload import upload_image
    data, filename, width, height = image_input(path)
    account = client.account()
    own = str(account.get('user_id_str') or account.get('user_id') or account.get('uid') or '')
    if own not in conversation.id.split(':')[2:]:
        raise DMError('Photo conversation does not belong to the authenticated account')
    config = upload_config(client)
    # MultimediaPlugin's uploadRegion default, separately from HTTP host region.
    result = upload_image(config, data, filename=filename, user_id=own, region='cn-north-1')
    payload = photo_payload(conversation, result, size=len(data), filename=filename,
                            width=width, height=height, client_id=client_id)
    return client.send_payload(payload, client_id)
