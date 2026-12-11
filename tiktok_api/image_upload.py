"""Bounded stdlib implementation of TikTok's ImageX image upload flow.

Evidence: public web chunks 41466.c15504c7.js (MultimediaPlugin's
attemptUploadFile) and 25486.8d13a717.js (BytedUpload 2.0.14), under
https://sf16-website-login.neutral.tiktokcdn-eu.com/obj/tiktok_web_login_static_eu/
tiktok/webapp/main/react-v18/webapp-desktop/static/js/async/ .

The SDK invokes its signer with service='imagex' and NO isVolcengine option:
AWS4-HMAC-SHA256 / aws4_request / X-Amz-* are therefore intentional. The
signer does not add a Host header to its canonical headers. Region is supplied
by the caller (SDK default us-east-1), never inferred from a host or STS token.
No cookies, account discovery, retries, redirects, or credential logging.
"""
from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import zlib

MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_RESPONSE_BYTES = 1024 * 1024
TIMEOUT = 30
# Deliberately bounded to supported first-party upload/CDN domain families.
_HOST_SUFFIXES = ('tiktokcdn.com', 'tiktokcdn-eu.com', 'tiktokcdn-us.com',
                  'tiktokv.com', 'ibytedtos.com', 'byteoversea.com',
                  'byteimg.com', 'ibyteimg.com', 'volcimagex.com')
_API_HOSTS = {'imagex-upload-sg.tiktok.com'}


class ImageUploadError(ValueError):
    """A scrubbed local validation, transport, or protocol failure."""


def _text(value, label, limit=8192):
    if (not isinstance(value, str) or not value or len(value) > limit
            or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        raise ImageUploadError('Invalid ' + label)
    return value


def _endpoint(value):
    value = _text(value, 'upload host', 1024)
    url = value if '://' in value else 'https://' + value
    try:
        p = urllib.parse.urlsplit(url)
        host = p.hostname or ''
        valid = (p.scheme == 'https' and p.port in (None, 443)
                 and not p.username and not p.password and not p.query
                 and not p.fragment and p.path in ('', '/')
                 and re.fullmatch(r'[a-z0-9.-]+', host)
                 and all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', x)
                         for x in host.split('.'))
                 and (host in _API_HOSTS or any(host.endswith('.' + s) for s in _HOST_SUFFIXES))
                 and not any(c.isspace() for c in value))
    except ValueError:
        valid = False
    if not valid:
        raise ImageUploadError('Unsupported upload host')
    return 'https://' + host


def _uri(value, label):
    value = _text(value, label, 2048)
    # Store URIs are opaque object keys, not URLs or executable paths.
    if (not re.fullmatch(r'[A-Za-z0-9_./~-]+', value) or value.startswith('/')
            or any(x in ('', '.', '..') for x in value.split('/'))):
        raise ImageUploadError('Invalid ' + label)
    return value


def _query(params):
    return '&'.join(urllib.parse.quote(k, safe='-_.~') + '='
                    + urllib.parse.quote(str(params[k]), safe='-_.~')
                    for k in sorted(params))


def _sign(method, params, body, token, region, timestamp):
    """Mirror the bundled ImageX SDK signer; body is exact JSON wire bytes."""
    headers = {'X-Amz-Date': timestamp,
               'X-Amz-Security-Token': token['session_token']}
    digest = hashlib.sha256(body or b'').hexdigest()
    if body is not None:
        headers['Content-Type'] = 'application/json'
        headers['X-Amz-Content-Sha256'] = digest
    # Content-Type is explicitly excluded by the source signer; Host is absent.
    signed = sorted((k.lower(), ' '.join(v.split())) for k, v in headers.items()
                    if k.lower() != 'content-type')
    names = ';'.join(k for k, _ in signed)
    canonical = '\n'.join((method, '/', _query(params),
                           '\n'.join(k + ':' + v for k, v in signed) + '\n',
                           names, digest))
    scope = timestamp[:8] + '/' + region + '/imagex/aws4_request'
    to_sign = '\n'.join(('AWS4-HMAC-SHA256', timestamp, scope,
                         hashlib.sha256(canonical.encode()).hexdigest()))
    key = ('AWS4' + token['secret_access_key']).encode()
    for part in (timestamp[:8], region, 'imagex', 'aws4_request'):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    headers['Authorization'] = ('AWS4-HMAC-SHA256 Credential='
                                + token['access_key_id'] + '/' + scope
                                + ', SignedHeaders=' + names
                                + ', Signature=' + signature)
    return headers


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ImageUploadError('Upload redirect refused')


def _request_json(opener, stage, url, method, headers, body=None):
    # Never include remote text, URLs, tokens, or exception messages in errors.
    try:
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        with opener.open(request, timeout=TIMEOUT) as response:
            if response.status != 200:
                raise ImageUploadError(stage + ' HTTP failure')
            length = response.headers.get('Content-Length')
            if length is not None and (not length.isdecimal()
                                       or int(length) > MAX_RESPONSE_BYTES):
                raise ImageUploadError(stage + ' response size invalid')
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise ImageUploadError(stage + ' response too large')
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise ImageUploadError(stage + ' response invalid')
        return result
    except ImageUploadError:
        raise
    except Exception:
        raise ImageUploadError(stage + ' request or response failed') from None


