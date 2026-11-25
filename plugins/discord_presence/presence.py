"""Build a Discord activity from the app's locally observed state."""

from collections.abc import Mapping
from unicodedata import category

from core.capture_health import CaptureHealthFlag

from .capture_source import public_capture_source, steam_app_id


DOWNLOAD_URL = 'https://fthrclips.com/downloads'
DEFAULT_OPTIONS = {
    'show_activity': True,
    'show_capture': True,
    'show_capture_source': False,
    'show_resolution': True,
    'show_fps': True,
    'show_quality': True,
    'show_timer': True,
    'show_logo': True,
    'show_button': True,
    'custom_text': '',
    'custom_status_enabled': False,
    'artwork_api_key': '',
    'artwork_choices': {},
}

_RESOLUTIONS = {
    (0, 0): 'Source',
    (854, 480): '480p',
    (1280, 720): '720p',
    (1920, 1080): '1080p',
    (2560, 1440): '1440p',
}
_CODECS = {'h264': 'H.264', 'hevc': 'HEVC', 'av1': 'AV1'}
_BLOCKED_CAPTURE = (CaptureHealthFlag.PAUSED | CaptureHealthFlag.RECOVERING
                    | CaptureHealthFlag.BACKEND_FAILED
                    | CaptureHealthFlag.RECONFIGURE_REQUIRED)


def normalize_options(options):
    """Use safe defaults for missing settings and discard malformed values."""
    options = options if isinstance(options, Mapping) else {}
    result = DEFAULT_OPTIONS.copy()
    for key, default in DEFAULT_OPTIONS.items():
        value = options.get(key, default)
        if isinstance(default, bool) and isinstance(value, bool):
            result[key] = value
    custom = options.get('custom_text')
    if isinstance(custom, str):
        custom = ' '.join(custom.split())
        result['custom_text'] = ''.join(
            char for char in custom if category(char) not in ('Cc', 'Cs'))[:128].rstrip()
    if 'custom_status_enabled' not in options:
        result['custom_status_enabled'] = bool(result['custom_text'])
    key = options.get('artwork_api_key', '')
    if isinstance(key, str) and len(key.strip()) <= 128 and key.strip().isascii():
        key = key.strip()
        if not any(char.isspace() or category(char).startswith('C') for char in key):
            result['artwork_api_key'] = key
    result['artwork_choices'] = {}
    choices = options.get('artwork_choices', {})
    if isinstance(choices, Mapping):
        for app_id, choice in list(choices.items())[:256]:
            if (isinstance(app_id, str) and app_id.isascii() and app_id.isdigit()
                    and 0 < len(app_id) <= 10 and isinstance(choice, Mapping)
                    and isinstance(choice.get('url'), str) and len(choice['url']) <= 2048
                    and type(choice.get('page')) is int and 0 <= choice['page'] <= 100):
                # This is a preference only. It cannot be used until the URL
                # is found again in this game's fetched and verified choices.
                result['artwork_choices'][app_id] = {'url': choice['url'], 'page': choice['page']}
    return result


def _editor_visible(window):
    viewer = getattr(window, '_active_clip_viewer', None)
    if viewer is None or getattr(window, '_active_editor_session', None) is None:
        return False
    try:
        return (not getattr(viewer, '_closing', False) and viewer.isVisible()
                and not viewer.isMinimized())
    except (AttributeError, RuntimeError):
        # A hidden or deleted Qt window may still be referenced during cleanup.
        return False


def _read(target, method, default=None):
    try:
        reader = getattr(target, method, None)
        return reader() if callable(reader) else default
    except (OSError, RuntimeError):
        return default


def _capture_state(window, allow_paused=False):
    """Use acknowledged native activity and the matching accepted profile."""
    if (getattr(window, '_shutdown_requested', False)
            or getattr(window, '_shutdown_complete', False)):
        return False, False, None, None
    bridge = getattr(window, 'bridge', None)
    status = _read(bridge, 'get_status')
    if not isinstance(status, Mapping) or status.get('connected') is not True:
        return False, False, None, None
    process = getattr(window, 'engine_process', None)
    if process is not None and _read(process, 'poll', -1) is not None:
        return False, False, None, None
    recording = status.get('is_recording') is True
    manual = getattr(window, '_manual_record_session', None) if recording else None
    session = manual or getattr(window, '_accepted_capture_session', None)
    generation = status.get('capture_generation')
    process_generation = getattr(session, 'process_generation', None)
    session_current = (
        type(generation) is int and generation > 0
        and generation == getattr(session, 'native_capture_generation', None)
        and process_generation == getattr(window, '_engine_process_generation', process_generation)
    )
    request = getattr(session, 'request', None) if session_current else None
    flags = status.get('capture_health_flags')
    blocked = _BLOCKED_CAPTURE & ~CaptureHealthFlag.PAUSED if allow_paused else _BLOCKED_CAPTURE
    healthy = (type(flags) is int
               and bool(flags & CaptureHealthFlag.ACTIVE) and not flags & blocked)
    purpose = getattr(request, 'purpose', None)
    replay = purpose == 'clips' and healthy
    config = getattr(request, 'capture_config', None) if recording or replay else None
    current_source = healthy and process is not None and type(process_generation) is int and (
        (recording and manual is not None and purpose == 'recording')
        or (not recording and replay))
    return recording, replay, config, request if current_source else None


