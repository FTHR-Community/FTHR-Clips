"""Build the separately installable Send to Phone feature plugin."""
import io
from pathlib import Path
import zipfile

from build_border_free_capture_plugin import _write


ROOT = Path(__file__).resolve().parents[1]


def build(destination=None):
    source = ROOT / 'plugins/phone_transfer'
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, 'w') as archive:
        for name in ('__init__.py', 'bluetooth.py', 'dialog.py', 'phone_audio.py', 'usb.py', 'linux_usb.py', 'linux_bluetooth.py'):
            _write(archive, name, (source / name).read_bytes())
    package = Path(destination) if destination else (
        ROOT / 'plugin-packages/FTHR-Send-to-Phone.zip')
    package.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(package, 'w') as archive:
        _write(archive, 'manifest.json', (ROOT / 'plugins/send-to-phone-manifest.json').read_bytes())
        _write(archive, 'feature.zip', payload.getvalue())
    return package


if __name__ == '__main__':
    print(build())
