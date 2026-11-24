"""Opt-in startup diagnostics for the existing FTHR 2.1 feature API.

Instance wrappers observe existing methods; they never replace admission logic.
No tracing hooks, worker threads, native process launches or settings writes.
"""
from collections import deque
from datetime import datetime, timezone
from functools import wraps
import hashlib
import json
from pathlib import Path
import time
import traceback
import zipfile

VERSION = '1.0.0'
HOOKS = (
    '_finish_library_recovery', '_start_background_services',
    '_configure_keyboard_capture_for_request', '_start_mic_recorder',
    'start_engine', '_admission_decision_for_settings',
    '_admission_decision_for_request', '_admission_deny',
    '_resolve_capture_request', '_request_camera_apply',
    '_restart_capture_engine', 'stop_engine', '_prepared_source_is_live',
    '_admission_transition_active', '_owns_capture_apply',
)
# These helpers also run in normal status polling. Trace them only as children
# of an observed operation so idle polls cannot evict the startup evidence.
NESTED_ONLY = {'_admission_decision_for_settings', '_admission_decision_for_request',
               '_prepared_source_is_live', '_admission_transition_active',
               '_owns_capture_apply'}
REQUIRED = ('start_engine', '_capture_resources_busy',
            '_admission_transition_active')


class Plugin:
    def __init__(self, context):
        self.context = context
        self.active = False
        self.panel = None
        self.timer = None
        self.hooks = []
        self.events = deque(maxlen=1500)
        self.sequence = 0
        self.call_id = 0
        self.stack = []
        self.last_snapshot = None
        self.last_heartbeat = 0
        self.armed_at = None
        self.last_block = None
        self.last_result = 'Diagnostics only. Experimental retry is off.'
        self.diagnostic_error = None

    def _text(self, value):
        # Fail closed if the host redactor is unavailable. Never dump settings,
        # window titles, arguments, locals, environment or command lines.
        try:
            from core.field_diagnostics import redact_path
            return redact_path(str(value))[:1600]
        except Exception:
            return '<detail unavailable>'

    def snapshot(self):
        w = self.context.window
        tracker = getattr(w, '_capture_config', None)
        process = getattr(w, 'engine_process', None)
        bridge = getattr(w, 'bridge', None)
        try:
            process_state = ('none' if process is None else
                             'running' if process.poll() is None else 'exited')
        except Exception:
            process_state = 'unknown'
        try:
            connected = bool(bridge and bridge.is_connected())
        except Exception:
            connected = None
        state = {
            'recovery_ready': bool(getattr(w, '_file_operations_ready', False)),
            'recovery_started': bool(getattr(w, '_library_recovery_started', False)),
            'background_services_started': bool(getattr(w, '_background_services_started', False)),
            'process': process_state, 'connected': connected,
            'accepted_session': getattr(w, '_accepted_capture_session', None) is not None,
            'transition_active': getattr(w, '_admission_transition_latch', None) is not None,
            'restart_pending': bool(getattr(w, '_restart_pending', False)),
            'settings_applying': bool(getattr(w, '_capture_settings_applying', False)),
            'launch_pending': getattr(w, '_pending_launch_config', None) is not None,
            'camera_pending': getattr(w, '_camera_pending_operation', None) is not None,
            'tracker_applying': getattr(tracker, 'applying', None) is not None,
            'tracker_token_present': getattr(tracker, 'applying_token', None) is not None,
            'tracker_revision': getattr(tracker, 'transition_revision', None),
            'tracker_status': self._text(getattr(tracker, 'status', 'unavailable')),
            'tracker_error': self._text(getattr(tracker, 'error', '')),
            'pending_reason': self._text(getattr(w, '_pending_capture_reason', '')),
            'recovery_error': self._text(getattr(w, '_library_recovery_error', '')),
            'engine_generation': getattr(w, '_engine_gen', None),
            'start_count': getattr(w, '_diagnostic_engine_start_count', None),
            'manual_state': self._text(getattr(w, '_manual_record_state', 'unknown')),
            'shutdown': bool(getattr(w, '_shutdown_requested', False)
                             or getattr(w, '_shutdown_complete', False)),
        }
        # Only diagnostics about the selected policy, never the target identity.
        for key in ('capture_mode', 'encoder_pref', 'codec_pref',
                    'audio_capture_enabled', 'camera_enabled', 'game_detection_enabled'):
            value = self.context.settings.get(key, None)
            state[key] = value if isinstance(value, (bool, int)) or value is None else self._text(value)
        return state

    def _snapshot(self):
        try:
            return self.snapshot()
        except Exception as error:
            return {'snapshot_error': type(error).__name__}

    def record(self, event, **fields):
        # Logging must not turn a successful host action into a failure.
        try:
            self.sequence += 1
            item = {'sequence': self.sequence,
                    'timestamp_utc': datetime.now(timezone.utc).isoformat(),
                    'event': event, **fields}
            self.events.append(item)
            try:
                from core.field_diagnostics import emit_event
                emit_event('capture_startup_doctor', event,
                           plugin_version=VERSION, **item_without_event(item))
            except Exception as error:
                self.diagnostic_error = type(error).__name__
        except Exception:
            pass

    def _wrap(self, name, original):
        @wraps(original)
        def observed(*args, **kwargs):
            if not self.active or (name in NESTED_ONLY and not self.stack):
                return original(*args, **kwargs)
            self.call_id += 1
            call_id = self.call_id
            parent = self.stack[-1] if self.stack else None
            self.stack.append(call_id)
            before = self._snapshot()
            started = time.monotonic()
            self.record('call_enter', method=name, call_id=call_id,
                        parent_call_id=parent, snapshot=before)
            try:
                result = original(*args, **kwargs)
            except Exception as error:
                frames = [{'file': Path(f.filename).name, 'line': f.lineno,
                           'function': f.name}
                          for f in traceback.extract_tb(error.__traceback__)[-16:]]
                self.record('call_exception', method=name, call_id=call_id,
                            exception=type(error).__name__, detail=self._text(error),
                            frames=frames, snapshot=self._snapshot())
                raise
            else:
                outcome = result if isinstance(result, bool) or result is None else type(result).__name__
                fields = {}
                try:
                    if hasattr(result, 'allowed'):
                        fields = {'allowed': bool(result.allowed),
                                  'reason': self._text(getattr(result, 'reason', ''))}
                except Exception:
                    fields = {'result_detail': 'unavailable'}
                after = self._snapshot()
                self.record('call_return', method=name, call_id=call_id,
                            result=outcome, elapsed_ms=round((time.monotonic() - started) * 1000, 2),
                            changed={k: v for k, v in after.items() if before.get(k) != v},
                            snapshot=after, **fields)
                if name == 'start_engine' and result is False:
                    self.last_result = 'Startup returned without launching successfully. Export the report for the recorded checks.'
                    self.record('startup_returned_false', call_id=call_id, snapshot=after)
                return result
            finally:
                self.stack.pop()
        return observed

    def start(self):
        if self.active:
            return
        w = self.context.window
        missing = [name for name in REQUIRED if not callable(getattr(w, name, None))]
        if missing:
            raise RuntimeError('Startup Doctor requires the FTHRClips 2.1 capture host: ' + ', '.join(missing))
        from PySide6.QtCore import QTimer
        self.active = True
        try:
            for name in HOOKS:
                original = getattr(w, name, None)
                if not callable(original):
                    continue
                owned_before = name in vars(w)
                wrapper = self._wrap(name, original)
                setattr(w, name, wrapper)
                self.hooks.append((name, original, wrapper, owned_before))
            self.timer = QTimer()
            self.timer.setInterval(2000)
            self.timer.timeout.connect(self._tick)
            self.timer.start()
            code = getattr(getattr(w.start_engine, '__wrapped__', None), '__code__', None)
            self.record('plugin_started', hooks=[h[0] for h in self.hooks],
                        start_engine_bytecode_sha256=hashlib.sha256(code.co_code).hexdigest() if code else None,
                        snapshot=self._snapshot())
            self._tick()
        except Exception:
            self.stop()
            raise

    def retry_block_reason(self):
        if not self.active:
            return 'Plugin is stopped.'
        w = self.context.window
        s = self._snapshot()
        if 'snapshot_error' in s:
            return 'Host state could not be inspected.'
        if s['shutdown']:
            return 'App is shutting down.'
        if not s['recovery_ready']:
            return 'Waiting for library recovery; it will not be bypassed.'
        if s['accepted_session'] or s['process'] in ('running', 'unknown') or s['connected'] is not False:
            return 'An existing or unverified capture owner must be handled by the app.'
        if any(s[k] for k in ('transition_active', 'restart_pending', 'settings_applying',
                             'launch_pending', 'camera_pending', 'tracker_applying', 'tracker_token_present')):
            return 'A capture transition is pending; its state will not be cleared.'
        if s['manual_state'] != 'idle':
            return 'A manual recording operation is active.'
        try:
            if w._admission_transition_active() or w._capture_resources_busy():
                return 'Capture, save or finalization work is busy.'
        except Exception:
            return 'Capture activity could not be verified.'
        return ''

    def retry_now(self):
        reason = self.retry_block_reason()
        if reason:
            self.last_result = reason
            self.record('retry_blocked', reason=reason, snapshot=self._snapshot())
            self._refresh_panel()
            return False
        self.armed_at = None  # one attempt, never a restart loop
        self.record('experimental_retry_requested', snapshot=self._snapshot())
        try:
            result = self.context.window.start_engine()
            self.last_result = ('Startup request submitted; waiting for connection.' if result
                                else 'Startup declined. The report contains the completed checks.')
        except Exception as error:
            self.last_result = 'Startup raised ' + type(error).__name__ + '. Export the report.'
            result = False
        self.record('experimental_retry_returned', result=bool(result), snapshot=self._snapshot())
        self._refresh_panel()
        return bool(result)

    def arm_retry(self):
        self.armed_at = time.monotonic()
        self.last_block = None
        self.last_result = 'One retry armed for this app session, after 10 seconds and when idle.'
        self.record('experimental_retry_armed')
        self._refresh_panel()

    def cancel_retry(self):
        self.armed_at = None
        self.last_result = 'Delayed retry cancelled. Diagnostics remain active.'
        self.record('experimental_retry_cancelled')
        self._refresh_panel()

    def _tick(self):
        if not self.active:
            return
        state = self._snapshot()
        now = time.monotonic()
        if state != self.last_snapshot or now - self.last_heartbeat >= 30:
            self.record('state_observed', snapshot=state)
            self.last_snapshot = state
            self.last_heartbeat = now
        if self.armed_at is not None:
            if state.get('accepted_session') and state.get('connected'):
                self.armed_at = None
                self.last_result = 'Capture connected; delayed retry is no longer needed.'
                self.record('experimental_retry_no_longer_needed')
            elif now - self.armed_at >= 10:
                reason = self.retry_block_reason()
                if not reason:
                    self.retry_now()
                elif reason != self.last_block:
                    self.last_block = reason
                    self.last_result = reason
                    self.record('armed_retry_waiting', reason=reason)
        self._refresh_panel()

    def export_report(self, destination):
        self.record('report_export_requested', snapshot=self._snapshot())
        from version import __version__
        metadata = {
            'plugin_version': VERSION, 'app_version': __version__,
            'session_id': getattr(getattr(self.context.window, '_diagnostics', None), 'session_id', None),
            'retained_events': len(self.events), 'total_events': self.sequence,
            'diagnostic_emit_error': self.diagnostic_error,
            'scope': 'Observed since plugin enabled; bounded to last 1500 events. No media or full settings.',
            'experimental_retry_armed': self.armed_at is not None,
        }
        data = '\n'.join(json.dumps(e, ensure_ascii=True) for e in self.events) + '\n'
        with zipfile.ZipFile(destination, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('startup-doctor-summary.json', json.dumps(metadata, indent=2))
            archive.writestr('startup-doctor-events.jsonl', data)
        return Path(destination)

    def _export_clicked(self):
        from PySide6.QtWidgets import QFileDialog
        name = 'FTHR-Startup-Doctor-' + datetime.now().strftime('%Y%m%d-%H%M%S') + '.zip'
        path, _ = QFileDialog.getSaveFileName(self.panel, 'Export startup report', name, 'ZIP report (*.zip)')
        if path:
            try:
                self.export_report(path)
                self.last_result = 'Report saved. Send it with the app diagnostic ZIP.'
            except Exception as error:
                self.last_result = 'Report could not be saved: ' + self._text(error)
            self._refresh_panel()

    def settings_widget(self):
        if self.panel is None:
            from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel, QPushButton
            from ui.style import label_body, button_outline_qss, set_theme_style
            self.panel = QWidget()
            layout = QVBoxLayout(self.panel)
            layout.setSpacing(12)
            for text in (
                'Records capture startup checks, silent returns and exceptions locally. '
                'Install, then fully exit and reopen FTHR to observe startup from the beginning. '
                'Leave Ultra Performance off so feature plugins can run.',
                'Experimental recovery retries the normal startup path. It may recover a missed '
                'handoff; it cannot repair every cause of disconnection. It preserves capture '
                'permissions, selected source and settings. Retry is off unless you request it.',
            ):
                label = QLabel(text)
                label.setWordWrap(True)
                set_theme_style(label, lambda: label_body())
                layout.addWidget(label)
            self.status_label = QLabel()
            self.status_label.setWordWrap(True)
            self.status_label.setAccessibleName('Capture diagnostic status')
            set_theme_style(self.status_label, lambda: label_body())
            layout.addWidget(self.status_label)
            for text, callback in (
                ('Export startup report…', self._export_clicked),
                ('Experimental: retry startup now', self.retry_now),
                ('Experimental: arm one delayed retry', self.arm_retry),
                ('Cancel delayed retry', self.cancel_retry),
            ):
                button = QPushButton(text)
                button.setMinimumHeight(36)
                set_theme_style(button, lambda: button_outline_qss())
                button.clicked.connect(callback)
                layout.addWidget(button)
            self._refresh_panel()
        return self.panel

    def _refresh_panel(self):
        if self.panel is not None:
            state = self._snapshot()
            connection = ('Connected' if state.get('connected') and state.get('accepted_session')
                          else 'No accepted connection')
            armed = ' Armed.' if self.armed_at is not None else ''
            self.status_label.setText(f'{connection}. {len(self.events)} events retained.{armed}\n{self.last_result}')

    def stop(self):
        if self.active:
            self.record('plugin_stopped')
        self.active = False
        self.armed_at = None
        if self.timer is not None:
            self.timer.stop()
            self.timer.deleteLater()
            self.timer = None
        w = self.context.window
        for name, original, wrapper, owned_before in reversed(self.hooks):
            if vars(w).get(name) is wrapper:
                if owned_before:
                    setattr(w, name, original)
                else:
                    delattr(w, name)
            # A later plugin may wrap us. Leave its hook alone; our inactive
            # closure forwards without logging or altering the original call.
        self.hooks.clear()
        if self.panel is not None:
            self.panel.close()
            self.panel.deleteLater()
            self.panel = None


def item_without_event(item):
    return {key: value for key, value in item.items() if key != 'event'}
