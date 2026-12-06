"""FTHRClips actions for the StreamController plugin loader."""
from threading import Event, Lock, Thread
from time import monotonic

from src.backend.DeckManagement.InputIdentifier import Input
from src.backend.PluginManager.ActionCore import ActionCore
from src.backend.PluginManager.ActionHolder import ActionHolder
from src.backend.PluginManager.ActionInputSupport import ActionInputSupport
from src.backend.PluginManager.EventAssigner import EventAssigner
from src.backend.PluginManager.PluginBase import PluginBase

from .bridge import BridgeClient, BridgeError


ACTIONS = {
    'save_clip': ('Save Clip', 'Save Clip'),
    'mark_highlight': ('Mark Highlight', 'Highlight'),
    'toggle_recording': ('Toggle Recording', 'Record'),
    'save_screenshot': ('Save Screenshot', 'Screenshot'),
    'status': ('FTHRClips Status', 'FTHRClips'),
}


class FthrAction(ActionCore):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.command = self.action_id.split('::', 1)[1]
        self.label = None
        self.rejected = Event()
        self.add_event_assigner(EventAssigner(
            id='fthr-press', ui_label='Press', default_events=[Input.Key.Events.DOWN],
            callback=self._press))

    def _press(self, _data):
        self.on_trigger()

    def on_trigger(self):
        if self.command == 'status':
            self.plugin_base.snapshot()
        else:
            self.plugin_base.press(self.command, self.rejected)

    def on_ready(self):
        self.label = None
        self.on_tick()

    def on_tick(self):
        status = self.plugin_base.snapshot()
        label = ACTIONS[self.command][1]
        if status is None:
            detail = 'Offline'
        elif not status['ready']:
            detail = 'Not ready'
        elif self.command != 'status' and self.command not in status['capabilities']:
            detail = 'Unavailable'
        elif status['recording'] in {'preparing', 'starting', 'stopping', 'finalizing'}:
            detail = status['recording'].capitalize()
        elif status['recording'] == 'recording':
            detail = 'Stop' if self.command == 'toggle_recording' else 'Recording'
        elif self.command == 'toggle_recording' and status['recording'] == 'idle':
            detail = 'Start'
        else:
            detail = 'Capturing' if status['capturing'] else 'Idle'
        text = f'{label}\n{detail}'
        if self.label != text:
            self.set_label(text, position='center')
            self.label = text
        if self.rejected.is_set():
            self.rejected.clear()
            self.show_error(duration=1)


class FthrClips(PluginBase):
    def __init__(self):
        super().__init__()
        self.client = BridgeClient()
        self._status = None
        self._next_poll = 0
        self._polling = Lock()
        self._dispatching = Lock()
        self._last_press = float('-inf')
        support = dict.fromkeys((Input.Dial, Input.Touchscreen, Input.TouchKey, Input.Screen),
                                ActionInputSupport.UNSUPPORTED)
        support[Input.Key] = ActionInputSupport.SUPPORTED
        for command, (title, _) in ACTIONS.items():
            self.add_action_holder(ActionHolder(
                plugin_base=self, action_core=FthrAction, action_id_suffix=command,
                action_name=title, action_support=support))
        self.register()

    def snapshot(self):
        if monotonic() >= self._next_poll and self._polling.acquire(blocking=False):
            Thread(target=self._poll, daemon=True).start()
        return self._status

    def _poll(self):
        try:
            self._status = self.client.status()
        except BridgeError:
            self._status = None
        finally:
            self._next_poll = monotonic() + 1
            self._polling.release()

    def press(self, command, rejected):
        if not self._dispatching.acquire(blocking=False):
            return
        now = monotonic()
        if now - self._last_press < 0.7:
            self._dispatching.release()
            return
        self._last_press = now
        Thread(target=self._dispatch, args=(command, rejected), daemon=True).start()

    def _dispatch(self, command, rejected):
        try:
            self.client.command(command)
        except BridgeError:
            rejected.set()
        finally:
            self._dispatching.release()
