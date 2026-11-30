"""Read the MAIN (primary) monitor's resolution and refresh rate from Windows. Standard library only.

primary_monitor() returns (width, height, refresh_hz), or None when it cannot be read (not Windows, no display).
The primary monitor is the one Windows marks as "main display" in Settings > System > Display.
"""
import ctypes
import os
from ctypes import wintypes

ENUM_CURRENT_SETTINGS = -1
DISPLAY_DEVICE_PRIMARY_DEVICE = 0x00000004
SM_CXSCREEN, SM_CYSCREEN = 0, 1


class DISPLAY_DEVICEW(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("DeviceName", wintypes.WCHAR * 32),
                ("DeviceString", wintypes.WCHAR * 128), ("StateFlags", wintypes.DWORD),
                ("DeviceID", wintypes.WCHAR * 128), ("DeviceKey", wintypes.WCHAR * 128)]


class DEVMODEW(ctypes.Structure):
    _fields_ = [("dmDeviceName", wintypes.WCHAR * 32), ("dmSpecVersion", wintypes.WORD),
                ("dmDriverVersion", wintypes.WORD), ("dmSize", wintypes.WORD), ("dmDriverExtra", wintypes.WORD),
                ("dmFields", wintypes.DWORD), ("dmUnion", ctypes.c_byte * 16),
                ("dmColor", ctypes.c_short), ("dmDuplex", ctypes.c_short), ("dmYResolution", ctypes.c_short),
                ("dmTTOption", ctypes.c_short), ("dmCollate", ctypes.c_short),
                ("dmFormName", wintypes.WCHAR * 32), ("dmLogPixels", wintypes.WORD),
                ("dmBitsPerPel", wintypes.DWORD), ("dmPelsWidth", wintypes.DWORD), ("dmPelsHeight", wintypes.DWORD),
                ("dmDisplayFlags", wintypes.DWORD), ("dmDisplayFrequency", wintypes.DWORD),
                ("dmICMMethod", wintypes.DWORD), ("dmICMIntent", wintypes.DWORD), ("dmMediaType", wintypes.DWORD),
                ("dmDitherType", wintypes.DWORD), ("dmReserved1", wintypes.DWORD), ("dmReserved2", wintypes.DWORD),
                ("dmPanningWidth", wintypes.DWORD), ("dmPanningHeight", wintypes.DWORD)]


def primary_monitor():
    if os.name != "nt":
        return None
    try:
        user32 = ctypes.windll.user32
        name = None
        i = 0
        while True:
            dd = DISPLAY_DEVICEW()
            dd.cb = ctypes.sizeof(dd)
            if not user32.EnumDisplayDevicesW(None, i, ctypes.byref(dd), 0):
                break
            if dd.StateFlags & DISPLAY_DEVICE_PRIMARY_DEVICE:
                name = dd.DeviceName
                break
            i += 1
        if name is None:
            return None
        dm = DEVMODEW()
        dm.dmSize = ctypes.sizeof(dm)
        if not user32.EnumDisplaySettingsW(name, ENUM_CURRENT_SETTINGS, ctypes.byref(dm)):
            return None
        hz = int(dm.dmDisplayFrequency)
        w, h = int(dm.dmPelsWidth), int(dm.dmPelsHeight)
        if w < 16 or h < 16:
            return None
        return w, h, hz if hz > 1 else None
    except Exception:
        return None


if __name__ == "__main__":
    print(primary_monitor())
