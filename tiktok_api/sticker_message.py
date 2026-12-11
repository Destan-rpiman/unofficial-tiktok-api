"""Source-backed TikTok sticker receive extraction and seen-catalog search.

Native sticker search and arbitrary-ID sending deliberately fail before I/O:
current first-party web assets expose sticker rendering, not either full flow.
See PROTOCOL.md for source evidence and unsupported wire stages.
"""
from __future__ import annotations

from collections.abc import Mapping
import unicodedata
import urllib.parse

from .dm_http import fields
from .dm_media import UnsupportedMediaError

_CDN_SUFFIXES = ('tiktokcdn.com', 'tiktokcdn-eu.com', 'tiktokcdn-us.com',
                 'tiktokv.com', 'ibyteimg.com', 'ibytedtos.com', 'byteoversea.com')


def _mapping(value):
    if isinstance(value, bytes):
        return fields(value)
    return value if isinstance(value, Mapping) else {}


def _values(value, name, number):
    obj = _mapping(value)
    item = obj.get(name, obj.get(number, obj.get(str(number), [])))
    return item if isinstance(item, list) else [item]


def _one(value, name, number, default=None):
    items = _values(value, name, number)
    return items[0] if items else default


def _text(value):
    if isinstance(value, bytes):
        try:
            return value.decode('utf-8')
        except UnicodeDecodeError:
            return ''
    return value if isinstance(value, str) else ''


def _dimension(value):
    if type(value) is int and 0 < value <= 16384:
        return value
    return None


def _urls(values):
    if not isinstance(values, (list, tuple)):
        return []
    result = []
    for value in values[:10]:
        url = _text(value)
        try:
            parsed = urllib.parse.urlsplit(url)
            host = (parsed.hostname or '').lower()
            valid = (0 < len(url) <= 8192 and parsed.scheme == 'https'
                     and not parsed.username and not parsed.password
                     and parsed.port in (None, 443)
                     and not any(ord(c) < 33 or ord(c) == 127 for c in url)
                     and any(host == suffix or host.endswith('.' + suffix)
                             for suffix in _CDN_SUFFIXES))
        except ValueError:
            valid = False
        if valid and url not in result:
            result.append(url)
    return result


def _extra(query):
    """Decode protobuf map entries; named schemas already expose a mapping."""
    obj = _mapping(query)
    if isinstance(obj.get('extra'), Mapping):
        return obj['extra']
    result = {}
    for entry in _values(obj, 'extra', 2)[:32]:
        key = _text(_one(entry, 'key', 1, ''))
        val = _text(_one(entry, 'value', 2, ''))
        if key:
            result[key] = val
    return result


