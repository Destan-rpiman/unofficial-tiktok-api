"""Offline fixtures derived from the current public im_proto JS schema."""
import importlib.util
import io
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import MagicMock, patch
import urllib.error

ROOT = Path(__file__).resolve().parents[1]
# Load just the two stdlib protocol modules: package __init__ imports the
# legacy websocket/plugin client, which is unrelated to this offline suite.
PACKAGE = '_tiktok_media_offline_tests'
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / 'tiktok_api')]
sys.modules[PACKAGE] = package


def _load(name):
    spec = importlib.util.spec_from_file_location(PACKAGE + '.' + name, ROOT / 'tiktok_api' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


p = _load('dm_http')
m = _load('dm_media')
IMAGE_URL = 'https://p16.tiktokcdn.com/tos/image~orig.jpeg?signature=keep%2Bexact'
AUDIO_URL = 'https://v16.tiktokv.com/voice/audio?signature=keep%3D'


class ExtractionTests(unittest.TestCase):
    def test_picture_content_pb_and_resolution(self):
        image = (p.blob(1, 'image-id') + p.blob(2, IMAGE_URL)
                 + p.blob(5, p.integer(1, 640) + p.integer(2, 480)))
        body = p.integer(6, 1802) + p.blob(20, p.blob(4, p.blob(1, image)))
        item, = m.extract_media({'aweType': 1802}, body)
        self.assertEqual(item['type'], 'image')
        self.assertEqual(item['urls'], [IMAGE_URL])
        self.assertEqual((item['width'], item['height']), (640, 480))
        self.assertEqual(item['status'], 'url_available')

    def test_repeated_media_preserves_voice_urls_and_large_duration(self):
        variant = (p.blob(1, 'original') + p.blob(2, AUDIO_URL)
                   + p.blob(2, AUDIO_URL) + p.integer(22, 9007199254740993)
                   + p.integer(23, 5000) + p.blob(25, 'aac'))
        audio = p.blob(1, 'voice-id') + p.integer(2, 3) + p.blob(20, variant)
        image = p.blob(1, 'photo-id') + p.integer(2, 1)
        body = p.blob(24, audio) + p.blob(24, image)
        items = m.extract_media({'aweType': 1813}, p.fields(body))
        self.assertEqual([x['type'] for x in items], ['audio', 'image'])
        self.assertEqual(items[0]['id'], 'voice-id')
        self.assertEqual(items[0]['urls'], [AUDIO_URL])
        self.assertEqual(items[0]['duration'], 9007199254740993)
        self.assertEqual(items[0]['codec'], 'aac')
        self.assertEqual(items[1]['status'], 'url_unavailable')
        self.assertEqual(items[1]['urls'], [])

    def test_named_and_string_numbered_decoded_inputs(self):
        named = {'content_pb': {'picture_card': {'image': {
            'image_id': 'photo', 'url_list': [IMAGE_URL]}}},
            'media_info_list': [{'id': 'audio', 'type': 3,
                                 'url_info_list': [{'url_list': [AUDIO_URL]}]}]}
        numeric = {'20': {'4': {'1': {'1': 'photo', '2': [IMAGE_URL]}}},
                   '24': [{'1': 'audio', '2': '3', '20': [{'2': [AUDIO_URL]}]}]}
        self.assertEqual(m.extract_media({}, named), m.extract_media({}, numeric))

    def test_content_can_be_decoded_message_content(self):
        item, = m.extract_media({'picture_card': {'image': {
            'image_id': 'id', 'url_list': [IMAGE_URL]}}})
        self.assertEqual(item['urls'], [IMAGE_URL])

    def test_voice_type_without_media_urls_is_recognized_but_unavailable(self):
        for content, proto in (({'aweType': 1813}, None), ({}, p.integer(6, 1813))):
            item, = m.extract_media(content, proto)
            self.assertEqual(item['type'], 'audio')
            self.assertEqual(item['status'], 'url_unavailable')
            self.assertEqual(item['urls'], [])

    def test_media_id_is_never_mistaken_for_url(self):
        item, = m.extract_media({'aweType': 1813}, {'24': {'1': 'abc123', '2': 3}})
        self.assertEqual(item['id'], 'abc123')
        self.assertEqual(item['urls'], [])
        self.assertEqual(item['status'], 'url_unavailable')

    def test_encrypted_media_does_not_expose_decrypt_key(self):
        item, = m.extract_media({}, {'media_info_list': [{
            'id': 'id', 'type': 3, 'decrypt_key': 'private-key',
            'url_info_list': [{'url_list': [AUDIO_URL]}]}]})
        self.assertTrue(item['encrypted'])
        self.assertEqual(item['status'], 'encrypted_unsupported')
        self.assertNotIn('private-key', repr(item))
        with patch.object(m.urllib.request, 'build_opener') as opener:
            with self.assertRaises(m.UnsupportedMediaError):
                m.download_media(item)
            opener.assert_not_called()

    def test_no_arbitrary_recursive_url_search_or_sticker_as_photo(self):
        for content in ({'text': IMAGE_URL}, {'aweType': 1805, 'url': IMAGE_URL},
                        {'image_card': {'videos': [{'cover': {'url_list': [IMAGE_URL]}}]}}):
            self.assertEqual(m.extract_media(content), [])

    def test_invalid_urls_and_thumbnails_are_not_download_candidates(self):
        content = {'picture_card': {'image': {'url_list': [
            'javascript:alert(1)', 'http://p16.tiktokcdn.com/a',
            'https://u:p@p16.tiktokcdn.com/a', 'https://p16.tiktokcdn.com:bad/a',
            'https://p16.tiktokcdn.com/a\nCookie:secret', IMAGE_URL]},
            'thumbnail': {'url_list': ['https://p16.tiktokcdn.com/thumb']}}}
        item, = m.extract_media(content)
        self.assertEqual(item['urls'], [IMAGE_URL])

    def test_malformed_protobuf_is_explicit(self):
        with self.assertRaises(p.DMError):
            m.extract_media({}, p.blob(24, b'\x0a\x05x'))


class DownloadTests(unittest.TestCase):
    def test_cookie_free_download_preserves_signed_url(self):
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value = io.BytesIO(b'audio')
        with patch.object(m.urllib.request, 'build_opener', return_value=opener):
            data = m.download_media({'type': 'audio', 'urls': [AUDIO_URL]})
        self.assertEqual(data, b'audio')
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, AUDIO_URL)
        self.assertFalse(request.has_header('Cookie'))
        self.assertFalse(request.has_header('Authorization'))

    def test_destination_checks_precede_network(self):
        for url in ('https://127.0.0.1/a', 'https://tiktokcdn.com.evil.example/a',
                    'https://eviltiktokcdn.com/a', 'https://example.com/a'):
            with self.subTest(url=url), patch.object(m.urllib.request, 'build_opener') as opener:
                with self.assertRaises(m.DMError):
                    m.download_media({'type': 'image', 'urls': [url]})
                opener.assert_not_called()

    def test_missing_url_is_explicit(self):
        with self.assertRaises(m.UnsupportedMediaError):
            m.download_media({'type': 'audio', 'id': 'uri', 'urls': []})

    def test_download_is_bounded(self):
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value = io.BytesIO(b'12345')
        with patch.object(m.urllib.request, 'build_opener', return_value=opener):
            with self.assertRaisesRegex(m.DMError, 'size limit'):
                m.download_media({'type': 'image', 'urls': [IMAGE_URL]}, max_bytes=4)

    def test_redirects_refused(self):
        with self.assertRaisesRegex(m.DMError, 'redirect'):
            m._NoRedirect().redirect_request(None, None, 302, '', {}, IMAGE_URL)

    def test_http_error_omits_sensitive_url_and_does_not_retry(self):
        opener = MagicMock()
        opener.open.side_effect = urllib.error.HTTPError(AUDIO_URL, 403, 'secret', {}, None)
        with patch.object(m.urllib.request, 'build_opener', return_value=opener):
            with self.assertRaisesRegex(m.DMError, '^Media HTTP 403; request not retried$'):
                m.download_media({'type': 'audio', 'urls': [AUDIO_URL]})
        self.assertEqual(opener.open.call_count, 1)

    def test_send_and_upload_fail_before_any_io(self):
        with patch.object(m.urllib.request, 'build_opener') as opener:
            for function in (m.upload_media,):
                with self.subTest(function=function.__name__), self.assertRaises(m.UnsupportedMediaError):
                    function('/does/not/exist', client=object())
            opener.assert_not_called()

    def test_unsupported_photo_forms_fail_before_upload(self):
        for kwargs in ({'kind': 'image', 'path': '/nonexistent', 'text': 'caption'},
                       {'kind': 'image', 'url': IMAGE_URL}):
            with self.subTest(kwargs=kwargs), patch.object(m, 'send_image') as send:
                with self.assertRaises(m.UnsupportedMediaError):
                    m.send_media(object(), object(), client_id='stable-id', **kwargs)
                send.assert_not_called()

    def test_native_voice_delegate_preserves_stable_client_id(self):
        import importlib
        voice = importlib.import_module(PACKAGE + '.voice_message')
        with patch.object(voice, 'send_voice', return_value={'accepted': True}) as send:
            result = m.send_media('client', 'conversation', kind='audio', path='/tmp/audio', client_id='stable')
        send.assert_called_once_with('client', 'conversation', path='/tmp/audio', client_id='stable')
        self.assertTrue(result['accepted'])


if __name__ == '__main__':
    unittest.main()
