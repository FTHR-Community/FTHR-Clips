"""Build one installable ZIP per plugin, or verify the exact release files."""
import argparse
import hashlib
from importlib import import_module
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ROOT / 'examples' / 'plugins'
# Builder, download name, and stable installation ID.
FEATURES = (
    ('border_free_capture', 'border-free-capture', 'fthr.border-free-capture'),
    ('capture_startup_doctor', 'capture-startup-doctor', 'fthr.capture-startup-doctor'),
    ('christmas', 'christmas', 'fthr.christmas'),
    ('discord_presence', 'discord-presence', 'fthr.discord-presence'),
    ('gary', 'gary-mode', 'fthr.gary-mode'),
    ('osu_capture', 'osu-capture', 'fthr.osu-capture'),
    ('phone_transfer', 'send-to-phone', 'fthr.send-to-phone'),
    ('rnnoise', 'rnnoise', 'fthr.rnnoise'),
    ('stream_deck', 'stream-deck', 'fthr.stream-deck'),
)


def verify(directory):
    """Check IDs and exercise installs, disabled upgrades and removals in isolation."""
    sys.path.insert(0, str(ROOT / 'FTHR_UI'))
    from core.plugin_manager import PluginManager

    checksums = []
    with TemporaryDirectory() as installed:
        manager = PluginManager(installed)
        for _, slug, plugin_id in FEATURES:
            path = directory / f'fthr-{slug}.zip'
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            installed_plugin = manager.install(path)
            if installed_plugin['id'] != plugin_id or not installed_plugin['enabled']:
                raise ValueError(f'{path.name} did not install as {plugin_id}.')
            manager.set_enabled(plugin_id, False)
            if manager.install(path)['enabled']:
                raise ValueError(f'Updating {plugin_id} re-enabled a disabled plugin.')
            manager.set_enabled(plugin_id, True)
            manager.uninstall(plugin_id)
            if manager.list_plugins():
                raise ValueError(f'{plugin_id} was left installed.')
            checksums.append(f'{digest}  {path.name}\n')
    return ''.join(checksums)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=PACKAGES)
    parser.add_argument('--verify', action='store_true', help='verify existing ZIPs and SHA256SUMS.txt')
    args = parser.parse_args()
    if args.verify:
        expected = (args.output / 'SHA256SUMS.txt').read_text(encoding='ascii')
        if verify(args.output) != expected:
            raise ValueError('Release ZIP checksums differ from SHA256SUMS.txt.')
    else:
        args.output.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=args.output) as staging:
            stage = Path(staging)
            for builder, slug, _ in FEATURES:
                path = stage / f'fthr-{slug}.zip'
                import_module(f'build_{builder}_plugin').build(path)
            checksums = verify(stage)
            (stage / 'SHA256SUMS.txt').write_bytes(checksums.encode('ascii'))
            for _, slug, _ in FEATURES:
                path = stage / f'fthr-{slug}.zip'
                path.replace(args.output / path.name)
            (stage / 'SHA256SUMS.txt').replace(args.output / 'SHA256SUMS.txt')
    print(f'Verified {len(FEATURES)} plugin ZIPs in {args.output}')


if __name__ == '__main__':
    main()
