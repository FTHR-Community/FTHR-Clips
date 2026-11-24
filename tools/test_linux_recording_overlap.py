"""Exercise the Linux engine and UI bridge on a private virtual display and audio sink."""

import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'FTHR_UI'))
from core.capture_bridge import CaptureBridge


def wait_for(check, description, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.05)
    raise RuntimeError(f'Timed out waiting for {description}')


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def run_app(launch, app, output, env):
    home = output / 'home'
    config = home / '.fthr'
    config.mkdir(parents=True)
    clips = output / 'library'
    settings = {'clips_directory': str(clips), 'recording_directory': str(clips / 'Recordings'),
                'clip_length': 5, 'framerate': 30, 'recording_framerate': 30,
                'encoder_pref': 'software', 'game_detection_enabled': False}
    (config / 'settings.json').write_text(json.dumps(settings))
    env.update(HOME=str(home), XDG_CONFIG_HOME=str(home / '.config'),
               APPIMAGE_EXTRACT_AND_RUN='1')
    proc = launch('app', [app], start_new_session=True)
    try:
        endpoint = Path(env['XDG_RUNTIME_DIR']) / 'fthr/hotkey.sock'

        def send(action):
            with socket.socket(socket.AF_UNIX) as client:
                client.connect(str(endpoint))
                client.sendall(action.encode())

        wait_for(lambda: endpoint.is_socket(), 'hotkey socket', timeout=40)
        bridge = CaptureBridge()
        try:
            mapping = Path('/dev/shm') / bridge.SHARED_MEM_NAME
            wait_for(lambda: mapping.exists() and bridge.initialize(), 'app engine', timeout=45)
            wait_for(lambda: bridge.get_status().get('frames_captured', 0) >= 90, 'replay history')
        finally:
            bridge.shutdown()
        send('start_recording')
        recording = wait_for(lambda: next((clips / 'Recordings').glob('*.mp4'), None),
                             'manual recording', timeout=40)
        time.sleep(7)
        send('save_clip')
        replay = wait_for(lambda: next((p for p in clips.rglob('*.mp4')
                              if p.parent != recording.parent and not p.name.startswith('.')), None),
                          'saved replay', timeout=45)
        time.sleep(2)
        send('stop_recording')
        def recording_closed():
            return any('"manual_recording_finalized"' in log.read_text(errors='replace')
                       for log in (config / 'diagnostics').glob('session-*/events.jsonl'))
        wait_for(recording_closed,
                 'recording close', timeout=40)
        return recording, replay
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGTERM)


