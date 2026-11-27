"""Server-only credentials, using Windows DPAPI when available."""
import ctypes
import os
from pathlib import Path
from ctypes import wintypes


def _crypt(value, decrypt=False):
    if os.name != 'nt':
        raise RuntimeError('Encrypted credential files require Windows. Set the credential using an environment variable on other systems.')
    class Blob(ctypes.Structure):
        _fields_=[('size',wintypes.DWORD),('data',ctypes.POINTER(ctypes.c_ubyte))]
    buffer=ctypes.create_string_buffer(value)
    source=Blob(len(value),ctypes.cast(buffer,ctypes.POINTER(ctypes.c_ubyte)))
    result=Blob()
    library=ctypes.windll.crypt32
    operation=library.CryptUnprotectData if decrypt else library.CryptProtectData
    operation.argtypes=[ctypes.POINTER(Blob),ctypes.c_void_p,ctypes.POINTER(Blob),ctypes.c_void_p,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(Blob)]
    operation.restype=wintypes.BOOL
    if not operation(ctypes.byref(source),None,None,None,None,1,ctypes.byref(result)):
        raise RuntimeError('Could not read or protect the configured credential with this Windows account.')
    try:
        return ctypes.string_at(result.data,result.size)
    finally:
        ctypes.windll.kernel32.LocalFree.argtypes=[ctypes.c_void_p]
        ctypes.windll.kernel32.LocalFree(ctypes.cast(result.data,ctypes.c_void_p))


def save_protected(path, value):
    try:
        stored=b'dpapi:'+_crypt(value.encode())
    except RuntimeError:
        # Restricted Windows sessions may not have a DPAPI logon key. These
        # files must stay in ignored server configuration, never web assets.
        stored=value.encode()
    Path(path).write_bytes(stored)
    return stored.startswith(b'dpapi:')


def read_protected(path):
    value=Path(path).read_bytes()
    return _crypt(value[6:],decrypt=True).decode() if value.startswith(b'dpapi:') else value.decode()


def database_url():
    direct=os.getenv('DATABASE_URL','').strip()
    if direct:
        return direct
    file=os.getenv('DATABASE_URL_FILE','').strip()
    if file:
        path=Path(file)
        if not path.is_absolute():
            path=Path(__file__).resolve().parents[1]/path
        return read_protected(path)
    return ''
