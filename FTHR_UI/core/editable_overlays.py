"""Store clip-owned overlay sources and render their saved layout."""
from __future__ import annotations

from collections.abc import Mapping
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading

from core.camera_overlay import clamp_overlay_rect
from core.clip_mutations import rename_no_replace
from core.export_lifecycle import ExportJob, ExportState
from core.ffmpeg_tools import software_video_args
from core.hdr_color import sdr_command
from core.library_ownership import media_file_identity
from core.media_identity import file_identity
from core.media_metadata import probe_video_metadata
from core.media_process import run_media_process
from core.transactional_output import create_staged_output_path


OVERLAY_LAYOUT_SUFFIX = '.overlay-layout.json'
OVERLAY_PREVIEW_SUFFIX = '.overlay-preview.mp4'
CAMERA_SUFFIX = '.overlay-camera.mp4'
KEYBOARD_SUFFIX = '.overlay-keyboard.mkv'
_IMAGE_SUFFIX = re.compile(r'\.overlay-image-[1-9][0-9]{0,2}\.png')
_LAYOUT_LOCK = threading.RLock()
_MAX_LAYERS = 130
_MAX_LAYOUT_BYTES = 128 * 1024
_STACK_ORDER = {'image': 0, 'keyboard': 1, 'camera': 2}


def _layer_kind(suffix: str) -> str | None:
    if suffix == CAMERA_SUFFIX:
        return 'camera'
    if suffix == KEYBOARD_SUFFIX:
        return 'keyboard'
    if _IMAGE_SUFFIX.fullmatch(suffix):
        return 'image'
    return None


def overlay_asset_path(source, suffix: str) -> Path:
    if not isinstance(suffix, str) or (
            suffix not in (OVERLAY_LAYOUT_SUFFIX, OVERLAY_PREVIEW_SUFFIX)
            and _layer_kind(suffix) is None):
        raise ValueError('Invalid editable overlay suffix')
    source = Path(source)
    return source.with_name(source.name + suffix)


def _checked_rect(rect) -> dict[str, float]:
    if not isinstance(rect, Mapping) or any(
            type(rect.get(key)) not in (int, float) or not math.isfinite(rect[key])
            for key in ('x', 'y', 'w', 'h')):
        raise ValueError('Invalid editable overlay rectangle')
    return clamp_overlay_rect(dict(rect))


def _validate_layout(layout) -> dict:
    if not isinstance(layout, Mapping) or layout.get('version') != 1:
        raise ValueError('Unsupported editable overlay layout')
    width, height = layout.get('width'), layout.get('height')
    if any(type(size) is not int or not 2 <= size <= 16384 for size in (width, height)):
        raise ValueError('Invalid editable overlay canvas')
    layers = layout.get('layers')
    if not isinstance(layers, (list, tuple)) or not 1 <= len(layers) <= _MAX_LAYERS:
        raise ValueError('Invalid editable overlay layers')
    checked = []
    seen = set()
    for layer in layers:
        if not isinstance(layer, Mapping):
            raise ValueError('Invalid editable overlay layer')
        suffix = layer.get('suffix')
        kind = _layer_kind(suffix) if isinstance(suffix, str) else None
        fit = layer.get('fit', 'fit')
        opacity = layer.get('opacity', 100)
        offset = layer.get('offset_seconds', 0)
        if (kind is None or layer.get('kind', kind) != kind or suffix in seen
                or fit not in ('fit', 'fill', 'stretch')
                or type(opacity) not in (float, int) or not 0 <= opacity <= 100
                or type(offset) not in (float, int) or not -3600 <= offset <= 3600):
            raise ValueError('Invalid editable overlay layer')
        seen.add(suffix)
        checked.append({
            'suffix': suffix, 'kind': kind, 'rect': _checked_rect(layer.get('rect')),
            'fit': fit, 'opacity': opacity, 'offset_seconds': offset,
            **({'removed': True} if layer.get('removed') is True else {}),
            **({'still': True} if kind == 'camera' and layer.get('still') is True else {}),
        })
    return {
        'version': 1, 'width': width, 'height': height, 'layers': checked,
        'save_preview': layout.get('save_preview') is True,
    }


