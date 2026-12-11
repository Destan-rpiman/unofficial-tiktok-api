"""CLI, Cookie-Editor parsing and replay protection; no live provider requests."""
import json
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tiktok_api import cli
from tiktok_api.dm_http import Conversation, DMError


class FakeClient:
    def __init__(self):
        self.sent = 0
    def account(self):
        return {'user_id': '123'}
    def conversations(self):
        return [Conversation('0:1:123:456', 789, 1, 'synthetic-ticket')]
    def request(self, url):
        return json.dumps({'status_code': 0, 'users': [{'im_user_profile': {'unique_id': 'example', 'user_id': '456'}}]}).encode()
    def send(self, conversation, text, client_id):
        self.sent += 1
        return {'accepted': True, 'server_message_id': '999'}


class CliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        self.cookie = self.root / 'cookies.json'
    def write(self, data):
        self.cookie.write_text(json.dumps(data))
        return self.cookie

    def test_cookie_editor_list_filters_other_domains(self):
        self.write([{'name': 'sessionid', 'value': 'synthetic-session', 'domain': '.tiktok.com'},
                    {'name': 'sessionid', 'value': 'unrelated-secret', 'domain': 'example.org'},
                    {'name': 'msToken', 'value': 'synthetic-token', 'domain': '.www.tiktok.com'}])
        self.assertEqual(cli.load_cookies(self.cookie), {'sessionid': 'synthetic-session', 'msToken': 'synthetic-token'})

    def test_cookie_object_and_wrapper(self):
        for data in [{'sessionid': 'synthetic-session'}, {'cookies': {'sessionid': 'synthetic-session'}}]:
            self.assertEqual(cli.load_cookies(self.write(data))['sessionid'], 'synthetic-session')

    def test_missing_placeholder_conflict_and_injection_are_explicit(self):
        cases = [{}, {'sessionid': 'PASTE_YOUR_OWN_SESSIONID'}, {'sessionid': 'x\r\nsecret'},
                 [{'name': 'sessionid', 'value': 'x'}, {'name': 'sessionid', 'value': 'y'}],
                 {'sessionid': 'x', 'bad;name': 'value'}, []]
        for data in cases:
            with self.subTest(data=type(data).__name__), self.assertRaises(DMError):
                cli.load_cookies(self.write(data))

    def test_symlink_cookie_file_is_rejected(self):
        self.write({'sessionid': 'synthetic'})
        alias = self.root / 'alias.json'
        try:
            alias.symlink_to(self.cookie)
        except OSError:
            self.skipTest('Creating symlinks requires OS permission')
        with self.assertRaises(DMError): cli.load_cookies(alias)

    def test_oversized_cookie_file_is_rejected(self):
        self.cookie.write_text('x' * (cli.MAX_COOKIE_BYTES + 1))
        with self.assertRaises(DMError): cli.load_cookies(self.cookie)

    def test_recipient_lookup_only_existing_own_private_chats(self):
        client = FakeClient()
        own, target, chat = cli.resolve(client, '@EXAMPLE')
        self.assertEqual((own, target, chat.id), ('123', '456', '0:1:123:456'))
        for target in ['@different', '*', '@invalid/name']:
            with self.subTest(target=target), self.assertRaises(DMError): cli.resolve(client, target)
        with patch.object(client, 'conversations', return_value=[Conversation('0:1:111:456', 789, 1, '')]), self.assertRaises(DMError):
            cli.resolve(client, 'example')

    def test_accepted_send_is_deduplicated_and_conflicting_id_refused(self):
        client = FakeClient()
        kwargs = dict(username='example', message='hello', request_id='one', state_dir=self.root / 'state')
        self.assertEqual(cli.send_once(client, **kwargs)['state'], 'accepted')
        self.assertTrue(cli.send_once(client, **kwargs)['deduplicated'])
        self.assertEqual(client.sent, 1)
        with self.assertRaises(DMError): cli.send_once(client, **dict(kwargs, message='changed'))
        records = list((self.root / 'state').glob('*.json'))
        if os.name != 'nt':
            self.assertEqual(records[0].stat().st_mode & 0o777, 0o600)
        self.assertNotIn('hello', records[0].read_text())

    def test_uncertain_attempt_is_not_resent(self):
        client = FakeClient()
        kwargs = dict(username='example', message='hello', request_id='one', state_dir=self.root / 'state')
        with patch.object(client, 'send', side_effect=TimeoutError):
            with self.assertRaises(TimeoutError): cli.send_once(client, **kwargs)
        with patch.object(client, 'send') as sender, self.assertRaises(DMError): cli.send_once(client, **kwargs)
        sender.assert_not_called()

    def test_image_uses_verified_conversation_and_native_sender(self):
        from tiktok_api import image_message
        client = FakeClient()
        with patch.object(image_message, 'image_input', return_value=(b'synthetic-image', 'photo.png', 1, 1)), \
             patch.object(image_message, 'send_image', return_value={'server_message_id': '999'}) as sender:
            def accepted(*args, **kwargs):
                self.assertEqual(Path(kwargs['path']).read_bytes(), b'synthetic-image')
                return {'server_message_id': '999'}
            sender.side_effect = accepted
            result = cli.send_once(client, username='example', image='photo.png', request_id='photo', state_dir=self.root / 'state')
        self.assertEqual(result['messageId'], '999')
        self.assertEqual(sender.call_args.args[1].id, '0:1:123:456')
        self.assertNotEqual(str(sender.call_args.kwargs['path']), 'photo.png')
        self.assertFalse(Path(sender.call_args.kwargs['path']).exists())
        self.assertEqual(client.sent, 0)

    def test_dry_run_reads_json_and_never_sends(self):
        self.write([{'name': 'sessionid', 'value': 'synthetic-session', 'domain': '.tiktok.com'}])
        client = FakeClient()
        with patch.object(cli, 'DMClient', return_value=client), patch('builtins.print'):
            result = cli.main(['--cookies', str(self.cookie), 'sendto', '@example', 'hello', '--dry-run'])
        self.assertEqual(result, 0)
        self.assertEqual(client.sent, 0)

    def test_uid_account_alias_resolves_same_verified_private_chat(self):
        client = FakeClient()
        with patch.object(client, 'account', return_value={'uid': '123'}):
            self.assertEqual(cli.resolve(client, '@example')[0], '123')

    def test_text_and_image_combination_fails_before_authentication(self):
        with patch.object(cli, 'DMClient') as client, patch('sys.stderr'):
            with self.assertRaises(SystemExit): cli.main(['sendto', '@example', 'caption', '--img', 'photo.png'])
        client.assert_not_called()

    def test_voice_sends_exact_private_snapshot_and_deduplicates(self):
        from tiktok_api import voice_message
        client = FakeClient()
        source = self.root / 'voice.mp3'
        source.write_bytes(b'ID3synthetic-original')
        snapshot_paths = []
        def accepted(*args, **kwargs):
            source.write_bytes(b'ID3changed')
            snapshot = Path(kwargs['path'])
            snapshot_paths.append(snapshot)
            self.assertEqual(snapshot.read_bytes(), b'ID3synthetic-original')
            if os.name != 'nt':
                self.assertEqual(snapshot.stat().st_mode & 0o777, 0o600)
            return {'server_message_id': '999'}
        kwargs = dict(username='example', voice=source, request_id='voice', state_dir=self.root / 'state')
        with patch.object(voice_message, 'send_voice', side_effect=accepted) as sender:
            self.assertEqual(cli.send_once(client, **kwargs)['messageId'], '999')
            source.write_bytes(b'ID3synthetic-original')
            self.assertTrue(cli.send_once(client, **kwargs)['deduplicated'])
        sender.assert_called_once()
        self.assertFalse(snapshot_paths[0].exists())

    def test_sticker_refuses_unverified_protocol_without_sending(self):
        client = FakeClient()
        with self.assertRaisesRegex(DMError, 'STICKER_SEND_UNSUPPORTED'):
            cli.send_once(client, username='example', sticker='12345', request_id='sticker', state_dir=self.root / 'state')
        self.assertEqual(client.sent, 0)

    def test_receive_authorizes_chat_and_sender_before_download_and_redacts_metadata(self):
        from tiktok_api import media_receive
        client = FakeClient()
        original = {'id': '999', 'conversationId': '0:1:123:456', 'senderId': '456',
                    'text': '', 'timestamp': 1000, 'messageType': 1802,
                    'content': {'picture_card': {'image': {'image_id': 'test-image',
                        'url_list': ['https://p.tiktokcdn.com/private?signature=synthetic'],
                        'decrypt_key': 'ab' * 32}}}}
        wrong_chat = {**original, 'conversationId': '0:1:123:999'}
        wrong_peer = {**original, 'senderId': '999'}
        outgoing = {**original, 'senderId': '123'}
        with patch.object(client, 'history', return_value=[wrong_chat, original, wrong_peer, outgoing], create=True), \
             patch.object(media_receive, 'materialize_message', return_value=[{'kind': 'image', 'path': '/synthetic/photo.png'}]) as download:
            result = cli.receive(client, username='example', download_dir=self.root / 'downloads')
        self.assertEqual(len(result['messages']), 1)
        download.assert_called_once_with(original, self.root / 'downloads', own_id='123')
        rendered = json.dumps(result)
        for forbidden in ('signature', 'synthetic-ticket', 'test-image', 'decrypt_key', 'abababab'):
            self.assertNotIn(forbidden, rendered)
        self.assertEqual(result['messages'][0]['attachments'][0]['kind'], 'image')

    def test_receive_partial_audio_failure_keeps_text_and_explicit_status(self):
        from tiktok_api import media_receive
        from tiktok_api.dm_media import UnsupportedMediaError
        messages = [{'id': '999', 'conversationId': '0:1:123:456', 'senderId': '456',
                     'text': '', 'messageType': 1813, 'content': {'aweType': 1813}},
                    {'id': '1000', 'conversationId': '0:1:123:456', 'senderId': '456',
                     'text': 'synthetic text', 'content': {}}]
        client = FakeClient()
        with patch.object(client, 'history', return_value=messages, create=True), \
             patch.object(media_receive, 'materialize_message', side_effect=UnsupportedMediaError('Unresolved audio URL')):
            result = cli.receive(client, username='example', download_dir=self.root / 'downloads')
        self.assertEqual(result['state'], 'partial')
        self.assertEqual(result['messages'][0]['downloadState'], 'unsupported')
        self.assertEqual(result['messages'][1]['text'], 'synthetic text')

    def test_receive_metadata_only_does_not_download_or_send(self):
        from tiktok_api import media_receive
        client = FakeClient()
        self.write({'sessionid': 'synthetic'})
        with patch.object(cli, 'DMClient', return_value=client), \
             patch.object(client, 'history', return_value=[], create=True), \
             patch.object(media_receive, 'materialize_message') as download, \
             patch('sys.stdout', new_callable=io.StringIO) as stdout:
            self.assertEqual(cli.main(['--cookies', str(self.cookie), 'receive', '@example']), 0)
        download.assert_not_called()
        self.assertEqual(json.loads(stdout.getvalue())['state'], 'received')
        self.assertEqual(client.sent, 0)

    def test_receive_unknown_recipient_never_reads_history(self):
        client = FakeClient()
        with patch.object(client, 'history', create=True) as history, self.assertRaises(DMError):
            cli.receive(client, username='unknown')
        history.assert_not_called()

    def test_receive_downloads_photo_sticker_and_voice_through_real_local_pipeline(self):
        from tiktok_api import dm_http, media_receive
        photo = dm_http.blob(1, 'synthetic-photo') + dm_http.blob(2, 'https://p.tiktokcdn.com/photo')
        audio = (dm_http.blob(1, 'synthetic-voice') + dm_http.integer(2, 3)
                 + dm_http.blob(20, dm_http.blob(2, 'https://p.tiktokcdn.com/voice')))
        template = {'conversationId': '0:1:123:456', 'senderId': '456', 'text': ''}
        messages = [
            {**template, 'id': '1001', 'content': {}, '_proto': dm_http.blob(20, dm_http.blob(4, dm_http.blob(1, photo)))},
            {**template, 'id': '1002', 'content': {'aweType': 5, 'url': {'url_list': ['https://p.tiktokcdn.com/sticker']}}},
            {**template, 'id': '1003', 'content': {}, '_proto': dm_http.blob(24, audio)},
        ]
        png, gif, ogg = b'\x89PNG\r\n\x1a\nsynthetic', b'GIF89asynthetic', b'OggSsynthetic'
        client = FakeClient()
        with patch.object(client, 'history', return_value=messages, create=True), \
             patch.object(media_receive, 'fetch_media', side_effect=[png, gif, ogg]):
            result = cli.receive(client, username='example', download_dir=self.root / 'downloads')
        self.assertEqual(result['state'], 'received')
        files = [message['attachments'][0] for message in result['messages']]
        self.assertEqual([item['mimeType'] for item in files], ['image/png', 'image/gif', 'audio/ogg'])
        self.assertEqual([Path(item['path']).read_bytes() for item in files], [png, gif, ogg])
        self.assertTrue(result['messages'][1]['media'][0]['isSticker'])


if __name__ == '__main__':
    unittest.main()
