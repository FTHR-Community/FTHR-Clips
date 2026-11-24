"""Interface design documents and atomic per-user design storage."""
from copy import deepcopy
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from uuid import uuid4

MAX_BYTES = 128 * 1024 * 1024
MAX_NODES = 2100  # Original objects plus their text and icon layers.
GEOMETRY = ('x', 'y', 'width', 'height')
STYLE = ('radius', 'padding', 'margin', 'border', 'font_size')
COLOR_FIELDS = ('fill', 'text_color', 'border_color')
ACTIONS = {'label', 'settings', 'library', 'trash', 'record', 'capture', 'source', 'hotkeys'}
NATIVE = 'native'


def empty_document(mode=NATIVE):
    return {'version': 1, 'mode': mode, 'nodes': [],
            'settings_order': [], 'settings_sections': {}, 'groups': []}


def _identifier(value):
    if (not isinstance(value, str) or not value or len(value) > 180
            or any(not (char.isascii() and (char.isalnum() or char in ':._-'))
                   for char in value)):
        raise ValueError('A design contains an invalid element identifier.')
    return value


def design_name(value):
    if not isinstance(value, str):
        raise ValueError('Enter a design name.')
    value = value.strip()
    if not value or len(value) > 80 or not value.isprintable():
        raise ValueError('Enter a design name with 1 to 80 printable characters.')
    return value


def _integer(source, key, default, low, high):
    value = source.get(key, default)
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{key.title()} must be between {low} and {high}.')
    return value


def _flag(source, key):
    value = source.get(key, False)
    if type(value) is not bool:
        raise ValueError(f'{key.title()} must be true or false.')
    return value


def _order(values):
    if not isinstance(values, list) or len(values) > 400:
        raise ValueError('A settings order must be a list of up to 400 identifiers.')
    return list(dict.fromkeys(_identifier(value) for value in values))


def validate(document):
    if not isinstance(document, dict) or type(document.get('version')) is not int or document['version'] != 1:
        raise ValueError('This file is not a version 1 interface design.')
    mode = document.get('mode', NATIVE)
    if mode not in (NATIVE, 'blank'):
        raise ValueError('Choose a default or blank starting layout.')
    result = empty_document(mode)
    items = document.get('nodes', [])
    if not isinstance(items, list) or len(items) > MAX_NODES:
        raise ValueError(f'A design can contain up to {MAX_NODES} layers, including text and icons.')
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError('Each design element must be an object.')
        identifier = _identifier(item.get('id'))
        if identifier in seen:
            raise ValueError(f'Duplicate element identifier: {identifier}')
        seen.add(identifier)
        surface = _identifier(item.get('surface', 'main'))
        if surface not in {'main', 'clip-card', 'clip-editor', *{f'settings:{i}' for i in range(11)}}:
            raise ValueError('Unknown design surface.')
        label = item.get('label', 'Element')
        if not isinstance(label, str) or len(label) > 180 or any(not c.isprintable() for c in label):
            raise ValueError('Element names must use up to 180 printable characters.')
        node = {'id': identifier, 'surface': surface, 'label': label.strip() or 'Element',
                'hidden': _flag(item, 'hidden'), 'locked': _flag(item, 'locked')}
        if _flag(item, 'free'):
            node['free'] = True
        if 'parent' in item:
            node['parent'] = _identifier(item['parent'])
        if 'part' in item:
            if item['part'] not in ('text', 'icon'):
                raise ValueError('A content layer must be text or an icon.')
            node['part'] = item['part']
        for key in GEOMETRY:
            dimension = key in ('width', 'height')
            node[key] = _integer(item, key, 32 if dimension else 0,
                                 1 if dimension else -8192, 8192)
        for key in STYLE:
            node[key] = _integer(item, key, -1, -1, 128)
        for key in COLOR_FIELDS:
            value = item.get(key)
            if value is not None:
                if not isinstance(value, str) or re.fullmatch(r'#[0-9a-fA-F]{6}', value) is None:
                    raise ValueError('Use six-digit hexadecimal design colors.')
                node[key] = value.lower()
        if 'text' in item:
            text = item['text']
            if (not isinstance(text, str) or len(text) > 500
                    or any(not char.isprintable() and char != '\n' for char in text)):
                raise ValueError('Element text must use up to 500 printable characters.')
            node['text'] = text
        if 'icon' in item:
            from .assets import validate_image
            node['icon'] = validate_image(item['icon'], allow_empty=True)
        if 'icon_size' in item:
            node['icon_size'] = _integer(item, 'icon_size', 24, 8, 128)
        if 'background' in item:
            from .assets import validate_background
            node['background'] = validate_background(item['background'])
        action = item.get('action')
        if action is not None:
            if not isinstance(action, str) or action not in ACTIONS:
                raise ValueError('Unknown element action.')
            node['action'] = action
        if identifier.startswith('custom:') and action is None and 'part' not in node:
            raise ValueError('Custom elements require a supported action.')
        original = item.get('base')
        if original is not None:
            if not isinstance(original, dict):
                raise ValueError('Original bounds must be an object.')
            node['base'] = {key: _integer(original, key, node[key],
                                         1 if key in ('width', 'height') else -8192, 8192)
                            for key in GEOMETRY}
            node['base']['hidden'] = _flag(original, 'hidden')
        result['nodes'].append(node)
    indexed = {node['id']: node for node in result['nodes']}
    for node in result['nodes']:
        ancestors = {node['id']}
        parent = indexed.get(node.get('parent'))
        while parent is not None:
            if parent['id'] in ancestors or parent['surface'] != node['surface']:
                raise ValueError('Layer parents must stay on the same surface without cycles.')
            ancestors.add(parent['id'])
            parent = indexed.get(parent.get('parent'))
    parts = set()
    for node in result['nodes']:
        if 'part' not in node:
            continue
        parent = indexed.get(node.get('parent'))
        if parent is None or 'part' in parent or parent['surface'] != node['surface']:
            raise ValueError('A content layer needs an object parent on the same surface.')
        identity = (parent['id'], node['part'])
        if identity in parts:
            raise ValueError('An object can have only one text layer and one icon layer.')
        if 'action' in node:
            raise ValueError('Content layers use their parent object\'s action.')
        parts.add(identity)
    result['settings_order'] = _order(document.get('settings_order', []))
    sections = document.get('settings_sections', {})
    if not isinstance(sections, dict) or len(sections) > 11:
        raise ValueError('Settings sections must be organized by category.')
    result['settings_sections'] = {
        _identifier(surface): _order(order) for surface, order in sections.items()}
    groups = document.get('groups', [])
    if not isinstance(groups, list) or len(groups) > 350:
        raise ValueError('A design can contain up to 350 groups.')
    grouped, group_ids = set(), set()
    surfaces = {node['id']: node['surface'] for node in result['nodes']}
    for group in groups:
        if not isinstance(group, dict):
            raise ValueError('Groups must be objects.')
        identifier = _identifier(group.get('id'))
        if identifier in group_ids or identifier in seen:
            raise ValueError('Group identifiers must be unique.')
        group_ids.add(identifier)
        members = _order(group.get('members'))
        surface = group.get('surface')
        if not members or any(member not in seen or member in grouped
                              or surfaces[member] != surface for member in members):
            raise ValueError('Group members must be distinct elements on the same surface.')
        grouped.update(members)
        result['groups'].append({'id': identifier, 'name': design_name(group.get('name')),
                                 'surface': surface, 'members': members})
    if 'appearance' in document:
        from .appearance import validate_appearance
        result['appearance'] = validate_appearance(document['appearance'])
    return result


