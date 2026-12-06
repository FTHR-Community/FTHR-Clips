"""Build the separately installable Startup Doctor without changing the app."""
import io
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def _write(archive, name, data):
    info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
    # Keep these source-only packages byte-identical across zlib implementations.
    info.create_system = 3
    info.compress_type = zipfile.ZIP_STORED
    info.external_attr = 0o100644 << 16
    archive.writestr(info, data)


def build(destination=None):
    source = ROOT / 'plugins/capture_startup_doctor'
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, 'w') as archive:
        for path in sorted(source.rglob('*.py')):
            _write(archive, path.relative_to(source).as_posix(), path.read_bytes())
    package = io.BytesIO()
    with zipfile.ZipFile(package, 'w') as archive:
        _write(archive, 'manifest.json',
               (ROOT / 'plugins/capture-startup-doctor-manifest.json').read_bytes())
        _write(archive, 'feature.zip', payload.getvalue())
    destinations = [Path(destination)] if destination else [
        ROOT / 'plugin-packages/FTHR-Capture-Startup-Doctor.fthrplugin',
        ROOT / 'examples/plugins/fthr-capture-startup-doctor.zip']
    for path in destinations:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(package.getvalue())
    return destinations[0]


if __name__ == '__main__':
    print(build())
