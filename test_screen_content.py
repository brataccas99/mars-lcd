import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep, time
import unittest
from unittest.mock import MagicMock, Mock, patch

import av
from PIL import Image

from hardware_sensors import CPUReading, cpu_package_temperature, read_cpu_log, read_cpu_temperature
from screen_content import (
    DisplaySettings, background_image, card_grid, dashboard_boxes, dashboard_image, fit_image,
    move_card, orient, orient_box, scene_size,
)
from video_player import VideoPlayer


class SceneTests(unittest.TestCase):
    def test_saves_selection_and_recovers_from_invalid_fields(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            settings = DisplaySettings(mode="Image", image="photo.png", rotation=90, cards=("clock",),
                                       keep_running_on_close=False,
                                       heading="My build", columns=3, text_size=140, wide_cards=("clock",))
            settings.save(path)
            self.assertEqual(DisplaySettings.load(path), settings)
            path.write_text(json.dumps({"mode": "Unknown", "rotation": 13, "cards": ["clock", {}, "cpu", "cpu"]}),
                            encoding="utf-8")
            restored = DisplaySettings.load(path)
            self.assertEqual(restored.mode, "Dashboard")
            self.assertEqual(restored.rotation, 0)
            self.assertEqual(restored.cards, ("clock", "cpu"))

    def test_fit_and_rotation_preserve_the_output_dimensions(self):
        source = Image.new("RGBA", (80, 40), (230, 120, 10, 255))
        self.assertEqual(scene_size((360, 960), 90), (960, 360))
        fitted = fit_image(source, (960, 360), "Fit", "#101820")
        self.assertEqual(fitted.getpixel((0, 0)), (16, 24, 32))
        self.assertEqual(orient(fitted, 90).size, (360, 960))

    def test_dashboard_defaults_to_a_blank_heading_and_uses_the_panel_height(self):
        settings = DisplaySettings()
        size = (360, 960)
        self.assertEqual(settings.heading, "")
        self.assertNotEqual(dashboard_image(size, settings, {}).getpixel((40, 900)),
                            background_image(size, settings, None).getpixel((40, 900)))

    def test_wide_cards_wrap_without_overlapping_neighbours(self):
        result = list(card_grid(("cpu", "clock", "gpu"), 2, ("clock",)))
        self.assertEqual(result, [("cpu", 0, 0, 1), ("clock", 1, 0, 2), ("gpu", 2, 0, 1)])

    @unittest.skipUnless(sys.platform == "win32", "Desktop controls use the Windows tray")
    def test_close_hides_controls_without_exiting_when_the_option_is_on(self):
        from desktop import ControlPanel

        panel = Mock(settings=DisplaySettings())
        ControlPanel._close_controls(panel)
        panel._hide.assert_called_once()
        panel._exit.assert_not_called()
        panel.settings.keep_running_on_close = False
        ControlPanel._close_controls(panel)
        panel._exit.assert_called_once()

    def test_drag_reorders_cards_and_rotates_the_same_hit_boxes(self):
        order = ("cpu", "memory", "gpu")
        moved = move_card(order, "cpu", "gpu")
        self.assertEqual(moved, ("memory", "gpu", "cpu"))
        self.assertEqual(move_card(moved, "gpu", None), moved)
        settings = DisplaySettings(cards=moved)
        logical = (960, 360)
        boxes = dashboard_boxes(logical, settings)
        self.assertEqual(tuple(boxes), moved)
        x1, y1, x2, y2 = boxes["memory"]
        self.assertEqual(orient_box(boxes["memory"], logical, 90), (360-y2, x1, 360-y1, x2))


class SensorTests(unittest.TestCase):
    def test_reads_cpu_packages_and_ignores_other_temperature_sensors(self):
        data = {"Children": [
            {"Text": "CPU Package", "SensorId": "/gpu-nvidia/0/temperature/0", "RawValue": 83},
            {"Text": "CPU CCD1", "SensorId": "/amdcpu/0/temperature/1", "RawValue": 68},
            {"Text": "CPU Package", "SensorId": "/intelcpu/0/temperature/0", "RawValue": 58.2},
            {"Children": [{"Text": "Core (Tctl/Tdie)", "SensorId": "/amdcpu/0/temperature/0",
                           "RawValue": "140,0 °F", "Value": "140,0 °F"}]},
        ]}
        self.assertEqual(cpu_package_temperature(data), 60)
        self.assertIsNone(cpu_package_temperature({"Children": data["Children"][:2]}))

    def test_reads_a_loopback_feed_with_an_exact_host_binding(self):
        response = MagicMock()
        response.__enter__.return_value = response
        response.status = 200
        response.read.return_value = json.dumps({"Text": "CPU Package", "RawValue": 48.5,
                                                 "SensorId": "/intelcpu/0/temperature/0"}).encode()
        with patch("hardware_sensors.HTTPConnection") as connect:
            connect.return_value.getresponse.return_value = response
            self.assertEqual(read_cpu_temperature(), CPUReading(48.5, "CPU package"))

        connect.assert_called_once_with("127.0.0.1", 8085, timeout=0.4)
        connect.return_value.request.assert_called_once_with("GET", "/data.json", headers={"Host": "127.0.0.1:8085"})

    def test_reports_an_offline_source_without_inventing_a_temperature(self):
        with patch("hardware_sensors.HTTPConnection") as connect:
            connect.return_value.request.side_effect = ConnectionRefusedError()
            self.assertEqual(read_cpu_temperature(), CPUReading(None, "Sensor server offline"))

    def test_reads_the_last_complete_cpu_csv_sample_and_rejects_stale_logs(self):
        with TemporaryDirectory() as directory:
            log = Path(directory) / "LibreHardwareMonitorLog-2026-12-21.csv"
            log.write_text(
                ',/intelcpu/0/temperature/0,/gpu-nvidia/0/temperature/0\n'
                'Time,"CPU Package","GPU Core"\n'
                '12/21/2026 15:00:00,58,87\n'
                '12/21/2026 15:00:02,63.5,91\n'
                '12/21/2026 15:00:04,64',
                encoding="utf-8",
            )
            self.assertEqual(read_cpu_log(directory), CPUReading(63.5, "CPU package"))
            old = time() - 60
            os.utime(log, (old, old))
            self.assertEqual(read_cpu_log(directory), CPUReading(None, "Sensor log is stale"))


class VideoTests(unittest.TestCase):
    def wait_for(self, condition):
        until = monotonic() + 3
        while monotonic() < until:
            if condition():
                return
            sleep(0.01)
        self.fail("Video did not reach the expected playback state")

    def test_decodes_seeks_and_resumes_a_real_mp4(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "sample.mp4"
            with av.open(str(path), mode="w") as container:
                track = container.add_stream("mpeg4", rate=12)
                track.width, track.height, track.pix_fmt = 96, 64, "yuv420p"
                for index in range(24):
                    frame = av.VideoFrame.from_image(Image.new("RGB", (96, 64), (15 * (index % 12), 80, 120)))
                    for packet in track.encode(frame):
                        container.mux(packet)
                for packet in track.encode():
                    container.mux(packet)
            player = VideoPlayer(path, loop=False, playing=False)
            try:
                self.wait_for(lambda: player.state.image is not None)
                self.assertEqual(player.state.image.size, (96, 64))
                self.assertFalse(player.playing)
                player.seek(0.75)
                self.wait_for(lambda: player.state.position >= 0.65)
                paused_at = player.state.position
                self.assertFalse(player.playing)
                player.play(True)
                self.wait_for(lambda: player.state.position > paused_at)
                self.assertFalse(player.state.error)
            finally:
                player.close(wait=True)


if __name__ == "__main__":
    unittest.main()
