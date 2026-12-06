"""Build the separately installable FTHR Stream Deck bridge package."""
from base64 import b64encode
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import io
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'plugins/stream_deck_bridge'
INTEGRATION = ROOT / 'integrations/stream-deck'

# The installer depends only on the standard library. Load its archive contract
# without importing the Qt plugin entry point at build time.
_spec = spec_from_file_location('controller_install', SOURCE / 'controller_install.py')
installer = module_from_spec(_spec)
_spec.loader.exec_module(installer)


def _write(archive, name, data):
    info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o100644 << 16
    archive.writestr(info, data)


def build(destination=None):
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, 'w') as archive:
        for path in sorted(SOURCE.glob('*.py')):
            _write(archive, path.name, path.read_bytes())
        for name in installer.LINUX_FILES:
            asset = f'controller/{installer.CONTROLLER_ID}/{installer.linux_asset_name(name)}'
            _write(archive, asset, _controller_source(name).read_bytes())
        companion = (INTEGRATION / 'release' / installer.WINDOWS_PACKAGE).read_bytes()
        if sha256(companion).hexdigest() != installer.WINDOWS_SHA256:
            raise ValueError('Elgato Stream Deck companion differs from the reviewed catalog package.')
        _write(archive, f'controller/{installer.WINDOWS_PACKAGE}.txt', b64encode(companion))
    package = io.BytesIO()
    with zipfile.ZipFile(package, 'w') as archive:
        _write(archive, 'manifest.json',
               (ROOT / 'plugins/stream-deck-bridge-manifest.json').read_bytes())
        _write(archive, 'feature.zip', payload.getvalue())
    destinations = [Path(destination)] if destination else [
        ROOT / 'plugin-packages/FTHR-Stream-Deck.fthrplugin',
        ROOT / 'examples/plugins/fthr-stream-deck.zip']
    for path in destinations:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(package.getvalue())
    return destinations[0]


def _controller_source(name):
    if name == 'LICENSE':
        return ROOT / name
    return INTEGRATION / 'streamcontroller' / installer.CONTROLLER_ID / name


def build_linux_companion(destination=None):
    package = Path(destination) if destination else (
        ROOT / 'plugin-packages/FTHR-StreamController.zip')
    package.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(package, 'w') as archive:
        for name in installer.LINUX_FILES:
            _write(archive, f'{installer.CONTROLLER_ID}/{name}', _controller_source(name).read_bytes())
    return package


if __name__ == '__main__':
    print(build())
    print(build_linux_companion())
