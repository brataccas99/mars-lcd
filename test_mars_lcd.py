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

    def test_continuous_mode_resends_after_reconnect(self):
        original, reconnected = Mock(), Mock()
        original.show.side_effect = [None, OSError("USB disconnected")]
        render = Mock(return_value=b"same frame")

        with (
            patch.object(mars_lcd, "ensure_vendor_closed"),
            patch.object(mars_lcd, "Display", side_effect=[original, reconnected]),
            patch.object(mars_lcd, "WindowsSuspendClock") as clock,
            patch.object(mars_lcd, "sleep", side_effect=[None, None, KeyboardInterrupt]),
            self.assertLogs(mars_lcd.LOG, "WARNING") as logs,
            self.assertRaises(KeyboardInterrupt),
        ):
            clock.return_value.milliseconds.return_value = 0
            mars_lcd.stream(Mock(), render, seconds=None)

        self.assertEqual(original.show.call_count, 2)
        reconnected.show.assert_called_once_with(b"same frame")
        self.assertIn("Retrying", logs.output[0])

    def test_continuous_mode_waits_for_the_vendor_app_to_exit(self):
        display, video = Mock(), Mock()
        verify_vendor = Mock(side_effect=[mars_lcd.VendorAppRunning("Vendor is running"), None])

        with (
            patch.object(mars_lcd, "ensure_vendor_closed", verify_vendor),
            patch.object(mars_lcd, "Display", return_value=display) as open_display,
            patch.object(mars_lcd, "WindowsSuspendClock") as clock,
            patch.object(mars_lcd, "sleep", side_effect=[None, KeyboardInterrupt]) as sleep,
            self.assertLogs(mars_lcd.LOG, "WARNING"),
            self.assertRaises(KeyboardInterrupt),
        ):
            clock.return_value.milliseconds.return_value = 0
            mars_lcd.stream(video, lambda: b"dashboard", seconds=None)

        self.assertEqual(sleep.call_args_list[0].args, (mars_lcd.VENDOR_RETRY_INTERVAL,))
        open_display.assert_called_once()
        display.show.assert_called_once_with(b"dashboard")

    def test_static_image_is_resent_before_the_next_render(self):
        display, render = Mock(), Mock(return_value=b"same frame")
        elapsed = 0.0

        def advance(seconds):
            nonlocal elapsed
            elapsed += seconds

        with (
            patch.object(mars_lcd, "ensure_vendor_closed"),
            patch.object(mars_lcd, "Display", return_value=display),
            patch.object(mars_lcd, "WindowsSuspendClock") as clock,
            patch.object(mars_lcd, "monotonic", side_effect=lambda: elapsed),
            patch.object(mars_lcd, "sleep", side_effect=advance),
        ):
            clock.return_value.milliseconds.return_value = 0
            mars_lcd.stream(Mock(), render, seconds=1.1)

        render.assert_called_once()
        self.assertEqual(display.show.call_count, 3)
        self.assertTrue(all(call.args == (b"same frame",) for call in display.show.call_args_list))

    def test_live_video_is_sent_between_the_regular_status_polls(self):
        display = Mock()
        frames = [b"first", b"second", b"third"]
        render = Mock(side_effect=[mars_lcd.LiveFrame(packet, 0.125) for packet in frames])
        elapsed = 0.0

        def advance(seconds):
            nonlocal elapsed
            elapsed += seconds

        with (
            patch.object(mars_lcd, "ensure_vendor_closed"),
            patch.object(mars_lcd, "Display", return_value=display),
            patch.object(mars_lcd, "WindowsSuspendClock") as clock,
            patch.object(mars_lcd, "monotonic", side_effect=lambda: elapsed),
            patch.object(mars_lcd, "sleep", side_effect=advance),
        ):
            clock.return_value.milliseconds.return_value = 0
            mars_lcd.stream(Mock(), render, seconds=0.3)

        self.assertEqual([call.args[0] for call in display.show.call_args_list], frames)
        display.check_output.assert_not_called()

    def test_dashboard_warmup_keeps_the_same_display_connection(self):
        display, render = Mock(), Mock(return_value=b"dashboard")
        elapsed = 0.0

        def advance(seconds):
            nonlocal elapsed
            elapsed += seconds

        with (
            patch.object(mars_lcd, "ensure_vendor_closed"),
            patch.object(mars_lcd, "Display", return_value=display) as open_display,
            patch.object(mars_lcd, "diagnostic_frame", return_value=b"bars"),
            patch.object(mars_lcd, "WindowsSuspendClock") as clock,
            patch.object(mars_lcd, "monotonic", side_effect=lambda: elapsed),
            patch.object(mars_lcd, "sleep", side_effect=advance),
        ):
            clock.return_value.milliseconds.return_value = 0
            mars_lcd.stream(Mock(), render, seconds=2.1, warmup_seconds=2)

        open_display.assert_called_once()
        render.assert_called_once()
        self.assertEqual([call.args[0] for call in display.show.call_args_list], [b"bars"] * 4 + [b"dashboard"])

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
