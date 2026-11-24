from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QComboBox, QWidget

import main

from core import camera_recorder
from main import _SettingsPage


class _ProbeCapture:
    def __init__(self, index, opened=False, error=None):
        self.index = index
        self.opened = opened
        self.error = error
        self.release_count = 0

    def isOpened(self):
        if self.error:
            raise self.error
        return self.opened

    def release(self):
        self.release_count += 1


class _Settings:
    def __init__(self, selected=0, enabled=True):
        self.values = {
            'camera_device_index': selected,
            'camera_enabled': enabled,
        }
        self.save_count = 0

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value

    def save_settings(self):
        self.save_count += 1


@pytest.fixture
def fake_recorder(monkeypatch):
    monkeypatch.setattr(camera_recorder.CameraRecorder, '_instance', None)
    instance = camera_recorder.CameraRecorder()
    with instance._lock:
        instance._running = True
        instance._device_index = 4
        instance._cap = object()
    yield instance
    instance._running = False
    instance._cap = None
    camera_recorder.CameraRecorder._instance = None


def test_listing_keeps_exclusive_active_camera_without_reopening(
        fake_recorder, monkeypatch):
    probes = []

    def video_capture(index):
        assert index != 4, 'active exclusive camera must not be probed again'
        cap = _ProbeCapture(index, opened=index == 2)
        probes.append(cap)
        return cap

    monkeypatch.setattr(camera_recorder, '_AVAILABLE', True)
    monkeypatch.setattr(camera_recorder.sys, 'platform', 'linux')
    monkeypatch.setattr(camera_recorder, '_cv2', SimpleNamespace(
        VideoCapture=video_capture))

    devices = camera_recorder.CameraRecorder.list_devices()

    assert devices == [
        {'index': 2, 'name': 'Camera 3'},
        {'index': 4, 'name': 'Camera 5'},
    ]
    assert len(probes) == 7
    assert all(cap.release_count == 1 for cap in probes)


def test_inactive_missing_devices_are_not_invented_and_probe_errors_release(
        monkeypatch):
    monkeypatch.setattr(camera_recorder.CameraRecorder, '_instance', None)
    probes = []

    def video_capture(index):
        cap = _ProbeCapture(
            index, opened=False,
            error=RuntimeError('probe failure') if index == 3 else None)
        probes.append(cap)
        return cap

    monkeypatch.setattr(camera_recorder, '_AVAILABLE', True)
    monkeypatch.setattr(camera_recorder.sys, 'platform', 'linux')
    monkeypatch.setattr(camera_recorder, '_cv2', SimpleNamespace(
        VideoCapture=video_capture))

    assert camera_recorder.CameraRecorder.list_devices() == []
    assert len(probes) == 8
    assert all(cap.release_count == 1 for cap in probes)


@pytest.fixture
def camera_page(monkeypatch, qtbot):
    monkeypatch.setattr(_SettingsPage, '_setup_ui', lambda self: None)
    monkeypatch.setattr(_SettingsPage, '_apply_styles', lambda self: None)
    monkeypatch.setattr(main, 'PresetsManager', lambda: object())
    owner = QWidget()
    qtbot.addWidget(owner)
    page = _SettingsPage(_Settings(selected=5), parent=owner)
    combo = QComboBox(page)
    page.camera_device_combo = combo
    combo.addItem('Existing camera', 5)
    combo.currentIndexChanged.connect(page._on_camera_device_changed)
    yield page


@pytest.mark.parametrize('initial_blocked', [False, True])
@pytest.mark.parametrize('busy', [False, True])
def test_refresh_preserves_saved_selection_and_suppresses_change_signal(
        qtbot, monkeypatch, camera_page, initial_blocked, busy):
    page = camera_page
    combo = page.camera_device_combo
    combo.blockSignals(initial_blocked)
    requests = []
    page.camera_settings_requested.connect(requests.append)
    inventory = [{'index': 2, 'name': 'Camera 3'}, {'index': 5, 'name': 'Saved camera'}]
    scans = []
    def list_devices():
        scans.append(True)
        return inventory

    monkeypatch.setattr(camera_recorder.CameraRecorder, 'is_available', lambda: True)
    monkeypatch.setattr(camera_recorder.CameraRecorder, 'list_devices', list_devices)
    if busy:
        page.window()._capture_resources_busy = lambda: True
        page._camera_inventory_cache = inventory
        page._populate_camera_devices()
        assert page._camera_inventory_deferred
        assert not scans
    else:
        with qtbot.waitSignal(page._camera_inventory_ready, timeout=3000):
            page._populate_camera_devices()
        assert scans == [True]
    assert [combo.itemData(i) for i in range(combo.count())] == [2, 5]
    assert combo.currentData() == 5
    assert combo.signalsBlocked() is initial_blocked
    assert not requests
    assert page.sm.get('camera_device_index') == 5
    assert page.sm.save_count == 0


def test_refresh_restores_signal_state_when_scan_raises(qtbot, monkeypatch, camera_page):
    page = camera_page
    combo = page.camera_device_combo
    combo.blockSignals(True)
    def fail():
        raise RuntimeError('enumeration failed')
    monkeypatch.setattr(camera_recorder.CameraRecorder, 'is_available', lambda: True)
    monkeypatch.setattr(camera_recorder.CameraRecorder, 'list_devices', fail)
    with qtbot.waitSignal(page._camera_inventory_ready, timeout=3000):
        page._populate_camera_devices()
    assert not combo.isEnabled()
    assert combo.currentText() == 'Camera discovery failed; try Refresh'
    assert combo.signalsBlocked()
    assert page.sm.get('camera_device_index') == 5
    assert page.sm.save_count == 0
