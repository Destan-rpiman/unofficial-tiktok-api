"""Headless Textual interaction tests; no browser launch, network, or real cookies."""
import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from textual.widgets import Button, Input, RichLog, Select, TextArea

from tiktok_api import tui


class TerminalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # The default unittest debug loop makes terminal rendering very slow
        # on Windows; worker/interaction assertions remain active.
        asyncio.get_running_loop().set_debug(False)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cookie = self.root / 'cookies.json'

    def export(self, value='synthetic-session'):
        self.cookie.write_text(json.dumps([
            {'name': 'sessionid', 'value': value, 'domain': '.tiktok.com'}
        ]), encoding='utf-8')

    def app(self):
        return tui.TikTokTerminal(cookie_path=self.cookie, state_dir=self.root / '.state')

    async def settle(self, app, pilot):
        # Modal dismissal schedules its callback on the app message queue.
        # Let it register the worker before waiting for worker completion.
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()

    async def connect(self, app, pilot):
        await pilot.click('#connect')
        await self.settle(app, pilot)
        self.assertIsNotNone(app.client)

    async def test_missing_invalid_placeholder_and_new_export_never_access_network(self):
        app = self.app()
        with patch.object(tui, 'DMClient') as factory:
            async with app.run_test(size=(120, 45)) as pilot:
                self.assertTrue(app.query_one('#connect', Button).disabled)
                self.assertTrue(app.query_one('#send', Button).disabled)
                for content in ('{unfinished', '[]', '[{"name":"sessionid","value":"PASTE_YOUR_OWN_SESSIONID"}]'):
                    self.cookie.write_text(content)
                    app.check_cookie()
                    self.assertFalse(app.cookie_ready)
                self.export()
                app.check_cookie()
                self.assertTrue(app.cookie_ready)
                self.assertFalse(app.query_one('#connect', Button).disabled)
                self.assertTrue(app.query_one('#send', Button).disabled)
                await pilot.pause()
            factory.assert_not_called()

    async def test_authentication_requires_click_and_lock_clears_private_screen(self):
        self.export()
        client = Mock()
        app = self.app()
        with patch.object(tui, 'DMClient', return_value=client) as factory:
            async with app.run_test(size=(120, 45)) as pilot:
                factory.assert_not_called()
                await self.connect(app, pilot)
                client.account.assert_called_once()
                app.query_one('#message', TextArea).text = 'private draft'
                app.query_one('#recipient', Input).value = '@example'
                app.action_lock_session()
                self.assertIsNone(app.client)
                self.assertEqual(app.query_one('#message', TextArea).text, '')
                self.assertEqual(app.query_one('#recipient', Input).value, '')
                self.assertTrue(app.query_one('#send', Button).disabled)
                self.assertTrue(self.cookie.exists())

    async def test_auth_failure_does_not_render_cookie_or_exception(self):
        self.export('synthetic-private-cookie')
        client = Mock()
        client.account.side_effect = RuntimeError('synthetic-private-cookie https://private.test/?token=secret')
        app = self.app()
        with patch.object(tui, 'DMClient', return_value=client):
            async with app.run_test(size=(120, 45)) as pilot:
                await pilot.click('#connect')
                await self.settle(app, pilot)
                self.assertIsNone(app.client)
                self.assertNotIn('synthetic-private', app.status_text)
                self.assertNotIn('token=', app.export_screenshot())
                self.assertNotIn('synthetic-private-cookie', app.export_screenshot())

    async def test_cancel_then_confirm_sends_one_captured_draft(self):
        self.export()
        app = self.app()
        with patch.object(tui, 'DMClient'), patch.object(tui, 'send_once', return_value={'state': 'accepted'}) as send:
            async with app.run_test(size=(120, 45)) as pilot:
                await self.connect(app, pilot)
                app.query_one('#recipient', Input).value = '@example'
                app.query_one('#message', TextArea).text = 'synthetic hello'
                await pilot.click('#send')
                await pilot.click('#cancel-send')
                send.assert_not_called()
                await pilot.click('#send')
                await pilot.click('#confirm-send')
                await self.settle(app, pilot)
                send.assert_called_once()
                self.assertEqual(send.call_args.kwargs['username'], '@example')
                self.assertEqual(send.call_args.kwargs['message'], 'synthetic hello')
                self.assertEqual(app.query_one('#message', TextArea).text, '')

    async def test_uncertain_send_cannot_be_repeated_with_new_request_id(self):
        self.export()
        app = self.app()
        with patch.object(tui, 'DMClient'), patch.object(tui, 'send_once', side_effect=TimeoutError('private-token')) as send:
            async with app.run_test(size=(120, 45)) as pilot:
                await self.connect(app, pilot)
                app.query_one('#recipient', Input).value = '@example'
                app.query_one('#message', TextArea).text = 'synthetic hello'
                await pilot.click('#send')
                await pilot.click('#confirm-send')
                await self.settle(app, pilot)
                self.assertTrue(app.uncertain)
                self.assertTrue(app.query_one('#send', Button).disabled)
                app.action_request_send()
                send.assert_called_once()
                self.assertNotIn('private-token', app.export_screenshot())

    async def test_history_is_manual_bounded_and_plain_text(self):
        self.export()
        app = self.app()
        result = {'messages': [{'text': '[bold]not markup[/bold]\x1b]52;c;bad\x07',
                                'timestamp': 1000, 'media': [{'kind': 'image'}]}]}
        with patch.object(tui, 'DMClient'), patch.object(tui, 'receive', return_value=result) as receive:
            async with app.run_test(size=(120, 45)) as pilot:
                await self.connect(app, pilot)
                receive.assert_not_called()
                app.query_one('#recipient', Input).value = '@example'
                await pilot.click('#refresh')
                await self.settle(app, pilot)
                receive.assert_called_once_with(app.client, username='@example', limit=20)
                self.assertFalse(app.query_one('#timeline', RichLog).markup)
                self.assertIn('Geçmiş okundu', app.status_text)
                self.assertFalse((self.root / '.state').exists())

    async def test_voice_and_image_modes_keep_experimental_warning(self):
        self.export()
        app = self.app()
        with patch.object(tui, 'DMClient'):
            async with app.run_test(size=(120, 45)) as pilot:
                await self.connect(app, pilot)
                app.query_one('#kind', Select).value = 'voice'
                await pilot.pause()
                self.assertTrue(app.query_one('#media-path').display)
                self.assertFalse(app.query_one('#message').display)
                self.assertIn('deneysel', app.export_screenshot())

    async def test_default_terminal_size_has_accessible_connect_and_composer(self):
        app = self.app()
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            self.assertTrue(app.has_class('compact'))
            self.assertGreater(app.query_one('#sidebar').virtual_size.height,
                               app.query_one('#sidebar').size.height)
            app.query_one('#send').scroll_visible()
            await pilot.pause()
            self.assertGreater(app.query_one('#send').region.height, 0)

    async def test_blocking_network_does_not_freeze_ui_or_allow_double_send(self):
        import threading
        self.export()
        app = self.app()
        started, release = threading.Event(), threading.Event()
        def slow_send(*args, **kwargs):
            started.set()
            release.wait(5)
            return {'state': 'accepted'}
        with patch.object(tui, 'DMClient'), patch.object(tui, 'send_once', side_effect=slow_send) as send:
            async with app.run_test(size=(120, 45)) as pilot:
                await self.connect(app, pilot)
                app.query_one('#recipient', Input).value = '@example'
                app.query_one('#message', TextArea).text = 'synthetic hello'
                try:
                    await pilot.click('#send')
                    await pilot.click('#confirm-send')
                    await asyncio.to_thread(started.wait, 2)
                    self.assertTrue(app.busy)
                    self.assertTrue(app.query_one('#send', Button).disabled)
                    app.action_request_send()
                    app.action_lock_session()
                    self.assertIsNotNone(app.client)
                    await pilot.press('ctrl+q')
                    self.assertIn('İşlem sürüyor', app.status_text)
                finally:
                    release.set()
                await self.settle(app, pilot)
                send.assert_called_once()


class HelperTests(unittest.TestCase):
    def test_browser_only_opens_fixed_public_firefox_url(self):
        with patch.object(tui.shutil, 'which', return_value='firefox'), patch.object(tui.subprocess, 'Popen') as launch:
            tui.open_firefox('addon')
        self.assertEqual(launch.call_args.args[0], ['firefox', '-new-tab', tui.FIREFOX_URLS['addon']])

    def test_terminal_controls_are_removed_but_unicode_and_plain_markup_remain(self):
        self.assertEqual(tui.terminal_text('ç[bold]\x1b\x07\x00\n'), 'ç[bold]\n')

    def test_no_command_opens_terminal_not_cli_network(self):
        from tiktok_api import cli
        with patch.object(tui.TikTokTerminal, 'run') as run, patch.object(cli, 'DMClient') as client:
            self.assertEqual(cli.main([]), 0)
        run.assert_called_once()
        client.assert_not_called()


if __name__ == '__main__':
    unittest.main()
