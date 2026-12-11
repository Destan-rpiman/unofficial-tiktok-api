"""TikTok AudioCard voice send through the first-party VOD pipeline.

Wire evidence: public web 41466.c15504c7.js MultimediaPlugin,
5202.85cbc98e.js generated schema, 25486.8d13a717.js BytedUpload.
Source-backed, offline-tested; live upload/provider delivery is NOT proven.
"""
from __future__ import annotations

import math
from pathlib import Path
import re

from .dm_http import DMError, blob, fields, first, integer, text
from .voice_upload import upload_audio, MAX_AUDIO_BYTES
from .local_files import read_local


def audio_input(path):
    """Accept bounded common TTS output containers without transcoding/network."""
    source = Path(path)
    try:
        data = read_local(source, MAX_AUDIO_BYTES)
    except OSError:
        raise DMError('Voice input unavailable or not a regular file') from None
    if not 0 < len(data) <= MAX_AUDIO_BYTES:
        raise DMError('Voice input empty or exceeds ten MiB')
    if data.startswith(b'ID3') or len(data) >= 2 and data[0] == 255 and data[1] & 0xE0 == 0xE0:
        name = 'voice.mp3'
    elif data.startswith(b'OggS') and (b'OpusHead' in data[:256] or b'vorbis' in data[:256]):
        name = 'voice.ogg'
    elif len(data) >= 12 and data[:4] == b'RIFF' and data[8:12] == b'WAVE':
        name = 'voice.wav'
    elif len(data) >= 12 and data[4:8] == b'ftyp' and data[8:12] == b'M4A ':
        name = 'voice.m4a'
    else:
        raise DMError('Voice input is not a supported MP3, Opus/Ogg, WAV or M4A container')
    return data, name


def upload_config(client):
    """Select audio STS but video host/space exactly as MultimediaPlugin does.

    Both are required; do not silently reuse video credentials for audio.
    """
    raw = client.call('/v1/media/upload_config', 2059, b'')
    configs = [fields(item) for item in fields(first(raw, 2059, b'')).get(1, [])]
    audio = [c for c in configs if first(c, 1, 1) == 3]
    video = [c for c in configs if first(c, 1, 1) == 2]
    if len(audio) != 1 or len(video) != 1:
        raise DMError('Native voice requires audio and video upload configurations')
    a, v = audio[0], video[0]
    config = {'space_name': text(v, 2), 'host': text(v, 3), 'auth_token': {
        'access_key_id': text(a, 6), 'session_token': text(a, 7), 'secret_access_key': text(a, 8)}}
    if not config['space_name'] or not config['host'] or not all(config['auth_token'].values()):
        raise DMError('Native voice upload configuration incomplete')
    return config


def voice_payload(conversation, result, *, size, filename, client_id):
    if (conversation.type != 1 or type(conversation.short_id) is not int or conversation.short_id <= 0
            or not re.fullmatch(r'0:1:[0-9]+:[0-9]+', conversation.id)):
        raise DMError('Validated direct conversation required')
    vid, meta = result.get('Vid'), result.get('VideoMeta')
    if not isinstance(vid, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,256}', vid) or not isinstance(meta, dict):
        raise DMError('Committed voice ID and metadata required')
    duration, codec = meta.get('Duration'), meta.get('Codec')
    if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not math.isfinite(duration) or not 0 < duration <= 600:
        raise DMError('Committed voice duration invalid')
    if not isinstance(codec, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}', codec):
        raise DMError('Committed voice codec invalid')
    if type(size) is not int or not 0 < size <= MAX_AUDIO_BYTES:
        raise DMError('Voice size invalid')
    if filename not in ('voice.mp3', 'voice.ogg', 'voice.wav', 'voice.m4a'):
        raise DMError('Voice filename invalid')
    if not isinstance(client_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', client_id):
        raise DMError('Voice client ID invalid')
    # AudioCard.req_base (200) -> BaseReq.query_data (1) -> resource_id (1).
    card = blob(200, blob(1, blob(1, vid)))
    content = blob(14, card)
    metadata = (integer(3, int(duration * 1000)) + integer(4, size)
                + blob(5, filename) + blob(6, codec))
    media = integer(1, 3) + blob(2, vid) + blob(10, metadata)
    # The card itself contains no invented waveform/duration fields. Server
    # resolves the resource from req_base; duration belongs to media metadata.
    ext = {'s:client_message_id': client_id, 'a:entrance_type': '1', 's:mode': '0'}
    return (blob(1, conversation.id) + integer(2, 1) + integer(3, conversation.short_id)
            + blob(4, '') + b''.join(blob(5, blob(1, k) + blob(2, v)) for k, v in ext.items())
            + integer(6, 1813) + blob(7, conversation.ticket) + blob(8, client_id)
            + blob(13, content) + blob(17, media))


def send_voice(client, conversation, *, path, client_id):
    """Upload one local voice file, then require the matching real IM receipt.

    No fallback text, no caption, no upload retries; caller owns request-ID
    deduplication before invoking this operation. No live validation is implied.
    """
    if (conversation.type != 1 or type(conversation.short_id) is not int or conversation.short_id <= 0
            or not re.fullmatch(r'0:1:[0-9]+:[0-9]+', conversation.id)):
        raise DMError('Validated direct conversation required')
    if not isinstance(client_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', client_id):
        raise DMError('Voice client ID invalid')
    data, filename = audio_input(path)
    account = client.account()
    own = str(account.get('user_id_str') or account.get('user_id') or account.get('uid') or '')
    if own not in conversation.id.split(':')[2:]:
        raise DMError('Voice conversation does not belong to the authenticated account')
    config = upload_config(client)
    result = upload_audio(config, data, user_id=own)
    payload = voice_payload(conversation, result, size=len(data), filename=filename, client_id=client_id)
    return client.send_payload(payload, client_id)
