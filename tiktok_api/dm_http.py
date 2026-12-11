"""Small cookie-authenticated TikTok HTTPS/Protobuf DM client.

Wire schema reference: https://github.com/etrnkz/tiktok-unofficial-api
(src/utils/dm.proto and dm-rest-client.ts, MIT). Does not start bot plugins.
"""
from __future__ import annotations

import http.cookiejar
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass

UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36'
BASE = 'https://im-api-sg.tiktok.com'
ALLOWED_HOSTS = {'www.tiktok.com', 'im-api-sg.tiktok.com'}


class DMError(RuntimeError):
    pass


def varint(value: int) -> bytes:
    if value < 0 or value >= 1 << 64:
        raise ValueError('uint64 out of range')
    result = bytearray()
    while value > 127:
        result.append((value & 127) | 128)
        value >>= 7
    result.append(value)
    return bytes(result)


def integer(field: int, value: int) -> bytes:
    return varint(field << 3) + varint(value)


def blob(field: int, value: str | bytes) -> bytes:
    raw = value.encode() if isinstance(value, str) else value
    return varint((field << 3) | 2) + varint(len(raw)) + raw


def _read_varint(raw: bytes, pos: int) -> tuple[int, int]:
    value = 0
    for shift in range(0, 70, 7):
        if pos >= len(raw):
            raise DMError('Truncated protobuf varint')
        byte = raw[pos]
        pos += 1
        if shift == 63 and byte > 1:
            raise DMError('Protobuf varint overflow')
        value |= (byte & 127) << shift
        if not byte & 128:
            return value, pos
    raise DMError('Protobuf varint overflow')


def fields(raw: bytes) -> dict[int, list[int | bytes]]:
    result: dict[int, list[int | bytes]] = {}
    pos = 0
    while pos < len(raw):
        tag, pos = _read_varint(raw, pos)
        number, wire = tag >> 3, tag & 7
        if number == 0:
            raise DMError('Invalid protobuf field zero')
        if wire == 0:
            value, pos = _read_varint(raw, pos)
        elif wire == 2:
            length, pos = _read_varint(raw, pos)
            if length > len(raw) - pos:
                raise DMError('Truncated protobuf bytes')
            value = raw[pos:pos + length]
            pos += length
        elif wire in (1, 5):
            length = 8 if wire == 1 else 4
            if length > len(raw) - pos:
                raise DMError('Truncated fixed protobuf field')
            value = raw[pos:pos + length]
            pos += length
        else:
            raise DMError('Unsupported protobuf wire type')
        result.setdefault(number, []).append(value)
    return result


def first(data: dict, number: int, default=0):
    return data.get(number, [default])[0]


def text(data: dict, number: int) -> str:
    value = first(data, number, b'')
    return value.decode('utf-8', errors='replace') if isinstance(value, bytes) else str(value)


@dataclass
class Conversation:
    id: str
    short_id: int
    type: int
    ticket: str


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise DMError('Unexpected HTTP redirect; request not retried')


