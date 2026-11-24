"""Standalone lookup behavior with controlled HTTP responses and real image decoding."""
import json
import time

import pytest
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from plugins.discord_presence.artwork_lookup import ArtworkLookup, candidates, square_image


def png(width=512, height=512):
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(0)
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, 'PNG')
    return bytes(buffer.data())


@pytest.fixture
def lookup():
    app = QApplication.instance() or QApplication([])
    resolver = ArtworkLookup()
    yield resolver
    resolver.cancel()
    resolver.deleteLater()
    app.processEvents()


def test_image_dimensions_are_validated_from_bytes():
    assert square_image(png(), 512)
    assert not square_image(png(1024, 256), 256)
    assert not square_image(png(32, 32), 256)
    assert not square_image(b'not an image', 256)


def test_candidates_reject_untrusted_urls_and_flagged_content():
    safe = 'https://cdn2.steamgriddb.com/grid/abc.png'
    rows = [{'url': safe, 'score': 10}, {'url': safe, 'score': 2},
            {'url': 'https://example.com/tracking.png'},
            {'url': 'https://cdn2.steamgriddb.com/grid/flag.png', 'tags': ['nsfw']},
            {'url': 'https://[invalid'},
            {'url': 'https://cdn2.steamgriddb.com/grid/joke.png', 'humor': True},
            {'url': 'https://cdn2.steamgriddb.com/grid/../secret.png'}]
    assert candidates({'success': True, 'data': rows}) == [safe]


def test_lookup_checks_square_grids_when_icon_is_unsuitable_and_caches(lookup):
    calls = []
    image_url = 'https://cdn2.steamgriddb.com/grid/square.png'
    def get(url, key, limit, token, callback):
        calls.append((url, key))
        if '/api/v2/icons/' in url:
            callback(200, json.dumps({'success': True, 'data': [
                {'url': 'https://cdn2.steamgriddb.com/icon/wide.png'}]}).encode())
        elif '/api/v2/grids/' in url:
            callback(200, json.dumps({'success': True, 'data': [{'url': image_url}]}).encode())
        else:
            callback(200, png(1024, 256) if 'wide' in url else png(1024, 1024))
    lookup._get = get
    key = 'a' * 32
    lookup.resolve('2357570', None, key)
    assert lookup.resolve('2357570', None, key) == image_url
    assert len(calls) == 4
    assert all(sent_key == (key if '/api/v2/' in url else '') for url, sent_key in calls)


def test_no_key_uses_verified_steam_full_icon_without_external_api(lookup):
    calls = []
    fallback = 'https://shared.akamai.steamstatic.com/community_assets/images/apps/42/' + 'a' * 40 + '.jpg'
    def get(url, key, limit, token, callback):
        calls.append(url)
        assert key == ''
        callback(200, png(184, 184))
    lookup._get = get
    lookup.resolve('42', fallback, '')
    assert lookup.resolve('42', fallback, '') == fallback[:-4] + '_full.jpg'
    assert len(calls) == 1


def test_invalid_api_key_backs_off_and_preserves_fallback(lookup):
    calls = []
    def get(url, key, limit, token, callback):
        calls.append(url)
        callback(401, b'')
    lookup._get = get
    lookup.resolve('42', None, 'a' * 32)
    assert 'rejected' in lookup.status
    lookup.resolve('43', None, 'a' * 32)
    assert len(calls) == 1
    lookup.resolve('43', None, 'b' * 32)
    assert len(calls) == 2


def test_missing_full_icon_is_cached_and_stale_result_cannot_replace_game(lookup):
    requests = []
    def get(url, key, limit, token, callback):
        requests.append((token, callback))
    lookup._get = get
    fallback = 'https://shared.akamai.steamstatic.com/community_assets/images/apps/42/' + 'a' * 40 + '.jpg'
    lookup.resolve('42', fallback, '')
    _, old_callback = requests[-1]
    lookup.resolve('43', None, '')
    old_callback(200, png(184, 184))
    assert ('42', fallback) not in lookup.cache
    assert lookup.resolve('43', None, '') is None
    lookup.resolve('42', fallback, '')
    requests[-1][1](404, b'')
    count = len(requests)
    assert lookup.resolve('42', fallback, '') == fallback
    assert len(requests) == count


