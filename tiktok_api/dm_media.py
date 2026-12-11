"""Source-backed TikTok DM media extraction and encrypted photo sending.

Protocol provenance (public, inspected 2026-12-11):
* TikTok webapp-desktop builder-runtime.1dbc238a.js -> messages.49e11a0d.js
  -> 5202.85cbc98e.js (generated im_proto schema), and 85075.98cd21a0.js
  (message type/content selection), served below SOURCE_BASE.
* im_proto.MessageBody: content_pb=20, repeated media_info_list=24.
  MediaInfo: id=1, type=2 (IMG=1/AUDIO=3), decrypt_key=3,
  repeated MediaURLStruct url_info_list=20. Its URL list is field 2.
* MessageContent.picture_card=4; PictureCard.image=1, thumbnail=2,
  image_mint=6, thumbnail_mint=7. BaseImage: image_id=1, url_list=2,
  resolution=5, decrypt_key=6. Template picture type=1802, audio=1813.
* GET_MEDIA_UPLOAD_TOKEN=2003 has vsdk_version=1, token_type=2;
  response access_key=1, hosts=2, token=3, token_type=4,
  secret_access_key=5, space_name=6, service_id=7, expire_time=8,
  current_time=9. Tokens alone do not establish a working uploader.
* GET_MEDIA_URLS=2004 exists, but its HTTP route and required runtime
  options were not established. No URI-to-URL conversion is invented.

The maintained Linkmail16/ReLttk-TikTok-Client-Bot client.py at commit
cc8d1419d2b35d8fc96c051eb9d0b769e9437a25 recognizes voice type 1813,
but treats field 24.1 as a URL. Current TikTok JS defines it as an ID;
this module deliberately reads the actual URL list instead.

Receive extraction and cookie-free unencrypted CDN downloads are implemented.
Encrypted PNG/JPEG sending delegates to image_message/image_upload, validated
live during development. Native voice delegates to voice_message/voice_upload
and is source-backed/offline-tested, not live-proven. Receive materialization
and photo decryption live in media_receive; encrypted audio remains unsupported.
See PROTOCOL.md for evidence and verification boundaries.
"""
from __future__ import annotations

from collections.abc import Mapping
import urllib.error
import urllib.parse
import urllib.request

from .dm_http import DMError, fields

SOURCE_BASE = ('https://sf16-website-login.neutral.tiktokcdn-eu.com/obj/'
               'tiktok_web_login_static_eu/tiktok/webapp/main/react-v18/'
               'webapp-desktop/static/js/async/')
PROTOCOL_SOURCES = (SOURCE_BASE + '5202.85cbc98e.js',
                    SOURCE_BASE + '85075.98cd21a0.js')
_CDN_SUFFIXES = ('tiktokcdn.com', 'tiktokcdn-eu.com', 'tiktokcdn-us.com',
                 'tiktokv.com', 'ibyteimg.com', 'ibytedtos.com', 'byteoversea.com')


class UnsupportedMediaError(DMError):
    """A media operation whose complete wire flow has not been established."""


def _mapping(value):
    if isinstance(value, bytes):
        return fields(value)
    return value if isinstance(value, Mapping) else {}


def _values(data, name, number):
    data = _mapping(data)
    value = data.get(name, data.get(number, data.get(str(number), [])))
    return value if isinstance(value, list) else [value]


def _one(data, name, number, default=None):
    values = _values(data, name, number)
    return values[0] if values else default


def _string(value):
    if isinstance(value, bytes):
        try:
            return value.decode('utf-8')
        except UnicodeDecodeError:
            return ''
    return value if isinstance(value, str) else ''


def _number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value >= 0:
        return value
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        return int(value)
    return None


def _urls(values):
    result = []
    for value in values:
        url = _string(value)
        try:
            parsed = urllib.parse.urlsplit(url)
            valid = (parsed.scheme == 'https' and parsed.hostname
                     and not parsed.username and not parsed.password
                     and parsed.port in (None, 443)
                     and not any(ord(c) < 33 or ord(c) == 127 for c in url))
        except ValueError:
            valid = False
        if valid and url not in result:
            result.append(url)
    return result


def _descriptor(kind, media_id, urls, key, source, **metadata):
    encrypted = bool(key)
    return {'type': kind, 'id': _string(media_id), 'urls': _urls(urls),
            'encrypted': encrypted, 'source': source,
            'status': ('encrypted_unsupported' if encrypted else
                       'url_available' if _urls(urls) else 'url_unavailable'),
            **{k: v for k, v in metadata.items() if v is not None and v != ''}}


