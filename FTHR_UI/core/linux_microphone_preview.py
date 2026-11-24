"""Settings meter and loopback for the selected PulseAudio endpoint."""
from dataclasses import dataclass
from PySide6.QtCore import QProcess


@dataclass(frozen=True)
class LinuxMicrophone:
    engine: str
    endpoint_id: str


class LinuxMicrophonePreview:
    def __init__(self, parent, source, gain, *, meter=None):
        self.process = QProcess(parent)
        self.meter = meter
        self.process.setProgram(source.engine)
        self.process.setArguments(['--preview-microphone', source.endpoint_id,
                                   'listen' if meter is None else 'meter', str(gain)])
        if meter is not None:
            self.process.readyReadStandardOutput.connect(self._levels)

    def _levels(self):
        while self.process.canReadLine():
            line = bytes(self.process.readLine(128))
            try:
                self.meter(float(line))
            except ValueError:
                continue  # Ignore non-level output from the native preview.

    def start(self):
        self.process.start()

    def set_gain(self, gain):
        if self.process.state() == QProcess.ProcessState.Running:
            self.process.write(bytes([max(0, min(200, int(gain)))]))

    def stop(self):
        self.process.terminate()
        if not self.process.waitForFinished(250):
            self.process.kill()
            self.process.waitForFinished(250)

    def close(self):
        self.process.deleteLater()
