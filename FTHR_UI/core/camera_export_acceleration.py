"""Conservative admission for full-length, opaque SDR camera GPU compositions."""

from dataclasses import dataclass
from fractions import Fraction
import json
import math

from core.editable_overlays import overlay_filter
from core.ffmpeg_tools import get_ffprobe_exe
from core.media_process import run_media_process


def _video_stream(path, cancel):
    result = run_media_process(
        [get_ffprobe_exe(), '-v', 'error', '-select_streams', 'v:0', '-show_entries',
         'stream=codec_name,pix_fmt,width,height,duration,nb_frames,start_time,field_order,avg_frame_rate,r_frame_rate,'
         'sample_aspect_ratio,color_range,color_space,color_transfer,color_primaries:stream_side_data',
         '-of', 'json', str(path)], cancel, timeout_seconds=5)
    if result is None or result[0]:
        return {}
    streams = json.loads(result[1]).get('streams', [])
    return streams[0] if streams else {}


def _sdr_input(stream):
    return (stream.get('pix_fmt') == 'yuv420p'
            and stream.get('color_transfer') in (None, 'bt709')
            and stream.get('color_primaries') in (None, 'bt709')
            and stream.get('color_space') in (None, 'bt709')
            and stream.get('color_range') in (None, 'tv')
            and stream.get('sample_aspect_ratio') in (None, '1:1')
            and stream.get('field_order') in (None, 'unknown', 'progressive')
            and not stream.get('side_data_list')
            and float(stream.get('start_time', -1)) == 0)


def _cfr_frame_count(path, stream, cancel):
    """Count presented samples on the frame grid, ignoring MP4 edit-list preroll."""
    rate = Fraction(stream.get('avg_frame_rate', '0'))
    count = int(stream.get('nb_frames', 0))
    if rate <= 0 or rate != Fraction(stream.get('r_frame_rate', '0')) or not 0 < count <= 216_000:
        return 0
    result = run_media_process(
        [get_ffprobe_exe(), '-v', 'error', '-select_streams', 'v:0', '-read_intervals',
         f'%+#{count + 1}', '-show_entries', 'packet=pts_time,flags', '-of', 'csv=p=0', str(path)],
        cancel, timeout_seconds=10)
    if result is None or result[0]:
        return 0
    fps = float(rate)
    expected = round(float(stream['duration']) * fps)
    if not 0 < expected <= count:
        return 0
    seen = bytearray(expected)
    for line in result[1].splitlines():
        fields = line.split(b',', 2)
        if not line or len(fields) < 2 or b'D' in fields[1]:
            continue
        position = float(fields[0]) * fps
        tick = round(position)
        if not 0 <= tick < expected or abs(position - tick) > .075 or seen[tick]:
            return 0
        seen[tick] = 1
    return expected if all(seen) else 0


@dataclass(frozen=True)
class CameraComposition:
    source: str
    camera: str
    camera_index: int
    width: int
    height: int
    camera_width: int
    camera_height: int
    box_width: int
    box_height: int
    x: int
    y: int
    duration: float
    camera_duration: float
    frame_count: int
    cpu_graph: str

    def with_graph(self, command, backend_graph):
        result = list(command)
        graph_index = result.index('-filter_complex') + 1
        result[graph_index] = backend_graph + result[graph_index][len(self.cpu_graph):]
        return result

    def verify_output(self, path, cancel):
        stream = _video_stream(path, cancel)
        if ((stream.get('width'), stream.get('height')) != (self.width, self.height)
                or stream.get('sample_aspect_ratio') not in (None, '1:1')
                or _cfr_frame_count(path, stream, cancel) != self.frame_count
                or abs(float(stream.get('duration', -1)) - self.duration) > .05):
            raise ValueError('GPU compositor changed the video geometry, duration or frame count')


def accelerated_camera_command(command, cancel, overlay, segments):
    """Return a hardware candidate plus its validation contract, or use the ordinary graph."""
    if '-c:v' not in command or '-filter_complex' not in command:
        return None
    encoder = command[command.index('-c:v') + 1]
    if encoder not in ('h264_nvenc', 'h264_qsv'):
        return None
    layers = overlay.layout['layers']
    if len(layers) != 1 or len(segments) != 1 or segments[0][0] != 0:
        return None
    layer = layers[0]
    if (layer['kind'] != 'camera' or layer['fit'] != 'fit'
            or layer['offset_seconds'] != 0 or layer['opacity'] != 100):
        return None
    end = segments[0][1]
    inputs = [command[i + 1] for i, arg in enumerate(command[:-1]) if arg == '-i']
    camera = str(overlay.assets[0][0].resolve())
    if not inputs or inputs[0] != overlay.source or inputs[-1] != camera:
        return None
    camera_index = len(inputs) - 1
    graph, label = overlay_filter(overlay.layout, first_layer_index=camera_index)
    graph += (f';{label}format=yuv444p,trim=start=0.000000:end={end:.6f},'
              'setpts=PTS-0.000000/TB[fthr_overlay_edit_0]')
    actual = command[command.index('-filter_complex') + 1]
    maps = [command[i + 1] for i, arg in enumerate(command[:-1]) if arg == '-map']
    if ('[fthr_overlay_edit_0]' not in maps
            or (actual != graph and not actual.startswith(graph + ';'))):
        return None
    try:
        main = _video_stream(overlay.source, cancel)
        cam = _video_stream(camera, cancel)
        width, height = overlay.layout['width'], overlay.layout['height']
        if (main.get('codec_name') != 'h264' or cam.get('codec_name') not in ('h264', 'mpeg4')
                or (main.get('width'), main.get('height')) != (width, height)
                or not _sdr_input(main) or not _sdr_input(cam)):
            return None
        duration = float(main['duration'])
        camera_duration = float(cam['duration'])
        frames = _cfr_frame_count(overlay.source, main, cancel)
        if (not math.isclose(end, duration, rel_tol=0, abs_tol=.001)
                or frames < 1 or not math.isfinite(camera_duration) or camera_duration <= 0):
            return None
        rect = layer['rect']
        spec = CameraComposition(
            overlay.source, camera, camera_index, width, height, cam['width'], cam['height'],
            max(2, round(width * rect['w'])), max(2, round(height * rect['h'])),
            round(width * rect['x']), round(height * rect['y']), duration, camera_duration,
            frames, graph)
    except (KeyError, OSError, RuntimeError, TypeError, ValueError, ArithmeticError):
        # The ordinary export command handles inputs the GPU compositor cannot prepare.
        return None
    if encoder == 'h264_nvenc':
        from core.cuda_overlay import build_cuda_overlay
        result = build_cuda_overlay(command, spec)
    else:
        from core.qsv_overlay import build_qsv_overlay
        result = build_qsv_overlay(command, spec)
    return (result, spec) if result is not None else None