def extract_media(content: dict, proto: bytes | Mapping | None = None) -> list[dict]:
    """Extract photo/voice descriptors without I/O, URL guessing, or secret keys.

    ``content`` may be the decoded MessageContent dict or an existing JSON
    message content. ``proto`` may be raw MessageBody protobuf, dm_http.fields
    output, its string-keyed equivalent, or a named decoded MessageBody dict.
    JSON text alone does not contain modern media URLs: retain fields 20/24.
    ``duration`` preserves the wire integer; its unit is not assumed.
    Encrypted objects remain visible but cannot be downloaded by this module.
    """
    if not isinstance(content, Mapping):
        raise TypeError('Message content must be a mapping')
    body = _mapping(proto)
    cards = _mapping(_one(body, 'content_pb', 20, {}))
    if not cards:
        cards = content
    result = []
    picture = _mapping(_one(cards, 'picture_card', 4, {}))
    # Full image variants only; thumbnail URLs are not a photo substitute.
    for name, number in (('image', 1), ('image_mint', 6)):
        image = _mapping(_one(picture, name, number, {}))
        if not image:
            continue
        resolution = _mapping(_one(image, 'resolution', 5, {}))
        result.append(_descriptor(
            'image', _one(image, 'image_id', 1, ''),
            _values(image, 'url_list', 2), _one(image, 'decrypt_key', 6, ''),
            'picture_card.' + name,
            width=_number(_one(resolution, 'width', 1)),
            height=_number(_one(resolution, 'height', 2))))
    for raw in _values(body, 'media_info_list', 24):
        info = _mapping(raw)
        kind = {1: 'image', 3: 'audio'}.get(_number(_one(info, 'type', 2, 1)))
        if not kind:
            continue
        variants = _values(info, 'url_info_list', 20) or [{}]
        for raw_variant in variants:
            variant = _mapping(raw_variant)
            result.append(_descriptor(
                kind, _one(info, 'id', 1, ''),
                _values(variant, 'url_list', 2),
                _one(info, 'decrypt_key', 3, ''), 'media_info_list',
                display_type=_string(_one(variant, 'display_type', 1)),
                width=_number(_one(variant, 'width', 20)),
                height=_number(_one(variant, 'height', 21)),
                duration=_number(_one(variant, 'duration', 22)),
                size=_number(_one(variant, 'size', 23)),
                codec=_string(_one(variant, 'codec', 25))))
    # Preserve recognition when a server omits media fields, without claiming
    # that an opaque resource ID or a waveform is a downloadable voice file.
    message_type = _number(_one(body, 'message_type', 6))
    if message_type is None:
        message_type = _number(content.get('aweType'))
    expected_kind = {1802: 'image', 1813: 'audio'}.get(message_type)
    if expected_kind and not any(item['type'] == expected_kind for item in result):
        result.append(_descriptor(expected_kind, '', [], '', 'message_type'))
    # Do not collapse encrypted and unencrypted variants or distinct sizes.
    unique = []
    for item in result:
        if item not in unique:
            unique.append(item)
    return unique


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise DMError('Media redirect refused; request not retried')


def download_media(media: Mapping, *, max_bytes: int = 20 * 1024 * 1024,
                   timeout: float = 30) -> bytes:
    """Fetch the first supplied CDN URL with no account cookies or redirects.

    No retry is made; URL resolution, encryption and expired URLs are explicit
    failures. A fresh opener prevents inheriting DMClient's cookie processor.
    """
    if media.get('encrypted'):
        raise UnsupportedMediaError('Encrypted TikTok media decryption is not implemented')
    if media.get('type') not in ('image', 'audio'):
        raise UnsupportedMediaError('Only image and voice media downloads are implemented')
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        raise ValueError('max_bytes must be a positive integer')
    if timeout <= 0:
        raise ValueError('timeout must be positive')
    urls = _urls(media.get('urls') or [])
    if not urls:
        raise UnsupportedMediaError('Message has no HTTPS media URL; URI resolution is not implemented')
    url = urls[0]
    host = urllib.parse.urlsplit(url).hostname.lower()
    if not any(host == suffix or host.endswith('.' + suffix) for suffix in _CDN_SUFFIXES):
        raise DMError('Media URL is outside the supported TikTok CDN hosts')
    request = urllib.request.Request(url, headers={
        'User-Agent': 'Mozilla/5.0', 'Referer': 'https://www.tiktok.com/',
        'Accept': 'image/*' if media['type'] == 'image' else 'audio/*',
    })
    opener = urllib.request.build_opener(_NoRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            data = response.read(max_bytes + 1)
    except urllib.error.HTTPError as exc:
        raise DMError(f'Media HTTP {exc.code}; request not retried') from None
    except urllib.error.URLError:
        raise DMError('Media download failed; request not retried') from None
    if len(data) > max_bytes:
        raise DMError('Media response exceeded size limit')
    return data


def upload_media(*args, **kwargs):
    """Fail before reading files or making requests; uploader is unverified."""
    raise UnsupportedMediaError(
        'TikTok DM upload is not implemented: token command 2003 is documented, '
        'but ImageX/VSDK upload, commit and required message metadata are unverified')


def send_image(client, conversation, *, path, client_id):
    from .image_message import send_image as send_photo
    return send_photo(client, conversation, path=path, client_id=client_id)


def send_media(client, conversation, *, kind, path=None, url=None, text='', client_id):
    """Local photos or native voice; reject unsupported forms before upload."""
    if kind not in ('image', 'audio'):
        raise UnsupportedMediaError('Only local photos or native voice are supported')
    if text:
        raise UnsupportedMediaError('Media captions have no verified wire contract')
    if url or not path:
        raise UnsupportedMediaError('Photo sending requires a staged local file')
    if kind == 'audio':
        from .voice_message import send_voice as native_voice
        return native_voice(client, conversation, path=path, client_id=client_id)
    return send_image(client, conversation, path=path, client_id=client_id)


def send_voice(*args, **kwargs):
    from .voice_message import send_voice as native_voice
    return native_voice(*args, **kwargs)
