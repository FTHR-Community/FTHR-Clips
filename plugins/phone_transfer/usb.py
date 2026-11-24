"""USB/MTP transfers using the Windows Portable Devices API (PortableDeviceApi.h).

All COM objects belong to the calling worker thread. The only persisted identifier
is the device path; MTP object IDs are resolved anew for every connection.
"""
import ctypes as c
import os
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID

PTR = c.c_void_p
DWORD = c.c_uint32
U64 = c.c_uint64
WSTR = c.c_wchar_p
REF = c.byref
OLE = c.windll.ole32 if os.name == "nt" else None


class Guid(c.Structure):
    _fields_ = [("data", c.c_ubyte * 16)]

    @classmethod
    def parse(cls, value):
        return cls.from_buffer_copy(UUID(value).bytes_le)


class Key(c.Structure):
    _fields_ = [("fmtid", Guid), ("pid", DWORD)]


def obj_key(pid):
    return Key(Guid.parse("ef6b490d-5cd8-437a-affc-da8b60ee4a3c"), pid)


PARENT, NAME, FORMAT, TYPE, SIZE, FILENAME = map(obj_key, (3, 4, 6, 7, 11, 12))
STORAGE_TYPE = Key(Guid.parse("01a3057a-74d6-4e80-bea7-dc4c212ce50a"), 2)
FOLDER = Guid.parse("27e2e392-a111-48e0-ab0c-e17705a05f85")
VIDEO = Guid.parse("9261b03c-3d78-4519-85e3-02c5e1f50bb9")
FORMAT_SUFFIX = "-ae6c-4804-98ba-c57b46965fe7"
MP4 = Guid.parse("b9820000" + FORMAT_SUFFIX)
FOLDER_FORMAT = Guid.parse("30010000" + FORMAT_SUFFIX)
MANAGER = ("0af10cec-2ecd-4b92-9581-34f6ae0637f3", "a1567595-4c2f-4574-a6fa-ecef917b9a40")
DEVICE = ("f7c0039a-4762-488a-b4b3-760ef9a1ba9b", "625e2df8-6392-4cf0-9ad1-3cfa5f17775c")
VALUES = ("0c15d503-d017-47ce-9016-7b3f978721cc", "6848f6f2-3155-4f86-b6f5-263eeeab3143")
KEYS = ("de2d022d-2480-43be-97f0-d1fa2cf98f4f", "dada2357-e0ad-492e-98db-dd61c53ba353")


def checked(hr):
    if hr < 0:
        raise OSError(f"USB transfer failed (0x{hr & 0xffffffff:08X}). Check the cable and unlock the phone.")


def take_string(pointer):
    try:
        return c.wstring_at(pointer)
    finally:
        OLE.CoTaskMemFree(c.cast(pointer, PTR))


class Interface:
    """Own one COM reference. Slot numbers below match the Windows SDK interfaces."""

    def __init__(self):
        self.ptr = PTR()

    def call(self, slot, types=(), *args):
        vtable = c.cast(self.ptr, c.POINTER(c.POINTER(PTR))).contents
        method = c.WINFUNCTYPE(c.c_long, PTR, *types)(vtable[slot])
        hr = method(self.ptr, *args)
        checked(hr)
        return hr

    def close(self):
        if self.ptr:
            self.call(2)  # IUnknown::Release
            self.ptr = PTR()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def create(ids):
    obj = Interface()
    cls, iid = map(Guid.parse, ids)
    checked(OLE.CoCreateInstance(REF(cls), None, 1, REF(iid), REF(obj.ptr)))
    return obj


@contextmanager
def apartment():
    if not OLE:
        raise OSError("USB transfers require Windows.")
    hr = OLE.CoInitializeEx(None, 0)
    # A Qt UI thread may already be STA. Only balance our own S_OK/S_FALSE.
    if hr != -2147417850:  # RPC_E_CHANGED_MODE
        checked(hr)
    try:
        yield
    finally:
        if hr >= 0:
            OLE.CoUninitialize()


def devices():
    with apartment(), create(MANAGER) as manager:
        count = DWORD()
        manager.call(3, (PTR, PTR), None, REF(count))
        entries = (PTR * count.value)()
        manager.call(3, (PTR, PTR), entries, REF(count))
        paths = [take_string(p) for p in entries if p]
        found = []
        for path in paths:
            if not path.lower().startswith(r"\\?\usb#"):
                continue
            length = DWORD()
            manager.call(5, (WSTR, PTR, PTR), path, None, REF(length))
            buf = c.create_unicode_buffer(max(1, length.value))
            manager.call(5, (WSTR, PTR, PTR), path, buf, REF(length))
            found.append((path, buf.value))
        return found


def children(content, parent):
    with Interface() as enum:
        content.call(3, (DWORD, WSTR, PTR, PTR), 0, parent, None, REF(enum.ptr))
        while True:
            ids = (PTR * 32)()
            count = DWORD()
            enum.call(3, (DWORD, PTR, PTR), len(ids), ids, REF(count))
            if not count.value:
                break
            yield from [take_string(ids[i]) for i in range(count.value)]


