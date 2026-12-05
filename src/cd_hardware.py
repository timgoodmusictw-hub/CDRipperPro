"""唯讀 MMC 能力查詢原型；不把 C2 支援宣告當成品質掃描或無損證明。"""
import ctypes
import hashlib
import os
import re
import struct
from utils import get_cd_drives


def parse_cd_read_feature(data):
    if len(data) < 8: raise ValueError('MMC 回應表頭不完整')
    size = int.from_bytes(data[:4], 'big')+4
    if size < 8 or size > len(data): raise ValueError('MMC 回應被截斷或長度不正確')
    position = 8
    while position < size:
        if position+4 > size: raise ValueError('MMC 功能表頭不完整')
        feature, flags, length = struct.unpack_from('>HBB', data, position)
        end = position+4+length
        if end > size: raise ValueError('MMC 功能資料不完整')
        if feature == 0x001e:
            if length < 4: raise ValueError('CD Read 功能資料過短')
            return dict(status='capability_reported', c2_error_data_declared=bool(data[position+4] & 2),
                        current=bool(flags & 1), c1_scan='backend_not_implemented', c2_scan='not_implemented',
                        reliability_validated=False)
        position = end
    return dict(status='not_reported', c2_error_data_declared=None, c1_scan='backend_not_implemented',
                c2_scan='not_implemented', reliability_validated=False)


def c2_sample_result(data, lba):
    if len(data) != 2648: raise ValueError('單扇區 RawWithC2 回傳長度不符')
    raw = data[2352:]
    return dict(status='raw_returned_unvalidated', lba=lba, sampled_sectors=1, raw_c2_bytes=len(raw),
                raw_c2_sha256=hashlib.sha256(raw).hexdigest(), raw_c2_hex=raw.hex(),
                health_conclusion='not_evaluated', full_disc_scan=False)


def probe_drive(drive, lba=None):
    if os.name != 'nt': return dict(status='unsupported_platform')
    if not re.fullmatch(r'[A-Za-z]:', drive) or drive.upper() not in get_cd_drives():
        raise ValueError('能力查詢只接受目前的光碟機代號')
    if lba is not None and (type(lba) is not int or not 0 <= lba <= 1000000): raise ValueError('C2 測試扇區不正確')
    class Request(ctypes.Structure):
        _fields_ = [('feature', ctypes.c_uint32), ('request_type', ctypes.c_uint32), ('reserved', ctypes.c_void_p*2)]
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                                  ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    kernel.CreateFileW.restype = ctypes.c_void_p
    kernel.DeviceIoControl.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32,
                                      ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p]
    kernel.DeviceIoControl.restype = ctypes.c_int
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.CreateFileW('\\\\.\\'+drive, 0x80000000, 3, None, 3, 0, None)
    if handle == ctypes.c_void_p(-1).value: raise ctypes.WinError(ctypes.get_last_error())
    try:
        request = Request(0x001e, 2)
        output = ctypes.create_string_buffer(4096)
        received = ctypes.c_uint32()
        if not kernel.DeviceIoControl(handle, 0x24058, ctypes.byref(request), ctypes.sizeof(request),
                                      output, len(output), ctypes.byref(received), None):
            raise ctypes.WinError(ctypes.get_last_error())
        result = parse_cd_read_feature(output.raw[:received.value])
        if lba is not None and result.get('c2_error_data_declared'):
            class RawRead(ctypes.Structure):
                _fields_ = [('disk_offset', ctypes.c_int64), ('sector_count', ctypes.c_uint32), ('track_mode', ctypes.c_uint32)]
            raw = RawRead(lba*2048, 1, 4)
            sample = ctypes.create_string_buffer(2648)
            try:
                if not kernel.DeviceIoControl(handle, 0x2403e, ctypes.byref(raw), ctypes.sizeof(raw),
                                              sample, len(sample), ctypes.byref(received), None):
                    raise ctypes.WinError(ctypes.get_last_error())
                result['c2_sample'] = c2_sample_result(sample.raw[:received.value], lba)
            except (OSError, ValueError) as exc:
                result['c2_sample'] = dict(status='unavailable', reason=str(exc), full_disc_scan=False)
        return result
    finally:
        kernel.CloseHandle(handle)
