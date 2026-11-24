"""Read mapped game controllers through the desktop's SDL2 runtime."""
import ctypes
import time


_BUTTONS = ('A', 'B', 'X', 'Y', 'Back', None, 'Start', 'LS', 'RS', 'LB', 'RB',
            'DPad Up', 'DPad Down', 'DPad Left', 'DPad Right', 'Share')
_GAMECONTROLLER = 0x2000


class LinuxGamepads:
    def __init__(self):
        self.controllers = {}
        self.next_scan = 0.0
        self.sdl = ctypes.CDLL('libSDL2-2.0.so.0')
        integer, pointer = ctypes.c_int, ctypes.c_void_p
        signatures = {
            'SDL_InitSubSystem': (integer, [ctypes.c_uint32]),
            'SDL_QuitSubSystem': (None, [ctypes.c_uint32]),
            'SDL_SetHint': (integer, [ctypes.c_char_p, ctypes.c_char_p]),
            'SDL_PumpEvents': (None, []),
            'SDL_NumJoysticks': (integer, []),
            'SDL_IsGameController': (integer, [integer]),
            'SDL_JoystickGetDeviceInstanceID': (ctypes.c_int32, [integer]),
            'SDL_GameControllerOpen': (pointer, [integer]),
            'SDL_GameControllerClose': (None, [pointer]),
            'SDL_GameControllerGetAttached': (integer, [pointer]),
            'SDL_GameControllerUpdate': (None, []),
            'SDL_GameControllerGetButton': (ctypes.c_uint8, [pointer, integer]),
            'SDL_GameControllerGetAxis': (ctypes.c_int16, [pointer, integer]),
        }
        for name, (result, args) in signatures.items():
            function = getattr(self.sdl, name)
            function.restype, function.argtypes = result, args
        self.sdl.SDL_SetHint(b'SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS', b'1')
        if self.sdl.SDL_InitSubSystem(_GAMECONTROLLER) < 0:
            raise OSError('SDL2 could not initialize game controllers')

    def poll(self):
        self.sdl.SDL_PumpEvents()
        self.sdl.SDL_GameControllerUpdate()
        for identity, pad in tuple(self.controllers.items()):
            if not self.sdl.SDL_GameControllerGetAttached(pad):
                self.sdl.SDL_GameControllerClose(pad)
                del self.controllers[identity]
        now = time.monotonic()
        if now >= self.next_scan:
            self.next_scan = now + 1.0
            for index in range(self.sdl.SDL_NumJoysticks()):
                identity = self.sdl.SDL_JoystickGetDeviceInstanceID(index)
                if identity >= 0 and identity not in self.controllers and self.sdl.SDL_IsGameController(index):
                    pad = self.sdl.SDL_GameControllerOpen(index)
                    if pad:
                        self.controllers[identity] = pad
        pressed = set()
        for pad in self.controllers.values():
            for index, name in enumerate(_BUTTONS):
                if name and self.sdl.SDL_GameControllerGetButton(pad, index):
                    pressed.add(name)
            for axis, name in ((4, 'LT'), (5, 'RT')):
                if self.sdl.SDL_GameControllerGetAxis(pad, axis) >= 4096:
                    pressed.add(name)
        return pressed

    def close(self):
        for pad in self.controllers.values():
            self.sdl.SDL_GameControllerClose(pad)
        self.controllers.clear()
        self.sdl.SDL_QuitSubSystem(_GAMECONTROLLER)
