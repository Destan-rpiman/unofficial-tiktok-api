"""Synthetic/offline sticker protocol tests. No real account or network."""
import importlib
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
s = importlib.import_module('tiktok_api.sticker_message')
dm = importlib.import_module('tiktok_api.dm_http')


def modern(*, key='', url='https://p16-common-sign-va.tiktokcdn-us.com/a.webp?x=1%3D2', sticker_id='123'):
    image = (dm.blob(1, 'image-resource') + dm.blob(2, url) + dm.blob(4, 'GÜLEN İFADE')
             + dm.blob(5, dm.integer(1, 140) + dm.integer(2, 112)))
    if key:
        image += dm.blob(6, key)
    query = dm.blob(1, sticker_id)
    for k, v in [('a:sticker_id', sticker_id), ('a:sticker_type', '2'), ('a:creator_uid', '999')]:
        query += dm.blob(2, dm.blob(1, k) + dm.blob(2, v))
    card = dm.blob(1, image) + dm.blob(200, dm.blob(1, query))
    return dm.integer(6, 1805) + dm.blob(20, dm.blob(7, card))


class StickerTests(unittest.TestCase):
    def test_modern_exact_fields_and_no_extra_leak(self):
        result = s.extract_sticker({}, modern())[0]
        self.assertEqual(result['type'], 'image')
        self.assertEqual(result['stickerId'], '123')
        self.assertEqual(result['stickerType'], 2)
        self.assertEqual(result['displayName'], 'GÜLEN İFADE')
        self.assertEqual((result['width'], result['height']), (140, 112))
        self.assertEqual(result['status'], 'url_available')
        self.assertEqual(result['urls'], ['https://p16-common-sign-va.tiktokcdn-us.com/a.webp?x=1%3D2'])
        self.assertNotIn('creator_uid', str(result))
        self.assertNotIn('999', str(result))

    def test_named_and_integer_proto_variants(self):
        raw = modern()
        from_fields = s.extract_sticker({}, dm.fields(raw))
        from_strings = s.extract_sticker({}, {str(k): v for k, v in dm.fields(raw).items()})
        self.assertEqual(from_fields, from_strings)
        named = {'content_pb': {'sticker_card': {'sticker': {
            'image_id': 'x', 'url_list': ['https://a.ibyteimg.com/a.webp'],
            'resolution': {'width': 50, 'height': 70}}, 'req_base': {
            'query_data': {'resource_id': '456', 'extra': {'a:sticker_type': '1'}}}}}}
        result = s.extract_sticker({}, named)[0]
        self.assertEqual(result['stickerId'], '456')
        self.assertEqual(result['width'], 50)

    def test_encryption_flag_without_key_leak(self):
        result = s.extract_sticker({}, modern(key='DO_NOT_LEAK'))[0]
        self.assertTrue(result['encrypted'])
        self.assertEqual(result['status'], 'encrypted_unsupported')
        self.assertNotIn('DO_NOT_LEAK', str(result))

    def test_shared_baseimage_key_field_does_not_claim_verified_sticker_cipher(self):
        key = bytes(range(32)).hex()
        named = {'content_pb': {'sticker_card': {'sticker': {
            'image_id': 'image-resource', 'url_list': ['https://a.ibyteimg.com/a.webp'],
            'decrypt_key': key}}}}
        for proto in (modern(key=key), named):
            with self.subTest(proto=proto):
                result, = s.extract_sticker({}, proto)
                self.assertTrue(result['isSticker'])
                self.assertTrue(result['encrypted'])
                self.assertEqual(result['status'], 'encrypted_unsupported')
                self.assertNotIn(key, str(result))

    def test_legacy_json_image_url_path(self):
        content = {'aweType': 5, 'url': {'url_list': ['https://a.ibyteimg.com/a.webp']},
                   'width': 100, 'height': 70}
        result = s.extract_sticker(content)[0]
        self.assertTrue(result['isSticker'])
        self.assertEqual(result['width'], 100)
        self.assertEqual(result['source'], 'legacy_sticker.url')
        self.assertEqual(s.extract_sticker(dict(content, aweType=7)), [])

    def test_urls_reject_private_hosts_auth_redirect_tricks_and_do_not_modify_signatures(self):
        for url in ['http://a.ibyteimg.com/a', 'https://localhost/a',
                    'https://127.0.0.1/a', 'https://a.ibyteimg.com.attacker.org/a',
                    'https://user:password@a.ibyteimg.com/a',
                    'https://a.ibyteimg.com:444/a', 'https://a.ibyteimg.com/a\nsecret']:
            with self.subTest(url=url):
                result = s.extract_sticker({}, modern(url=url))[0]
                self.assertEqual(result['urls'], [])
                self.assertEqual(result['status'], 'url_unavailable')
        signed = 'https://a.ibyteimg.com/a.awebp?signature=123%3D&expires=123'
        self.assertEqual(s.extract_sticker({}, modern(url=signed))[0]['urls'], [signed])

    def test_observed_catalog_scope_turkish_labels_limit_and_dedup(self):
        descriptor = s.extract_sticker({}, modern())[0]
        results = s.search_stickers(query='gülen ifade', catalog=[descriptor, descriptor], limit=1)
        self.assertEqual(results['scope'], 'observed_catalog')
        self.assertFalse(results['nativeSearchAvailable'])
        self.assertEqual(len(results['results']), 1)
        self.assertFalse(results['results'][0]['nativeSendAvailable'])
        self.assertEqual(s.search_stickers(query='nonmatching', catalog=[descriptor])['results'], [])
        self.assertEqual(s.search_stickers(query='', catalog=[])['results'], [])

    def test_unverified_operations_fail_before_client_io(self):
        client = Mock(side_effect=AssertionError('network forbidden'))
        with self.assertRaisesRegex(s.UnsupportedMediaError, 'STICKER_SEARCH_UNSUPPORTED'):
            s.search_stickers(client, 'hello')
        with self.assertRaisesRegex(s.UnsupportedMediaError, 'STICKER_SEND_UNSUPPORTED'):
            s.send_sticker(client, Mock(), '123', client_id='test-only')
        self.assertEqual(client.mock_calls, [])

    def test_query_catalog_and_limit_bounds(self):
        for kwargs in [{'query': '*' * 257}, {'query': None}, {'limit': True}, {'limit': 0},
                       {'limit': 21}, {'catalog': [{}] * 1001}]:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                s.search_stickers(**kwargs)
        self.assertEqual(s.extract_sticker({'aweType': 7, 'text': 'normal'}), [])
        with self.assertRaises(TypeError):
            s.extract_sticker('not a mapping')


if __name__ == '__main__':
    unittest.main()
