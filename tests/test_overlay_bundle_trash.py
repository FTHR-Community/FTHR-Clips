"""Exercise export-bound Trash and restore on isolated libraries."""
from pathlib import Path

import pytest

from core.clip_file_operations import ClipFileOperations
from core.clip_files import is_library_media_path
from core.editable_overlays import save_editable_layout, update_editable_positions
from core.library_ownership import media_file_identity
from core.library_storage import build_inventory
from core.overlay_members import overlay_members, source_bundle_revision
from test_library_trash import _fresh, _seed
from test_original_export import _record
from core.original_export import export_originals


def _editable_library(directory, preview):
    library = _seed(directory)
    source = library['source']
    rect = dict(x=.1, y=.1, w=.3, h=.3)
    layers = []
    for suffix, kind in [('.overlay-camera.mp4', 'camera'), ('.overlay-image-1.png', 'image'),
                         ('.overlay-keyboard.mkv', 'keyboard')]:
        Path(str(source) + suffix).write_bytes(kind.encode())
        layers.append(dict(suffix=suffix, kind=kind, rect=rect))
    if preview:
        Path(str(source) + '.overlay-preview.mp4').write_bytes(b'capture-time composition')
    save_editable_layout(source, dict(version=1, width=1280, height=720,
                                      layers=layers, save_preview=preview))
    return library


def _receipt(library, directory):
    source = library['source']
    output = directory / 'published.mp4'
    output.write_bytes(b'published export fixture')
    return dict(sources=source_bundle_revision(source),
                output=dict(path=str(output), identity=media_file_identity(output)))


def _prepare(library, service, receipt):
    return service.prepare_trash(library['binding'].clip_id, admission=library['admission'],
                                 expected_identity=library['evidence'], export_receipt=receipt)


@pytest.mark.parametrize('preview', [False, True])
def test_trash_restore_edit_and_original_export_round_trip(tmp_path, preview):
    library = _editable_library(tmp_path, preview)
    source = library['source']
    receipt = _receipt(library, tmp_path)
    originals = {p[len(str(source)):]: Path(p).read_bytes() for p in overlay_members(source)}
    assert not any(is_library_media_path(p) for p in overlay_members(source))
    inventory = build_inventory(library['owned'],
                                metadata_snapshot=library['manager'].storage_bindings_snapshot())
    primary, = [item for item in inventory.files if item.category == 'active']
    assert primary.bundle_size == sum(i['size'] for i in receipt['sources'].values())
    service = ClipFileOperations(library['manager'])
    operation = _prepare(library, service, receipt)
    assert all(Path(p).exists() for p in receipt['sources'])
    assert service.execute(operation.op_id).succeeded
    item, = service.list_trash()
    assert {p.name for p in Path(item.stored_path).parent.iterdir()} == {
        Path(p).name for p in receipt['sources']}
    assert not any(Path(p).exists() for p in receipt['sources'])
    assert media_file_identity(receipt['output']['path']) == receipt['output']['identity']
    # A replacement at the original name must remain untouched.
    source.write_bytes(b'replacement')
    manager, service = _fresh(library)
    restore = service.prepare_restore(item.trash_id, admission=library['admission'])
    result = service.execute(restore.op_id)
    assert result.succeeded and not service.list_trash()
    restored = Path(result.new_path)
    assert restored != source and restored.read_bytes() == library['media_bytes']
    assert {p[len(str(restored)):]: Path(p).read_bytes() for p in overlay_members(restored)} == originals
    assert source.read_bytes() == b'replacement'
    changed = dict(x=.55, y=.55, w=.3, h=.3)
    layout = update_editable_positions(restored, {'.overlay-camera.mp4': changed})
    assert layout['layers'][0]['rect'] == changed
    rename = service.prepare_rename(item.clip_id, restored.with_name('renamed.mp4'),
                                    admission=library['admission'])
    renamed = service.execute(rename.op_id)
    assert renamed.succeeded
    path = Path(renamed.new_path)
    assert len(overlay_members(path)) == len(originals)
    result = export_originals([_record(path)], tmp_path, member_snapshot=manager.export_members_snapshot)
    assert not result.failures
    copies = list(Path(result.output).rglob(path.name))
    assert len(copies) == 1
    assert all(Path(str(copies[0]) + suffix).read_bytes() == Path(str(path) + suffix).read_bytes()
               for suffix in originals)


@pytest.mark.parametrize('change', ['layout', 'export', 'alias', 'interrupted'])
def test_changed_or_unverified_bundle_never_commits_trash(tmp_path, change):
    library = _editable_library(tmp_path, False)
    receipt = _receipt(library, tmp_path)
    source = library['source']
    output = Path(receipt['output']['path'])
    def checkpoint(phase, op):
        if phase == 'after_member_move' and op.state == 'APPLYING' and change == 'interrupted':
            output.unlink(missing_ok=True)
    service = ClipFileOperations(library['manager'], checkpoint=checkpoint)
    if change == 'layout':
        update_editable_positions(source, {'.overlay-camera.mp4': dict(x=.4, y=0, w=.5, h=.5)})
    if change == 'alias':
        receipt['output'] = dict(path=str(source), identity=media_file_identity(source))
    if change in ('alias', 'layout'):
        with pytest.raises(OSError):
            _prepare(library, service, receipt)
    else:
        plan = _prepare(library, service, receipt)
        if change == 'export':
            output.write_bytes(b'changed after verification')
        result = service.execute(plan.op_id)
        assert result.status == 'ROLLED_BACK'
    assert not service.list_trash()
    assert all(Path(p).is_file() for p in receipt['sources'])