def _result(response, stage):
    metadata = response.get('ResponseMetadata')
    if (not isinstance(metadata, dict) or metadata.get('Error')
            or not isinstance(response.get('Result'), dict)):
        raise ImageUploadError(stage + ' acknowledgement invalid')
    return response['Result']


def _first(value, label):
    if not isinstance(value, list) or not value or not isinstance(value[0], dict):
        raise ImageUploadError(label + ' acknowledgement invalid')
    return value[0]


def upload_image(config: dict, data: bytes, *, filename: str,
                 user_id: str, region: str) -> dict:
    """Upload bytes using a caller-supplied image_upload_config and STS token.

    Returns Results[0] merged with PluginResult[0], including the required
    server Encryption metadata. A failure after transfer may leave an uploaded
    object; this helper never automatically retries an uncertain write.
    """
    if not isinstance(config, dict):
        raise ImageUploadError('Invalid image upload config')
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_IMAGE_BYTES:
        raise ImageUploadError('Image bytes empty or too large')
    filename = _text(filename, 'filename', 255)
    suffix = filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
    if suffix not in ('png', 'jpg', 'jpeg', 'webp', 'gif', 'bmp', 'heic', 'heif'):
        raise ImageUploadError('Unsupported image extension')
    user_id = _text(user_id, 'user id', 128)
    region = _text(region, 'region', 64)
    service = _text(config.get('service_id'), 'service id', 128)
    if not re.fullmatch(r'[A-Za-z0-9_-]+', region + service):
        raise ImageUploadError('Invalid region or service id')
    endpoint = _endpoint(config.get('host'))
    auth = config.get('auth_token')
    if not isinstance(auth, dict):
        raise ImageUploadError('Invalid upload auth token')
    token = {k: _text(auth.get(k), 'upload auth token') for k in
             ('access_key_id', 'secret_access_key', 'session_token')}
    # Build a dedicated opener: no global cookie/auth handlers or environment proxies.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def api(action, body=None, extra=None):
        params = {'Action': action, 'Version': '2018-08-01', 'ServiceId': service}
        params.update(extra or {})
        wire = (json.dumps(body, separators=(',', ':'), ensure_ascii=False).encode()
                if body is not None else None)
        timestamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        headers = _sign('POST' if body is not None else 'GET', params, wire,
                        token, region, timestamp)
        return _result(_request_json(opener, action, endpoint + '/?' + _query(params),
                                    'POST' if body is not None else 'GET', headers, wire), action)

    applied = api('ApplyImageUpload', extra={'FileExtension': '.' + suffix})
    address = applied.get('UploadAddress')
    if not isinstance(address, dict):
        raise ImageUploadError('ApplyImageUpload acknowledgement invalid')
    store = _first(address.get('StoreInfos'), 'ApplyImageUpload')
    hosts = address.get('UploadHosts')
    if not isinstance(hosts, list) or not hosts:
        raise ImageUploadError('ApplyImageUpload upload host missing')
    upload_host = _endpoint(hosts[0])
    store_uri = _uri(store.get('StoreUri'), 'store URI')
    storage_auth = _text(store.get('Auth'), 'storage auth')
    session_key = _text(address.get('SessionKey'), 'upload session key')
    # Do not replay arbitrary UploadHeader values supplied by a remote response.
    if address.get('UploadHeader'):
        raise ImageUploadError('Additional storage headers unsupported')
    transferred = _request_json(opener, 'TransferImageUpload',
                                upload_host + '/upload/v1/' + store_uri, 'POST',
                                {'Authorization': storage_auth,
                                 'Content-CRC32': format(zlib.crc32(data) & 0xffffffff, '08x'),
                                 'X-Storage-U': urllib.parse.quote(user_id, safe="~!*'()-._"),
                                 'Content-Type': 'application/octet-stream'}, data)
    if type(transferred.get('code')) is not int or transferred['code'] != 2000:
        raise ImageUploadError('TransferImageUpload acknowledgement invalid')
    committed = api('CommitImageUpload', {
        'SessionKey': session_key,
        'Functions': [{'name': 'Encryption', 'input': {'Config': {'copies': 'cipher_v2'}}}]})
    result = dict(_first(committed.get('Results'), 'CommitImageUpload'))
    result.update(_first(committed.get('PluginResult'), 'CommitImageUpload plugin'))
    if 'Uri' in result:
        _uri(result['Uri'], 'result URI')
    for field in ('ImageWidth', 'ImageHeight'):
        value = result.get(field)
        if (isinstance(value, bool) or not isinstance(value, (int, str))
                or not re.fullmatch(r'[0-9]{1,7}', str(value)) or int(value) <= 0):
            raise ImageUploadError('CommitImageUpload image metadata invalid')
    _text(result.get('ImageFormat'), 'image format', 32)
    encrypted = result.get('Encryption')
    if not isinstance(encrypted, dict):
        raise ImageUploadError('CommitImageUpload encryption missing')
    _uri(encrypted.get('Uri'), 'encrypted URI')
    _text(encrypted.get('SecretKey'), 'encryption key')
    _text(encrypted.get('Algorithm'), 'encryption algorithm', 128)
    if not isinstance(encrypted.get('SourceMd5'), str) or not re.fullmatch(
            r'[a-fA-F0-9]{32}', encrypted['SourceMd5']):
        raise ImageUploadError('CommitImageUpload source MD5 invalid')
    if encrypted['SourceMd5'].lower() != hashlib.md5(data).hexdigest():
        raise ImageUploadError('CommitImageUpload source MD5 mismatch')
    return result
