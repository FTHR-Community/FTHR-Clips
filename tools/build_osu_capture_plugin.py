"""Build deterministic, separately installable osu! Capture Compatibility packages."""
import io
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def _write(archive, name, data):
    info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
    # Store these small sources so different zlib builds emit the same ZIP.
    info.create_system = 3
    info.external_attr = 0o100644 << 16
    archive.writestr(info, data)


def build(destination=None):
    source = ROOT / 'plugins/osu_capture'
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, 'w') as archive:
        for path in sorted(source.rglob('*.py')):
            _write(archive, path.relative_to(source).as_posix(),
                   path.read_text(encoding='utf-8').encode('utf-8'))
    package = io.BytesIO()
    with zipfile.ZipFile(package, 'w') as archive:
        manifest = ROOT / 'plugins/osu-capture-manifest.json'
        _write(archive, 'manifest.json', manifest.read_text(encoding='utf-8').encode('utf-8'))
        _write(archive, 'feature.zip', payload.getvalue())
    destinations = [Path(destination)] if destination else [
        ROOT / 'plugin-packages/FTHR-osu-Capture.fthrplugin',
        ROOT / 'examples/plugins/fthr-osu-capture.zip']
    for path in destinations:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(package.getvalue())
    return destinations[0]


if __name__ == '__main__':
    print(build())
