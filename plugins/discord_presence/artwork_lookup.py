"""Bounded asynchronous artwork lookup; no backend or local image uploads."""
from collections import OrderedDict
import json
import re
import time
from urllib.parse import urlencode, urlsplit

from PySide6.QtCore import QObject, QUrl, QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QImageReader, QImage
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest



def candidates(payload, limit=3):
    """Treat API results as untrusted; only return safe static CDN images."""
    if not isinstance(payload, dict) or payload.get('success') is not True:
        return []
    rows = payload.get('data')
    if not isinstance(rows, list):
        return []
    selected = []
    for row in rows[:50]:
        if not isinstance(row, dict):
            continue
        tags = row.get('tags', [])
        if not isinstance(tags, list) or any(tag in tags for tag in ('nsfw', 'humor', 'epilepsy')):
            continue
        if any(row.get(flag) for flag in ('nsfw', 'humor', 'epilepsy')):
            continue
        url = row.get('url', '')
        if not isinstance(url, str) or len(url) > 2048:
            continue
        try:
            parsed = urlsplit(url)
        except ValueError:
            continue
        if (parsed.scheme != 'https' or parsed.netloc not in
                ('cdn2.steamgriddb.com', 'cdn.steamgriddb.com')
                or not re.fullmatch(r'/(?:icon|grid)/[a-zA-Z0-9/_.-]+\.(?:png|jpg|jpeg|webp)', parsed.path)
                or parsed.query or parsed.fragment or '..' in parsed.path):
            continue
        score = row.get('score', 0)
        selected.append((score if type(score) is int else 0, url))
    return list(dict.fromkeys(url for _, url in sorted(selected, reverse=True)))[:limit]


def square_image(data, minimum):
    buffer = QBuffer()
    buffer.setData(QByteArray(data))
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buffer)
    size = reader.size()
    if not minimum <= size.width() == size.height() <= 4096:
        return False
    if reader.supportsAnimation():
        return False
    return not reader.read().isNull()


class ArtworkLookup(QObject):
    def __init__(self):
        super().__init__()
        self.network = QNetworkAccessManager(self)
        self.reply = None
        self.token = 0
        self.pending = None
        self.key = None
        self.cache = OrderedDict()
        self.status = 'Automatic game artwork'
        self.api_blocked_until = 0
        self.current_game = None

    def cancel(self):
        self.token += 1
        self.pending = None
        reply, self.reply = self.reply, None
        if reply is not None:
            reply.abort()

    def resolve(self, app_id, fallback, key):
        if not re.fullmatch(r'[1-9][0-9]{0,9}', app_id):
            return fallback
        self.current_game = (app_id, fallback)
        if key != self.key:
            self.cancel()
            self.key = key
            self.cache.clear()
            self.api_blocked_until = 0
        identity = (app_id, fallback)
        if identity in self.cache:
            until, url, status = self.cache[identity]
            if until > time.monotonic():
                self.cache.move_to_end(identity)
                self.status = status
                return url
            del self.cache[identity]
        if self.pending == identity:
            return fallback
        self.cancel()
        token = self.token
        self.pending = identity
        self.status = 'Looking for square game artwork…'

        def done(url, status, success=False):
            if token != self.token:
                return
            self.pending = None
            self.status = status
            self.cache[identity] = (time.monotonic() + (86400 if success else 600), url, status)
            while len(self.cache) > 64:
                self.cache.popitem(last=False)

        def steam_fallback(reason=''):
            match = re.fullmatch(
                r'https://shared\.(?:akamai|fastly)\.steamstatic\.com/community_assets/images/apps/'
                + re.escape(app_id) + r'/([0-9a-f]{40})\.jpg', fallback or '')
            if not match:
                done(fallback, reason or 'Using available automatic artwork')
                return
            full = fallback[:-4] + '_full.jpg'

            def verified(code, data):
                if code == 200 and square_image(data, 184):
                    done(full, reason or 'Using Steam’s full-size square icon (184px or larger)', True)
                else:
                    done(fallback, reason or 'No larger square artwork found; using the original icon')
            self._get(full, '', 5 * 1024 * 1024, token, verified)

        def try_images(urls, next_step, minimum):
            if not urls:
                next_step()
                return
            url = urls[0]

            def verified(code, data):
                if code == 200 and square_image(data, minimum):
                    done(url, f'Using verified square artwork from SteamGridDB ({minimum}px or larger)', True)
                else:
                    try_images(urls[1:], next_step, minimum)
            self._get(url, '', 5 * 1024 * 1024, token, verified)

        def query(kind):
            parameters = {'types': 'static', 'nsfw': 'false', 'humor': 'false',
                          'epilepsy': 'false', 'limit': '20'}
            if kind in ('icons', 'small_icons'):
                parameters.update(styles='official', dimensions=(
                    '512,768,1024' if kind == 'icons' else '256,310'), mimes='image/png')
            else:
                parameters.update(dimensions='512x512,1024x1024', mimes='image/png,image/jpeg,image/webp')
            endpoint = 'icons' if kind == 'small_icons' else kind
            url = f'https://www.steamgriddb.com/api/v2/{endpoint}/steam/{app_id}?' + urlencode(parameters)

            def received(code, data):
                if code in (401, 403, 429):
                    self.api_blocked_until = time.monotonic() + (300 if code == 429 else 3600)
                    steam_fallback('SteamGridDB rate limit; using available artwork' if code == 429
                                   else 'SteamGridDB rejected the API key; check it in settings')
                    return
                try:
                    urls = candidates(json.loads(data)) if code == 200 else []
                except (ValueError, UnicodeError):
                    urls = []
                next_step = ((lambda: query('grids')) if kind == 'icons' else
                             (lambda: query('small_icons')) if kind == 'grids' else steam_fallback)
                try_images(urls, next_step, 256 if kind == 'small_icons' else 512)
            self._get(url, key, 512 * 1024, token, received)

        if key and time.monotonic() >= self.api_blocked_until:
            query('icons')
        else:
            steam_fallback('SteamGridDB temporarily unavailable; using available artwork'
                           if key else '')
        return fallback

    def _get(self, url, key, limit, token, callback):
        request = QNetworkRequest(QUrl(url))
        request.setTransferTimeout(8000)
        request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
        if key:
            request.setRawHeader(b'Authorization', ('Bearer ' + key).encode('ascii'))
        reply = self.network.get(request)
        self.reply = reply
        data = bytearray()

        def read():
            if reply.isOpen():
                data.extend(bytes(reply.readAll()))
            if len(data) > limit:
                reply.abort()

        def finished():
            read()
            if self.reply is reply:
                self.reply = None
            code = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
            valid = len(data) <= limit and reply.error() == reply.NetworkError.NoError
            reply.deleteLater()
            if token == self.token:
                callback(code if valid or code in (401, 403, 404, 429) else 0,
                         bytes(data) if valid else b'')
        reply.readyRead.connect(read)
        reply.finished.connect(finished)


