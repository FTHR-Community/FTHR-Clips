"""Freeze an editable overlay composition for a queued editor export."""

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
import re
import sys
import tempfile

from core.editable_overlays import (
    OVERLAY_LAYOUT_SUFFIX, load_editable_layout, overlay_asset_path, overlay_filter,
    render_editable_clip,
)
from core.hdr_color import inspect_hdr
from core.library_ownership import media_file_identity


OVERLAY_VIDEO_INPUT = 'fthr_overlay_composition_input'


def _inline_overlay_command(command, source, layout, assets, segments):
    """Replace the editor's prepared video input with its live overlay graph."""
    command = list(command)
    if command.count(OVERLAY_VIDEO_INPUT) != 1 or '-vf' in command:
        return None
    placeholder = command.index(OVERLAY_VIDEO_INPUT)
    if command[placeholder - 1] != '-i' or command[command.index('-i') + 1] != source:
        return None

    index = command[:placeholder - 1].count('-i')
    replace_from = placeholder - 1
    single_segment = len(segments) == 1
    if single_segment != (command[placeholder - 3] == '-ss'):
        return None
    start, end = segments[0]
    if single_segment:
        if command[placeholder - 3:placeholder - 1] != ['-ss', str(max(0., float(start)))]:
            return None
        replace_from -= 2

    # A nonzero audio seek must keep its input-local semantics. Decode the
    # clean video from time zero as a separate input so overlays retain their
    # original timestamps, including assets which end before the edit starts.
    base_index = index if single_segment and start > 0 else 0
    new_inputs = ['-i', source] if base_index else []
    first_layer_index = index + bool(base_index)
    for path in assets:
        new_inputs.extend(('-i', str(path.resolve())))
    command[replace_from:placeholder + 1] = new_inputs

    graph_index = command.index('-filter_complex') + 1 if '-filter_complex' in command else None
    graph = command[graph_index] if graph_index is not None else ''
    video_reference = re.compile(rf'\[{index}:v(?::0)?\]')
    maps = [i + 1 for i, flag in enumerate(command[:-1])
            if flag == '-map' and command[i + 1] == f'{index}:v:0']
    consumers = len(video_reference.findall(graph)) + len(maps)
    if not consumers:
        return None
    overlay, video = overlay_filter(layout, base_index=base_index,
                                    first_layer_index=first_layer_index)
    # Match the pixel format of the pre-rendered composition. Keep the
    # fractional video offset relative to the input-local audio seek.
    chain = f'{video}format=yuv444p'
    if single_segment:
        chain += f',trim=start={start:.6f}:end={end:.6f},setpts=PTS-{start:.6f}/TB'
    if consumers > 1:
        chain += f',split={consumers}'
    labels = [f'[fthr_overlay_edit_{i}]' for i in range(consumers)]
    next_label = iter(labels)
    for position in maps:
        command[position] = next(next_label)
    graph = video_reference.sub(lambda _match: next(next_label), graph)
    merged_graph = ';'.join(part for part in (overlay, chain + ''.join(labels), graph) if part)
    if graph_index is None:
        output_options = command.index('-map')
        command[output_options:output_options] = ['-filter_complex', merged_graph]
    else:
        command[graph_index] = merged_graph
    if sys.platform == 'win32' and sum(len(arg) + 3 for arg in command) > 28_000:
        return None
    return tuple(command)


@dataclass(frozen=True)
class EditorOverlayExport:
    source: str
    layout: dict
    source_identity: dict
    assets: tuple[tuple[Path, dict], ...]

    @property
    def read_paths(self):
        return (overlay_asset_path(self.source, OVERLAY_LAYOUT_SUFFIX),
                *(path for path, _ in self.assets))

    def check_sources(self):
        if media_file_identity(self.source) != self.source_identity or any(
                media_file_identity(path) != identity for path, identity in self.assets):
            raise OSError('Editable overlay media changed while the export was queued')

    @contextmanager
    def prepare(self, command, cancel, *, segments=(), on_render=None, on_progress=None):
        self.check_sources()
        if segments:
            inspected, hdr = inspect_hdr(self.source, cancel)
            if inspected and hdr is None:
                inline = _inline_overlay_command(command, self.source, self.layout,
                                                 (path for path, _ in self.assets), segments)
                if inline is not None:
                    yield inline, self.source
                    return
        if on_render is not None and not cancel.is_set():
            on_render()
        render_until = max((end for _, end in segments), default=None)
        with tempfile.TemporaryDirectory(
                prefix='.fthr-overlay-export-', dir=Path(command[-1]).parent) as directory:
            composition = Path(directory) / 'composition.mkv'
            # Audio still comes from the editor's original inputs. Copying
            # priming packets into Matroska can shift the video cut timestamps.
            render_editable_clip(self.source, composition, command[0], layout=self.layout,
                                 cancel=cancel, lossless=True, render_until=render_until,
                                 on_progress=on_progress, include_audio=False)
            self.check_sources()
            prepared = tuple(str(composition) if value == OVERLAY_VIDEO_INPUT else value
                             for value in command)
            yield prepared, str(composition)


def capture_editor_overlay_export(source):
    path = overlay_asset_path(source, OVERLAY_LAYOUT_SUFFIX)
    if not path.exists() and not path.is_symlink():
        return None
    layout_identity = media_file_identity(path)
    layout = load_editable_layout(source)
    if layout is None:
        raise ValueError('The editable overlay layout is unreadable')
    layout['layers'] = [layer for layer in layout['layers'] if not layer.get('removed')]
    assets = []
    for layer in layout['layers']:
        asset = overlay_asset_path(source, layer['suffix'])
        assets.append((asset, media_file_identity(asset)))
    if media_file_identity(path) != layout_identity:
        raise OSError('The editable overlay layout changed while preparing the export')
    if not assets:
        return None
    return EditorOverlayExport(str(source), layout, media_file_identity(source), tuple(assets))
