import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest

import av
from PIL import Image

from screen_content import DisplaySettings, background_image, card_grid, dashboard_image, fit_image, orient, scene_size
from video_player import VideoPlayer


class SceneTests(unittest.TestCase):
    def test_saves_selection_and_recovers_from_invalid_fields(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            settings = DisplaySettings(mode="Image", image="photo.png", rotation=90, cards=("clock",),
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
