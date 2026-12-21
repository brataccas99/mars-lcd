"""Decode local video on a worker and expose the latest presentation frame."""

from dataclasses import dataclass
from pathlib import Path
from threading import Condition, Thread
from time import monotonic

import av
from PIL import Image


@dataclass(frozen=True)
class VideoState:
    image: Image.Image | None = None
    position: float = 0.0
    duration: float | None = None
    finished: bool = False
    error: str = ""


class VideoPlayer:
    def __init__(self, path, *, loop=True, playing=True):
        self.path = Path(path)
        self.state = VideoState()
        self._changed = Condition()
        self._playing = playing
        self._loop = loop
        self._stop = False
        self._seek = None
        self._thread = Thread(target=self._decode, name="Video decoder", daemon=True)
        self._thread.start()

    @property
    def playing(self):
        with self._changed:
            return self._playing and not self.state.finished and not self.state.error

    def play(self, playing):
        with self._changed:
            if playing and self.state.finished:
                self._seek = 0.0
            self._playing = playing
            self._changed.notify()

    def seek(self, seconds):
        with self._changed:
            end = self.state.duration
            self._seek = max(0.0, min(seconds, end - 0.05) if end else seconds)
            self._changed.notify()

    def set_loop(self, loop):
        with self._changed:
            self._loop = loop
            self._changed.notify()

    def close(self, *, wait=False):
        with self._changed:
            self._stop = True
            self._changed.notify()
        if wait:
            self._thread.join(timeout=3)

    def _decode(self):
        try:
            if not self.path.is_file():
                raise OSError("Video file could not be found")
            with av.open(str(self.path)) as container:
                if not container.streams.video:
                    raise ValueError("The file contains no video stream")
                self._play(container, container.streams.video[0])
        except (OSError, ValueError, av.error.FFmpegError) as error:
            self.state = VideoState(error=str(error), finished=True)

    def _play(self, container, stream):
        base = float(stream.time_base)
        origin = (stream.start_time or 0) * base
        duration = stream.duration * base if stream.duration else (
            container.duration / av.time_base if container.duration else None
        )
        fallback_interval = 1 / float(stream.average_rate or 25)
        frames = iter(container.decode(stream))
        next_time = 0.0
        target = 0.0
        clock = monotonic()
        last_image_time = None
        preview_needed = True
        while True:
            with self._changed:
                paused_at = monotonic()
                while not self._stop and self._seek is None and not self._playing and not preview_needed:
                    self._changed.wait()
                clock += monotonic() - paused_at
                if self._stop:
                    return
                seek, self._seek = self._seek, None
            if seek is not None:
                container.seek(int((origin + seek) / base), stream=stream, backward=True)
                frames = iter(container.decode(stream))
                next_time = target = seek
                clock = monotonic() - seek
                last_image_time = None
                preview_needed = True

            item = next(frames, None)
            if item is None:
                if self.state.image is None:
                    raise ValueError("The file contains no decodable video frames")
                with self._changed:
                    if self._loop and self._playing and self._seek is None:
                        self._seek = 0.0
                    else:
                        self.state = VideoState(self.state.image, self.state.position, duration, finished=True)
                        self._playing = False
                preview_needed = False
                continue

            timestamp = next_time if item.time is None else max(0.0, item.time - origin)
            next_time = timestamp + fallback_interval
            if timestamp + fallback_interval < target:
                continue
            if preview_needed:
                clock = monotonic() - timestamp
            else:
                clock = self._wait_for_frame(clock, timestamp)
                if clock is None:
                    return
                with self._changed:
                    if self._seek is not None:
                        continue
            if last_image_time is not None and timestamp - last_image_time < 1 / 20:
                continue
            scale = min(1.0, 1440 / max(item.width, item.height))
            if scale < 1:
                item = item.reformat(width=round(item.width * scale), height=round(item.height * scale))
            self.state = VideoState(item.to_image(), timestamp, duration)
            last_image_time = timestamp
            preview_needed = False

    def _wait_for_frame(self, clock, timestamp):
        with self._changed:
            while not self._stop and self._seek is None:
                if not self._playing:
                    paused_at = monotonic()
                    self._changed.wait_for(lambda: self._stop or self._playing or self._seek is not None)
                    clock += monotonic() - paused_at
                    continue
                delay = clock + timestamp - monotonic()
                if delay <= 0:
                    break
                self._changed.wait(delay)
            return None if self._stop else clock
