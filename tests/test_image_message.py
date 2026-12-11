"""Offline photo protobuf and upload configuration contract tests."""
import importlib.util
from pathlib import Path
import struct
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = '_tiktok_image_message_tests'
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
m = load('image_message')


class PhotoTests(unittest.TestCase):
    def setUp(self):
        self.conversation = p.Conversation('0:1:123:456', 789, 1, 'ticket')
        self.upload = {'ImageWidth': 640, 'ImageHeight': 480, 'Encryption': {
            'Uri': 'tos-test/photo.enc', 'SecretKey': 'a' * 64, 'Algorithm': 'aes-256-gcm'}}

    def payload(self, **kwargs):
        return m.photo_payload(self.conversation, self.upload, size=1200,
                               filename='photo.png', width=640, height=480,
                               client_id='stable-client', **kwargs)

    def test_photo_has_encrypted_card_and_attachment_not_url_text(self):
        body = p.fields(self.payload())
        self.assertEqual(p.first(body, 6), 1802)
        self.assertEqual(p.text(body, 4), '{"hack":"1"}')
        self.assertEqual(p.text(body, 14), 'private_image')
        card = p.fields(p.first(p.fields(p.first(body, 13)), 4))
        image = p.fields(p.first(card, 1))
        self.assertEqual(p.text(image, 1), 'tos-test/photo.enc')
        self.assertEqual(p.text(image, 6), 'a' * 64)
        self.assertNotIn(2, image)  # Server resolves URLs; no URL guess.
        resolution = p.fields(p.first(image, 5))
        self.assertEqual((p.first(resolution, 1), p.first(resolution, 2)), (640, 480))
        query = p.fields(p.first(p.fields(p.first(card, 200)), 1))
        self.assertEqual(p.text(query, 1), 'tos-test/photo.enc')
        attachment = p.fields(p.first(body, 17))
        self.assertEqual(p.first(attachment, 1), 1)
        self.assertEqual(p.text(attachment, 2), p.text(image, 1))
        self.assertEqual(p.text(attachment, 3), p.text(image, 6))
        metadata = p.fields(p.first(attachment, 10))
        self.assertEqual(p.first(metadata, 4), 1200)
        self.assertEqual(p.text(metadata, 5), 'photo.png')

    def test_no_send_with_missing_encryption_or_dimension_mismatch(self):
        for upload in ({}, {'Encryption': {'Uri': 'uri', 'SecretKey': 'bad'}},
                       dict(self.upload, ImageWidth=100),
                       dict(self.upload, Encryption=dict(self.upload['Encryption'], Algorithm='unknown'))):
            self.upload = upload
            with self.assertRaises(p.DMError):
                self.payload()

    def test_reject_groups(self):
        self.conversation.type = 2
        with self.assertRaises(p.DMError):
            self.payload()

    def test_config_uses_current_command_and_never_returns_video_credentials(self):
        record = (p.integer(1, 1) + p.blob(2, 'service') + p.blob(3, 'imagex-upload-sg.tiktok.com')
                  + p.integer(4, 2000000000000) + p.integer(5, 1900000000000)
                  + p.blob(6, 'access') + p.blob(7, 'token') + p.blob(8, 'secret'))
        video = p.integer(1, 2) + p.blob(6, 'video-access')
        client = MagicMock()
        client.call.return_value = {2059: [p.blob(1, record) + p.blob(1, video)]}
        config = m.upload_config(client)
        client.call.assert_called_once_with('/v1/media/upload_config', 2059, b'')
        self.assertEqual(config['service_id'], 'service')
        self.assertEqual(config['auth_token']['access_key_id'], 'access')
        self.assertNotIn('video-access', str(config))

    def test_config_missing_auth_fails_closed(self):
        client = MagicMock()
        client.call.return_value = {2059: [p.blob(1, p.integer(1, 1))]}
        with self.assertRaises(p.DMError):
            m.upload_config(client)

    def test_image_input_uses_bytes_not_filename(self):
        data = b'\x89PNG\r\n\x1a\n' + struct.pack('>I', 13) + b'IHDR' + struct.pack('>II', 8, 9) + b'\x08\x02\0\0\0' + b'\0' * 4
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'unexpected-name'
            source.write_bytes(data)
            self.assertEqual(m.image_input(source)[1:], ('photo.png', 8, 9))
            source.write_bytes(b'not an image')
            with self.assertRaises(p.DMError):
                m.image_input(source)
            source.write_bytes(data[:16] + struct.pack('>II', 100000, 9) + data[24:])
            with self.assertRaises(p.DMError):
                m.image_input(source)

    def test_send_receipt_checks_apply_to_photos(self):
        client = p.DMClient({'sessionid': 'synthetic-offline'})
        with patch.object(client, 'call', return_value={100: [p.integer(1, 999) + p.blob(4, 'wrong')]}):
            with self.assertRaisesRegex(p.DMError, 'Mismatched'):
                client.send_payload(self.payload(), 'stable-client')
        with patch.object(client, 'call', return_value={100: [p.integer(1, 999) + p.blob(4, 'stable-client')]}):
            self.assertEqual(client.send_payload(self.payload(), 'stable-client')['server_message_id'], '999')


if __name__ == '__main__':
    unittest.main()
