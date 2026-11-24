"""Build the installable Gary Mode ZIP from its separate source directory."""
import io
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def build(destination=None):
    destination = Path(destination) if destination else ROOT / 'examples/plugins/fthr-gary-mode.zip'
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, 'w', zipfile.ZIP_DEFLATED) as archive:
        source = ROOT / 'plugins/gary_mode'
        for path in sorted(source.rglob('*')):
            if path.is_file() and path.suffix in ('.py', '.png'):
                archive.write(path, path.relative_to(source).as_posix())
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.write(ROOT / 'plugins/gary-mode-manifest.json', 'manifest.json')
        archive.write(ROOT / 'plugins/gary_mode/assets/gary.png', 'cover.png')
        archive.writestr('feature.zip', payload.getvalue())
    return destination


if __name__ == '__main__':
    print(build())