def run(engine, output, app=False, wayland=False):
    mapping = Path('/dev/shm') / CaptureBridge.SHARED_MEM_NAME
    if mapping.exists():
        raise RuntimeError('An engine mapping already exists. Use an isolated Linux session.')
    output.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
        env = os.environ.copy()
        env.pop('WAYLAND_DISPLAY', None)
        env.update(PULSE_SERVER=f'unix:{temp}/audio.sock', XDG_RUNTIME_DIR=temp,
                   SDL_AUDIODRIVER='dummy')

        def launch(name, args, **kwargs):
            log = stack.enter_context((output / f'{name}.log').open('wb'))
            proc = subprocess.Popen(args, env=env, stderr=log,
                                    stdout=kwargs.pop('stdout', log), **kwargs)
            stack.callback(stop, proc)
            return proc

        if wayland:
            env.pop('DISPLAY', None)
            env.update(WLR_BACKENDS='headless', WLR_RENDERER='pixman', SDL_VIDEODRIVER='wayland',
                       XDG_SESSION_TYPE='wayland', QT_QPA_PLATFORM='wayland')
            config = Path(temp) / 'sway.conf'
            config.write_text('xwayland disable\noutput HEADLESS-1 mode --custom 320x240@30Hz\n')
            launch('display', ['sway', '-c', config])
            display = wait_for(lambda: next((p for p in Path(temp).glob('wayland-*')
                                             if p.is_socket()), None), 'headless compositor')
            env['WAYLAND_DISPLAY'] = display.name
        else:
            env.update(SDL_VIDEODRIVER='x11', XDG_SESSION_TYPE='x11', QT_QPA_PLATFORM='xcb')
            display = Path(temp) / 'display'
            with display.open('wb') as number:
                launch('display', ['Xvfb', '-displayfd', str(number.fileno()),
                                   '-screen', '0', '320x240x24', '-nolisten', 'tcp'],
                       pass_fds=(number.fileno(),))
            env['DISPLAY'] = ':' + wait_for(lambda: display.read_text().strip(), 'Xvfb')
        launch('pulse', ['pulseaudio', '-n', '--daemonize=no', '--exit-idle-time=-1',
                         '-L', f'module-native-protocol-unix socket={temp}/audio.sock auth-anonymous=1',
                         '-L', 'module-null-sink sink_name=fthr_test rate=48000 channels=2'])
        wait_for(lambda: Path(temp, 'audio.sock').is_socket(), 'private PulseAudio server')
        launch('audio', ['ffmpeg', '-nostdin', '-loglevel', 'error', '-re', '-f', 'lavfi',
                         '-i', 'sine=frequency=440:sample_rate=48000', '-f', 'pulse',
                         '-device', 'fthr_test', 'tone'])
        launch('pattern', ['ffplay', '-loglevel', 'error', '-an', '-fs', '-f', 'lavfi',
                           '-i', 'testsrc2=size=320x240:rate=15'])
        if app:
            recording, replay = run_app(launch, engine, output, env)
            verify_outputs(recording, replay)
            return
        monitor = 'HEADLESS-1' if wayland else '@x11:0,0,320,240'
        proc = launch('engine', [engine, '15', '6', '320', '240', '1500', '0', '0', '0',
                                 '0', monitor, '0', '4', '0', '1', '0', '0', '4'])
        bridge = CaptureBridge()
        stack.callback(bridge.shutdown)
        wait_for(lambda: mapping.exists() and bridge.initialize(), 'capture bridge')
        wait_for(lambda: bridge.get_status().get('frames_captured', 0) >= 30, 'capture frames')
        recording, replay = output / 'manual.mp4', output / 'replay.mp4'

        def expect(reader, consumer, kind):
            def check():
                reply = reader()
                if reply and reply[0] == 'error':
                    raise RuntimeError(reply[1])
                if reply and reply[0] == kind:
                    return consumer()
                if proc.poll() is not None:
                    raise RuntimeError(f'Engine exited with {proc.returncode}')
                return False
            wait_for(check, kind)

        if not bridge.start_manual_recording(str(recording)):
            raise RuntimeError('Manual recording command rejected')
        expect(bridge.peek_manual_recording_response, bridge.consume_manual_recording_response, 'started')
        time.sleep(4)
        if not bridge.get_status()['is_recording'] or not bridge.save_clip(str(replay), 2):
            raise RuntimeError('Could not submit a replay during recording')
        expect(bridge.peek_save_response, bridge.consume_save_response, 'saved')
        time.sleep(2)
        if not bridge.get_status()['is_recording'] or not bridge.stop_manual_recording():
            raise RuntimeError('Manual recording stopped during replay save')
        expect(bridge.peek_manual_recording_response, bridge.consume_manual_recording_response, 'stopped')
        if not bridge.request_engine_shutdown() or proc.wait(timeout=10):
            raise RuntimeError('Engine shutdown failed')
        verify_outputs(recording, replay)


def verify_outputs(recording, replay):
    for path, minimum in ((replay, 1.8), (recording, 5.0)):
        info = json.loads(subprocess.check_output(
            ['ffprobe', '-v', 'error', '-show_streams', '-of', 'json', path]))
        streams = {stream['codec_type']: stream for stream in info['streams']}
        durations = [float(streams[kind]['duration']) for kind in ('video', 'audio')]
        if min(durations) < minimum or abs(durations[0] - durations[1]) > 0.4:
            raise RuntimeError(f'{path.name} has unexpected video/audio durations {durations}')
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-i', path,
                        '-map', '0:v:0', '-map', '0:a:0', '-f', 'null', '-'], check=True)
        pcm = subprocess.check_output(['ffmpeg', '-nostdin', '-v', 'error', '-i', path,
                                       '-map', '0:a:0', '-f', 's16le', '-'])
        if max(memoryview(pcm).cast('h'), default=0) < 256:
            raise RuntimeError(f'{path.name} contains no test tone')
        print(f'{path.name}: video {durations[0]:.3f}s, audio {durations[1]:.3f}s')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('engine', type=Path)
    parser.add_argument('--app', action='store_true', help='drive a complete app through its hotkey socket')
    parser.add_argument('--wayland', action='store_true', help='use a private headless Sway session')
    parser.add_argument('output', type=Path, help='new directory for logs and both MP4 files')
    args = parser.parse_args()
    run(args.engine.resolve(), args.output.resolve(), args.app, args.wayland)
