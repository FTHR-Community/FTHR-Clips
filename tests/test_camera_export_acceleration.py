from pathlib import Path
import threading

import pytest

from core import camera_export_acceleration as acceleration, export_queue as queue
from core.export_lifecycle import ExportResult, ExportState


@pytest.mark.parametrize('failure', ['process', 'geometry', 'published', 'cancel'])
def test_gpu_overlay_retry_never_publishes_bad_candidate(tmp_path, monkeypatch, failure):
    staged = tmp_path / 'temp.mp4'
    final = tmp_path / 'final.mp4'
    cancel = threading.Event()
    checks, commits, stages = [], [], []

    class Spec:
        def verify_output(self, path, _cancel):
            checks.append(Path(path).read_bytes())
            if failure == 'geometry':
                raise ValueError('unexpected dimensions')

    class Job:
        def __init__(self, command, stage, dest, **kw):
            self.gpu = 'gpu-test' in command
            self.commit = kw['commit_output']

        def run(self, **_kw):
            if self.gpu and failure == 'cancel':
                cancel.set()
                return ExportResult(ExportState.CANCELLED)
            if self.gpu and failure == 'process':
                return ExportResult(ExportState.FAILED, 'device refused')
            staged.write_bytes(b'gpu' if self.gpu else b'normal')
            try:
                self.commit(staged, final)
            except ValueError as error:
                staged.unlink(missing_ok=True)
                return ExportResult(ExportState.FAILED, str(error), finalization_target=final)
            return ExportResult(ExportState.COMPLETED)

    def verified(path, _cancel):
        commits.append(Path(path).read_bytes())
        if failure == 'published':
            raise ValueError('verification failed')

    monkeypatch.setattr(queue, 'ExportJob', Job)
    monkeypatch.setattr(queue, 'choose_video_args', lambda *a, **k: ['-c:v', 'h264_nvenc'])
    monkeypatch.setattr(queue, 'sdr_command', lambda cmd, **kw: cmd)
    result = queue.run_export(
        ['ffmpeg', '-c:v', 'fthr_export_encoder', str(staged)], staged, final,
        quality='quality', duration=1, cancel=cancel, validate=None, verify_published=verified,
        status=stages.append, hardware_overlay=lambda cmd, _cancel: (['gpu-test', *cmd], Spec()))
    assert stages.count('Exporting · CUDA overlays') == 1
    if failure in ('geometry', 'process'):
        assert result.succeeded
        assert commits == [b'normal']
        assert stages.count('Exporting · NVIDIA hardware') == 1
    else:
        assert not result.succeeded
        assert commits == ([b'gpu'] if failure == 'published' else [])
        assert 'Exporting · NVIDIA hardware' not in stages
    assert checks == ([b'gpu'] if failure in ('geometry', 'published') else [])


def test_amd_uses_regular_hardware_encode_after_overlay_composition():
    assert acceleration.accelerated_camera_command(
        ['ffmpeg', '-filter_complex', 'graph', '-c:v', 'h264_amf', 'out.mp4'],
        threading.Event(), None, ()) is None

@pytest.mark.parametrize(('packets', 'expected'), [
    (b'-0.5,KD_\n0,___\n0.5,___\n', 2),
    (b'0,___\n0.45,___\n', 0),
    (b'0,___\n0,___\n', 0),
    (b'0,___\n', 0),
])
def test_constant_frame_grid_excludes_preroll_and_rejects_lost_or_shifted_frames(
        monkeypatch, packets, expected):
    monkeypatch.setattr(acceleration, 'get_ffprobe_exe', lambda: 'ffprobe')
    monkeypatch.setattr(acceleration, 'run_media_process', lambda *args, **kwargs: (0, packets, b''))
    stream = dict(avg_frame_rate='2/1', r_frame_rate='2/1', nb_frames='3', duration='1.0')
    assert acceleration._cfr_frame_count('clip.mp4', stream, threading.Event()) == expected
