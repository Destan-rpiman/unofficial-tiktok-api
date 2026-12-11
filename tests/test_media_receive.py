"""Synthetic offline inbound media tests; provider/network boundaries are mocked."""
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = '_tiktok_receive_offline'
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / 'tiktok_api')]
sys.modules[PACKAGE] = package


def load(name):
    spec = importlib.util.spec_from_file_location(PACKAGE + '.' + name, ROOT / 'tiktok_api' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


p = load('dm_http')
m = load('dm_media')
r = load('media_receive')
URL = 'https://p16.tiktokcdn.com/photo?signature=private%2Bexact'
PNG = b'\x89PNG\r\n\x1a\n' + b'\x00' * 64
AUDIO = b'OggS' + b'\x00' * 64
KEY = bytes(range(32))


def photo(key='', url=URL):
    image = p.blob(1, 'photo-id') + p.blob(2, url) + p.blob(6, key)
    return {'content': {}, '_proto': p.blob(20, p.blob(4, p.blob(1, image)))}


def voice(key='', duration=2345):
    variant = p.blob(2, URL) + p.integer(22, duration)
    item = p.blob(1, 'voice-id') + p.integer(2, 3) + p.blob(3, key) + p.blob(20, variant)
    return {'content': {}, '_proto': p.blob(24, item)}


def sticker(key=''):
    image = p.blob(1, 'sticker-id') + p.blob(2, URL) + p.blob(6, key)
    return {'content': {}, '_proto': p.integer(6, 1805) + p.blob(20, p.blob(7, p.blob(1, image)))}


class ReceiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / 'downloads'
        self.addCleanup(self.temp.cleanup)

    def test_plain_photo_and_voice_materialize_private_files_without_urls_or_keys(self):
        for msg, data, kind, mime in [(photo(), PNG, 'image', 'image/png'), (voice(), AUDIO, 'audio', 'audio/ogg')]:
            with self.subTest(kind=kind), patch.object(r, 'fetch_media', return_value=data) as fetch:
                result, = r.materialize_message(msg, self.root, own_id='123')
                path = Path(result['path'])
                self.assertEqual(path.parent, self.root)
                self.assertEqual(path.read_bytes(), data)
                if os.name != 'nt':
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                    self.assertEqual(self.root.stat().st_mode & 0o777, 0o700)
                self.assertEqual((result['kind'], result['mimeType']), (kind, mime))
                self.assertNotIn(URL, json.dumps(result))
                self.assertNotIn('decrypt', json.dumps(result))
                self.assertEqual(fetch.call_args.kwargs['own_id'], '123')
                if kind == 'audio': self.assertEqual(result['durationMs'], 2345)

    def test_authenticated_gcm_photo_and_wrong_tag(self):
        from Crypto.Cipher import AES
        nonce = bytes(range(12))
        cipher = AES.new(KEY, AES.MODE_GCM, nonce=nonce)
        ciphertext, tag = cipher.encrypt_and_digest(PNG)
        wire = nonce + ciphertext + tag
        self.assertEqual(r.decrypt_photo(wire, KEY.hex()), PNG)
        with patch.object(r, 'fetch_media', return_value=wire):
            item, = r.materialize_message(photo(KEY.hex()), self.root)
        self.assertEqual(Path(item['path']).read_bytes(), PNG)
        for bad in (wire[:-1] + bytes([wire[-1] ^ 1]), wire[:20]):
            with self.assertRaises(p.DMError): r.decrypt_photo(bad, KEY.hex())
        with self.assertRaises(p.DMError): r.decrypt_photo(wire, 'not-a-key')
        self.assertNotIn(KEY.hex(), repr(m.extract_media({}, photo(KEY.hex())['_proto'])))

    def test_unsupported_cipher_or_missing_url_fails_before_network(self):
        for message in (voice(KEY.hex()), photo('invalid'), {'content': {'aweType': 1813}}):
            with self.subTest(message=str(message)[:20]), patch.object(r, 'fetch_media') as fetch:
                with self.assertRaises(p.DMError): r.materialize_message(message, self.root)
                fetch.assert_not_called()

    def test_plain_modern_and_legacy_stickers_materialize_original_animation_bytes(self):
        animated = b'GIF89a' + b'\x00' * 64
        legacy = {'content': {'aweType': 5, 'url': {'url_list': [URL]}}}
        for message in (sticker(), legacy):
            with self.subTest(message=message), patch.object(r, 'fetch_media', return_value=animated) as fetch:
                item, = r.materialize_message(message, self.root)
                self.assertEqual(item['kind'], 'image')
                self.assertEqual(item['mimeType'], 'image/gif')
                self.assertEqual(Path(item['path']).read_bytes(), animated)
                self.assertTrue(fetch.call_args.kwargs['image'])
                self.assertNotIn(URL, json.dumps(item))

    def test_encrypted_stickers_are_explicitly_unsupported_before_dedup_or_io(self):
        raw = sticker(KEY.hex())
        duplicate = p.blob(1, 'sticker-id') + p.integer(2, 1) + p.blob(3, KEY.hex()) + p.blob(20, p.blob(2, URL))
        repeated = dict(raw, _proto=raw['_proto'] + p.blob(24, duplicate))
        named = {'content': {'sticker_card': {'sticker': {
            'image_id': 'sticker-id', 'url_list': [URL], 'decrypt_key': KEY.hex()}}}}
        for message in (raw, repeated, named):
            with self.subTest(message=message), patch.object(r, 'fetch_media') as fetch, patch.object(r, 'decrypt_photo') as decrypt:
                with self.assertRaisesRegex(m.UnsupportedMediaError, 'Encrypted sticker receive cipher is unverified') as error:
                    r.materialize_message(message, self.root)
                self.assertNotIn(KEY.hex(), str(error.exception))
                self.assertNotIn(URL, str(error.exception))
                fetch.assert_not_called()
                decrypt.assert_not_called()
                self.assertFalse(self.root.exists())

    def test_encrypted_audio_never_uses_photo_decryptor_or_creates_files(self):
        named = {'content': {}, '_proto': {'media_info_list': [{
            'id': 'voice-id', 'type': 3, 'decrypt_key': KEY.hex(),
            'url_info_list': [{'url_list': [URL], 'duration': 2345}]}]}}
        for message in (voice(KEY.hex()), named):
            with self.subTest(message=message), patch.object(r, 'fetch_media') as fetch, patch.object(r, 'decrypt_photo') as decrypt:
                with self.assertRaisesRegex(m.UnsupportedMediaError, 'Encrypted audio receive cipher is unverified') as error:
                    r.materialize_message(message, self.root)
                self.assertNotIn(KEY.hex(), str(error.exception))
                fetch.assert_not_called()
                decrypt.assert_not_called()
                self.assertFalse(self.root.exists())

    def test_duplicate_picture_and_media_info_is_downloaded_once(self):
        msg = photo()
        duplicate = p.blob(1, 'photo-id') + p.integer(2, 1) + p.blob(20, p.blob(2, URL))
        msg['_proto'] += p.blob(24, duplicate)
        with patch.object(r, 'fetch_media', return_value=PNG) as fetch:
            items = r.materialize_message(msg, self.root)
        self.assertEqual(len(items), 1)
        self.assertEqual(fetch.call_count, 1)

    def test_wrong_mime_and_partial_failure_leave_no_files(self):
        with patch.object(r, 'fetch_media', return_value=b'<html>not image</html>'):
            with self.assertRaises(p.DMError): r.materialize_message(photo(), self.root)
        both = {'content': {}, '_proto': photo()['_proto'] + voice()['_proto']}
        with patch.object(r, 'fetch_media', side_effect=[PNG, p.DMError('failed')]):
            with self.assertRaises(p.DMError): r.materialize_message(both, self.root)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_symlink_directory_and_ancestor_are_rejected_before_network(self):
        actual = Path(self.temp.name) / 'actual'
        actual.mkdir()
        alias = Path(self.temp.name) / 'alias'
        try:
            alias.symlink_to(actual, target_is_directory=True)
        except OSError:
            self.skipTest('Creating symlinks requires OS permission')
        for path in (alias, alias / 'downloads'):
            with patch.object(r, 'fetch_media') as fetch:
                with self.assertRaises(p.DMError): r.materialize_message(photo(), path)
                fetch.assert_not_called()

    def test_byte_budget_is_total_not_per_attachment(self):
        both = {'content': {}, '_proto': photo()['_proto'] + voice()['_proto']}
        with patch.object(r, 'fetch_media', side_effect=[PNG, AUDIO]) as fetch:
            r.materialize_message(both, self.root, max_bytes=1024)
        self.assertEqual(fetch.call_args_list[0].kwargs['max_bytes'], 1024)
        self.assertEqual(fetch.call_args_list[1].kwargs['max_bytes'], 1024 - len(PNG))

    def test_ordinary_text_never_fetches_or_creates_directory(self):
        with patch.object(r, 'fetch_media') as fetch:
            self.assertEqual(r.materialize_message({'content': {'text': 'hey'}}, self.root), [])
            fetch.assert_not_called()
        self.assertFalse(self.root.exists())


class FetchTests(unittest.TestCase):
    def setUp(self):
        self.response = MagicMock()
        self.response.status = 200
        self.response.getheader.return_value = None
        self.response.read.return_value = PNG
        self.conn = MagicMock()
        self.conn.getresponse.return_value = self.response
        self.addr = [(2, 1, 6, '', ('8.8.8.8', 443))]

    def test_validated_dns_is_pinned_exact_signed_path_and_no_credentials_or_proxy(self):
        with patch.object(r.socket, 'getaddrinfo', return_value=self.addr), patch.object(r, '_PinnedHTTPS', return_value=self.conn) as pinned:
            self.assertEqual(r.fetch_media(URL, max_bytes=1024, image=True, own_id='123'), PNG)
        pinned.assert_called_once_with('p16.tiktokcdn.com', ('8.8.8.8', 443), 10)
        method, target = self.conn.request.call_args.args
        headers = self.conn.request.call_args.kwargs['headers']
        self.assertEqual((method, target), ('GET', '/photo?signature=private%2Bexact'))
        self.assertNotIn('Cookie', headers)
        self.assertNotIn('Authorization', headers)
        self.assertEqual(headers['X-User'], '202cb962ac59075b964b07152d234b70')
        self.conn.close.assert_called_once()

    def test_bad_host_or_dns_never_connects(self):
        for url in ('https://example.com/a', 'http://p16.tiktokcdn.com/a', 'https://tiktokcdn.com.evil.test/a', 'https://127.0.0.1/a', 'https://u:p@p16.tiktokcdn.com/a'):
            with patch.object(r, '_PinnedHTTPS') as conn, self.assertRaises(p.DMError):
                r.fetch_media(url, max_bytes=1024)
            conn.assert_not_called()
        for address in ('127.0.0.1', '10.0.0.1', '169.254.169.254', '::1'):
            with patch.object(r.socket, 'getaddrinfo', return_value=[(2,1,6,'',(address,443))]), patch.object(r,'_PinnedHTTPS') as conn:
                with self.assertRaises(p.DMError): r.fetch_media(URL, max_bytes=1024)
                conn.assert_not_called()

    def test_redirect_error_size_and_empty_are_explicit_without_retry_or_url_leak(self):
        for status, length, data in [(302,None,PNG),(403,None,PNG),(200,'1025',PNG),(200,None,b'x'*1025),(200,None,b'')]:
            self.conn.reset_mock()
            self.response.status = status
            self.response.getheader.return_value = length
            self.response.read.return_value = data
            with patch.object(r.socket, 'getaddrinfo', return_value=self.addr), patch.object(r, '_PinnedHTTPS', return_value=self.conn):
                with self.assertRaises(p.DMError) as error: r.fetch_media(URL, max_bytes=1024)
            self.assertNotIn('signature', str(error.exception))
            self.assertEqual(self.conn.request.call_count, 1)
            self.conn.close.assert_called_once()

    def test_audio_has_no_image_identity_headers(self):
        with patch.object(r.socket, 'getaddrinfo', return_value=self.addr), patch.object(r, '_PinnedHTTPS', return_value=self.conn):
            r.fetch_media(URL, max_bytes=1024, own_id='123')
        headers = self.conn.request.call_args.kwargs['headers']
        self.assertNotIn('mint-token', headers)
        self.assertNotIn('X-User', headers)


if __name__ == '__main__': unittest.main()