class DMClient:
    def __init__(self, cookies: dict[str, str], device_id: str = '0'):
        if not cookies.get('sessionid'):
            raise DMError('Session cookie missing')
        self.device_id = device_id
        self.jar = http.cookiejar.CookieJar()
        for name, value in cookies.items():
            if not isinstance(value, str) or any(c in name + value for c in '\r\n'):
                raise DMError('Invalid cookie')
            domain = '.www.tiktok.com' if name in {'perf_feed_cache', 'tiktok_webapp_theme', 'tiktok_webapp_theme_source', 'last_login_method'} else '.tiktok.com'
            self.jar.set_cookie(http.cookiejar.Cookie(0, name, value, None, False, domain, True, True, '/', True, True, None, True, None, None, {}))
        self.opener = urllib.request.build_opener(_NoRedirect(), urllib.request.HTTPCookieProcessor(self.jar))
        self.cookies = cookies
        self.region = cookies.get('store-country-code', 'tr').upper()

    def request(self, url: str, body: bytes | None = None) -> bytes:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme != 'https' or parsed.hostname not in ALLOWED_HOSTS:
            raise DMError('Unexpected request destination')
        req = urllib.request.Request(url, data=body, headers={
            'User-Agent': UA, 'Origin': 'https://www.tiktok.com',
            'Referer': 'https://www.tiktok.com/',
            'Accept': 'application/x-protobuf' if body is not None else 'application/json',
            'Content-Type': 'application/x-protobuf' if body is not None else 'application/json',
        })
        try:
            with self.opener.open(req, timeout=20) as resp:
                raw = resp.read(8 * 1024 * 1024 + 1)
            if len(raw) > 8 * 1024 * 1024:
                raise DMError('Response exceeded size limit')
            return raw
        except urllib.error.HTTPError as exc:
            raise DMError(f'HTTP {exc.code}; request not retried') from None

    def account(self) -> dict:
        result = json.loads(self.request('https://www.tiktok.com/passport/web/account/info/?aid=1459&account_sdk_source=web&sdk_version=2.1.12-tiktok'))
        data = result.get('data') or {}
        if result.get('message') != 'success' or not (data.get('user_id_str') or data.get('user_id') or data.get('uid')):
            raise DMError('Account authentication failed')
        return data

    def _envelope(self, command: int, payload: bytes) -> bytes:
        params = {
            'aid': '1988', 'app_name': 'tiktok_web', 'channel': 'web',
            'device_platform': 'web_pc', 'device_id': self.device_id,
            'region': self.region, 'priority_region': self.region, 'os': 'windows',
            'referer': 'https://www.tiktok.com/messages', 'cookie_enabled': 'true',
            'browser_language': 'tr-TR', 'browser_platform': 'Win32',
            'browser_name': 'Mozilla', 'browser_version': UA.removeprefix('Mozilla/'),
            'browser_online': 'true', 'app_language': 'tr', 'webcast_language': 'tr',
            'tz_name': 'Europe/Istanbul', 'user_is_login': 'true',
            'from_appID': '1988', 'locale': 'tr-TR', 'user_agent': UA,
            'Web-Sdk-Ms-Token': self.cookies.get('msToken', ''),
        }
        return (integer(1, command) + integer(2, time.time_ns() // 1_000_000)
                + blob(3, '1.7.0') + blob(4, '') + integer(5, 3) + integer(6, 0)
                + blob(7, '3035f17:feat/call-trace-plugin') + blob(8, blob(command, payload))
                + blob(9, self.device_id) + blob(11, 'web')
                + b''.join(blob(15, blob(1, k) + blob(2, v)) for k, v in params.items())
                + integer(18, 1))

    def call(self, endpoint: str, command: int, payload: bytes) -> dict:
        raw = self.request(BASE + endpoint, self._envelope(command, payload))
        result = fields(raw)
        if first(result, 1) != command:
            raise DMError('Unexpected protobuf response command')
        if first(result, 3) != 0:
            # Do not include arbitrary server text, tickets or response bodies in logs.
            raise DMError(f'TikTok IM status={first(result, 3)}')
        body = first(result, 6, b'')
        if not isinstance(body, bytes):
            raise DMError('Invalid response body')
        return fields(body)

    def conversations(self) -> list[Conversation]:
        result = self.call('/v2/message/get_by_user_init', 203, integer(1, 0))
        inner = fields(first(result, 203, b''))
        conversations = []
        for raw in inner.get(2, []):
            data = fields(raw)
            conversations.append(Conversation(text(data, 1), first(data, 2), first(data, 3), text(data, 4)))
        return conversations

    @staticmethod
    def decode_message(raw: bytes) -> dict:
        data = fields(raw)
        content = text(data, 8)
        try:
            obj = json.loads(content)
        except (ValueError, TypeError):
            obj = {'text': content}
        if not isinstance(obj, dict):
            obj = {}
        timestamp = first(data, 10)
        return {
            'id': str(first(data, 3)), 'conversationId': text(data, 1),
            'senderId': str(first(data, 7)), 'text': str(obj.get('text') or ''),
            'timestamp': timestamp * 1000 if timestamp < 10**12 else timestamp,
            'content': obj, 'messageType': first(data, 6), '_proto': data,
        }

    def inbox(self) -> tuple[list[dict], str]:
        result = self.call('/v2/message/get_by_user_init', 203, integer(1, 0))
        inner = fields(first(result, 203, b''))
        return [self.decode_message(raw) for raw in inner.get(1, [])], str(first(inner, 3))

    def history(self, conversation: Conversation, limit: int = 20) -> list[dict]:
        payload = (blob(1, conversation.id) + integer(2, conversation.type)
                   + integer(3, conversation.short_id) + integer(4, 1)
                   + integer(5, 0) + integer(6, min(max(limit, 1), 50)))
        result = self.call('/v1/message/get_by_conversation', 301, payload)
        inner = fields(first(result, 301, b''))
        return [self.decode_message(raw) for raw in inner.get(1, [])]

    def send(self, conversation: Conversation, message: str, client_id: str) -> dict:
        if conversation.type != 1 or not conversation.short_id or not conversation.id:
            raise DMError('Validated direct conversation required')
        if not message or len(message) > 6000:
            raise DMError('Message length invalid')
        content = json.dumps({'aweType': 700, 'text': message}, ensure_ascii=False, separators=(',', ':'))
        ext = {'s:client_message_id': client_id, 'a:entrance_type': '1', 's:mode': '0'}
        payload = (blob(1, conversation.id) + integer(2, conversation.type)
                   + integer(3, conversation.short_id) + blob(4, content)
                   + b''.join(blob(5, blob(1, k) + blob(2, v)) for k, v in ext.items())
                   + integer(6, 7) + blob(7, conversation.ticket) + blob(8, client_id))
        return self.send_payload(payload, client_id)

    def set_typing(self, conversation: Conversation, active: bool) -> None:
        """Send first-party input status (411); this is ephemeral, not a DM.

        Public web chunks 41466.c15504c7 and 5202.85cbc98e establish the
        endpoint, fields 1..4, and TYPING=3 / CLEAR_INPUT=4. The web SDK
        ignores the inner response status and requires outer IM success.
        """
        if (conversation.type != 1 or not conversation.short_id or
                not conversation.id or type(active) is not bool):
            raise DMError('Validated direct conversation and boolean typing state required')
        payload = (blob(1, conversation.id) + integer(2, conversation.type)
                   + integer(3, conversation.short_id) + integer(4, 3 if active else 4))
        self.call('/v1/client/input_status', 411, payload)

    def send_payload(self, payload: bytes, client_id: str) -> dict:
        """Submit one fully encoded message and require its matching receipt."""
        result = self.call('/v1/message/send', 100, payload)
        data = fields(first(result, 100, b''))
        server_id = first(data, 1)
        returned_client_id = text(data, 4)
        if first(data, 3) != 0 or first(data, 5) != 0:
            raise DMError(f'Message rejected: status={first(data, 3)}, check_code={first(data, 5)}')
        if returned_client_id and returned_client_id != client_id:
            raise DMError('Mismatched message acknowledgement; do not retry')
        if not server_id:
            raise DMError('No server message ID; delivery uncertain, do not retry')
        return {'server_message_id': str(server_id), 'client_message_id': client_id, 'accepted': True}
