"""Package Christmas Lodge with its offline assets and license notices."""
import io
import base64
import hashlib
import json
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def build(destination=None):
    destination = Path(destination) if destination else ROOT / 'examples/plugins/fthr-christmas.zip'
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, 'w', zipfile.ZIP_DEFLATED) as archive:
        source = ROOT / 'plugins/christmas'
        binary_index = {}
        for path in sorted(source.rglob('*')):
            if path.name in ('sleigh-bells.wav', 'fireplace.wav'):
                continue  # Superseded by the user's own Jolly recordings.
            if path.is_file() and path.suffix in ('.ttf', '.wav'):
                data = path.read_bytes()
                encoded = base64.b64encode(data).decode('ascii')
                chunks = [encoded[i:i + 200000] for i in range(0, len(encoded), 200000)]
                binary_index[path.name] = {'chunks': len(chunks), 'sha256': hashlib.sha256(data).hexdigest()}
                for index, chunk in enumerate(chunks):
                    archive.writestr(f'assets/{path.name}.{index:03}.txt', chunk)
            elif path.is_file() and path.suffix in ('.py', '.txt', '.png'):
                archive.write(path, path.relative_to(source).as_posix())
        archive.writestr('assets/binary-assets.txt', json.dumps(binary_index))
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.write(ROOT / 'plugins/christmas-manifest.json', 'manifest.json')
        archive.writestr('feature.zip', payload.getvalue())
    # SVG source travels separately: the host only needs raster assets, while
    # the user can import these named vector groups directly into Figma.
    with zipfile.ZipFile(destination.with_name('christmas-editable-artwork.zip'), 'w', zipfile.ZIP_DEFLATED) as archive:
        for path in sorted((ROOT / 'plugins/christmas/assets/svg').glob('*.svg')):
            archive.write(path, path.name)
    return destination


if __name__ == '__main__':
    print(build())
