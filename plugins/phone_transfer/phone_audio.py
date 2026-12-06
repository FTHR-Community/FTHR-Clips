"""Prepare a temporary MP4 with the clip's audio mix in AAC."""
from contextlib import ExitStack, contextmanager
import json
import logging
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from core.audio_processing import mixed_output_metadata
from core.ffmpeg_playback import PlaybackError, discover_playback_sources
from core.ffmpeg_tools import FFmpegUnavailable, get_ffmpeg_exe, get_ffprobe_exe
from core.media_identity import file_identity
from core.media_process import run_media_process
from core.playback_mix_model import SourceMixState, audio_input_paths, ffmpeg_mix_filter


log = logging.getLogger(__name__)
ERROR = 'Could not prepare phone-compatible audio. Try again or select Send original.'


class MissingSavedAudio(OSError):
    """An audible track in the saved mix no longer has a local file."""


def _media(command, cancel, **options):
    result = run_media_process(command, cancel, **options)
    if cancel.is_set():
        raise InterruptedError('Transfer canceled.')
    if result is None or result[0] != 0:
        if result is not None:
            log.debug('Phone audio media process failed: %s', result[2].decode(errors='replace'))
        raise OSError(ERROR)
    return result[1]


def _inspect(path, cancel):
    output = _media([
        get_ffprobe_exe(), '-v', 'error', '-protocol_whitelist', 'file', '-f', 'mov',
        '-show_entries', ('stream=codec_name,codec_type,codec_tag_string,duration,start_time:'
                         'stream_disposition=attached_pic:format=duration'),
        '-of', 'json', str(path),
    ], cancel)
    clip = json.loads(output)
    streams = clip['streams']
    needs_aac = any(stream.get('codec_type') == 'audio'
                    and (stream.get('codec_name', '').startswith('pcm_')
                         or stream.get('codec_tag_string') in ('fpcm', 'ipcm'))
                    for stream in streams)
    if not needs_aac:
        return None
    video = next(stream for stream in streams if stream.get('codec_type') == 'video'
                 and not stream.get('disposition', {}).get('attached_pic'))
    try:
        end = float(video['duration']) + max(0.0, float(video.get('start_time', 0)))
    except (KeyError, ValueError):
        end = float(clip['format']['duration'])
    if not math.isfinite(end) or end <= 0:
        raise ValueError('Invalid video duration.')
    return end


def _saved_mix(path, loader):
    if loader is None:
        return None
    from ui.clip_viewer import _editor_snapshot_from_draft

    try:
        return _editor_snapshot_from_draft(loader(str(path)))
    except (OSError, TypeError, ValueError):
        log.debug('Could not read the saved clip mix', exc_info=True)
        return None


def _encode(path, output, end, audio_sources, draft, master, cancel):
    volumes = dict(draft.source_volumes) if draft else {}
    mutes = dict(draft.source_mutes) if draft else {}
    removed = draft.removed_audio_sources if draft else ()
    imports = draft.imported_sources if draft else ()
    master = draft.master_volume if draft else master
    sources = (*audio_sources, *imports)
    states = {source.source_id: SourceMixState(volumes.get(source.source_id, 100),
                                              source.source_id in removed or
                                              mutes.get(source.source_id, source.default_muted))
              for source in sources}
    active_imports = tuple(source for source in imports if master and states[source.source_id].gain)
    if any(not source.available for source in active_imports):
        raise MissingSavedAudio('A saved audio file is missing. Restore it in the editor or select Send original.')
    sources = (*audio_sources, *active_imports)
    filters, mix = ffmpeg_mix_filter(sources, states, master,
                                    limiter_enabled=draft.limiter_enabled if draft else True)
    command = [get_ffmpeg_exe(), '-nostdin', '-v', 'error', '-protocol_whitelist', 'file',
               '-f', 'mov', '-i', str(path)]
    for imported in audio_input_paths(sources):
        command += ['-protocol_whitelist', 'file', '-i', imported]
    command += ['-map', '0:V:0', '-c:v', 'copy', '-metadata', 'fthr_audio_mode=']
    if mix:
        # FFmpeg 6 can keep requesting frames from an unbounded apad after
        # atrim reaches EOF when the mix reads from a separate audio file.
        filters[-1] = filters[-1].replace(f',apad{mix}', f',apad=whole_dur={end:.9f}{mix}')
        filters.append(f'{mix}atrim=end={end:.9f}[phoneaudio]')
        command += ['-filter_complex', ';'.join(filters), '-map', '[phoneaudio]',
                    '-c:a', 'aac', '-profile:a', 'aac_low', '-b:a', '192k',
                    *mixed_output_metadata()]
    command += ['-movflags', '+faststart', '-f', 'mp4', str(output)]
    _media(command, cancel, timeout_seconds=max(60.0, end + 60.0), background=True)


@contextmanager
def prepare(path, cancel, *, draft_loader=None, master=80):
    if cancel.is_set():
        raise InterruptedError('Transfer canceled.')
    if path.suffix.lower() != '.mp4':
        yield path
        return
    with ExitStack() as cleanup:
        output = path
        try:
            identity = file_identity(path)
            end = _inspect(path, cancel)
            if end is not None:
                sources = discover_playback_sources(str(path), cancel)
                if not any(source.available and source.audio_index is not None for source in sources):
                    raise OSError('No usable embedded audio was found.')
                draft = _saved_mix(path, draft_loader)
                directory = cleanup.enter_context(TemporaryDirectory(prefix='fthr-phone-audio-'))
                output = Path(directory) / path.name
                _encode(path, output, end, sources, draft, master, cancel)
                if file_identity(path) != identity or output.stat().st_size <= 0:
                    raise OSError('The clip changed while preparing the transfer.')
        except (InterruptedError, MissingSavedAudio):
            raise
        except (FFmpegUnavailable, PlaybackError, OSError, ValueError, KeyError, TypeError, StopIteration) as exc:
            if cancel.is_set():
                raise InterruptedError('Transfer canceled.') from exc
            raise OSError(ERROR) from exc
        yield output
