"""Install the bundled controller actions only when requested in settings."""
from base64 import b64decode
from hashlib import sha256
import json
import os
from pathlib import Path
from shutil import copyfile
from tempfile import NamedTemporaryFile, TemporaryDirectory


CONTROLLER_ID = 'com_fthr_clips'
LINUX_FILES = ('bridge.py', 'main.py', 'manifest.json', 'locales/en_US.json', 'LICENSE')
WINDOWS_PACKAGE = 'com.fthr.clips.streamDeckPlugin'
WINDOWS_SHA256 = '4179026abd7750505cd61cf2d124005c61c1f1c28e6a8ca7cf9ae38935e76a39'
ASSETS = Path(__file__).resolve().parent / 'controller'


def linux_asset_name(name):
    return name if name.endswith('.py') else f'{name}.txt'


def _streamcontroller_plugins(home):
    profile = home / '.var' / 'app' / 'com.core447.StreamController'
    data = profile / 'data'
    settings = profile / 'static' / 'settings.json'
    if settings.is_file():
        config = json.loads(settings.read_text(encoding='utf-8'))
        configured = config.get('data-path') if isinstance(config, dict) else None
        if configured:
            if not isinstance(configured, str) or not Path(configured).is_absolute():
                raise ValueError('Open StreamController and check its data folder setting.')
            data = Path(configured)
    if not data.is_dir():
        raise OSError('Install and open StreamController once, then try again.')
    return data / 'plugins'


def install_linux_controller(home=None, assets=ASSETS):
    """Register via the controller's local plugin directory. Keep existing mappings."""
    home = Path.home() if home is None else Path(home)
    plugins = _streamcontroller_plugins(home)
    destination = plugins / CONTROLLER_ID
    if destination.exists() or destination.is_symlink():
        try:
            manifest = json.loads((destination / 'manifest.json').read_text(encoding='utf-8'))
            if isinstance(manifest, dict) and manifest.get('id') == CONTROLLER_ID:
                return False
        except (ValueError, OSError):
            pass
        raise OSError('StreamController already has a different plugin at the FTHRClips location.')

    plugins.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=plugins, prefix='.fthr-controller-') as working:
        # Move the complete directory into place. A concurrent installation
        # creates a nonempty destination, and the rename leaves it in place.
        staged = Path(working) / CONTROLLER_ID
        for name in LINUX_FILES:
            target = staged / name
            target.parent.mkdir(parents=True, exist_ok=True)
            copyfile(assets / CONTROLLER_ID / linux_asset_name(name), target)
        staged.rename(destination)
    return True


def prepare_windows_controller(home=None, assets=ASSETS):
    """Recover the pinned catalog archive and hand it to the desktop file association."""
    encoded = (assets / f'{WINDOWS_PACKAGE}.txt').read_bytes()
    if len(encoded) > 200_000:
        raise ValueError('The bundled Elgato Stream Deck companion is invalid.')
    payload = b64decode(encoded, validate=True)
    if sha256(payload).hexdigest() != WINDOWS_SHA256:
        raise ValueError('The bundled Elgato Stream Deck companion is invalid.')

    home = Path.home() if home is None else Path(home)
    directory = home / '.fthr' / 'cache' / 'stream-deck'
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / WINDOWS_PACKAGE
    temporary = None
    try:
        with NamedTemporaryFile(dir=directory, delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(payload)
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return target
