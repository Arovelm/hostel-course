import base64
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import tempfile

from backend import RuleError


class Blob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]


def crypt(data, protect, machine_scope=False):
    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source = Blob(len(data), buffer)
    result = Blob()
    api = ctypes.WinDLL('crypt32', use_last_error=True)
    release = ctypes.WinDLL('kernel32').LocalFree
    release.argtypes = [ctypes.c_void_p]
    transform = api.CryptProtectData if protect else api.CryptUnprotectData
    if not transform(ctypes.byref(source), None, None, None, None, 5 if machine_scope else 1, ctypes.byref(result)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        release(result.data)


def config_path():
    return Path(os.environ['LOCALAPPDATA']) / 'Hostel' / 'db.json'


def save_config(port, password):
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = password.encode('utf-8')
    try:
        protected = crypt(data, True)
    except OSError as exc:
        if exc.winerror != 2:
            raise
        protected = crypt(data, True, machine_scope=True)
    encrypted = base64.b64encode(protected).decode('ascii')
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump({'port': port, 'password': encrypted}, file)
            file.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def load_config():
    config = {'host': '127.0.0.1', 'database': 'hostel_course', 'user': 'hostel_app'}
    try:
        if 'HOSTEL_DB_PASSWORD' in os.environ:
            return dict(config, port=int(os.environ.get('HOSTEL_DB_PORT', '3306')),
                        password=os.environ['HOSTEL_DB_PASSWORD'])
        saved = json.loads(config_path().read_text(encoding='utf-8'))
        return dict(config, port=int(saved['port']),
                    password=crypt(base64.b64decode(saved['password'], validate=True), False).decode('utf-8'))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise RuleError('Подключение к базе не настроено. Запустите Configure.exe.') from exc