def extract_sticker(content, proto=None):
    """Return image descriptors for modern card 1805 or legacy emoji type 5.

    Accept raw MessageBody protobuf, integer-keyed fields, or named decoded
    MessageBody. Keys, req/resp blobs, source user IDs and arbitrary extras never
    leave this extractor. URL signatures are preserved exactly, never stripped.
    The caller must authorize the sender before downloading any descriptor.
    An encrypted BaseImage is recognized but its sticker cipher is unverified;
    sharing the photo schema does not establish a shared encryption format.
    """
    if not isinstance(content, Mapping):
        raise TypeError('Message content must be a mapping')
    body = _mapping(proto)
    cards = _mapping(_one(body, 'content_pb', 20, {})) or content
    card = _mapping(_one(cards, 'sticker_card', 7, {}))
    if not card:
        message_type = _one(body, 'message_type', 6, content.get('aweType'))
        if message_type not in (5, '5'):
            return []
        # 60516.209e821e.js JSON.parse(t.content).url.url_list
        urls = _urls(_values(_mapping(content.get('url')), 'url_list', 2))
        if not urls:
            return []
        return [{'type': 'image', 'id': '', 'urls': urls, 'encrypted': False,
                 'source': 'legacy_sticker.url', 'status': 'url_available',
                 'isSticker': True,
                 **{k: v for k, v in [('width', _dimension(content.get('width'))),
                                      ('height', _dimension(content.get('height')))]
                    if v is not None}}]
    image = _mapping(_one(card, 'sticker', 1, {}))
    query = _mapping(_one(_one(card, 'req_base', 200, {}), 'query_data', 1, {}))
    extra = _extra(query)
    urls = _urls(_values(image, 'url_list', 2))
    encrypted = bool(_one(image, 'decrypt_key', 6, ''))
    image_id = _text(_one(image, 'image_id', 1, ''))[:256]
    sticker_id = _text(extra.get('a:sticker_id'))[:256]
    if not sticker_id:
        sticker_id = _text(_one(query, 'resource_id', 1, ''))[:256]
    if sticker_id and not (sticker_id.isascii() and sticker_id.isdecimal()):
        sticker_id = ''
    resolution = _mapping(_one(image, 'resolution', 5, {}))
    descriptor = {'type': 'image', 'id': image_id, 'urls': urls,
                  'encrypted': encrypted, 'source': 'sticker_card.sticker',
                  'status': 'encrypted_unsupported' if encrypted else
                            'url_available' if urls else 'url_unavailable',
                  'isSticker': True}
    if sticker_id:
        descriptor['stickerId'] = sticker_id
    display = _text(_one(image, 'display_name', 4, ''))[:256]
    if display:
        descriptor['displayName'] = display
    sticker_type = _text(extra.get('a:sticker_type'))
    if sticker_type in ('1', '2', '3', '4', '5'):
        descriptor['stickerType'] = int(sticker_type)
    for key, field in [('width', 1), ('height', 2)]:
        value = _dimension(_one(resolution, key, field))
        if value is not None:
            descriptor[key] = value
    return [descriptor]


def _search_text(value):
    # Turkish dotted/dotless I should not prevent searching an observed label.
    return unicodedata.normalize('NFC', str(value)).casefold().replace('i\u0307', 'i').replace('ı', 'i')


def search_stickers(client=None, query='', limit=10, *, catalog=None):
    """Search ONLY caller-supplied observed descriptors, without network I/O.

    catalog=None means the requested native remote search, whose complete wire
    contract is unverified. An explicit empty catalog returns zero seen matches.
    Results label their scope; do not advertise this as global TikTok search.
    """
    if not isinstance(query, str) or len(query) > 256:
        raise ValueError('Sticker query must be a string of at most 256 characters')
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError('Sticker result limit must be between 1 and 20')
    if catalog is None:
        raise UnsupportedMediaError('STICKER_SEARCH_UNSUPPORTED: native TikTok sticker search endpoint is unverified; only an explicitly supplied seen-sticker catalog can be searched')
    if not isinstance(catalog, (list, tuple)) or len(catalog) > 1000:
        raise ValueError('Observed sticker catalog must contain at most 1000 descriptors')
    terms = _search_text(query).split()
    matches, seen = [], set()
    for item in catalog:
        if not isinstance(item, Mapping) or item.get('isSticker') is not True:
            continue
        searchable = _search_text(' '.join(str(item.get(k, '')) for k in
                                          ('stickerId', 'id', 'displayName')))
        if not all(term in searchable for term in terms):
            continue
        identifier = str(item.get('stickerId') or item.get('id') or '')
        if not identifier or identifier in seen:
            continue
        seen.add(identifier)
        result = {'id': identifier, 'displayName': str(item.get('displayName') or '')[:256],
                  'urls': _urls(item.get('urls') or []), 'source': 'observed_catalog',
                  'nativeSendAvailable': False}
        matches.append(result)
        if len(matches) == limit:
            break
    return {'scope': 'observed_catalog', 'nativeSearchAvailable': False,
            'query': query, 'results': matches}


def send_sticker(client, conversation, sticker_id, *, client_id, **metadata):
    """Refuse before I/O until ID -> query/scene -> send flow is established."""
    raise UnsupportedMediaError('STICKER_SEND_UNSUPPORTED: native sticker request construction and server acceptance are unverified; no image fallback was sent')