def read_design(path):
    with Path(path).open('rb') as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError('Design files must be 128 MB or smaller, including theme assets.')
    return json.loads(data.decode('utf-8'))


def write_design(path, value):
    path = Path(path)
    data = json.dumps(value, indent=2, ensure_ascii=False).encode('utf-8') + b'\n'
    if len(data) > MAX_BYTES:
        raise ValueError('Design files must be 128 MB or smaller, including theme assets.')
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=path.name, delete=False) as stream:
            pending = Path(stream.name)
            stream.write(data)
        pending.replace(path)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


class DesignStore:
    """User designs survive disabling the plugin. A null active ID uses stock UI."""

    def __init__(self, path):
        self.path = Path(path)
        self.designs = {}
        self.active = None
        self.error = ''
        if self.path.is_file():
            try:
                self._load()
            except (OSError, ValueError) as exc:
                self.error = str(exc)

    def _load(self):
        raw = read_design(self.path)
        if not isinstance(raw, dict) or raw.get('version') != 1:
            raise ValueError('Unrecognized saved interface library.')
        entries = raw.get('designs')
        if not isinstance(entries, dict) or len(entries) > 40:
            raise ValueError('Invalid saved interface library.')
        designs = {}
        for key, entry in entries.items():
            _identifier(key)
            if not isinstance(entry, dict):
                raise ValueError('Invalid saved design.')
            designs[key] = {'name': design_name(entry.get('name')),
                            'document': validate(entry.get('document'))}
        active = raw.get('active')
        self.active = active if isinstance(active, str) and active in designs else None
        self.designs = designs

    def _commit(self, designs, active):
        if self.error:
            raise ValueError(f'Resolve the saved design file at {self.path} before saving. {self.error}')
        write_design(self.path, {'version': 1, 'active': active, 'designs': designs})
        self.designs, self.active = designs, active

    def save(self, key, name, document, *, activate=True):
        designs = deepcopy(self.designs)
        if key is None and len(designs) >= 40:
            raise ValueError('Delete a saved design before creating another.')
        key = key or uuid4().hex
        designs[key] = {'name': design_name(name), 'document': validate(document)}
        self._commit(designs, key if activate else self.active)
        return key

    def reset(self):
        if self.active is not None:
            self._commit(self.designs, None)

    def delete(self, key):
        if key not in self.designs:
            return
        designs = deepcopy(self.designs)
        del designs[key]
        self._commit(designs, None if key == self.active else self.active)
