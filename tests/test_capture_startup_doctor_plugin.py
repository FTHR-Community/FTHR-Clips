import json
from pathlib import Path
import sys
from types import SimpleNamespace
import zipfile

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from plugins import capture_startup_doctor as doctor
from tools.build_capture_startup_doctor_plugin import build


class Host:
    def __init__(self):
        self.settings_manager = {'encoder_pref': 'auto', 'capture_mode': 'desktop'}
        self._file_operations_ready = True
        self._manual_record_state = 'idle'
        self.engine_process = None
        self.bridge = None
        self.calls = 0

    def start_engine(self):
        self.calls += 1
        return self._admission_decision_for_settings().allowed

    def _admission_decision_for_settings(self):
        return SimpleNamespace(allowed=False, reason='Desktop permission denied')

    def _capture_resources_busy(self):
        return False

    def _admission_transition_active(self):
        return False


@pytest.fixture
def running(qtbot, monkeypatch):
    from core import field_diagnostics
    emitted = []
    monkeypatch.setattr(field_diagnostics, 'emit_event', lambda *a, **kw: emitted.append((a, kw)))
    host = Host()
    plugin = doctor.Plugin(SimpleNamespace(window=host, settings=host.settings_manager))
    plugin.start()
    yield host, plugin, emitted
    plugin.stop()


def test_observer_does_not_launch_and_records_silent_failure(running):
    host, plugin, emitted = running
    assert host.calls == 0
    assert plugin.armed_at is None
    assert host.start_engine() is False
    returns = [e for e in plugin.events if e['event'] == 'call_return']
    assert returns[0]['allowed'] is False
    assert returns[0]['reason'] == 'Desktop permission denied'
    assert returns[-1]['result'] is False
    assert any(e['event'] == 'startup_returned_false' for e in plugin.events)
    assert any(a == ('capture_startup_doctor', 'startup_returned_false') for a, _ in emitted)


def test_exception_preserved_and_trace_has_no_locals(qtbot):
    host = Host()
    original_error = RuntimeError(str(Path.home() / 'private-key.txt'))
    def fail():
        secret_local = 'never-export-this-secret'  # noqa: F841 - exercise traceback local redaction
        raise original_error
    host.start_engine = fail
    plugin = doctor.Plugin(SimpleNamespace(window=host, settings=host.settings_manager))
    plugin.start()
    try:
        with pytest.raises(RuntimeError) as caught:
            host.start_engine()
        assert caught.value is original_error
        event = next(e for e in plugin.events if e['event'] == 'call_exception')
        assert event['exception'] == 'RuntimeError'
        assert event['frames'][-1]['function'] == 'fail'
        payload = json.dumps(list(plugin.events))
        assert 'never-export-this-secret' not in payload
        assert str(Path.home()).replace('\\', '\\\\') not in payload
    finally:
        plugin.stop()
    assert host.start_engine is fail


@pytest.mark.parametrize('name,value', [
    ('_file_operations_ready', False), ('_shutdown_requested', True),
    ('_accepted_capture_session', object()), ('_admission_transition_latch', object()),
    ('_restart_pending', True), ('_capture_settings_applying', True),
    ('_pending_launch_config', object()), ('_camera_pending_operation', {}),
    ('_manual_record_state', 'recording'),
    ('_capture_config', SimpleNamespace(applying=object())),
    ('_capture_config', SimpleNamespace(applying_token=3)),
    ('engine_process', SimpleNamespace(poll=lambda: None)),
    ('bridge', SimpleNamespace(is_connected=lambda: True)),
    ('_capture_resources_busy', lambda: True),
    ('_admission_transition_active', lambda: True),
])
def test_retry_never_bypasses_existing_work(running, name, value):
    host, plugin, _ = running
    setattr(host, name, value)
    assert plugin.retry_now() is False
    assert host.calls == 0


def test_manual_retry_uses_authority_and_preserves_settings(running):
    host, plugin, _ = running
    before = dict(host.settings_manager)
    assert plugin.retry_now() is False
    assert host.calls == 1
    assert host.settings_manager == before
    assert 'declined' in plugin.last_result


def test_armed_retry_runs_once_and_can_be_cancelled(running, monkeypatch):
    host, plugin, _ = running
    now = [100.0]
    monkeypatch.setattr(doctor.time, 'monotonic', lambda: now[0])
    plugin.arm_retry()
    plugin._tick()
    assert host.calls == 0
    now[0] += 11
    plugin._tick()
    plugin._tick()
    assert host.calls == 1
    assert plugin.armed_at is None
    plugin.arm_retry()
    plugin.cancel_retry()
    now[0] += 20
    plugin._tick()
    assert host.calls == 1


def test_armed_retry_waits_for_recovery(running, monkeypatch):
    host, plugin, _ = running
    now = [100.0]
    monkeypatch.setattr(doctor.time, 'monotonic', lambda: now[0])
    host._file_operations_ready = False
    plugin.arm_retry()
    now[0] += 11
    plugin._tick()
    assert host.calls == 0
    host._file_operations_ready = True
    plugin._tick()
    assert host.calls == 1