def load_editable_layout(source) -> dict | None:
    try:
        path = overlay_asset_path(source, OVERLAY_LAYOUT_SUFFIX)
        with path.open('rb') as file:
            payload = file.read(_MAX_LAYOUT_BYTES + 1)
        if len(payload) > _MAX_LAYOUT_BYTES:
            return None
        return _validate_layout(json.loads(payload))
    except (OSError, ValueError, OverflowError):
        # A missing or invalid layout leaves the base clip playable.
        return None


def save_editable_layout(source, layout) -> None:
    path = overlay_asset_path(source, OVERLAY_LAYOUT_SUFFIX)
    checked = _validate_layout(layout)
    with _LAYOUT_LOCK, tempfile.TemporaryDirectory(
            prefix='.fthr-overlay-', dir=path.parent) as folder:
        staged = Path(folder) / 'layout.json'
        staged.write_text(json.dumps(checked, indent=2) + '\n', encoding='utf-8')
        staged.replace(path)


def update_editable_positions(source, positions: Mapping[str, dict]) -> dict:
    """Merge touched rectangles into the latest saved layout."""
    with _LAYOUT_LOCK:
        layout = load_editable_layout(source)
        if layout is None:
            raise ValueError('Editable overlay layout is unavailable')
        if positions.keys() - {layer['suffix'] for layer in layout['layers']}:
            raise ValueError('An editable overlay layer is no longer available')
        for layer in layout['layers']:
            if layer['suffix'] in positions:
                layer['rect'] = _checked_rect(positions[layer['suffix']])
        save_editable_layout(source, layout)
        return layout


def set_editable_layer_removed(source, suffix, removed):
    with _LAYOUT_LOCK:
        layout = load_editable_layout(source)
        layer = next((item for item in (layout or {}).get('layers', ())
                      if item['suffix'] == suffix), None)
        if layer is None:
            raise ValueError('The editable overlay layer is no longer available')
        layer['removed'] = removed
        save_editable_layout(source, layout)
        return layout


class _CallableCancellation:
    def __init__(self, callback):
        self.is_set = callback


def _run_checked(command, cancelled, *, timeout_seconds):
    result = run_media_process(command, cancelled, timeout_seconds=timeout_seconds)
    if result is None:
        raise RuntimeError('Editable overlay processing was cancelled or timed out')
    if result[0]:
        lines = result[2].decode(errors='replace').strip().splitlines()
        raise RuntimeError(lines[-1] if lines else 'FFmpeg could not process editable overlays')


def overlay_filter(layout, *, base_index=0, first_layer_index=1):
    previous = f'{base_index}:v:0'
    filters = []
    for index, layer in enumerate(layout['layers'], first_layer_index):
        rect = layer['rect']
        width = max(2, round(rect['w'] * layout['width']))
        height = max(2, round(rect['h'] * layout['height']))
        x = round(rect['x'] * layout['width'])
        y = round(rect['y'] * layout['height'])
        scale = f'scale={width}:{height}'
        if layer['fit'] == 'fill':
            scale += (
                ':force_original_aspect_ratio=increase,'
                f'crop={width}:{height}')
        elif layer['fit'] == 'fit':
            color = 'black' if layer['kind'] == 'camera' else '0x00000000'
            scale += (
                ':force_original_aspect_ratio=decrease,'
                f'pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color={color}')
        filters.append(
            f'[{index}:v:0]setpts=PTS-STARTPTS+{layer["offset_seconds"]}/TB,'
            f'format=rgba,{scale},setsar=1,'
            f'colorchannelmixer=aa={layer["opacity"] / 100:.6f}[fthr_overlay_in{index}]')
        filters.append(
            f'[{previous}][fthr_overlay_in{index}]overlay={x}:{y}:format=auto:'
            f'eof_action=repeat:shortest=0[fthr_overlay_out{index}]')
        previous = f'fthr_overlay_out{index}'
    if not filters:
        return f'[{previous}]null[fthr_overlay_base]', '[fthr_overlay_base]'
    return ';'.join(filters), f'[{previous}]'


