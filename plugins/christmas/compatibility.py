"""Appearance installation using the original API-1 host's theme storage.

Like Interface Studio, retain a durable baseline before applying appearance.
No host modules, executables, validators or methods are modified.
"""
import base64
from copy import deepcopy
import hashlib
import json
from pathlib import Path


def unpack_assets(directory):
    """Decode inert binary resources transported in bounded UTF-8 chunks."""
    directory = Path(directory)
    index = directory / 'binary-assets.txt'
    if not index.exists():
        return  # Source checkout already contains the original assets.
    for name, info in json.loads(index.read_text(encoding='utf-8')).items():
        if Path(name).name != name or Path(name).suffix not in ('.ttf', '.wav'):
            raise ValueError('Invalid Christmas asset name')
        encoded = ''.join((directory / f'{name}.{i:03}.txt').read_text(encoding='ascii')
                          for i in range(info['chunks']))
        data = base64.b64decode(encoded, validate=True)
        if hashlib.sha256(data).hexdigest() != info['sha256']:
            raise ValueError(f'Christmas asset checksum mismatch: {name}')
        (directory / name).write_bytes(data)


class AppearanceState:
    def __init__(self, manager):
        self.manager = manager
        self.path = manager._theme_dir / 'christmas-baseline.json'
        self.baseline = deepcopy(manager._data)
        self.applied = None
        if self.path.exists():
            state = json.loads(self.path.read_text(encoding='utf-8'))
            self.baseline = state['baseline']
            self.applied = state.get('applied')

    def _journal(self, applied):
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps({'baseline': self.baseline, 'applied': applied}), encoding='utf-8')
        temporary.replace(self.path)

    def apply(self, appearance):
        manager = self.manager
        config = deepcopy(manager._data)
        for group in ('colors', 'fonts', 'capture_card'):
            config[group] = {**config.get(group, {}), **appearance[group]}
        # Restore original sound mappings before optional Christmas replacements.
        config['sounds'] = deepcopy(self.baseline.get('sounds', {}))
        for group, source_group, folder in (('sounds', 'sound_paths', 'sounds'),
                                             ('font_files', 'font_paths', 'fonts')):
            config.setdefault(group, {})
            for key, source in appearance[source_group].items():
                source = Path(source)
                data = source.read_bytes()
                name = 'christmas-' + hashlib.sha256(data).hexdigest()[:20] + source.suffix
                destination = manager._theme_dir / folder / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                if not destination.exists():
                    destination.write_bytes(data)
                config[group][key] = name
        previous = manager._data
        # Journal BEFORE committing, so recovery is possible after a crash.
        self._journal(config)
        manager._data = config
        if manager.save() is False:
            manager._data = previous
            raise OSError('Could not save Christmas appearance; original theme retained.')
        self.applied = config

    def restore(self):
        if self.applied is None:
            return
        manager = self.manager
        previous = manager._data
        restored = deepcopy(previous)
        # Restore only values still owned by us. Preserve subsequent user edits.
        for group in ('colors', 'fonts', 'capture_card', 'sounds', 'font_files'):
            current = restored.setdefault(group, {})
            for key, value in self.applied.get(group, {}).items():
                if current.get(key) == value:
                    if key in self.baseline.get(group, {}):
                        current[key] = self.baseline[group][key]
                    else:
                        current.pop(key, None)
        manager._data = restored
        if manager.save() is False:
            manager._data = previous
            raise OSError('Could not restore appearance; recovery baseline retained.')
        self.path.unlink(missing_ok=True)
        self.applied = None
