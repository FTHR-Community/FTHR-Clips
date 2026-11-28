"""Editor/share encoding policy. Hardware is verified with the actual options."""
from __future__ import annotations

import os
import re
import subprocess
import threading
from itertools import pairwise

from core.ffmpeg_tools import (
    _NO_WINDOW, _sdr_color_args, _seekable_video_args, software_video_args,
    size_constrained_video_args,
)

QUALITY_OPTIONS = (('Very fast', 'fast'), ('High quality', 'quality'),
                   ('Lossless · MKV', 'lossless'))
VIDEO_PLACEHOLDER = ['-c:v', 'fthr_export_encoder']
# NVENC can reject 128x128 even when the same settings work for real clips.
_HARDWARE_PROBE_SOURCE = 'color=s=320x240:r=30'
_HARDWARE_VIDEO_ENCODERS = {
    'h264_nvenc', 'h264_amf', 'h264_qsv', 'hevc_nvenc', 'hevc_qsv', 'hevc_amf',
}
_CPU_HEAVY_PICTURE_EFFECT = re.compile(r'(?:^|[,;\]])\s*(?:curves|unsharp)=')
_working = {}
_probe_lock = threading.Lock()


def hdr_safe_template(template):
    """Only preserve HDR through filters reviewed to retain colour and depth."""
    safe = {'crop', 'scale', 'setsar', 'setdar', 'fps', 'trim', 'setpts',
            'concat', 'split', 'null', 'asplit', 'atrim', 'asetpts', 'amix',
            'volume', 'alimiter', 'aformat', 'aresample', 'atempo', 'asetrate',
            'anull', 'anullsrc', 'anullsink', 'pan', 'adelay', 'apad'}
    for i, flag in enumerate(template[:-1]):
        if flag not in {'-vf', '-filter_complex'}:
            continue
        for part in re.split('[,;]', template[i + 1]):
            part = re.sub(r'^(\[[^]]+\])+', '', part.strip())
            name = re.split(r'[=\[]', part, maxsplit=1)[0]
            if name not in safe:
                return False
    return True


def choose_hdr_video_args(ffmpeg, color, quality='quality', cancel=None):
    """Preserve HDR only after a real 10-bit HEVC encoder initialization."""
    from core.media_process import run_media_process
    cancel = cancel or threading.Event()
    for encoder in ('hevc_nvenc', 'hevc_qsv', 'hevc_amf'):
        if cancel.is_set():
            break
        args = ['-c:v', encoder, '-profile:v', 'main10', '-pix_fmt', 'p010le',
                '-b:v', '16000k' if quality == 'fast' else '32000k',
                '-g', '30', '-bf', '0', '-tag:v', 'hvc1', '-color_range', color.range,
                '-colorspace', color.matrix, '-color_primaries', color.primaries,
                '-color_trc', color.transfer]
        if encoder == 'hevc_nvenc':
            args += ['-preset', 'p1' if quality == 'fast' else 'p5']
        key = (ffmpeg, 'hdr10', encoder, quality, color)
        with _probe_lock:
            works = _working.get(key)
        if works is None:
            result = run_media_process(
                [ffmpeg, '-v', 'error', '-f', 'lavfi', '-i',
                 f'{_HARDWARE_PROBE_SOURCE},format=p010le', '-frames:v', '2',
                 *args, '-f', 'null', '-'], cancel, timeout_seconds=8)
            if cancel.is_set():
                return None
            works = result is not None and result[0] == 0
            with _probe_lock:
                _working[key] = works
        if works:
            return args
    return None


def normalize_quality(value):
    return value if value in {'fast', 'quality', 'lossless'} else 'quality'


