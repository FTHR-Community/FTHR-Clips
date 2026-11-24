"""Exercise the Linux engine and UI bridge on a private virtual display and audio sink."""

import argparse
from contextlib import ExitStack
import json
import math
import os
from pathlib import Path
import signal
import shutil
import select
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


def run_app(launch, app, output, env, separated):
    home = output / 'home'
    config = home / '.fthr'
    config.mkdir(parents=True)
    clips = output / 'library'
    settings = {'clips_directory': str(clips), 'recording_directory': str(clips / 'Recordings'),
                'clip_length': 5, 'framerate': 30, 'recording_framerate': 30,
                'encoder_pref': 'software', 'mic_device_id': 'fthr_microphone',
                'mic_volume': 50, 'playback_device_id': 'fthr_test',
                'audio_capture_mode': 'separated' if separated else 'combined',
                 'game_detection_enabled': False}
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


def run(engine, output, app=False, wayland=False, separated=False, devices=False, fit=False, program_policy=None, preview=False):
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
                                   '-screen', '0', '1280x800x24' if app else '320x240x24', '-nolisten', 'tcp'],
                       pass_fds=(number.fileno(),))
            env['DISPLAY'] = ':' + wait_for(lambda: display.read_text().strip(), 'Xvfb')
        launch('pulse', ['pulseaudio', '-n', '--daemonize=no', '--exit-idle-time=-1',
                         '-L', f'module-native-protocol-unix socket={temp}/audio.sock auth-anonymous=1',
                         '-L', 'module-null-sink sink_name=fthr_test rate=48000 channels=2',
                         '-L', 'module-null-sink sink_name=fthr_input rate=48000 channels=2',
                         '-L', 'module-remap-source master=fthr_input.monitor source_name=fthr_microphone',
                         *(['-L', 'module-sine sink=fthr_input frequency=997 rate=48000']
                           if program_policy else [])])
        wait_for(lambda: Path(temp, 'audio.sock').is_socket(), 'private PulseAudio server')
        subprocess.run(['pactl', 'set-default-sink', 'fthr_test'], env=env, check=True)
        subprocess.run(['pactl', 'set-default-source', 'fthr_test.monitor'], env=env, check=True)
        if devices:
            subprocess.run(['pactl', 'load-module', 'module-null-sink', 'sink_name=fthr_music'],
                           env=env, check=True, stdout=subprocess.DEVNULL)
            launch('music', ['ffmpeg', '-nostdin', '-loglevel', 'error', '-re', '-f', 'lavfi',
                             '-i', 'sine=frequency=1433:sample_rate=48000', '-f', 'pulse',
                             '-device', 'fthr_music', 'music'])
        def play_tone(name, executable, hz, sink):
            return launch(name, [executable, '-nostdin', '-loglevel', 'error', '-re', '-f', 'lavfi',
                                 '-i', f'sine=frequency={hz}:sample_rate=48000', '-f', 'pulse',
                                 '-device', sink, name])
        if program_policy:
            # The process names are the actual /proc/<pid>/exe identities.
            game = shutil.copy2(shutil.which('ffmpeg'), Path(temp) / 'fthr-game')
            music = shutil.copy2(shutil.which('ffmpeg'), Path(temp) / 'fthr-music')
            play_tone('game', game, 440, 'fthr_test')
            play_tone('music', music, 1433, 'fthr_test')
        else:
            play_tone('microphone', 'ffmpeg', 997, 'fthr_input')
            play_tone('audio', 'ffmpeg', 440, 'fthr_test')
        if preview:
            devices_json = json.loads(subprocess.check_output([engine, '--list-microphones'], env=env))
            ids = [item['endpoint_id'] for item in devices_json['microphones']]
            if 'fthr_microphone' not in ids or any(name.endswith('.monitor') for name in ids):
                raise RuntimeError(f'Unexpected native microphone inventory: {ids}')
            meter = launch('meter', [engine, '--preview-microphone', 'fthr_microphone', 'meter', '100'],
                           stdout=subprocess.PIPE, stdin=subprocess.PIPE, bufsize=0)
            def level(matches):
                if select.select([meter.stdout], [], [], 0.2)[0]:
                    line = meter.stdout.readline()
                    if not line:
                        raise RuntimeError('Native preview exited before producing a meter level')
                    return matches(float(line))
                return False
            wait_for(lambda: level(lambda rms: rms > 0.02), 'selected mic meter')
            meter.stdin.write(bytes([0]))
            wait_for(lambda: level(lambda rms: rms == 0), 'live preview gain update')
            stop(meter)
            subprocess.run(['pactl', 'set-default-sink', 'fthr_test'], env=env, check=True)
            listen = launch('listen', [engine, '--preview-microphone', 'fthr_microphone', 'listen', '50'],
                            stdin=subprocess.PIPE)
            time.sleep(0.3)
            preview_pcm = subprocess.check_output(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'pulse',
                '-i', 'fthr_test.monitor', '-t', '2', '-ac', '1', '-ar', '48000', '-f', 's16le', '-'], env=env)
            samples = memoryview(preview_pcm).cast('h')[-24000:]
            angle = 2 * math.pi * 997 / 48000
            tone = 2 * math.hypot(sum(v * math.cos(i * angle) for i, v in enumerate(samples)),
                                  sum(v * math.sin(i * angle) for i, v in enumerate(samples))) / len(samples)
            if tone < 400:
                raise RuntimeError(f'Selected mic was absent from listening output: {tone}')
            print(f'Native microphone meter gain and listening verified ({tone:.0f} at 997 Hz)')
            stop(listen)
        launch('pattern', ['ffplay', '-loglevel', 'error', '-an', '-fs', '-f', 'lavfi',
                           '-i', 'testsrc2=size=320x240:rate=15'])
        if app:
            recording, replay = run_app(launch, engine, output, env, separated)
            verify_outputs(recording, replay, separated, separated)
            return
        monitor = 'HEADLESS-1' if wayland else '@x11:0,0,320,240'
        proc = launch('engine', [engine, '15', '6', '320', '320' if fit else '240', '1500', '0', '0', '0',
                                 str(int(fit)), monitor, '0', '4', '0', '1', 'fthr_microphone', '50', '4',
                                 '0', '0', '0', '1', '1', str(int(separated or devices)), 'fthr_test', '1',
                                 'Game;fthr_test|Music;fthr_music' if devices else '', str(int(bool(program_policy))),
                                 *({'exclude': ['--audio-exclusions', 'fthr-music'],
                                    'no-backup': ['--keep-system-audio-backup', '0']}.get(program_policy, []))])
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
        if program_policy:
            # A second client from the same executable begins mid-recording.
            play_tone('game-extra', game, 660, 'fthr_test')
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
        verify_outputs(recording, replay, True, separated or devices or bool(program_policy), devices, fit, program_policy)


