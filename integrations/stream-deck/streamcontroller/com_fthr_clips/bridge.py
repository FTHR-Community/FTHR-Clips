"""Use the FTHRClips discovery file and authenticate directly over loopback."""
from http.client import HTTPConnection, HTTPException
import json
from pathlib import Path
import re


COMMANDS = ('save_clip', 'mark_highlight', 'toggle_recording', 'save_screenshot')


class BridgeError(Exception):
    pass


class BridgeClient:
    def __init__(self, discovery_path=None):
        self.discovery_path = (Path(discovery_path) if discovery_path is not None else
                               Path.home() / '.fthr' / 'stream-deck-bridge.json')

    def _request(self, path, *, command=None, endpoint=None):
        try:
            if endpoint is None:
                with self.discovery_path.open('rb') as discovery:
                    raw = discovery.read(4097)
                if len(raw) > 4096:
                    raise BridgeError('Invalid FTHRClips discovery.')
                info = json.loads(raw)
                if (not isinstance(info, dict) or info.get('protocol') != 1
                        or type(info.get('port')) is not int or not 0 < info['port'] <= 65535
                        or not isinstance(info.get('token'), str)
                        or not re.fullmatch(r'[A-Za-z0-9_-]{43}', info['token'])):
                    raise BridgeError('Invalid FTHRClips discovery.')
                endpoint = info['port'], info['token']
            port, token = endpoint
            headers = {'Authorization': f'Bearer {token}'}
            body = None
            if command is not None:
                body = json.dumps({'command': command}).encode('ascii')
                headers['Content-Type'] = 'application/json'
            connection = HTTPConnection('127.0.0.1', port, timeout=1.5)
            try:
                connection.request('POST' if command else 'GET', path, body=body, headers=headers)
                response = connection.getresponse()
                if response.status != 200:
                    raise BridgeError('FTHRClips declined the request.')
                raw = response.read(8193)
                if len(raw) > 8192:
                    raise BridgeError('Invalid FTHRClips response.')
                data = json.loads(raw)
                if not isinstance(data, dict):
                    raise BridgeError('Invalid FTHRClips response.')
                return data, endpoint
            finally:
                connection.close()
        except (OSError, ValueError, HTTPException) as error:
            raise BridgeError('FTHRClips is unavailable.') from error

    def _status(self):
        status, endpoint = self._request('/status')
        capabilities = status.get('capabilities')
        if (type(status.get('ready')) is not bool or type(status.get('capturing')) is not bool
                or not isinstance(status.get('recording'), str) or not isinstance(capabilities, list)
                or any(not isinstance(name, str) for name in capabilities)):
            raise BridgeError('Invalid FTHRClips status.')
        return status, endpoint

    def status(self):
        return self._status()[0]

    def command(self, command):
        if command not in COMMANDS:
            raise ValueError('Unsupported FTHRClips command.')
        status, endpoint = self._status()
        if not status['ready'] or command not in status['capabilities']:
            raise BridgeError('FTHRClips is not ready.')
        if command == 'toggle_recording' and status['recording'] not in {'idle', 'recording'}:
            raise BridgeError('A recording transition is in progress.')
        # If the host restarts after the status check, drop this press. The next
        # key press discovers the new process and token.
        response, _ = self._request('/command', command=command, endpoint=endpoint)
        if response.get('ok') is not True or response.get('accepted') is not True:
            raise BridgeError('FTHRClips declined the command.')
