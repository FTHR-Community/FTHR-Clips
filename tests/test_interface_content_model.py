"""Content layers remain portable and cannot target unrelated objects."""
from copy import deepcopy

import pytest

from plugins.interface_editor.model import STYLE, empty_document, validate


def _document():
    document = empty_document()
    owner = dict(id='custom:settings', surface='main', label='Settings',
                 x=10, y=20, width=100, height=80, hidden=False, locked=False,
                 action='settings', **{key: -1 for key in STYLE})
    text = dict(owner, id='custom:settings.content.text', label='Text',
                parent=owner['id'], part='text', text='Preferences', x=20, y=65,
                width=80, height=24)
    text.pop('action')
    document['nodes'] = [owner, text]
    return document


def test_content_layers_roundtrip_with_independent_geometry_and_visibility():
    document = _document()
    part = document['nodes'][1]
    part.update(font_size=22, hidden=True, x=37)
    assert validate(document) == document


@pytest.mark.parametrize('change', ['missing', 'surface', 'nested', 'duplicate', 'action', 'kind', 'cycle'])
def test_invalid_content_layer_ownership_is_rejected(change):
    document = _document()
    part = document['nodes'][1]
    if change == 'missing':
        part.pop('parent')
    elif change == 'surface':
        part['surface'] = 'clip-editor'
    elif change == 'nested':
        part['parent'] = part['id']
    elif change == 'duplicate':
        document['nodes'].append(dict(deepcopy(part), id='second-text'))
    elif change == 'action':
        part['action'] = 'trash'
    elif change == 'cycle':
        document['nodes'][0]['parent'] = part['id']
    else:
        part['part'] = 'unknown'
    with pytest.raises(ValueError):
        validate(document)


def test_legacy_control_content_stays_valid_without_child_layers():
    document = _document()
    document['nodes'] = [dict(document['nodes'][0], text='Legacy caption', icon_size=64)]
    assert validate(document) == document
