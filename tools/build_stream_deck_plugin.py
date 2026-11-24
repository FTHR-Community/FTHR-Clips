"""Build the separately installable FTHR Stream Deck bridge package."""
import io
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def _write(archive, name, data):
    info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o100644 << 16
    archive.writestr(info, data)


def build(destination=None):
    source = ROOT / 'plugins/stream_deck_bridge'
    if not (source / '__init__.py').is_file():
        raise FileNotFoundError('Stream Deck bridge source is missing')
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, 'w') as archive:
        for path in sorted(source.rglob('*.py')):
            _write(archive, path.relative_to(source).as_posix(), path.read_bytes())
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


if __name__ == '__main__':
    print(build())
