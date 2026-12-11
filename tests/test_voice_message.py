"""Offline voice wire/uploader tests. Synthetic values; no account/session I/O."""
import importlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
m = importlib.import_module('tiktok_api.voice_message')
u = importlib.import_module('tiktok_api.voice_upload')
dm = importlib.import_module('tiktok_api.dm_http')

CONFIG = {'space_name': 'test-space', 'host': 'vod-upload-sg.tiktok.com', 'auth_token': {
    'access_key_id': 'synthetic-access', 'secret_access_key': 'synthetic-secret', 'session_token': 'synthetic-token'}}
RESULT = {'Vid': 'v_test', 'VideoMeta': {'Duration': 1.25, 'Codec': 'mp3'}}
CONV = dm.Conversation('0:1:123:456', 789, 1, 'synthetic-ticket')


def api(result):
    return {'ResponseMetadata': {}, 'Result': result}


def responses():
    return [api({'InnerUploadAddress': {'UploadNodes': [{
        'StoreInfos': [{'StoreUri': 'video/test', 'Auth': 'synthetic-storage'}],
        'UploadHost': 'upload.tiktokcdn.com', 'SessionKey': 'synthetic-session'}]}}),
        {'code': 2000, 'data': {'uploadid': 'test-upload'}},
        {'code': 2000}, {'code': 2000}, api({'Results': [RESULT]})]


