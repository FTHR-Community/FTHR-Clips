"""Build the optional Discord Rich Presence plugin without extra dependencies."""
import io
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def build(destination=None):
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, 'w', zipfile.ZIP_DEFLATED) as archive:
        source = ROOT / 'plugins/discord_presence'
        for path in sorted(source.glob('*.py')):
            archive.write(path, path.name)
    destinations = [Path(destination)] if destination else [
        ROOT / 'examples/plugins/fthr-discord-presence.zip',
        ROOT / 'plugin-packages/FTHR-Discord-Presence.fthrplugin',
    ]
    package = io.BytesIO()
    with zipfile.ZipFile(package, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.write(ROOT / 'plugins/discord-presence-manifest.json', 'manifest.json')
        archive.writestr('feature.zip', payload.getvalue())
    for destination in destinations:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(package.getvalue())
    return destinations[0]


if __name__ == '__main__':
    print(build())
