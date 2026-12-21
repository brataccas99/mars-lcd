"""Manage the current user's Mars LCD shortcut in Windows Startup."""

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import subprocess
from uuid import UUID


STARTUP_FOLDER_ID = UUID("b97d20bb-f46a-4c97-ba10-5e3608430854")
SHORTCUT_NAME = "Mars LCD.lnk"

UPDATE_SHORTCUT = r"""
$ErrorActionPreference = 'Stop'
try {
    $path = $env:MARS_LCD_SHORTCUT
    $target = $env:MARS_LCD_EXECUTABLE
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($path)
    $description = 'Start the Mars LCD case display controls in the notification area'
    $legacy = 'Start the Mars LCD case display dashboard for this user'
    $managed = $shortcut.TargetPath -ieq $target -or $shortcut.Description -in @($description, $legacy)
    if ([IO.File]::Exists($path) -and -not $managed) {
        throw 'A different application uses the Mars LCD Startup shortcut name.'
    }
    if ($env:MARS_LCD_START_WITH_WINDOWS -eq '1') {
        $shortcut.TargetPath = $target
        $shortcut.Arguments = '--background'
        $shortcut.WorkingDirectory = [IO.Path]::GetDirectoryName($target)
        $shortcut.Description = $description
        $shortcut.Save()
        $saved = $shell.CreateShortcut($path)
        if ($saved.TargetPath -ine $target -or $saved.Arguments -ne '--background') {
            throw 'Windows did not save the requested Startup shortcut.'
        }
    } else {
        [IO.File]::Delete($path)
    }
    exit 0
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
"""


def startup_folder():
    shell = ctypes.WinDLL("shell32")
    shell.SHGetKnownFolderPath.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE,
                                          ctypes.POINTER(ctypes.c_wchar_p)]
    shell.SHGetKnownFolderPath.restype = ctypes.c_long
    ole = ctypes.WinDLL("ole32")
    ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole.CoTaskMemFree.restype = None
    identifier = (ctypes.c_ubyte * 16).from_buffer_copy(STARTUP_FOLDER_ID.bytes_le)
    result = ctypes.c_wchar_p()
    status = shell.SHGetKnownFolderPath(ctypes.byref(identifier), 0, None, ctypes.byref(result))
    try:
        if status != 0 or not result.value:
            raise OSError(f"Windows could not locate the Startup folder (0x{status & 0xFFFFFFFF:08X})")
        return Path(result.value)
    finally:
        if result:
            ole.CoTaskMemFree(ctypes.cast(result, ctypes.c_void_p))


class StartupShortcut:
    def __init__(self, executable, folder=None):
        self.executable = Path(executable).resolve()
        self.shortcut = (Path(folder) if folder is not None else startup_folder()) / SHORTCUT_NAME

    def enabled(self):
        return self.shortcut.is_file()

    def set_enabled(self, enabled):
        powershell = Path(os.environ["SystemRoot"]) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        if enabled and not self.executable.is_file():
            raise OSError("The Mars LCD executable is missing")
        environment = os.environ.copy()
        environment.update(MARS_LCD_SHORTCUT=str(self.shortcut), MARS_LCD_EXECUTABLE=str(self.executable),
                           MARS_LCD_START_WITH_WINDOWS="1" if enabled else "0")
        result = subprocess.run(
            [str(powershell), "-NoProfile", "-NonInteractive", "-Command", UPDATE_SHORTCUT],
            env=environment, capture_output=True, timeout=8, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if result.returncode:
            raise OSError(result.stderr.decode(errors="replace").strip() or "Windows could not update the Startup shortcut")
        if self.enabled() != enabled:
            raise OSError("The Startup shortcut did not match the requested setting")