def test_stop_restores_class_methods_and_leaves_later_wrappers(running):
    host, plugin, _ = running
    original_wrapper = host.start_engine
    later = lambda: original_wrapper()
    host.start_engine = later
    plugin.stop()
    assert host.start_engine is later
    assert '_admission_decision_for_settings' not in vars(host)
    count = plugin.sequence
    assert host.start_engine() is False
    assert plugin.sequence == count
    plugin.stop()


def test_logging_failure_does_not_change_host_result(running, monkeypatch):
    host, plugin, _ = running
    from core import field_diagnostics
    def fail(*args, **kwargs):
        raise OSError('disk unavailable')
    monkeypatch.setattr(field_diagnostics, 'emit_event', fail)
    assert host.start_engine() is False
    assert plugin.diagnostic_error == 'OSError'


def test_report_is_bounded_and_contains_no_full_settings(running, tmp_path):
    host, plugin, _ = running
    host.settings_manager['token'] = 'must-not-export'
    for n in range(1600):
        plugin.record('test', n=n)
    path = plugin.export_report(tmp_path / 'report.zip')
    with zipfile.ZipFile(path) as archive:
        events = archive.read('startup-doctor-events.jsonl').decode()
        summary = json.loads(archive.read('startup-doctor-summary.json'))
    assert len(events.splitlines()) == 1500
    assert summary['total_events'] > summary['retained_events']
    assert 'must-not-export' not in events


def test_widget_and_idempotent_lifecycle(running, qtbot):
    host, plugin, _ = running
    plugin.start()
    assert len(plugin.hooks) == 3
    panel = plugin.settings_widget()
    qtbot.addWidget(panel)
    assert panel is plugin.settings_widget()
    assert 'No accepted connection' in plugin.status_label.text()
    plugin.arm_retry()
    assert 'Armed.' in plugin.status_label.text()
    plugin.stop()
    assert 'start_engine' not in vars(host)
    assert plugin.panel is None
    plugin.start()
    assert host.calls == 0


def test_package_validates_installs_and_loads_in_runtime(qtbot, tmp_path):
    from core.plugin_manager import PluginManager
    from core.plugin_runtime import PluginRuntime
    package = build(tmp_path / 'doctor.zip')
    second = build(tmp_path / 'second.zip')
    assert package.read_bytes() == second.read_bytes()
    manager = PluginManager(tmp_path / 'installed')
    assert manager.inspect_archive(package)['id'] == 'fthr.capture-startup-doctor'
    manager.install(package)
    host = Host()
    runtime = PluginRuntime(host, manager)
    try:
        runtime.refresh()
        assert not runtime.errors
        assert 'fthr.capture-startup-doctor' in runtime.active
        assert host.start_engine() is False
        manager.set_enabled('fthr.capture-startup-doctor', False)
        runtime.refresh()
        assert not runtime.active
        assert 'start_engine' not in vars(host)
    finally:
        runtime.close()


def test_shipped_artifacts_match_source(tmp_path):
    data = build(tmp_path / 'rebuilt.zip').read_bytes()
    assert (ROOT / 'examples/plugins/fthr-capture-startup-doctor.zip').read_bytes() == data
    assert (ROOT / 'plugin-packages/FTHR-Capture-Startup-Doctor.fthrplugin').read_bytes() == data


def test_latest_packaged_runtime_can_install_and_observe(qtbot, tmp_path, monkeypatch):
    """Execute the loader/validator from the shipped binary, not just source."""
    readers = pytest.importorskip('PyInstaller.archive.readers')
    executable = ROOT / 'dist/FTHRClips/FTHRClips.exe'
    if not executable.exists():
        pytest.skip('local Windows release artifact is unavailable')
    import types
    archive = readers.CArchiveReader(str(executable))
    pyz_name = next(n for n in archive.toc if n.lower().endswith('.pyz'))
    pyz = archive.open_embedded_archive(pyz_name)
    modules = {}
    for name in ('core.plugin_manager', 'core.plugin_runtime'):
        isolated_name = '_doctor_test_' + name.replace('.', '_')
        module = types.ModuleType(isolated_name)
        monkeypatch.setitem(sys.modules, isolated_name, module)
        exec(pyz.extract(name), module.__dict__)
        modules[name] = module
    manager = modules['core.plugin_manager'].PluginManager(tmp_path / 'installed')
    manager.install(build(tmp_path / 'doctor.zip'))
    host = Host()
    runtime = modules['core.plugin_runtime'].PluginRuntime(host, manager)
    try:
        runtime.refresh()
        assert not runtime.errors
        plugin = runtime.active['fthr.capture-startup-doctor'][1]
        assert host.start_engine() is False
        assert any(e['event'] == 'startup_returned_false' for e in plugin.events)
    finally:
        runtime.close()
    assert 'start_engine' not in vars(host)