def test_gallery_collects_multiple_images_filters_and_paginates():
    from plugins.discord_presence.artwork_lookup import ArtworkChoices
    from urllib.parse import parse_qs, urlsplit
    app = QApplication.instance() or QApplication([])
    gallery = ArtworkChoices()
    calls = []
    def get(url, key, limit, token, callback):
        calls.append((url, key))
        if '/api/v2/' in url:
            page = int(parse_qs(urlsplit(url).query)['page'][0])
            rows = ([{'url': f'https://cdn2.steamgriddb.com/icon/p{page}_{n}.png'}
                     for n in range(20 if page == 0 else 2)] if '/icons/' in url else
                    [{'url': 'https://cdn2.steamgriddb.com/grid/cover.png'},
                     {'url': 'https://cdn2.steamgriddb.com/grid/wide.png'},
                     {'url': 'https://evil.example/injected.png'}])
            callback(200, json.dumps({'success': True, 'data': rows}).encode())
        else:
            callback(200, png(1024, 256) if 'wide' in url else png())
    gallery._get = get
    gallery.ensure('42', None, 'a' * 32)
    assert len(gallery.entries) == 21
    assert gallery.has_more and not gallery.loading
    assert all('wide' not in entry['url'] for entry in gallery.entries)
    assert all(key == ('a' * 32 if '/api/v2/' in url else '') for url, key in calls)
    gallery.ensure('42', None, 'a' * 32, 1)
    assert len(gallery.entries) == 23
    assert gallery.loaded_pages == {0, 1}
    assert not gallery.has_more
    picked = gallery.entries[-1]['url']
    assert gallery.verified_choice('42', picked)
    assert not gallery.verified_choice('43', picked)
    assert not gallery.verified_choice('42', 'https://example.com/custom.png')
    gallery.cancel()
    gallery.deleteLater()
    app.processEvents()


def test_gallery_discards_late_game_results_and_does_not_fetch_saved_urls():
    from plugins.discord_presence.artwork_lookup import ArtworkChoices
    app = QApplication.instance() or QApplication([])
    gallery = ArtworkChoices()
    requests = []
    gallery._get = lambda url, key, limit, token, callback: requests.append(callback)
    gallery.ensure('42', None, 'a' * 32)
    old = requests[-1]
    gallery.ensure('43', None, '')
    old(200, json.dumps({'success': True, 'data': [
        {'url': 'https://cdn2.steamgriddb.com/icon/old.png'}]}).encode())
    assert gallery.identity[0] == '43'
    assert gallery.entries == []
    assert not gallery.loading
    assert len(requests) == 1
    gallery.cancel()
    gallery.deleteLater()
    app.processEvents()


