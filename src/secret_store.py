"""以 Windows DPAPI 加密保存個人憑證（例如 Discogs token）。

加密結果只有同一個 Windows 使用者帳號能解開；設定檔被複製或分享時不會洩漏原文。
非 Windows 環境無 DPAPI，改以標記為 plain 的方式保存。
"""
import base64
import ctypes
import sys
from ctypes import wintypes

_ENTROPY = b'CDRipperPro secret v1'


class _Blob(ctypes.Structure):
    _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_char))]


def _blob(data):
    buffer = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))), buffer


def _crypt(function, data):
    source, keep = _blob(data)
    entropy, keep_entropy = _blob(_ENTROPY)
    output = _Blob()
    # CRYPTPROTECT_UI_FORBIDDEN = 0x1：不跳出任何提示
    if not function(ctypes.byref(source), None, ctypes.byref(entropy), None, None, 0x1, ctypes.byref(output)):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(output.pbData, output.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(output.pbData)


def protect(text):
    """回傳可放進 JSON 的加密字串；空字串代表未設定。"""
    if not text:
        return ''
    data = text.encode('utf-8')
    if sys.platform != 'win32':
        return 'plain:' + base64.b64encode(data).decode('ascii')
    crypt = ctypes.windll.crypt32.CryptProtectData
    return 'dpapi:' + base64.b64encode(_crypt(crypt, data)).decode('ascii')


def unprotect(value):
    """解開 protect() 的結果；無法解開（例如換了使用者帳號）時回傳空字串。"""
    if not isinstance(value, str) or not value:
        return ''
    try:
        kind, payload = value.split(':', 1)
        data = base64.b64decode(payload)
        if kind == 'plain':
            return data.decode('utf-8')
        if kind == 'dpapi' and sys.platform == 'win32':
            return _crypt(ctypes.windll.crypt32.CryptUnprotectData, data).decode('utf-8')
    except (ValueError, OSError, UnicodeDecodeError):
        pass
    return ''
