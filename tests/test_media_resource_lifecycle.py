"""Bound diagnostic memory and keep pipe/file ownership through failures."""
import io
import sys
import threading
import tracemalloc
from types import SimpleNamespace

from core.field_diagnostics import EngineLogCapture
from core import media_process


def test_engine_console_text_remains_only_in_bounded_startup_buffer(tmp_path):
    path = tmp_path / 'engine.log'
    capture = EngineLogCapture(path, startup_bytes=80)
    lines = ''.join(f'line {index}: unrelated terminal output\n' for index in range(500))
    capture._stream = io.StringIO(lines)
    capture._reader()
    assert not path.exists()
    assert capture.startup_text().endswith('line 499: unrelated terminal output\n')
    assert len(capture.startup_text().encode()) <= 80


def test_engine_pipe_still_delivers_structured_events_without_writing_log(tmp_path):
    path = tmp_path / 'engine.log'
    events = []
    capture = EngineLogCapture(path, SimpleNamespace(emit_native=events.append))
    capture._stream = io.StringIO('FTHR_DIAGNOSTIC_EVENT {"event":"first"}\n'
                                  'a plain console message\n'
                                  'FTHR_DIAGNOSTIC_EVENT {"event":"second"}\n')
    capture._reader()
    assert [event['event'] for event in events] == ['first', 'second']
    assert not path.exists()


def test_nonstreaming_child_keeps_only_stderr_tail_in_memory():
    before = media_process.media_process_snapshot()[0]
    tracemalloc.start()
    try:
        result = media_process.run_media_process(
            [sys.executable, '-B', '-c',
             'import sys;sys.stderr.buffer.write(b"e"*(16*1024*1024)+b"END");'
             'sys.stdout.buffer.write(b"payload")'],
            threading.Event(), timeout_seconds=10)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert result == (0, b'payload', b'e' * (32_768 - 3) + b'END')
    assert peak < 4 * 1024 * 1024
    assert media_process.media_process_snapshot()[0] == before


def test_nonstreaming_child_preserves_failure_output_and_exitcode():
    result = media_process.run_media_process(
        [sys.executable, '-B', '-c',
         'import sys;sys.stdout.write("output");sys.stderr.write("error");sys.exit(7)'],
        threading.Event(), timeout_seconds=5)
    assert result == (7, b'output', b'error')


def test_nonstreaming_timeout_reaps_child_and_readers():
    before = media_process.media_process_snapshot()[0]
    result = media_process.run_media_process(
        [sys.executable, '-B', '-c', 'import time;time.sleep(10)'],
        threading.Event(), timeout_seconds=0.1)
    assert result is None
    assert media_process.media_process_snapshot()[0] == before
