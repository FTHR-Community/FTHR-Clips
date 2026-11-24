"""Resolve shareable names and artwork from the accepted capture source."""
from collections.abc import Mapping
from functools import lru_cache
from itertools import islice
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import time
from unicodedata import category

from PySide6.QtGui import QImageReader



_STEAM_ICONS = 'https://shared.akamai.steamstatic.com/community_assets/images/apps'
_APP_MANIFEST = re.compile(r'appmanifest_([1-9][0-9]{0,9})\.acf', re.IGNORECASE)
_APP_ICON = re.compile(r'[0-9a-f]{40}\.jpg')
_ASSET_HASH = re.compile(r'[0-9a-f]{40}')
_STEAM_ART = 'https://shared.akamai.steamstatic.com/store_item_assets/steam/apps'
_ACF_FIELD = re.compile(r'"([^"\\]+)"\s+"((?:[^"\\]|\\.)*)"')
_MAX_METADATA_BYTES = 64 * 1024
_SCAN_LIMIT = 512
_CACHE_SECONDS = 300


def _manifest_fields(path):
    """Read the top-level fields in Steam's generated AppState file."""
    try:
        with path.open('rb') as manifest:
            data = manifest.read(_MAX_METADATA_BYTES + 1)
        if len(data) > _MAX_METADATA_BYTES:
            return {}
        header, opening, *lines = data.decode('utf-8-sig').splitlines()
    except (OSError, UnicodeError, ValueError):
        return {}
    if header.strip() != '"AppState"' or opening.strip() != '{':
        return {}
    fields = {}
    depth = 1
    for line in lines:
        line = line.strip()
        if line == '{':
            depth += 1
        elif line == '}':
            depth -= 1
            if depth == 0:
                return fields
        elif depth == 1 and (match := _ACF_FIELD.fullmatch(line)):
            key, value = match.groups()
            if key in fields:
                return {}
            fields[key] = re.sub(r'\\(["\\])', r'\1', value)
    return {}


def _steam_artwork(steamapps, app_id, launcher_path):
    # A secondary Steam library's manifest can point back to the main client.
    # Only the known Steam cache location is read, and its filename is validated
    # as a public content hash before constructing the CDN URL.
    launcher = PureWindowsPath(launcher_path)
    steam_root = steamapps.parent
    if (launcher.is_absolute() and len(launcher.drive) == 2
            and launcher.name.casefold() == 'steam.exe' and '..' not in launcher.parts):
        steam_root = Path(launcher.parent)
    cache = steam_root / 'appcache' / 'librarycache' / app_id
    try:
        entries = list(islice(cache.iterdir(), 128))
        # Steam's newer cache keeps publisher artwork under its CDN content
        # hash. Never use user-supplied grids or upload local image files.
        candidates = []
        for filename in ('logo.png', 'library_capsule.jpg', 'library_header.jpg',
                         'library_600x900.jpg', 'header.jpg'):
            for folder in [cache, *entries]:
                legacy = folder == cache
                if not legacy and (not _ASSET_HASH.fullmatch(folder.name) or not folder.is_dir()):
                    continue
                asset = folder / filename
                try:
                    if not asset.is_file() or asset.stat().st_size > 5 * 1024 * 1024:
                        continue
                    size = QImageReader(str(asset)).size()
                    # A large wordmark or portrait is not a suitable substitute
                    # for an icon. Rank only square assets, across all types.
                    if 256 <= size.width() == size.height() <= 4096:
                        candidates.append((size.width(), asset.stat().st_mtime_ns,
                                           '' if legacy else folder.name, filename))
                except OSError:
                    continue
        if candidates:
            _, _, content_hash, filename = max(candidates)
            prefix = f'{content_hash}/' if content_hash else ''
            return f'{_STEAM_ART}/{app_id}/{prefix}{filename}'
        icons = [file.name for file in entries
                 if _APP_ICON.fullmatch(file.name) and file.is_file()]
    except OSError:
        return None
    if len(icons) == 1:
        return f'{_STEAM_ICONS}/{app_id}/{icons[0]}'
    return None


@lru_cache(maxsize=16)
def _steam_record(steamapps, install_dir, _cache_bucket):
    match = None
    try:
        for manifest in islice(steamapps.glob('appmanifest_*.acf'), _SCAN_LIMIT):
            app_id = _APP_MANIFEST.fullmatch(manifest.name)
            if not app_id or int(app_id[1]) > 0xFFFFFFFF:
                continue
            fields = _manifest_fields(manifest)
            if (fields.get('appid') != app_id[1]
                    or fields.get('installdir', '').casefold() != install_dir):
                continue
            if match is not None:
                return None
            match = app_id[1], fields
    except OSError:
        return None
    if match is None:
        return None
    app_id, fields = match
    name = fields.get('name', '')
    if (not name or '\\' in name or ':/' in name or name.startswith('/')
            or any(category(char) in ('Cc', 'Cf', 'Cs') for char in name)):
        return None
    name = ' '.join(name.split())[:96].rstrip()
    if not name:
        return None
    return name, _steam_artwork(steamapps, app_id, fields.get('LauncherPath', '')), app_id


def _steam_game(steamapps, install_dir, cache_bucket):
    record = _steam_record(steamapps, install_dir, cache_bucket)
    return record[:2] if record else None


def _source_path(source):
    exe_path = getattr(source, 'exe_path', None)
    if not isinstance(exe_path, str):
        identity = getattr(source, 'live_identity', None)
        exe_path = identity.get('exe_path') if isinstance(identity, Mapping) else None
    if isinstance(exe_path, str) and exe_path.startswith('/') and not exe_path.startswith('//'):
        return PurePosixPath(exe_path)
    return PureWindowsPath(exe_path) if isinstance(exe_path, str) else PureWindowsPath()


def steam_app_id(source):
    if getattr(source, 'source_mode', None) != 'window':
        return None
    path = _source_path(source)
    parts = tuple(part.casefold() for part in path.parts)
    if path.is_absolute() and (isinstance(path, PurePosixPath) or len(path.drive) == 2) and '..' not in parts:
        for index in range(1, len(parts) - 3):
            if parts[index:index + 2] == ('steamapps', 'common'):
                record = _steam_record(Path(*path.parts[:index + 1]), parts[index + 2],
                                       int(time.monotonic()) // _CACHE_SECONDS)
                return record[2] if record else None
    return None


def public_capture_source(source):
    """Return only a generic source label or Steam manifest game details."""
    mode = getattr(source, 'source_mode', None)
    if mode == 'desktop':
        return 'Desktop capture', None
    if mode != 'window':
        return None, None
    path = _source_path(source)
    parts = tuple(part.casefold() for part in path.parts)
    if path.is_absolute() and (isinstance(path, PurePosixPath) or len(path.drive) == 2) and '..' not in parts:
        for index in range(1, len(parts) - 3):
            if parts[index:index + 2] == ('steamapps', 'common'):
                game = _steam_game(
                    Path(*path.parts[:index + 1]), parts[index + 2],
                    int(time.monotonic()) // _CACHE_SECONDS)
                if game is not None:
                    return game
                break
    return 'Window capture', None