def read_values(props, object_id, keys):
    values = Interface()
    props.call(5, (WSTR, PTR, PTR), object_id, keys.ptr, REF(values.ptr))
    return values


def read_name(values):
    for key in (FILENAME, NAME):
        out = PTR()
        try:
            values.call(8, (PTR, PTR), REF(key), REF(out))
            return take_string(out)
        except OSError:
            continue
    return ""


def set_object(values, parent, name, kind, fmt):
    for key, value in ((PARENT, parent), (NAME, name), (FILENAME, name)):
        values.call(7, (PTR, WSTR), REF(key), value)
    for key, value in ((TYPE, kind), (FORMAT, fmt)):
        values.call(27, (PTR, PTR), REF(key), REF(value))


def check_cancel(cancel):
    if cancel.is_set():
        raise InterruptedError("Transfer cancelled.")


def entries(content, props, keys, parent, cancel):
    result = {}
    for object_id in children(content, parent):
        check_cancel(cancel)
        with read_values(props, object_id, keys) as values:
            result[read_name(values).casefold()] = object_id
    return result


def find_folder(content, props, keys, parent, name, cancel):
    existing = entries(content, props, keys, parent, cancel).get(name.casefold())
    if existing:
        return existing
    with create(VALUES) as values:
        set_object(values, parent, name, FOLDER, FOLDER_FORMAT)
        result = PTR()
        content.call(6, (PTR, PTR), values.ptr, REF(result))
        return take_string(result)


def destination(content, props, keys, cancel):
    stores = []
    for oid in children(content, "DEVICE"):
        with read_values(props, oid, keys) as values:
            storage = DWORD()
            try:
                values.call(10, (PTR, PTR), REF(STORAGE_TYPE), REF(storage))
            except OSError:
                continue
            if storage.value in (0, 3, 4):
                stores.append((storage.value != 3, oid))
    if not stores:
        raise OSError("Unlock the phone and choose File transfer under USB.")
    movies = find_folder(content, props, keys, min(stores)[1], "Movies", cancel)
    return find_folder(content, props, keys, movies, "FTHR Clips", cancel)


def send(device_id, path, progress, cancel):
    check_cancel(cancel)
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError("The clip is no longer available.")
    with apartment(), create(DEVICE) as dev, create(VALUES) as client, Interface() as content, Interface() as props, create(KEYS) as keys:
        dev.call(3, (WSTR, PTR), device_id, client.ptr)
        dev.call(5, (PTR,), REF(content.ptr))
        content.call(4, (PTR,), REF(props.ptr))
        for key in (NAME, FILENAME, STORAGE_TYPE, SIZE):
            keys.call(5, (PTR,), REF(key))
        folder = destination(content, props, keys, cancel)
        names = entries(content, props, keys, folder, cancel)
        name = path.name
        suffix = 2
        while name.casefold() in names:
            name = f"{path.stem} ({suffix}){path.suffix}"
            suffix += 1
        with path.open("rb") as source, create(VALUES) as values, Interface() as stream:
            size = os.fstat(source.fileno()).st_size
            fmt = MP4 if path.suffix.lower() == ".mp4" else Guid.parse("30000000" + FORMAT_SUFFIX)
            set_object(values, folder, name, VIDEO, fmt)
            values.call(13, (PTR, U64), REF(SIZE), size)
            optimal = DWORD()
            check_cancel(cancel)
            content.call(7, (PTR, PTR, PTR, PTR), values.ptr, REF(stream.ptr), REF(optimal), None)
            try:
                sent = 0
                chunk_size = min(max(optimal.value, 65536), 1024 * 1024)
                while sent < size:
                    check_cancel(cancel)
                    data = source.read(min(size - sent, chunk_size))
                    if not data:
                        raise OSError("The source clip changed during transfer.")
                    written = DWORD()
                    stream.call(4, (c.c_char_p, DWORD, PTR), data, len(data), REF(written))
                    if written.value != len(data):
                        raise OSError("The phone could not store the complete clip.")
                    sent += written.value
                    progress(sent, size)
                check_cancel(cancel)
                stream.call(8, (DWORD,), 0)  # IStream::Commit
            except BaseException:
                try:
                    stream.call(9)  # IStream::Revert
                except OSError:
                    pass
                raise
            with Interface() as portable_stream:
                iid = Guid.parse("88e04db3-1012-4d64-9996-f703a950d3f4")
                stream.call(0, (PTR, PTR), REF(iid), REF(portable_stream.ptr))
                result = PTR()
                portable_stream.call(14, (PTR,), REF(result))
                saved_id = take_string(result)
            with read_values(props, saved_id, keys) as saved:
                actual_size = U64()
                saved.call(14, (PTR, PTR), REF(SIZE), REF(actual_size))
                if actual_size.value != size:
                    raise OSError("The phone reported an incomplete file.")
    return name


