"""Resolve local X11 capture targets using the server's X-Resource client PID."""

from contextlib import closing
import os
from pathlib import Path
import sys

from core.x11_monitor import is_native_x11_session


def native_x11():
    return sys.platform.startswith('linux') and is_native_x11_session()


def supports_window_identity():
    return sys.platform == 'win32' or native_x11()


def _property(dpy, window, name):
    atom = dpy.intern_atom(name, only_if_exists=True)
    return window.get_full_property(atom, 0) if atom else None


def _read_window(dpy, window, own_pid):
    from Xlib import X
    from Xlib.ext import res
    from core.game_detector import GameWindow

    root = dpy.screen().root
    if window.id == root.id or window.get_attributes().map_state != X.IsViewable:
        return None
    owners = dpy.res_query_client_ids([{'client': window.id, 'mask': res.LocalClientPIDMask}])
    pid = next((int(item.value[0]) for item in owners.ids
                if item.spec.mask & res.LocalClientPIDMask and len(item.value) == 1), 0)
    if not pid or pid == (own_pid or os.getpid()):
        return None
    proc = Path('/proc') / str(pid)
    created = int((proc / 'stat').read_text().rsplit(')', 1)[1].split()[19])
    path = os.readlink(proc / 'exe')
    classes = window.get_wm_class() or ()
    utf8_title = _property(dpy, window, '_NET_WM_NAME')
    title = (bytes(utf8_title.value).decode('utf-8', 'replace') if utf8_title is not None
             else window.get_wm_name())
    if not title or not classes or not os.path.isabs(path) or path.endswith(' (deleted)'):
        return None
    geometry = window.get_geometry()
    coords = root.translate_coords(window, 0, 0)
    state = _property(dpy, window, '_NET_WM_STATE')
    fullscreen = bool(state and dpy.intern_atom('_NET_WM_STATE_FULLSCREEN') in state.value)
    return GameWindow(hwnd=window.id, pid=pid, title=str(title), exe_path=path,
                      exe_name=Path(path).name, class_name=str(classes[-1]),
                      process_created=created, left=coords.x, top=coords.y,
                      right=coords.x + geometry.width, bottom=coords.y + geometry.height,
                      monitor_width=dpy.screen().width_in_pixels,
                      monitor_height=dpy.screen().height_in_pixels, is_fullscreen=fullscreen)


def query_windows(*, xid=None, foreground=False, own_pid=None):
    if not native_x11():
        return []
    try:
        from Xlib import display, error
        with closing(display.Display()) as dpy:
            if not dpy.has_extension('X-Resource'):
                return []
            root = dpy.screen().root
            if xid is not None:
                ids = [xid]
            elif foreground:
                active = _property(dpy, root, '_NET_ACTIVE_WINDOW')
                ids = active.value[:1] if active is not None else [getattr(
                    dpy.get_input_focus().focus, 'id', 0)]
            else:
                clients = _property(dpy, root, '_NET_CLIENT_LIST_STACKING')
                ids = clients.value if clients is not None else [w.id for w in root.query_tree().children]
            found = []
            for wid in ids:
                if not wid:
                    continue
                try:
                    window = dpy.create_resource_object('window', int(wid))
                    info = _read_window(dpy, window, own_pid)
                    if info is not None:
                        found.append(info)
                except (error.XError, OSError, ValueError, IndexError):
                    continue  # A closed window or process can vanish during lookup.
            return found
    except (ImportError, OSError, ValueError):
        return []
    except Exception:
        # Xlib uses separate exceptions for a failed connection and a closed display.
        return []


def open_visualizer(dpy, xid, identity):
    """Sample the selected window's backing pixmap, including when it is covered."""
    from Xlib import X, error
    from Xlib.ext import composite
    import numpy as np
    from core.source_authority import identity_matches

    window = dpy.create_resource_object('window', xid)
    initial = _read_window(dpy, window, None)
    if not identity_matches(identity, initial) or not dpy.has_extension('Composite'):
        raise ValueError('The selected X11 window is unavailable')
    dpy.composite_query_version()
    caught = error.CatchError()
    window.composite_redirect_window(composite.RedirectAutomatic, onerror=caught)
    pixmap = window.composite_name_window_pixmap(onerror=caught)
    dpy.sync()
    if caught.get_error() or not identity_matches(identity, _read_window(dpy, window, None)):
        raise ValueError('The selected window could not be redirected')
    visual_id = window.get_attributes().visual
    visual = next((v for depth in dpy.screen().allowed_depths for v in depth.visuals
                   if v.visual_id == visual_id), None)
    if (visual is None or dpy.display.info.image_byte_order != X.LSBFirst
            or (visual.red_mask, visual.green_mask, visual.blue_mask) != (0xff0000, 0xff00, 0xff)):
        raise ValueError('Unsupported X11 window pixel format')
    geometry = window.get_geometry()
    width, height = initial.width, initial.height
    if not (0 < width <= 4096 and 0 < height <= 4096):
        raise ValueError('Unsupported overlay dimensions')

    def capture():
        live = _read_window(dpy, window, None)
        if not identity_matches(identity, live) or (live.width, live.height) != (width, height):
            return None
        image = pixmap.get_image(geometry.border_width, geometry.border_width,
                                 width, height, X.ZPixmap, 0xffffffff)
        if image is None or len(image.data) != width * height * 4:
            return None
        return np.frombuffer(image.data, dtype=np.uint8).reshape(height, width, 4)[:, :, :3].copy()

    return capture
