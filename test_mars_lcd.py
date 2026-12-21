import unittest
from unittest.mock import Mock, patch

from PIL import Image

import mars_lcd
from msdisplay import HEIGHT, WIDTH, PanelTiming, encode_frame, preferred_timing


class DisplayTests(unittest.TestCase):
    def test_saturated_pixels_cannot_be_mistaken_for_frame_markers(self):
        frame = encode_frame(Image.new("RGB", (WIDTH, HEIGHT), (255, 18, 30)))
        self.assertEqual(frame[:8], bytes.fromhex("ff 00 00 00 00 16 83 c0"))
        self.assertEqual(frame[-8:], bytes.fromhex("ff c0 00 00 00 00 00 00"))
        self.assertEqual(frame[8:-8], bytes((30, 18, 254)) * (WIDTH * HEIGHT))

    def test_continuous_mode_resends_after_reconnect_only(self):
        original, reconnected = Mock(), Mock()
        original.check_output.side_effect = OSError("USB disconnected")
        render = Mock(return_value=b"same frame")

        with (
            patch.object(mars_lcd, "ensure_vendor_closed"),
            patch.object(mars_lcd, "Display", side_effect=[original, reconnected]),
            patch.object(mars_lcd, "WindowsSuspendClock") as clock,
            patch.object(mars_lcd, "sleep", side_effect=[None, None, None, KeyboardInterrupt]),
            self.assertLogs(mars_lcd.LOG, "WARNING") as logs,
            self.assertRaises(KeyboardInterrupt),
        ):
            clock.return_value.milliseconds.return_value = 0
            mars_lcd.stream(Mock(), render, seconds=None)

        original.show.assert_called_once_with(b"same frame")
        reconnected.show.assert_called_once_with(b"same frame")
        reconnected.check_output.assert_called_once()
        self.assertIn("Retrying", logs.output[0])

    def test_windows_resume_reopens_and_redraws_with_no_usb_error(self):
        original, after_resume = Mock(), Mock()
        render = Mock(return_value=b"same frame")

        with (
            patch.object(mars_lcd, "ensure_vendor_closed"),
            patch.object(mars_lcd, "Display", side_effect=[original, after_resume]),
            patch.object(mars_lcd, "WindowsSuspendClock") as clock,
            patch.object(mars_lcd, "sleep", side_effect=[None, KeyboardInterrupt]),
            self.assertLogs(mars_lcd.LOG, "INFO") as logs,
            self.assertRaises(KeyboardInterrupt),
        ):
            clock.return_value.milliseconds.side_effect = [0, 20_000, 20_000]
            mars_lcd.stream(Mock(), render, seconds=None)

        original.show.assert_called_once_with(b"same frame")
        after_resume.show.assert_called_once_with(b"same frame")
        original.check_output.assert_not_called()
        self.assertIn("resumed from sleep", logs.output[1])

    def test_reads_detailed_timing_and_rejects_an_invalid_checksum(self):
        edid = bytearray(128)
        edid[:8] = bytes.fromhex("00 ff ff ff ff ff ff 00")
        edid[54:72] = bytes.fromhex("04 0b 68 70 10 c0 24 30 18 20 3a 00 0f 06 00 00 00 1e")
        edid[-1] = -sum(edid) % 256
        self.assertEqual(preferred_timing(edid), PanelTiming(360, 960, 28_200_000, 472, 996))
        edid[-1] ^= 1
        with self.assertRaisesRegex(OSError, "invalid EDID"):
            preferred_timing(edid)


if __name__ == "__main__":
    unittest.main()
