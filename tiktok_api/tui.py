"""Private-first Textual terminal. No network until a valid export is connected."""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime
import os
from pathlib import Path
import re
import shutil
import subprocess
import unicodedata
import uuid

from textual import on, work
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Footer, Header, Input, RichLog, Select, Static, TextArea

from .cli import load_cookies, receive, resolve, send_once
from .dm_http import DMClient, DMError

FIREFOX_URLS = {
    'tiktok': 'https://www.tiktok.com/',
    'addon': 'https://addons.mozilla.org/firefox/addon/cookie-editor/',
}


def open_firefox(page):
    """Open only a fixed public URL in Firefox, never inspect a browser profile."""
    executable = shutil.which('firefox')
    if not executable:
        candidates = [
            Path(os.environ.get('ProgramFiles', 'C:/Program Files')) / 'Mozilla Firefox/firefox.exe',
            Path(os.environ.get('ProgramFiles(x86)', 'C:/Program Files (x86)')) / 'Mozilla Firefox/firefox.exe',
            Path(os.environ.get('LOCALAPPDATA', '~')).expanduser() / 'Mozilla Firefox/firefox.exe',
            Path('/Applications/Firefox.app/Contents/MacOS/firefox'),
        ]
        executable = next((str(path) for path in candidates if path.is_file()), None)
    if not executable:
        raise DMError('Firefox bulunamadı. Firefox kurup adresi kendin açabilirsin.')
    subprocess.Popen([executable, '-new-tab', FIREFOX_URLS[page]],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def terminal_text(value, limit=6000):
    """Provider text is plain text, not markup or terminal control sequences."""
    return ''.join(char for char in str(value)[:limit]
                   if char == '\n' or not unicodedata.category(char).startswith('C'))


class ConfirmSend(ModalScreen[bool]):
    BINDINGS = [('escape', 'cancel', 'Vazgeç')]

    def __init__(self, recipient, kind):
        super().__init__()
        self.recipient = recipient
        self.kind = kind

    def compose(self) -> ComposeResult:
        with Vertical(id='confirm-dialog'):
            yield Static('GÖNDERİMİ ONAYLA', classes='eyebrow')
            yield Static(f'{self.recipient} → {self.kind}', id='confirm-summary', markup=False)
            yield Static('Bu işlem gerçek bir özel mesaj gönderir.\n'
                         'Belirsiz teslimat otomatik tekrarlanmaz.', classes='muted')
            with Horizontal(classes='button-row'):
                yield Button('Vazgeç', id='cancel-send')
                yield Button('Evet, gönder', id='confirm-send', variant='primary')

    def on_mount(self):
        self.query_one('#cancel-send', Button).focus()

    def action_cancel(self):
        self.dismiss(False)

    @on(Button.Pressed)
    def decide(self, event):
        self.dismiss(event.button.id == 'confirm-send')


class TikTokTerminal(App):
    TITLE = 'unofficial / tiktok'
    SUB_TITLE = 'PRIVATE MESSAGING TERMINAL'
    CSS_PATH = 'terminal.tcss'
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [
        ('ctrl+q', 'quit', 'Çıkış'),
        ('ctrl+r', 'refresh_history', 'Geçmişi oku'),
        ('ctrl+s', 'request_send', 'Gönder'),
        ('ctrl+l', 'lock_session', 'Oturumu kilitle'),
    ]

    def __init__(self, *, cookie_path='cookies.json', state_dir='.state'):
        super().__init__()
        self.cookie_path = str(cookie_path)
        self.state_dir = state_dir
        self.client = None
        self.busy = False
        self.cookie_ready = False
        self.cookie_signature = None
        self.status_text = 'JSON bekleniyor · ağ kapalı'
        self.pending_send = None
        self.uncertain = False

    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical(id='hero'):
            yield Static('[bold #25f4ee]▌[/][bold #fe2c55]▌[/]  [bold]TikTok / Terminal[/]', id='wordmark')
            yield Static('UNOFFICIAL CLIENT     /     YOUR SESSION. YOUR DEVICE.', classes='muted')
        with Horizontal(id='workspace'):
            with VerticalScroll(id='sidebar'):
                yield Static('01  /  OTURUM', classes='eyebrow')
                yield Static('Firefox ile başla', classes='section-title')
                yield Static('1  Firefox → TikTok’a giriş.\n'
                             '2  Cookie-Editor → Export JSON.\n'
                             '3  JSON’u dosyaya kaydet.\n'
                             '4  Yolunu seç → Bağlan.', id='steps')
                yield Button('Firefox → TikTok', id='open-tiktok')
                yield Button('Cookie-Editor eklentisi', id='open-addon')
                yield Static('COOKIE JSON DOSYASI', classes='field-label')
                yield Input(value=self.cookie_path, placeholder='cookies.json', id='cookie-path')
                yield Static('JSON bekleniyor…', id='cookie-status', markup=False)
                yield Button('Bağlan', id='connect', variant='primary', disabled=True)
                yield Button('Oturumu kilitle', id='disconnect', disabled=True)
                yield Static('YEREL & ÖZEL', classes='eyebrow privacy-heading')
                yield Static('Cookie değerleri gösterilmez.\n'
                             'Tarayıcı profili okunmaz.\n'
                             'Mesaj geçmişi diske yazılmaz.\n'
                             'Gönderim otomatik tekrarlanmaz.', classes='muted', id='privacy-note')
                yield Static('Firefox: mozilla.org/firefox\n'
                             'Eklenti: cookie-editor.com', classes='muted', id='links')
            with Vertical(id='main-panel'):
                yield Static(self.status_text, id='session-status', markup=False)
                with Horizontal(id='recipient-row'):
                    yield Input(placeholder='@kullanici · mevcut özel sohbet', id='recipient', disabled=True)
                    yield Button('Doğrula', id='verify', disabled=True)
                    yield Button('Geçmişi oku', id='refresh', disabled=True)
                yield Static('02  /  SOHBET     ·     Tek geçmiş sayfası; canlı akış değil', id='chat-heading')
                yield RichLog(id='timeline', wrap=True, markup=False, highlight=False, min_width=1, max_lines=1000)
                with Vertical(id='composer'):
                    yield Static('03  /  YENİ MESAJ', classes='eyebrow')
                    yield Select([('Metin', 'text'), ('Fotoğraf · PNG / JPEG', 'image'),
                                  ('Ses · deneysel', 'voice')], value='text', allow_blank=False,
                                 id='kind', disabled=True)
                    yield TextArea(id='message', disabled=True)
                    yield Input(placeholder='Yerel medya dosyasının yolu · en fazla 10 MiB', id='media-path', disabled=True)
                    with Horizontal(id='send-row'):
                        yield Static('Enter: yeni satır  /  Ctrl+S: onayla ve gönder', id='compose-hint', classes='muted')
                        yield Button('Taslağı temizle', id='clear', disabled=True)
                        yield Button('Gönder →', id='send', variant='primary', disabled=True)
                yield Static('Resmi TikTok API’si değildir. Yalnızca kendi hesabını kullan.', id='disclaimer', classes='muted')
        yield Footer()

    def on_mount(self):
        self.query_one('#media-path').display = False
        self.query_one('#timeline', RichLog).border_title = 'ÖZEL MESAJLAR'
        self.write_line('Henüz bağlantı yok. Firefox dışa aktarımını bekliyorum.\n'
                        'Geçerli JSON ve Bağlan onayı olmadan TikTok isteği yapılmaz.')
        self.check_cookie()
        self.set_interval(1, self.check_cookie)

    def on_resize(self, event):
        self.set_class(event.size.width < 100, 'compact')

    def write_line(self, text):
        self.query_one('#timeline', RichLog).write(terminal_text(text))

    def set_status(self, text):
        self.status_text = text
        self.query_one('#session-status', Static).update(text)

    def update_controls(self):
        connected = self.client is not None
        for selector in ('#recipient', '#verify', '#refresh', '#kind', '#message', '#media-path', '#clear', '#send'):
            self.query_one(selector).disabled = not connected or self.busy or self.uncertain
        self.query_one('#cookie-path').disabled = connected or self.busy
        self.query_one('#connect').disabled = connected or self.busy or not self.cookie_ready
        self.query_one('#disconnect').disabled = not connected or self.busy

    @on(Input.Changed, '#cookie-path')
    def cookie_path_changed(self, event):
        self.cookie_path = event.value
        self.cookie_signature = None
        self.check_cookie()

    def check_cookie(self):
        """Poll only the chosen local file. Never discover arbitrary JSON exports."""
        if self.client is not None or self.busy:
            return
        try:
            path = Path(self.cookie_path).expanduser()
            info = path.lstat()
            signature = (str(path), info.st_mtime_ns, info.st_size, info.st_ino)
        except (OSError, ValueError):
            signature = ('missing', self.cookie_path)
        if signature == self.cookie_signature:
            return
        self.cookie_signature = signature
        self.cookie_ready = False
        if signature[0] == 'missing':
            message = 'JSON bekleniyor · dosya henüz yok'
        else:
            try:
                load_cookies(path)
                self.cookie_ready = True
                message = 'JSON hazır · Bağlan ile doğrula'
            except Exception:
                message = 'Geçerli TikTok JSON’u bekleniyor'
        self.query_one('#cookie-status', Static).update(message)
        self.query_one('#cookie-status').set_class(self.cookie_ready, 'ready')
        self.update_controls()

    @on(Button.Pressed, '#open-tiktok')
    def open_tiktok(self):
        self.launch_browser('tiktok')

    @on(Button.Pressed, '#open-addon')
    def open_addon(self):
        self.launch_browser('addon')

    def launch_browser(self, page):
        try:
            open_firefox(page)
            self.set_status('Firefox açıldı · giriş ve JSON dışa aktarımı sende')
        except Exception:
            self.set_status('Firefox açılamadı · Firefox’u kendin açıp sol adımları izle')

    @on(Button.Pressed, '#connect')
    def connect_pressed(self):
        if self.busy or self.client is not None or not self.cookie_ready:
            return
        self.busy = True
        self.update_controls()
        self.set_status('Oturum doğrulanıyor…')
        self.connect_session(str(Path(self.cookie_path).expanduser()))

    @work(exit_on_error=False)
    async def connect_session(self, path):
        def authenticate():
            client = DMClient(load_cookies(path))
            client.account()
            return client
        try:
            self.client = await asyncio.to_thread(authenticate)
            self.set_status('BAĞLI · oturum doğrulandı · yalnızca manuel işlemler')
            self.write_line('Oturum doğrulandı. Mevcut sohbetindeki @kullanici adını gir.')
        except Exception:
            self.client = None
            self.set_status('Bağlantı doğrulanamadı · Firefox’tan güncel JSON dışa aktar ve tekrar Bağlan')
        finally:
            self.busy = False
            self.cookie_signature = None
            self.update_controls()
        if self.client is not None:
            self.query_one('#recipient', Input).focus()

    @on(Button.Pressed, '#disconnect')
    def disconnect_pressed(self):
        self.action_lock_session()

    def action_lock_session(self):
        if self.busy:
            return
        self.client = None
        self.pending_send = None
        self.uncertain = False
        self.cookie_ready = False
        self.cookie_signature = None
        self.query_one('#timeline', RichLog).clear()
        self.query_one('#message', TextArea).text = ''
        self.query_one('#media-path', Input).value = ''
        self.query_one('#recipient', Input).value = ''
        self.set_status('KİLİTLİ · ağ kapalı · yerel cookie dosyası silinmedi')
        self.write_line('Ekrandaki geçmiş ve taslak temizlendi. Yeniden giriş için Bağlan.')
        self.update_controls()
        self.check_cookie()

    def recipient_value(self):
        value = self.query_one('#recipient', Input).value.strip().removeprefix('@')
        if not re.fullmatch(r'[A-Za-z0-9_.]{1,32}', value):
            raise DMError('Geçerli bir @kullanici adı gir.')
        return '@' + value

    def start_operation(self):
        if self.client is None or self.busy or self.uncertain:
            return None
        try:
            recipient = self.recipient_value()
        except DMError:
            self.set_status('Önce geçerli bir @kullanici adı gir')
            return None
        self.busy = True
        self.update_controls()
        return recipient

    @on(Button.Pressed, '#verify')
    def verify_pressed(self):
        if recipient := self.start_operation():
            self.read_operation(recipient, verify_only=True)

    @on(Button.Pressed, '#refresh')
    def refresh_pressed(self):
        self.action_refresh_history()

    def action_refresh_history(self):
        if recipient := self.start_operation():
            self.read_operation(recipient)

    @work(exit_on_error=False)
    async def read_operation(self, recipient, verify_only=False):
        self.set_status('Mevcut özel sohbet doğrulanıyor…')
        try:
            if verify_only:
                await asyncio.to_thread(resolve, self.client, recipient)
                self.set_status('Özel sohbet doğrulandı · mesaj gönderilmedi')
            else:
                result = await asyncio.to_thread(receive, self.client, username=recipient, limit=20)
                timeline = self.query_one('#timeline', RichLog)
                timeline.clear()
                self.write_line(f'{recipient} / SON GELEN MESAJLAR\n')
                for item in reversed(result['messages']):
                    timestamp = item.get('timestamp')
                    try:
                        when = datetime.fromtimestamp(timestamp / 1000).strftime('%d.%m %H:%M')
                    except (TypeError, ValueError, OSError, OverflowError):
                        when = '--:--'
                    self.write_line(f'{when}  {recipient}\n{item.get("text") or "(medya mesajı)"}')
                    for media in item.get('media', []):
                        self.write_line('  ↳ ' + ('sticker' if media.get('isSticker') else media['kind']))
                    self.write_line('')
                if not result['messages']:
                    self.write_line('Bu geçmiş sayfasında gelen mesaj yok.')
                self.set_status('Geçmiş okundu · en fazla 20 gelen mesaj · canlı akış değil')
        except Exception:
            self.set_status('Sohbet okunamadı · kullanıcıyı, mevcut sohbeti ve oturumu kontrol et')
        finally:
            self.busy = False
            self.update_controls()

    @on(Select.Changed, '#kind')
    def kind_changed(self, event):
        text = event.value == 'text'
        self.query_one('#message').display = text
        self.query_one('#media-path').display = not text
        self.query_one('#compose-hint', Static).update(
            'Ses deneysel · canlı gönderim doğrulanmadı' if event.value == 'voice'
            else 'Ctrl+S: onayla ve gönder · otomatik tekrar yok')

    @on(Button.Pressed, '#clear')
    def clear_pressed(self):
        if not self.busy:
            self.query_one('#message', TextArea).text = ''
            self.query_one('#media-path', Input).value = ''

    @on(Button.Pressed, '#send')
    def send_pressed(self):
        self.action_request_send()

    def action_request_send(self):
        if self.client is None or self.busy or self.uncertain:
            return
        try:
            recipient = self.recipient_value()
            kind = self.query_one('#kind', Select).value
            text = self.query_one('#message', TextArea).text
            path = self.query_one('#media-path', Input).value.strip()
            if kind == 'text' and (not text.strip() or len(text) > 6000):
                raise DMError('Metin 1–6000 karakter olmalı.')
            if kind != 'text' and not path:
                raise DMError('Yerel medya dosyasını seç.')
        except DMError as exc:
            self.set_status(str(exc))
            return
        # Capture the exact draft/recipient before showing the confirmation.
        self.pending_send = dict(username=recipient, message=text if kind == 'text' else None,
                                 image=path if kind == 'image' else None,
                                 voice=path if kind == 'voice' else None,
                                 request_id=uuid.uuid4().hex, state_dir=self.state_dir)
        self.push_screen(ConfirmSend(recipient, {'text': 'metin', 'image': 'fotoğraf', 'voice': 'ses (deneysel)'}[kind]),
                         self.confirm_send)

    def confirm_send(self, confirmed):
        draft, self.pending_send = self.pending_send, None
        if not confirmed or draft is None or self.client is None or self.busy:
            return
        self.busy = True
        self.update_controls()
        self.send_operation(draft)

    @work(exit_on_error=False)
    async def send_operation(self, draft):
        self.set_status('Gönderiliyor · uygulamayı kapatma · otomatik tekrar yok')
        try:
            await asyncio.to_thread(send_once, self.client, **draft)
            self.write_line('SEN → ' + draft['username'] + '\n' +
                            (draft['message'] or '(medya mesajı)') + '\nSunucu kabul etti; okunma kanıtı değil.\n')
            self.query_one('#message', TextArea).text = ''
            self.query_one('#media-path', Input).value = ''
            self.set_status('GÖNDERİLDİ · TikTok sunucusu kabul etti')
        except Exception:
            # Even validation/network failures may cross the effect boundary.
            # Lock sends rather than minting a fresh ID for an uncertain retry.
            self.uncertain = True
            self.write_line('Gönderim başarısız veya belirsiz. Aynı mesajı tekrar gönderme.\n'
                            'Önce Firefox’ta sohbeti kontrol et. Yerel işlem kimliği: ' + draft['request_id'])
            self.set_status('TESLİMAT BELİRSİZ · tekrar gönderim kilitlendi · önce Firefox’ta kontrol et')
        finally:
            self.busy = False
            self.update_controls()

    def action_quit(self):
        if self.busy:
            self.set_status('İşlem sürüyor · belirsiz teslimatı önlemek için bitmesini bekle')
            return
        self.exit()


def main(argv=None):
    parser = argparse.ArgumentParser(description='Private-first TikTok Textual terminal')
    parser.add_argument('--cookies', default='cookies.json')
    parser.add_argument('--state-dir', default='.state')
    args = parser.parse_args(argv)
    TikTokTerminal(cookie_path=args.cookies, state_dir=args.state_dir).run()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