def test_picker_saves_per_game_restores_and_resets(monkeypatch):
    from types import SimpleNamespace
    from plugins.discord_presence import Plugin, presence
    from test_discord_presence_model import _capture_window
    from PySide6.QtCore import Qt
    app = QApplication.instance() or QApplication([])
    game = ['42']
    monkeypatch.setattr(presence, 'steam_app_id', lambda source: game[0])
    requests = []
    def get(self, url, key, limit, token, callback):
        requests.append(url)
        if '/api/v2/' in url:
            candidate = 'https://cdn2.steamgriddb.com/grid/game' + game[0] + '.png'
            callback(200, json.dumps({'success': True, 'data': [{'url': candidate}]}).encode())
        else:
            callback(200, png())
    monkeypatch.setattr(ArtworkLookup, '_get', get)
    class Settings:
        def __init__(self):
            self.data = {'discord_presence_options': {
                'show_capture_source': True, 'artwork_api_key': 'a' * 32}}
        def get(self, key, default=None):
            return self.data.get(key, default)
        def set(self, key, value):
            self.data[key] = value
        def save_settings(self):
            return True
    context = SimpleNamespace(settings=Settings(), window=_capture_window())
    plugin = Plugin(context)
    panel = plugin.settings_widget()
    panel._open_gallery()
    assert panel.gallery_list.count() == 3  # Automatic, built-in, fetched alternative.
    entry = panel.gallery_list.item(2)
    selected_url = entry.data(Qt.ItemDataRole.UserRole)[1]
    panel._select_artwork(entry)
    assert '42' not in plugin.options['artwork_choices']
    panel.choose_artwork.click()
    assert panel.gallery_box.isHidden()
    assert not panel.choose_artwork.isChecked()
    assert panel.saved_choices['42']['url'] == selected_url
    panel.choose_artwork.click()
    assert not panel.gallery_box.isHidden()
    assert panel.choose_artwork.isChecked()
    panel._save()
    assert plugin.options['artwork_choices']['42']['url'] == selected_url
    restored = Plugin(context)
    assert restored.current_activity()['assets']['large_image'] == selected_url
    game[0] = '43'
    panel.refresh_preview()
    assert '43' not in panel.saved_choices
    assert plugin.current_activity()['assets']['large_image'] != selected_url
    game[0] = '42'
    panel.refresh_preview()
    panel._select_artwork(panel.gallery_list.item(0))
    panel._save()
    assert '42' not in plugin.options['artwork_choices']
    plugin.options['artwork_choices']['42'] = {'url': 'https://evil.example/custom.png', 'page': 0}
    assert plugin.current_activity()['assets']['large_image'] != 'https://evil.example/custom.png'
    assert not any('evil.example' in url for url in requests)
    restored.stop()
    plugin.stop()
    app.processEvents()


def test_paused_game_picker_refreshes_without_discord_polling(monkeypatch):
    from types import SimpleNamespace
    from plugins.discord_presence import Plugin, presence
    from core.capture_health import CaptureHealthFlag
    from test_discord_presence_model import _capture_window
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(presence, 'steam_app_id', lambda source:
                        '42' if 'ExampleOne' in source.exe_path else '43')
    requests = []
    monkeypatch.setattr(ArtworkLookup, '_get', lambda self, url, key, limit, token, callback:
                        requests.append((url, callback)))
    class Settings:
        def __init__(self):
            self.data = {'discord_presence_options': {'show_capture_source': True}}
        def get(self, key, default=None):
            return self.data.get(key, default)
        def set(self, key, value):
            self.data[key] = value
        def save_settings(self):
            return True
    window = _capture_window(flags=CaptureHealthFlag.ACTIVE | CaptureHealthFlag.PAUSED)
    plugin = Plugin(SimpleNamespace(window=window, settings=Settings()))
    panel = plugin.settings_widget()
    panel.show()
    app.processEvents()
    assert not plugin.running and plugin.poll is None
    assert panel.preview_timer.isActive()
    assert 'Capture paused' in panel.preview.text()
    assert 'Example One' in panel.preview.text()
    assert panel.choose_artwork.isEnabled()
    panel.choose_artwork.click()
    assert plugin.artwork_gallery.loading
    token = plugin.artwork_gallery.token
    assert 'Example One' not in str(plugin.current_activity())  # public behavior unchanged
    assert plugin.artwork_gallery.token == token
    assert plugin.current_artwork_game[0] == '42'
    window._accepted_capture_session.request.source.exe_path = r'C:\steamapps\common\ExampleTwo\game.exe'
    deadline = time.monotonic() + 2.5
    while 'Example Two' not in panel.preview.text() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.01)
    assert 'Example Two' in panel.preview.text()
    assert plugin.current_artwork_game[0] == '43'
    assert plugin.artwork_gallery.identity[0] == '43'
    panel.custom_override.click()
    panel.custom.setText('Updated status')
    panel._save()
    assert plugin.options['custom_text'] == 'Updated status'
    assert 'Updated status' in panel.preview.text()
    assert panel.choose_artwork.isEnabled()
    panel.hide()
    assert not panel.preview_timer.isActive()
    plugin.stop()
    app.processEvents()