class ArtworkChoices(ArtworkLookup):
    """A paginated, verified gallery for one game; never fetch a saved URL directly."""
    def __init__(self):
        super().__init__()
        self.identity = None
        self.entries = []
        self.loaded_pages = set()
        self.loading = False
        self.has_more = True
        self.message = ''

    def cancel(self):
        super().cancel()
        self.loading = False

    def ensure(self, app_id, fallback, key, page=0):
        identity = (app_id, fallback, key)
        if identity != self.identity:
            self.cancel()
            self.identity = identity
            self.entries = []
            self.loaded_pages = set()
            self.has_more = bool(key)
        if self.loading or page in self.loaded_pages or not 0 <= page <= 100:
            return
        self.loading = True
        self.message = 'Fetching and checking artwork…'
        token = self.token
        more = []
        errors = []

        def finish():
            if token != self.token:
                return
            self.loading = False
            self.loaded_pages.add(page)
            self.has_more = (bool(key) and any(more) and page < 100 and not errors
                             and len(self.entries) < 240)
            self.message = (errors[0] if errors else
                            f'{len(self.entries)} verified images available.' if self.entries else
                            'No suitable images found.')
            if not key:
                self.message += ' Add a personal SteamGridDB key for more alternatives.'

        def images(urls, minimum, label, next_step):
            if token != self.token:
                return
            if not urls or len(self.entries) >= 240:
                next_step()
                return
            url = urls[0]
            if any(entry['url'] == url for entry in self.entries):
                images(urls[1:], minimum, label, next_step)
                return

            def received(code, data):
                if token != self.token:
                    return
                if code == 200 and square_image(data, minimum):
                    image = QImage.fromData(data)
                    size = image.width()
                    thumb = image.scaledToWidth(96)
                    buffer = QBuffer()
                    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
                    thumb.save(buffer, 'PNG')
                    self.entries.append({'url': url, 'page': page, 'size': size,
                                         'label': label, 'thumbnail': bytes(buffer.data())})
                images(urls[1:], minimum, label, next_step)
            self._get(url, '', 5 * 1024 * 1024, token, received)

        def query(kind):
            if token != self.token:
                return
            if not key:
                finish()
                return
            params = {'types': 'static', 'nsfw': 'false', 'humor': 'false', 'epilepsy': 'false',
                      'limit': '20', 'page': str(page)}
            if kind == 'icons':
                params.update(styles='official', dimensions='256,310,512,768,1024', mimes='image/png')
            else:
                params.update(dimensions='512x512,1024x1024', mimes='image/png,image/jpeg,image/webp')
            url = f'https://www.steamgriddb.com/api/v2/{kind}/steam/{app_id}?' + urlencode(params)

            def received(code, data):
                if token != self.token:
                    return
                if code in (401, 403, 429):
                    errors.append('SteamGridDB rejected the key.' if code != 429
                                  else 'SteamGridDB rate limit reached. Try again later.')
                    finish()
                    return
                try:
                    payload = json.loads(data) if code == 200 else {}
                    urls = candidates(payload, 20)
                    rows = payload.get('data', []) if isinstance(payload, dict) else []
                    more.append(isinstance(rows, list) and len(rows) >= 20)
                except (ValueError, UnicodeError):
                    urls = []
                if code not in (200, 404):
                    errors.append('Could not fetch some artwork. You can still use the images shown.')
                images(urls, 256 if kind == 'icons' else 512,
                       'Icon' if kind == 'icons' else 'Cover',
                       (lambda: query('grids')) if kind == 'icons' else finish)
            self._get(url, key, 512 * 1024, token, received)

        if page == 0 and fallback:
            match = re.fullmatch(
                r'https://shared\.(?:akamai|fastly)\.steamstatic\.com/community_assets/images/apps/'
                + re.escape(app_id) + r'/[0-9a-f]{40}\.jpg', fallback)
            urls = ([fallback[:-4] + '_full.jpg', fallback] if match else [fallback])
            images(urls, 32, 'Default', lambda: query('icons'))
        else:
            query('icons')

    def verified_choice(self, app_id, url):
        return (self.identity is not None and self.identity[0] == app_id
                and any(entry['url'] == url for entry in self.entries))
