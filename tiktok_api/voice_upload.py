"""Source-backed bounded VOD upload for TikTok audio (not live validated).

25486.8d13a717.js: ApplyUploadInner -> part init/transfer/finish ->
CommitUploadInner, AWS4 signer service vod. Audio is transported as video by
41466.c15504c7.js genOption; STS comes from audio config, host/space from video.
No cookies, proxy inheritance, redirects, retries, or credential logging.
"""
from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import math
import re
import urllib.parse
import urllib.request
import zlib

from .image_upload import (_query, _request_json, _result, _first, _text,
                           _uri, _NoRedirect, ImageUploadError)

MAX_AUDIO_BYTES = 10 * 1024 * 1024


def _endpoint(value):
    value = _text(value, 'voice host', 1024)
    try:
        p = urllib.parse.urlsplit(value if '://' in value else 'https://' + value)
        host = p.hostname or ''
        suffixes = ('tiktokv.com', 'tiktokcdn.com', 'tiktokcdn-eu.com',
                    'tiktokcdn-us.com', 'ibytedtos.com', 'byteoversea.com')
        valid = (p.scheme == 'https' and p.port in (None, 443) and
                 not p.username and not p.password and not p.query and
                 not p.fragment and p.path in ('', '/') and
                 re.fullmatch(r'[a-z0-9.-]+', host) and
                 all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', x)
                     for x in host.split('.')) and
                 (host in {'vod-upload.tiktok.com', 'vod-upload-sg.tiktok.com'} or
                  any(host.endswith('.' + s) for s in suffixes)))
    except ValueError:
        valid = False
    if not valid:
        raise ImageUploadError('Unsupported voice upload host')
    return 'https://' + host


def _sign(method, params, body, token, region, timestamp):
    headers = {'X-Amz-Date': timestamp, 'X-Amz-Security-Token': token['session_token']}
    digest = hashlib.sha256(body or b'').hexdigest()
    if body is not None:
        headers['X-Amz-Content-Sha256'] = digest
    signed = sorted((k.lower(), ' '.join(v.split())) for k, v in headers.items())
    names = ';'.join(k for k, _ in signed)
    canonical = '\n'.join((method, '/', _query(params),
                           '\n'.join(k + ':' + v for k, v in signed) + '\n', names, digest))
    scope = timestamp[:8] + '/' + region + '/vod/aws4_request'
    to_sign = '\n'.join(('AWS4-HMAC-SHA256', timestamp, scope,
                         hashlib.sha256(canonical.encode()).hexdigest()))
    key = ('AWS4' + token['secret_access_key']).encode()
    for part in (timestamp[:8], region, 'vod', 'aws4_request'):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    headers['Authorization'] = ('AWS4-HMAC-SHA256 Credential=' + token['access_key_id'] + '/' + scope
                                + ', SignedHeaders=' + names + ', Signature=' + signature)
    return headers


def upload_audio(config, data, *, user_id, region='cn-north-1'):
    """One bounded multipart upload; failures never automatically replay writes.

    config = {host,space_name,auth_token:{access_key_id,secret_access_key,session_token}}.
    Duration and codec MUST come from the server's committed VideoMeta.
    """
    if not isinstance(config, dict) or not isinstance(data, bytes) or not 0 < len(data) <= MAX_AUDIO_BYTES:
        raise ImageUploadError('Audio bytes empty or too large')
    endpoint = _endpoint(config.get('host'))
    space = _text(config.get('space_name'), 'voice space', 128)
    user_id = _text(user_id, 'user id', 128)
    region = _text(region, 'region', 64)
    if not re.fullmatch(r'[A-Za-z0-9_-]+', space + region) or not re.fullmatch(r'[0-9]+', user_id):
        raise ImageUploadError('Invalid voice upload scope')
    auth = config.get('auth_token')
    if not isinstance(auth, dict):
        raise ImageUploadError('Missing voice upload token')
    token = {k: _text(auth.get(k), 'voice upload token') for k in
             ('access_key_id', 'secret_access_key', 'session_token')}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def api(action, body=None, extra=None):
        params = {'Action': action, 'Version': '2020-11-19', 'SpaceName': space}
        params.update(extra or {})
        raw = json.dumps(body, separators=(',', ':')).encode() if body is not None else None
        method = 'POST' if raw is not None else 'GET'
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        headers = _sign(method, params, raw, token, region, stamp)
        return _result(_request_json(opener, action, endpoint + '/?' + _query(params), method, headers, raw), action)

    result = api('ApplyUploadInner', extra={'FileType': 'video', 'IsInner': 1, 'FileSize': len(data)})
    address = result.get('InnerUploadAddress')
    if not isinstance(address, dict):
        raise ImageUploadError('Audio upload address invalid')
    node = _first(address.get('UploadNodes'), 'Audio upload')
    store = _first(node.get('StoreInfos'), 'Audio storage')
    host = _endpoint(node.get('UploadHost'))
    uri = _uri(store.get('StoreUri'), 'voice store URI')
    session = _text(node.get('SessionKey'), 'voice session')
    if node.get('UploadHeader'):
        raise ImageUploadError('Additional voice storage headers unsupported')
    headers = {'Authorization': _text(store.get('Auth'), 'voice storage auth'),
               'X-Storage-U': urllib.parse.quote(user_id, safe="~!*'()-._")}
    base = host + '/upload/v1/' + uri

    def transfer(stage, query, payload=None, extra_headers=None):
        r = _request_json(opener, stage, base + '?' + query, 'POST',
                          dict(headers, **(extra_headers or {})), payload)
        if type(r.get('code')) is not int or r['code'] != 2000:
            raise ImageUploadError(stage + ' acknowledgement invalid')
        return r

    initialized = transfer('Audio init', 'uploadmode=part&phase=init')
    upload_id = initialized.get('data', {}).get('uploadid') if isinstance(initialized.get('data'), dict) else None
    upload_id = _text(upload_id, 'voice upload id', 256)
    if not re.fullmatch(r'[A-Za-z0-9_-]+', upload_id):
        raise ImageUploadError('Invalid voice upload id')
    crc = format(zlib.crc32(data) & 0xffffffff, '08x')
    transfer('Audio transfer', 'uploadid=' + upload_id + '&part_number=1&phase=transfer', data,
             {'Content-CRC32': crc, 'Content-Type': 'application/octet-stream'})
    transfer('Audio finish', 'uploadmode=part&phase=finish&uploadid=' + upload_id, ('1:' + crc).encode())
    committed = api('CommitUploadInner', {'SessionKey': session,
                    'Functions': [{'name': 'Snapshot', 'input': {'SnapshotTime': 0, 'SkipBlackDetect': True}}]})
    result = dict(_first(committed.get('Results'), 'Audio commit'))
    vid = result.get('Vid')
    meta = result.get('VideoMeta')
    if not isinstance(vid, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,256}', vid) or not isinstance(meta, dict):
        raise ImageUploadError('Audio committed metadata invalid')
    duration = meta.get('Duration')
    if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not math.isfinite(duration) or not 0 < duration <= 600:
        raise ImageUploadError('Audio duration invalid or exceeds ten minutes')
    codec = meta.get('Codec')
    if not isinstance(codec, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}', codec):
        raise ImageUploadError('Audio codec unavailable')
    return result
