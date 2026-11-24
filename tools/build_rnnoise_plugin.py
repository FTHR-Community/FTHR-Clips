"""Build deterministic RNNoise packages offline from the verified vendored model."""
import hashlib
import io
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]
MODEL_SHA256 = '6b8943dc4a9b6b24425873992a44f29c0577503276456af46a8854774faeb294'


def _write(archive, name, data):
    info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o100644 << 16
    archive.writestr(info, data)


def build(destination=None):
    source = ROOT / 'plugins/rnnoise'
    if hashlib.sha256((source / 'assets/std.rnnn').read_bytes()).hexdigest() != MODEL_SHA256:
        raise ValueError('RNNoise model SHA-256 mismatch')
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, 'w') as archive:
        for path in sorted(source.rglob('*')):
            if path.is_file() and path.suffix in ('.py', '.rnnn', '.txt'):
                _write(archive, path.relative_to(source).as_posix(), path.read_bytes())
    package = io.BytesIO()
    with zipfile.ZipFile(package, 'w') as archive:
        _write(archive, 'manifest.json', (ROOT / 'plugins/rnnoise-manifest.json').read_bytes())
        _write(archive, 'feature.zip', payload.getvalue())
    destinations = [Path(destination)] if destination else [
        ROOT / 'plugin-packages/FTHR-RNNoise.fthrplugin',
        ROOT / 'examples/plugins/fthr-rnnoise.zip']
    for path in destinations:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(package.getvalue())
    return destinations[0]


if __name__ == '__main__':
    print(build())