class VoiceTests(unittest.TestCase):
    def test_upload_exact_stage_contract_and_token_isolation(self):
        with patch.object(u, '_request_json', side_effect=responses()) as request:
            self.assertEqual(u.upload_audio(CONFIG, b'ID3test', user_id='123'), RESULT)
        calls = request.call_args_list
        self.assertEqual(len(calls), 5)
        self.assertIn('Action=ApplyUploadInner', calls[0].args[2])
        self.assertIn('FileType=video', calls[0].args[2])
        self.assertIn('IsInner=1', calls[0].args[2])
        self.assertEqual(calls[1].args[2], 'https://upload.tiktokcdn.com/upload/v1/video/test?uploadmode=part&phase=init')
        self.assertEqual(calls[2].args[2], 'https://upload.tiktokcdn.com/upload/v1/video/test?uploadid=test-upload&part_number=1&phase=transfer')
        self.assertEqual(calls[2].args[5], b'ID3test')
        self.assertEqual(calls[3].args[5].decode(), '1:' + calls[2].args[4]['Content-CRC32'])
        self.assertIn('Action=CommitUploadInner', calls[4].args[2])
        for i in (0, 4):
            headers = calls[i].args[4]
            self.assertIn('/cn-north-1/vod/aws4_request', headers['Authorization'])
            self.assertEqual(headers['X-Amz-Security-Token'], 'synthetic-token')
        for i in (1, 2, 3):
            self.assertEqual(calls[i].args[4]['Authorization'], 'synthetic-storage')
            self.assertFalse(any('security-token' in key.lower() for key in calls[i].args[4]))

    def test_every_stage_failure_stops_without_replay(self):
        for stage in range(5):
            r = responses()
            r[stage] = {'code': 99} if stage in (1, 2, 3) else {'ResponseMetadata': {'Error': {'Code': 'failed'}}}
            with self.subTest(stage=stage), patch.object(u, '_request_json', side_effect=r) as request:
                with self.assertRaises(ValueError):
                    u.upload_audio(CONFIG, b'ID3test', user_id='123')
                self.assertEqual(request.call_count, stage + 1)

    def test_untrusted_hosts_and_headers_block_storage(self):
        for host in ['127.0.0.1', 'https://localhost/', 'evil.com', 'https://upload.tiktokcdn.com@evil.com',
                     'https://upload.tiktokcdn.com:8443', 'https://upload.tiktokcdn.com/evil', 'https://upload.tiktokcdn.com?x=1']:
            with self.subTest(host=host), patch.object(u, '_request_json') as req:
                with self.assertRaises(ValueError):
                    u.upload_audio(dict(CONFIG, host=host), b'ID3test', user_id='123')
                req.assert_not_called()
        for changes in [{'UploadHost': 'evil.com'}, {'UploadHeader': {'Cookie': 'forbidden'}},
                        {'StoreInfos': [{'StoreUri': '../evil', 'Auth': 'synthetic'}]}]:
            r = responses(); r[0]['Result']['InnerUploadAddress']['UploadNodes'][0].update(changes)
            with self.subTest(changes=changes), patch.object(u, '_request_json', side_effect=r) as req:
                with self.assertRaises(ValueError):u.upload_audio(CONFIG, b'ID3test', user_id='123')
                self.assertEqual(req.call_count, 1)

    def test_bad_commit_metadata_and_uploadid_are_rejected(self):
        for meta in [{'Duration': 0, 'Codec': 'mp3'}, {'Duration': float('nan'), 'Codec': 'mp3'},
                     {'Duration': 601, 'Codec': 'mp3'}, {'Duration': True, 'Codec': 'mp3'},
                     {'Duration': 1, 'Codec': ''}]:
            r=responses();r[-1]=api({'Results':[{'Vid':'v_test','VideoMeta':meta}]})
            with self.subTest(meta=meta), patch.object(u, '_request_json', side_effect=r), self.assertRaises(ValueError):
                u.upload_audio(CONFIG,b'ID3test',user_id='123')
        r=responses();r[1]['data']['uploadid']='../escape'
        with patch.object(u,'_request_json',side_effect=r) as req, self.assertRaises(ValueError):
            u.upload_audio(CONFIG,b'ID3test',user_id='123')
        self.assertEqual(req.call_count,2)

    def test_audio_card_exact_fields_and_ms_metadata(self):
        raw = m.voice_payload(CONV, RESULT, size=123, filename='voice.mp3', client_id='test-id')
        body = dm.fields(raw)
        self.assertEqual(dm.first(body,6),1813)
        content = dm.fields(dm.first(body,13))
        query = dm.fields(dm.first(dm.fields(dm.first(content,14)),200))
        self.assertEqual(dm.text(dm.fields(dm.first(query,1)),1),'v_test')
        media=dm.fields(dm.first(body,17));self.assertEqual(dm.first(media,1),3)
        self.assertEqual(dm.text(media,2),'v_test');self.assertNotIn(3,media)
        meta=dm.fields(dm.first(media,10));self.assertEqual(dm.first(meta,3),1250)
        self.assertEqual(dm.first(meta,4),123);self.assertEqual(dm.text(meta,6),'mp3')

    def test_container_selection_and_symlinks_fail_before_account(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'tts-output'
            for data,name in [(b'ID3test','voice.mp3'),(b'OggSxxxOpusHead','voice.ogg'),
                              (b'RIFFxxxxWAVE','voice.wav'),(b'xxxxftypM4A ','voice.m4a')]:
                p.write_bytes(data);self.assertEqual(m.audio_input(p),(data,name))
            client=Mock()
            for source in [Path(td)/'missing']:
                with self.assertRaises(dm.DMError):m.send_voice(client,CONV,path=source,client_id='test')
            p.write_bytes(b'not audio')
            with self.assertRaises(dm.DMError):m.send_voice(client,CONV,path=p,client_id='test')
            client.account.assert_not_called()

    def test_voice_symlink_fails_before_account(self):
        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / 'voice'
            source.write_bytes(b'ID3test')
            link = Path(td) / 'link'
            try:
                link.symlink_to(source)
            except OSError:
                self.skipTest('Creating symlinks requires OS permission')
            client = Mock()
            with self.assertRaises(dm.DMError):
                m.send_voice(client, CONV, path=link, client_id='test')
            client.account.assert_not_called()

    def test_exact_audio_sts_and_video_space_configuration(self):
        def config(t,space,host,key):
            return dm.integer(1,t)+dm.blob(2,space)+dm.blob(3,host)+dm.blob(6,key)+dm.blob(7,'token')+dm.blob(8,'secret')
        client=Mock();client.call.return_value={2059:[dm.blob(1,config(2,'video-space','vod-upload-sg.tiktok.com','video-key'))+
                                             dm.blob(1,config(3,'audio-space','audio.invalid','audio-key'))]}
        c=m.upload_config(client)
        self.assertEqual(c['space_name'],'video-space');self.assertEqual(c['auth_token']['access_key_id'],'audio-key')
        client.call.return_value={2059:[dm.blob(1,config(2,'space','vod-upload-sg.tiktok.com','video-key'))]}
        with self.assertRaises(dm.DMError):m.upload_config(client)

    def test_send_requires_ownership_and_matching_receipt_boundary(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'voice';p.write_bytes(b'ID3test')
            client=Mock();client.account.return_value={'user_id':'123'}
            client.send_payload.return_value={'accepted':True,'server_message_id':'test-message'}
            with patch.object(m,'upload_config',return_value=CONFIG),patch.object(m,'upload_audio',return_value=RESULT):
                result=m.send_voice(client,CONV,path=p,client_id='test-id')
            self.assertTrue(result['accepted']);self.assertEqual(client.send_payload.call_args.args[1],'test-id')
            client.account.return_value={'user_id':'999'}
            with patch.object(m,'upload_audio') as upload,self.assertRaises(dm.DMError):
                m.send_voice(client,CONV,path=p,client_id='test-id')
            upload.assert_not_called()


if __name__ == '__main__':unittest.main()