def _render(source, destination, ffmpeg, layout, assets, cancelled, *, lossless,
            render_until=None, on_progress=None, include_audio=True):
    graph, output_label = overlay_filter(layout)
    inputs = []
    for path in assets:
        if not path.is_file() or path.is_symlink():
            raise OSError(f'Editable overlay source is unavailable: {path.name}')
        inputs.extend(('-i', str(path.resolve())))
    encoding = (['-c:v', 'ffv1', '-level', '3', '-pix_fmt', 'yuv444p']
                if lossless else software_video_args(ffmpeg=ffmpeg))
    container = ([] if lossless else
                 ['-movflags', 'use_metadata_tags+faststart'])
    # MP4 software H.264 needs even dimensions. Preserve the original canvas
    # in Matroska and add at most a single edge pixel for flat MP4 delivery.
    if not lossless and (layout['width'] % 2 or layout['height'] % 2):
        graph += f';{output_label}pad=ceil(iw/2)*2:ceil(ih/2)*2[even]'
        output_label = '[even]'
    bounded_output = [] if render_until is None else ['-t', f'{render_until:.6f}']
    audio = ['-map', '0:a?', '-c:a', 'copy'] if include_audio else []
    output = create_staged_output_path(destination) if lossless else destination
    command = sdr_command(
        [str(ffmpeg), '-hide_banner', '-loglevel', 'error', '-y',
         '-i', str(source.resolve()), *inputs, '-filter_complex_threads', '1',
         '-filter_complex', graph, '-map', output_label, *audio,
         '-map_metadata', '0', '-map_chapters', '0',
         '-fps_mode', 'passthrough', '-enc_time_base', 'demux',
         *encoding, *container, *bounded_output, str(output.resolve())],
        str(source), cancelled)
    if lossless:
        kwargs = {'creationflags': subprocess.CREATE_NO_WINDOW} if sys.platform == 'win32' else {}
        result = ExportJob(
            command, output, destination, cancel_event=cancelled, overall_timeout=3600,
            inactivity_timeout=120, progress_callback=on_progress, popen_kwargs=kwargs).run()
        if result.state is ExportState.TIMED_OUT:
            raise RuntimeError('Editable overlay rendering timed out')
        if not result.succeeded:
            raise RuntimeError(result.failure_message())
    else:
        _run_checked(command, cancelled, timeout_seconds=3600)
    if not destination.is_file() or not destination.stat().st_size:
        raise OSError('Editable overlay render did not create a video')


def render_editable_clip(source, destination, ffmpeg, *, cancel=None,
                         layout=None, lossless=False, render_until=None,
                         on_progress=None, include_audio=True) -> Path:
    """Compose overlays through an optional end time; report rendered seconds for lossless exports."""
    source, destination = Path(source), Path(destination)
    if destination.resolve() == source.resolve():
        raise ValueError('Editable overlay render needs a separate output file')
    if lossless and destination.suffix.lower() != '.mkv':
        raise ValueError('Lossless editable overlay rendering requires Matroska')
    cancelled = (_CallableCancellation(cancel) if callable(cancel)
                 else (cancel or threading.Event()))
    layout = (_validate_layout(layout) if layout is not None
              else load_editable_layout(source))
    if layout is None:
        raise ValueError('Editable overlay layout is unavailable')
    all_assets = [overlay_asset_path(source, layer['suffix']) for layer in layout['layers']]
    layout['layers'] = [layer for layer in layout['layers'] if not layer.get('removed')]
    assets = [overlay_asset_path(source, layer['suffix']) for layer in layout['layers']]
    if any(destination.resolve() == path.resolve() for path in all_assets):
        raise ValueError('Editable overlay render needs a separate output file')
    with tempfile.TemporaryDirectory(
            prefix='.fthr-overlay-', dir=destination.parent) as folder:
        staged = Path(folder) / destination.name
        _render(source, staged, ffmpeg, layout, assets, cancelled, lossless=lossless,
                render_until=render_until, on_progress=on_progress, include_audio=include_audio)
        if cancelled.is_set():
            raise RuntimeError('Editable overlay rendering was cancelled')
        staged.replace(destination)
    return destination