def _capture_source(window, request):
    source = getattr(request, 'source', None)
    if getattr(source, 'source_mode', None) == 'window':
        is_live = getattr(window, '_prepared_source_is_live', None)
        if not callable(is_live):
            return None, None
        try:
            if not is_live(request):
                return None, None
        except (OSError, RuntimeError, TypeError, ValueError):
            return None, None
    accepted_name = getattr(window, '_accepted_source_name', None)
    name = accepted_name(request, public=True) if source is not None and callable(accepted_name) else None
    if name in ('Portal screen', 'Portal window'):
        return name, None
    label, artwork = public_capture_source(source)
    if name and label in ('Desktop capture', 'Window capture'):
        label = name
    return label, artwork


def _integer(value, low, high):
    return type(value) is int and low <= value <= high


def _bitrate(value):
    return f'{value / 1000:g} Mbps' if _integer(value, 500, 200_000) else ''


def _codec_label(value):
    if isinstance(value, str):
        # The bridge may return backend-qualified names such as h264_nvenc.
        name = value.lower().replace('.', '').replace('-', '_')
        tokens = name.replace('(', ' ').replace(')', ' ').replace('_', ' ').split()
        for token in tokens:
            if token in _CODECS:
                return _CODECS[token]
            if token in ('openh264', 'libopenh264'):
                return _CODECS['h264']
    return ''


def _capture_parts(window, settings, options, recording, config):
    read = getattr(settings, 'get', None)
    prefix = 'recording_' if recording else ''
    resolution = fps = bitrate = codec = ''
    active = config is not None
    if active:
        dims = (getattr(config, 'width', None), getattr(config, 'height', None))
        if all(_integer(value, 0, 16384) for value in dims):
            resolution = _RESOLUTIONS.get(dims, f'{dims[0]}×{dims[1]}')
        fps = getattr(config, 'fps', None)
        if options['show_quality']:
            bitrate = _bitrate(getattr(config, 'bitrate_kbps', None))
            codec = _codec_label(_read(getattr(window, 'bridge', None), 'get_active_codec'))
    elif callable(read):
        saved_res = read(prefix + 'resolution', None)
        if isinstance(saved_res, str) and saved_res.lower() in {
                'source', '480p', '720p', '1080p', '1440p'}:
            resolution = 'Source' if saved_res.lower() == 'source' else saved_res.lower()
        fps = read(prefix + 'framerate', None)
        if options['show_quality']:
            level = read(prefix + 'bitrate_level', None)
            if level in ('low', 'medium', 'high'):
                bitrate = f'{level.capitalize()} bitrate'
            elif level == 'custom':
                bitrate = _bitrate(read(prefix + 'custom_bitrate_kbps', None))
            pref = read('codec_pref', None)
            codec = _CODECS.get(pref, '') if isinstance(pref, str) else ''
    parts = []
    if options['show_resolution'] and resolution:
        parts.append(resolution)
    if options['show_fps'] and _integer(fps, 15, 240):
        parts.append(f'{fps} FPS')
    if options['show_quality']:
        parts.extend(part for part in (bitrate, codec) if part)
    if not parts:
        return ''
    summary = ' · '.join(parts)
    return summary if active else f'Clipping at: {summary}'


def build_activity(window, settings, options, started, artwork_resolver=None, preview=False):
    """Snapshot the enabled presence fields for the current host state."""
    options = normalize_options(options)
    details = 'Using FTHRClips'
    override = options['custom_status_enabled']
    custom = options['custom_text'] if override else ''
    show_activity = options['show_activity'] and not override
    show_source = options['show_capture_source']
    editor = (show_activity or show_source) and _editor_visible(window)
    want_capture = options['show_capture'] and any(
        options[key] for key in ('show_resolution', 'show_fps', 'show_quality'))
    recording, replay, config, request = (
        _capture_state(window, allow_paused=preview)
        if want_capture or ((show_activity or show_source) and not editor)
        else (False, False, None, None))
    source, artwork = (
        _capture_source(window, request) if show_source and not editor else (None, None))
    if artwork_resolver is not None and source not in (None, 'Window capture', 'Desktop capture'):
        app_id = steam_app_id(getattr(request, 'source', None))
        if app_id:
            artwork = artwork_resolver.resolve(app_id, artwork, options['artwork_api_key'])
    if custom:
        details = custom
    elif show_activity:
        if editor:
            details = 'Editing'
        elif recording:
            details = 'Recording'
        elif replay:
            details = 'Clipping'
        if preview and source:
            status = _read(getattr(window, 'bridge', None), 'get_status', {})
            flags = status.get('capture_health_flags', 0) if isinstance(status, Mapping) else 0
            if type(flags) is int and flags & CaptureHealthFlag.PAUSED:
                details = 'Capture paused'
    if source and not custom:
        details = f'{details} · {source}' if show_activity else source
    activity = {'details': details}
    capture = _capture_parts(window, settings, options, recording, config) if want_capture else ''
    state = ' · '.join(part for part in (source if custom else None, capture) if part)
    if state:
        activity['state'] = state[:128].rstrip(' ·')
    if options['show_timer'] and type(started) is int and started > 0:
        activity['timestamps'] = {'start': started}
    if artwork:
        activity['assets'] = {'large_image': artwork, 'large_text': source}
        if options['show_logo']:
            activity['assets'].update(small_image='fthr_logo', small_text='FTHRClips')
    elif options['show_logo']:
        activity['assets'] = {'large_image': 'fthr_logo', 'large_text': 'FTHRClips'}
    if options['show_button']:
        activity['buttons'] = [{'label': 'Get FTHRClips', 'url': DOWNLOAD_URL}]
    return activity
