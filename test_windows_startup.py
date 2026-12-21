from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from windows_startup import StartupShortcut, startup_folder


@unittest.skipUnless(sys.platform == "win32", "Windows Startup folder uses shell shortcuts")
class StartupTests(unittest.TestCase):
    def test_can_enable_disable_and_retarget_an_existing_startup_shortcut(self):
        with TemporaryDirectory(prefix="Mars LCD startup test ") as directory:
            root = Path(directory)
            first = root / "MarsLCD.exe"
            updated = root / "Mars LCD updated.exe"
            first.touch()
            updated.touch()
            shortcut = StartupShortcut(first, root)
            self.assertFalse(shortcut.enabled())
            shortcut.set_enabled(True)
            self.assertTrue(shortcut.enabled())
            replacement = StartupShortcut(updated, root)
            replacement.set_enabled(True)
            self.assertTrue(replacement.enabled())
            replacement.set_enabled(False)
            self.assertFalse(shortcut.enabled())
            self.assertTrue(first.exists())
            self.assertTrue(updated.exists())

    def test_resolves_current_user_startup_folder(self):
        self.assertTrue(startup_folder().is_dir())


if __name__ == "__main__":
    unittest.main()