class EditableOverlayCapture:
    """Stage independent sources and publish the layout once they are ready."""

    def __init__(self, source, folder):
        self.source = Path(source)
        self.folder = Path(folder)
        self.layers = []

    def stage(self, suffix, rect, *, fit='fit', opacity=100, offset_seconds=0, still=False):
        path = overlay_asset_path(self.source, suffix)
        self.layers.append({
            'suffix': suffix, 'kind': _layer_kind(suffix), 'rect': rect,
            'fit': fit, 'opacity': opacity, 'offset_seconds': offset_seconds,
            'still': still,
        })
        return self.folder / path.name

    def add_image(self, image, suffix, rect, *, fit, opacity, ffmpeg):
        staged = self.stage(suffix, rect, fit=fit, opacity=opacity)
        try:
            _run_checked(
                [str(ffmpeg), '-hide_banner', '-loglevel', 'error', '-y',
                 '-i', str(Path(image).resolve()), '-map', '0:v:0',
                 '-frames:v', '1', '-c:v', 'png', '-pix_fmt', 'rgba',
                 '-f', 'image2', '-update', '1', str(staged.resolve())],
                threading.Event(), timeout_seconds=30)
        except (OSError, RuntimeError):
            staged.unlink(missing_ok=True)
            raise

    def publish(self, ffmpeg, *, save_preview=False) -> str | None:
        pairs = [
            (layer, overlay_asset_path(self.source, layer['suffix']))
            for layer in sorted(self.layers, key=lambda item: _STACK_ORDER[item['kind']])
        ]
        pairs = [(layer, path) for layer, path in pairs
                 if (self.folder / path.name).is_file()
                 and (self.folder / path.name).stat().st_size]
        if not pairs:
            return None
        source_identity = file_identity(self.source)
        metadata = probe_video_metadata(self.source)
        if metadata is None or metadata.width is None or metadata.height is None:
            raise ValueError('Editable overlay capture could not read the clip dimensions')
        layout = _validate_layout({
            'version': 1, 'width': metadata.width, 'height': metadata.height,
            'layers': [layer for layer, _ in pairs],
        })
        outputs = [path for _, path in pairs]
        warning = None
        if save_preview:
            preview = overlay_asset_path(self.source, OVERLAY_PREVIEW_SUFFIX)
            try:
                _render(self.source, self.folder / preview.name, ffmpeg, layout,
                        [self.folder / path.name for path in outputs],
                        threading.Event(), lossless=False)
            except (OSError, RuntimeError, ValueError) as error:
                warning = f'Flattened overlay snapshot could not be saved: {error}'
            else:
                outputs.append(preview)
                layout['save_preview'] = True
        with _LAYOUT_LOCK:
            if file_identity(self.source) != source_identity:
                raise OSError('The clip changed while its overlay sources were being saved')
            manifest = overlay_asset_path(self.source, OVERLAY_LAYOUT_SUFFIX)
            if os.path.lexists(manifest) or any(os.path.lexists(path) for path in outputs):
                raise FileExistsError('Editable overlay files already exist for this clip')
            staged_manifest = self.folder / manifest.name
            staged_manifest.write_text(json.dumps(layout, indent=2) + '\n', encoding='utf-8')
            published = {}
            try:
                for path in (*outputs, manifest):
                    staged = self.folder / path.name
                    identity = media_file_identity(staged)
                    rename_no_replace(staged, path)
                    published[path] = identity
            except Exception:
                for path, identity in published.items():
                    if path.exists() and media_file_identity(path) == identity:
                        path.unlink()
                raise
        return warning
