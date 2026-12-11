"""Portable local-file boundaries, including Windows reparse rejection."""
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tiktok_api import local_files as files


class LocalFilesTests(unittest.TestCase):
    def test_bounded_binary_read_and_directory_rejection(self):
        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / 'input'
            source.write_bytes(b'\r\n\x00\xff')
            self.assertEqual(files.read_local(source, 4), b'\r\n\x00\xff')
            with self.assertRaises(OSError): files.read_local(source, 3)
            with self.assertRaises(OSError): files.read_local(td, 100)

    def test_reparse_points_are_rejected_even_without_symlink_privilege(self):
        info = SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0x400)
        with patch.object(Path, 'lstat', return_value=info):
            with self.assertRaises(OSError): files.reject_links('synthetic.json')

    def test_changed_file_identity_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / 'input'
            source.write_bytes(b'synthetic')
            actual = os.stat(source)
            changed = SimpleNamespace(st_mode=actual.st_mode, st_dev=actual.st_dev,
                                      st_ino=actual.st_ino + 1)
            with patch.object(os, 'fstat', return_value=changed):
                with self.assertRaises(OSError): files.read_local(source, 100)

    def test_cookie_bom_is_supported_without_values_in_parse_errors(self):
        from tiktok_api.cli import load_cookies
        from tiktok_api.dm_http import DMError
        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / 'cookies.json'
            source.write_text('{"sessionid": "synthetic"}', encoding='utf-8-sig')
            self.assertEqual(load_cookies(source)['sessionid'], 'synthetic')
            source.write_bytes(b'\xffsecret')
            with self.assertRaises(DMError) as error: load_cookies(source)
            self.assertNotIn('secret', str(error.exception))
