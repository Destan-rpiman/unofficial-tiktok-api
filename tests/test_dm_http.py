import importlib
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
m = importlib.import_module('tiktok_api.dm_http')


class ProtocolTests(unittest.TestCase):
    def test_large_ids_preserve_integer_precision(self):
        value = (1 << 63) - 123
        self.assertEqual(m.first(m.fields(m.integer(3, value)), 3), value)

    def test_malformed_wire_data_rejected(self):
        for raw in (b'\x00', b'\x0a\x05x', b'\x08\x80', b'\x09x', b'\x0b', b'\x08' + b'\xff' * 10):
            with self.subTest(raw=raw), self.assertRaises(m.DMError):
                m.fields(raw)

    def test_repeated_fields_kept(self):
        self.assertEqual(m.fields(m.blob(2, 'a') + m.blob(2, 'b'))[2], [b'a', b'b'])

    def test_send_checks_inner_rejection(self):
        client = m.DMClient({'sessionid': 'test'})
        response = {100: [m.integer(1, 123) + m.integer(3, 1)]}
        with patch.object(client, 'call', return_value=response), self.assertRaises(m.DMError):
            client.send(m.Conversation('0:1:123:456', 789, 1, ''), 'test', 'abc')

    def test_send_requires_server_id_and_matching_client_id(self):
        client = m.DMClient({'sessionid': 'test'})
        conv = m.Conversation('0:1:123:456', 789, 1, '')
        for ack in (b'', m.integer(1, 123) + m.blob(4, 'different')):
            with patch.object(client, 'call', return_value={100: [ack]}), self.assertRaises(m.DMError):
                client.send(conv, 'test', 'abc')
        with patch.object(client, 'call', return_value={100: [m.integer(1, 123) + m.blob(4, 'abc')]}):
            self.assertEqual(client.send(conv, 'test', 'abc')['server_message_id'], '123')

    def test_no_cross_host_cookie_requests(self):
        client = m.DMClient({'sessionid': 'test'})
        for url in ('https://example.com/', 'http://www.tiktok.com/'):
            with self.assertRaises(m.DMError):
                client.request(url)


if __name__ == '__main__':
    unittest.main()
