"""Offline ImageX wire tests; every network boundary is replaced.

Signer literals were generated independently by evaluating ONLY the signer
module from public 25486.8d13a717.js with synthetic credentials and fixed time.
No SDK is required at test runtime and no account credentials are loaded.
"""
import copy
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import urllib.error

spec = importlib.util.spec_from_file_location(
    'image_upload_offline', Path(__file__).resolve().parents[1] / 'tiktok_api' / 'image_upload.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

TOKEN = {'access_key_id': 'AKIDEXAMPLE', 'secret_access_key': 'secret-example',
         'session_token': 'session-token-example'}
CONFIG = {'host': 'imagex-va.tiktokv.com', 'service_id': 'svc', 'auth_token': TOKEN}
DATA = b'123456789'  # Standard CRC32 check vector: cbf43926.
APPLY = {'ResponseMetadata': {}, 'Result': {'UploadAddress': {
    'SessionKey': 'session', 'UploadHosts': ['upload.tiktokcdn.com'],
    'StoreInfos': [{'StoreUri': 'tos/image.png', 'Auth': 'storage-secret'}]}}}
TRANSFER = {'code': 2000}
COMMIT = {'ResponseMetadata': {}, 'Result': {
    'Results': [{'Uri': 'tos/original.png', 'ImageWidth': 640, 'ImageHeight': '480',
                 'ImageFormat': 'png'}],
    'PluginResult': [{'Encryption': {
        'Uri': 'tos/encrypted.png', 'SecretKey': 'encryption-secret',
        'Algorithm': 'aes', 'SourceMd5': hashlib.md5(DATA).hexdigest()}}]}}


class Response(io.BytesIO):
    def __init__(self, value, status=200, headers=None):
        super().__init__(value if isinstance(value, bytes) else json.dumps(value).encode())
        self.status = status
        self.headers = headers or {}


class FakeOpener:
    def __init__(self, values):
        self.values = iter(values)
        self.calls = []

    def open(self, req, timeout):
        self.calls.append((req, timeout))
        value = next(self.values)
        if isinstance(value, BaseException):
            raise value
        return value if isinstance(value, Response) else Response(value)


def upload(config=None, **kwargs):
    return m.upload_image(config if config is not None else copy.deepcopy(CONFIG), DATA,
                          filename=kwargs.pop('filename', 'photo.png'),
                          user_id=kwargs.pop('user_id', 'user /+'),
                          region=kwargs.pop('region', 'us-east-1'), **kwargs)


class SignerTests(unittest.TestCase):
    def test_sdk_get_reference_vector(self):
        params = {'Action': 'ApplyImageUpload', 'Version': '2018-08-01', 'ServiceId': 'svc'}
        headers = m._sign('GET', params, None, TOKEN, 'us-east-1', '20261211T155000Z')
        self.assertEqual(headers['Authorization'],
                         'AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20261211/us-east-1/'
                         'imagex/aws4_request, SignedHeaders=x-amz-date;x-amz-security-token, '
                         'Signature=8ea7e9360dd0bf89c024028df839f679483231bede45eef4207c732b7eee4981')
        self.assertNotIn('Host', headers)
        self.assertNotIn('X-Amz-Content-Sha256', headers)

    def test_sdk_commit_reference_vector(self):
        params = {'Action': 'CommitImageUpload', 'Version': '2018-08-01', 'ServiceId': 'svc'}
        body = b'{"SessionKey":"session","Functions":[{"name":"Encryption","input":{"Config":{"copies":"cipher_v2"}}}]}'
        headers = m._sign('POST', params, body, TOKEN, 'us-east-1', '20261211T155000Z')
        self.assertEqual(headers['X-Amz-Content-Sha256'],
                         'f3e7088e7d00b46b6ba246d75c95f89c43b0f2b561476e04a444e7c1ef638441')
        self.assertEqual(headers['Authorization'].split('Signature=')[1],
                         '34c425b0e84e43bc054ce5e45ec7901ae032b6a0bae199ecc44040d5b2f2382c')
        self.assertIn('SignedHeaders=x-amz-content-sha256;x-amz-date;x-amz-security-token,',
                      headers['Authorization'])

    def test_query_uses_rfc3986_sorted_keys(self):
        self.assertEqual(m._query({'z': '/*+ ', 'A': '~'}), 'A=~&z=%2F%2A%2B%20')


class UploadTests(unittest.TestCase):
    def test_full_wire_flow_and_credential_separation(self):
        opener = FakeOpener([APPLY, TRANSFER, COMMIT])
        with patch.object(m.urllib.request, 'build_opener', return_value=opener) as build:
            result = upload()
        self.assertEqual(result['Encryption'], COMMIT['Result']['PluginResult'][0]['Encryption'])
        self.assertEqual(result['ImageWidth'], 640)
        self.assertEqual(len(opener.calls), 3)
        apply, transfer, commit = [x[0] for x in opener.calls]
        self.assertEqual(apply.get_method(), 'GET')
        self.assertIn('Action=ApplyImageUpload&FileExtension=.png&ServiceId=svc&Version=2018-08-01', apply.full_url)
        self.assertEqual(transfer.full_url, 'https://upload.tiktokcdn.com/upload/v1/tos/image.png')
        self.assertEqual(transfer.data, DATA)
        self.assertEqual(transfer.get_header('Content-crc32'), 'cbf43926')
        self.assertEqual(transfer.get_header('X-storage-u'), 'user%20%2F%2B')
        self.assertEqual(transfer.get_header('Authorization'), 'storage-secret')
        self.assertNotIn('session-token-example', repr(transfer.header_items()))
        self.assertNotIn('storage-secret', repr(commit.header_items()))
        for request, timeout in opener.calls:
            self.assertEqual(timeout, 30)
            self.assertNotIn('Cookie', dict(request.header_items()))
        self.assertEqual(json.loads(commit.data), {'SessionKey': 'session', 'Functions': [
            {'name': 'Encryption', 'input': {'Config': {'copies': 'cipher_v2'}}}]})
        self.assertEqual(commit.get_header('X-amz-content-sha256'), hashlib.sha256(commit.data).hexdigest())
        self.assertIsInstance(build.call_args.args[0], m.urllib.request.ProxyHandler)
        self.assertEqual(build.call_args.args[0].proxies, {})
        self.assertIsInstance(build.call_args.args[1], m._NoRedirect)

    def test_explicit_region_is_used_and_config_not_mutated(self):
        config = copy.deepcopy(CONFIG)
        original = copy.deepcopy(config)
        config['region'] = 'ignored-region'
        opener = FakeOpener([APPLY, TRANSFER, COMMIT])
        with patch.object(m.urllib.request, 'build_opener', return_value=opener):
            upload(config, region='ap-singapore-1')
        self.assertIn('/ap-singapore-1/imagex/', opener.calls[0][0].get_header('Authorization'))
        self.assertEqual({k: v for k, v in config.items() if k != 'region'}, original)

    def test_unsafe_config_hosts_fail_before_network(self):
        for host in ('localhost', '127.0.0.1', 'evil.test', 'tiktokcdn.com.evil.test',
                     'https://u:p@upload.tiktokcdn.com', 'http://upload.tiktokcdn.com',
                     'upload.tiktokcdn.com:444', 'upload.tiktokcdn.com/a',
                     'upload.tiktokcdn.com?token=private', 'upload.tiktokcdn.com#x',
                     'https://upload.tiktokcdn.com\nCookie:secret', 'upload.tiktokcdn.com.',
                     'upload..tiktokcdn.com', 'https://[::1]'):
            with self.subTest(host=host), patch.object(m.urllib.request, 'build_opener') as build:
                config = copy.deepcopy(CONFIG)
                config['host'] = host
                with self.assertRaises(m.ImageUploadError):
                    upload(config)
                build.assert_not_called()

    def test_unsafe_storage_host_fails_before_transfer(self):
        applied = copy.deepcopy(APPLY)
        applied['Result']['UploadAddress']['UploadHosts'] = ['evil.test']
        opener = FakeOpener([applied])
        with patch.object(m.urllib.request, 'build_opener', return_value=opener):
            with self.assertRaisesRegex(m.ImageUploadError, 'Unsupported upload host'):
                upload()
        self.assertEqual(len(opener.calls), 1)

    def test_invalid_store_paths_and_remote_headers_are_rejected(self):
        for key, value in [('StoreUri', '../escape'), ('StoreUri', 'a?x=1'),
                           ('StoreUri', 'a%2fb'), ('Auth', 'secret\r\nCookie:x')]:
            applied = copy.deepcopy(APPLY)
            applied['Result']['UploadAddress']['StoreInfos'][0][key] = value
            opener = FakeOpener([applied])
            with self.subTest(key=key, value=value), patch.object(
                    m.urllib.request, 'build_opener', return_value=opener):
                with self.assertRaises(m.ImageUploadError):
                    upload()
            self.assertEqual(len(opener.calls), 1)
        applied = copy.deepcopy(APPLY)
        applied['Result']['UploadAddress']['UploadHeader'] = {'Cookie': 'secret'}
        with patch.object(m.urllib.request, 'build_opener', return_value=FakeOpener([applied])):
            with self.assertRaisesRegex(m.ImageUploadError, 'headers unsupported'):
                upload()

    def test_each_stage_requires_its_own_acknowledgement(self):
        cases = [([{}], 1), ([{'ResponseMetadata': {'Error': {'Message': 'private'}}}], 1),
                 ([APPLY, {'code': '2000'}], 2), ([APPLY, {'code': 5000}], 2),
                 ([APPLY, TRANSFER, {}], 3),
                 ([APPLY, TRANSFER, {'ResponseMetadata': {}, 'Result': {'Results': []}}], 3)]
        for responses, count in cases:
            opener = FakeOpener(responses)
            with self.subTest(count=count), patch.object(m.urllib.request, 'build_opener', return_value=opener):
                with self.assertRaises(m.ImageUploadError) as caught:
                    upload()
                self.assertNotIn('private', str(caught.exception))
            self.assertEqual(len(opener.calls), count)

    def test_encryption_and_metadata_must_be_complete(self):
        cases = [('Encryption', None), ('SecretKey', ''), ('Uri', 'https://evil.test/x'),
                 ('SourceMd5', 'invalid'), ('SourceMd5', '0' * 32), ('Algorithm', '')]
        for key, value in cases:
            commit = copy.deepcopy(COMMIT)
            plugin = commit['Result']['PluginResult'][0]
            if key == 'Encryption':
                plugin[key] = value
            else:
                plugin['Encryption'][key] = value
            opener = FakeOpener([APPLY, TRANSFER, commit])
            with self.subTest(key=key), patch.object(m.urllib.request, 'build_opener', return_value=opener):
                with self.assertRaises(m.ImageUploadError):
                    upload()
        for field, value in [('ImageWidth', True), ('ImageHeight', 0), ('ImageFormat', '')]:
            commit = copy.deepcopy(COMMIT)
            commit['Result']['Results'][0][field] = value
            with patch.object(m.urllib.request, 'build_opener', return_value=FakeOpener([APPLY, TRANSFER, commit])):
                with self.assertRaises(m.ImageUploadError):
                    upload()

    def test_invalid_inputs_never_open_network(self):
        cases = [({}, DATA, 'x.png', 'id', 'us-east-1'), (CONFIG, b'', 'x.png', 'id', 'us-east-1'),
                 (CONFIG, DATA, 'x.exe', 'id', 'us-east-1'), (CONFIG, DATA, 'x.png', '', 'us-east-1'),
                 (CONFIG, DATA, 'x.png', 'id', 'bad/region')]
        for config, data, filename, user, region in cases:
            with patch.object(m.urllib.request, 'build_opener') as build:
                with self.assertRaises(m.ImageUploadError):
                    m.upload_image(config, data, filename=filename, user_id=user, region=region)
                build.assert_not_called()
        with patch.object(m, 'MAX_IMAGE_BYTES', 2), patch.object(m.urllib.request, 'build_opener') as build:
            with self.assertRaises(m.ImageUploadError):
                upload()
            build.assert_not_called()


class TransportTests(unittest.TestCase):
    def test_redirect_handler_refuses_all_redirects(self):
        for status in (301, 302, 303, 307, 308):
            with self.assertRaisesRegex(m.ImageUploadError, 'redirect refused'):
                m._NoRedirect().redirect_request(None, None, status, 'secret', {}, 'https://evil.test')

    def test_response_bounds_malformed_json_http_and_errors_scrubbed(self):
        values = [Response(b'[]'), Response(b'not json'), Response(b'{}', status=302),
                  Response(b'{}', headers={'Content-Length': str(m.MAX_RESPONSE_BYTES + 1)}),
                  Response(b'{}', headers={'Content-Length': 'not-a-number'}),
                  Response(b'x' * (m.MAX_RESPONSE_BYTES + 1)),
                  urllib.error.URLError('secret-example session-token-example'),
                  urllib.error.HTTPError('https://private.example', 403, 'secret-example', {}, None)]
        for value in values:
            opener = FakeOpener([value])
            with self.subTest(value=type(value).__name__):
                with self.assertRaises(m.ImageUploadError) as caught:
                    m._request_json(opener, 'ApplyImageUpload', 'https://imagex-va.tiktokv.com/', 'GET', {})
                self.assertNotIn('secret-example', str(caught.exception))
                self.assertNotIn('private.example', str(caught.exception))
                self.assertEqual(len(opener.calls), 1)

    def test_transport_does_not_retry_after_transfer_failure(self):
        opener = FakeOpener([APPLY, TimeoutError('private')])
        with patch.object(m.urllib.request, 'build_opener', return_value=opener):
            with self.assertRaisesRegex(m.ImageUploadError, 'TransferImageUpload request or response failed'):
                upload()
        self.assertEqual(len(opener.calls), 2)


if __name__ == '__main__':
    unittest.main()