def verify_outputs(recording, replay, manual_separated, replay_separated, devices=False, fit=False, program_policy=None):
    for path, minimum in ((replay, 1.8), (recording, 5.0)):
        info = json.loads(subprocess.check_output(
            ['ffprobe', '-v', 'error', '-show_streams', '-of', 'json', path]))
        video = next(s for s in info['streams'] if s['codec_type'] == 'video')
        audio = [s for s in info['streams'] if s['codec_type'] == 'audio']
        separated = manual_separated if path == recording else replay_separated
        expected_tracks = ({'backup': 4, 'no-backup': 3, 'exclude': 2}[program_policy]
                           if program_policy else 3 if devices else 2 if separated else 1)
        if len(audio) != expected_tracks:
            raise RuntimeError(f'{path.name} has {len(audio)} audio tracks')
        duration = float(video['duration'])
        if duration < minimum:
            raise RuntimeError(f'{path.name} video is too short ({duration}s)')
        if fit:
            if (video['width'], video['height']) != (320, 320):
                raise RuntimeError('Fit did not retain the requested canvas dimensions')
            frame = subprocess.check_output(['ffmpeg', '-v', 'error', '-ss', '1', '-i', path,
                                             '-frames:v', '1', '-pix_fmt', 'gray', '-f', 'rawvideo', '-'])
            if max(frame[:320*30]) > 8 or max(frame[-320*30:]) > 8 or max(frame[320*50:320*260]) < 128:
                raise RuntimeError('Expected black bars around the 4:3 desktop in a square canvas')
        for index, stream in enumerate(audio):
            if abs(float(stream['duration']) - duration) > 0.4:
                raise RuntimeError(f'{path.name} audio track {index} is out of sync')
            pcm = subprocess.check_output(['ffmpeg', '-nostdin', '-v', 'error', '-xerror',
                                           '-ss', str(duration / 2), '-i', path, '-t', '1',
                                           '-map', f'0:a:{index}', '-ac', '1', '-ar', '48000',
                                           '-f', 's16le', '-'])
            samples = memoryview(pcm).cast('h')
            levels = []
            for hz in ((440, 997, 1433, 660) if program_policy else (440, 997, 1433) if devices else (440, 997)):
                angle = 2 * math.pi * hz / 48000
                real = sum(value * math.cos(angle * i) for i, value in enumerate(samples))
                imag = sum(value * math.sin(angle * i) for i, value in enumerate(samples))
                levels.append(2 * math.hypot(real, imag) / max(1, len(samples)))
            if program_policy:
                handler = stream.get('tags', {}).get('handler_name', '').lower()
                if 'microphone' in handler:
                    expected = {1}
                elif 'fthr-game' in handler:
                    expected = {0, 3}
                elif 'fthr-music' in handler and program_policy != 'exclude':
                    expected = {2}
                elif 'backup' in handler and program_policy == 'backup':
                    expected = {0, 2, 3}
                else:
                    raise RuntimeError(f'Unexpected program track: {handler}')
                if any((value > 350) != (i in expected) for i, value in enumerate(levels)):
                    raise RuntimeError(f'{path.name} {handler}: unexpected tone amplitudes {levels}')
            elif separated:
                target = index
                if devices:
                    handler = stream.get('tags', {}).get('handler_name', '').lower()
                    target = next((i for i, label in enumerate(('game', 'microphone', 'music'))
                                   if label in handler), -1)
                if (target == -1 or levels[target] < 400
                        or any(v > levels[target] * 0.05 for i,v in enumerate(levels) if i != target)):
                    raise RuntimeError(f'{path.name} track {index} has wrong sources: {levels}')
            elif min(levels) < 400:
                raise RuntimeError(f'{path.name} mixed audio lacks a source: {levels}')
            print(f'{path.name}: {duration:.3f}s, track {index}, tone amplitudes {levels}')
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-i', path,
                        '-map', '0:v:0', '-f', 'null', '-'], check=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('engine', type=Path)
    parser.add_argument('--program-policy', choices=('backup', 'no-backup', 'exclude'),
                        help='test passive program monitoring and active-source grouping (engine)')
    parser.add_argument('--preview', action='store_true', help='verify the native mic meter and listen helper')
    parser.add_argument('--fit', action='store_true', help='verify letterboxing on a square canvas (engine)')
    parser.add_argument('--devices', action='store_true', help='verify two named output devices (engine)')
    parser.add_argument('--separated', action='store_true', help='retain independent audio streams')
    parser.add_argument('--app', action='store_true', help='drive a complete app through its hotkey socket')
    parser.add_argument('--wayland', action='store_true', help='use a private headless Sway session')
    parser.add_argument('output', type=Path, help='new directory for logs and both MP4 files')
    args = parser.parse_args()
    run(args.engine.resolve(), args.output.resolve(), args.app, args.wayland, args.separated, args.devices, args.fit, args.program_policy, args.preview)