def video_args(quality, encoder, bitrate=None):
    quality = normalize_quality(quality)
    if quality == 'lossless':
        # FFV1 preserves the filtered frames without quantization. Do not force
        # yuv420p here: that could discard chroma/bit depth from imported media.
        return ['-c:v', 'ffv1', '-level', '3', '-coder', '1', '-context', '1']
    fast = quality == 'fast'
    args = ['-c:v', encoder]
    if encoder == 'h264_nvenc':
        args += ['-preset', 'p1' if fast else 'p5', '-tune', 'hq', '-rc', 'vbr']
        args += ['-b:v', f'{bitrate}k'] if bitrate else ['-cq', '23' if fast else '18', '-b:v', '0']
    elif encoder == 'h264_amf':
        args += ['-quality', 'speed' if fast else 'quality']
        args += (['-rc', 'vbr_peak', '-b:v', f'{bitrate}k'] if bitrate else
                 ['-rc', 'cqp', '-qp_i', '23' if fast else '18',
                  '-qp_p', '23' if fast else '18'])
    elif encoder == 'h264_qsv':
        args += ['-preset', 'veryfast' if fast else 'medium']
        args += ['-b:v', f'{bitrate}k'] if bitrate else ['-global_quality', '23' if fast else '18']
    return [*args, '-pix_fmt', 'yuv420p', *_seekable_video_args(), *_sdr_color_args()]


def software_args(quality, ffmpeg, bitrate=None):
    if quality == 'lossless':
        return video_args(quality, 'ffv1')
    args = (size_constrained_video_args(bitrate, ffmpeg) if bitrate else
            software_video_args(16000 if quality == 'fast' else 32000, ffmpeg))
    if args[1] == 'libopenh264':
        args += ['-coder', 'cavlc' if quality == 'fast' else 'cabac']
    return args


def choose_video_args(ffmpeg, quality='quality', bitrate=None, hardware=True, cancel=None):
    quality = normalize_quality(quality)
    if hardware and quality != 'lossless':
        for encoder in ('h264_nvenc', 'h264_amf', 'h264_qsv'):
            if cancel is not None and cancel.is_set():
                break
            args = video_args(quality, encoder, bitrate)
            key = (ffmpeg, quality, encoder, bitrate is not None)
            while not _probe_lock.acquire(timeout=.1):
                if cancel is not None and cancel.is_set():
                    return software_args(quality, ffmpeg, bitrate)
            try:
                if cancel is not None and cancel.is_set():
                    break
                works = _working.get(key)
                if works is None:
                    try:
                        works = subprocess.run(
                            [ffmpeg, '-v', 'error', '-f', 'lavfi', '-i',
                             _HARDWARE_PROBE_SOURCE, '-frames:v', '1', *args,
                             '-f', 'null', '-'], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, timeout=8, **_NO_WINDOW,
                        ).returncode == 0
                    except (OSError, subprocess.SubprocessError):
                        works = False
                    _working[key] = works
            finally:
                _probe_lock.release()
            if works:
                return args
    return software_args(quality, ffmpeg, bitrate)


def encode_command(template, args, quality):
    command = list(template)
    filter_threads = '2'
    if 'fthr_export_encoder' in command:
        index = command.index('fthr_export_encoder') - 1
        command[index:index + 2] = args
        if (len(args) > 1 and args[1] in _HARDWARE_VIDEO_ENCODERS
                and (os.cpu_count() or 0) >= 8
                and any(_CPU_HEAVY_PICTURE_EFFECT.search(graph)
                        for flag, graph in pairwise(command)
                        if flag in {'-vf', '-filter_complex'})):
            # Curves and sharpening still run on the CPU with hardware encoding.
            filter_threads = '4'
    command[1:1] = ['-threads', '2', '-filter_threads', filter_threads,
                    '-filter_complex_threads', filter_threads]
    # An edited export no longer has the original capture-to-playback mapping.
    # Preserve provenance only in the dedicated, timeline-aware merge writer.
    command[-1:-1] = ['-threads:v', '2', '-metadata', 'fthr_capture_timeline=']
    if quality == 'lossless' and '-c:a' in command:
        index = command.index('-c:a') + 1
        if command[index] != 'copy':
            command[index] = 'flac'
            if '-b:a' in command:
                index = command.index('-b:a')
                del command[index:index + 2]
    return command


