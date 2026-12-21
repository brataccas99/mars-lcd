"""Display an image or a lightweight PC dashboard on a Mars Gaming USB panel."""

import argparse
import ctypes
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from functools import partial
import logging
from pathlib import Path
import subprocess
import sys
from time import monotonic, sleep

from PIL import Image, ImageDraw, ImageFont, ImageOps

from msdisplay import Display, HEIGHT, UnsupportedDisplay, UsbVideo, WIDTH, encode_frame


LOG = logging.getLogger("mars-lcd")
SIZE = WIDTH, HEIGHT
BACKGROUND = "#101821"
FOREGROUND = "#eff6ff"
SECONDARY = "#a5bacd"
ACCENT = "#55d8bb"
FRAME_INTERVAL = 0.5
POLL_INTERVAL = 2.0
VENDOR_RETRY_INTERVAL = 5.0
RESUME_THRESHOLD_MS = 500


class MemoryStatus(ctypes.Structure):
    _fields_ = [
        ("length", ctypes.c_uint32),
        ("load", ctypes.c_uint32),
        ("total_physical", ctypes.c_uint64),
        ("available_physical", ctypes.c_uint64),
        ("total_page_file", ctypes.c_uint64),
        ("available_page_file", ctypes.c_uint64),
        ("total_virtual", ctypes.c_uint64),
        ("available_virtual", ctypes.c_uint64),
        ("available_extended_virtual", ctypes.c_uint64),
    ]


class WindowsMetrics:
    def __init__(self):
        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        self.previous_cpu = None

    def cpu_percent(self):
        idle = ctypes.c_uint64()
        kernel = ctypes.c_uint64()
        user = ctypes.c_uint64()
        if not self.api.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            self.previous_cpu = None
            return None
        current = idle.value, kernel.value + user.value
        previous, self.previous_cpu = self.previous_cpu, current
        if previous is None:
            return None
        idle_delta = current[0] - previous[0]
        total_delta = current[1] - previous[1]
        if total_delta <= 0 or not 0 <= idle_delta <= total_delta:
            return None
        return round(100 * (1 - idle_delta / total_delta))

    def memory_percent(self):
        status = MemoryStatus(length=ctypes.sizeof(MemoryStatus))
        if self.api.GlobalMemoryStatusEx(ctypes.byref(status)):
            return status.load
        return None


class WindowsSuspendClock:
    def __init__(self):
        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        self.api.GetTickCount64.restype = ctypes.c_uint64
        self.api.GetTickCount64.argtypes = []
        self.api.QueryUnbiasedInterruptTime.restype = ctypes.c_int
        self.api.QueryUnbiasedInterruptTime.argtypes = [ctypes.POINTER(ctypes.c_uint64)]

    def milliseconds(self):
        awake = ctypes.c_uint64()
        if not self.api.QueryUnbiasedInterruptTime(ctypes.byref(awake)):
            raise ctypes.WinError(ctypes.get_last_error())
        return self.api.GetTickCount64() - awake.value // 10_000


class VendorAppRunning(OSError):
    pass


def diagnostic_frame():
    image = Image.new("RGB", SIZE, BACKGROUND)
    draw = ImageDraw.Draw(image)
    draw.rectangle((7, 7, WIDTH - 8, HEIGHT - 8), outline=FOREGROUND, width=3)
    draw.text((30, 43), "DISPLAY TEST", fill=FOREGROUND, font=ImageFont.load_default(size=30))
    draw.text((30, 90), "360 × 960 · TOP", fill=SECONDARY, font=ImageFont.load_default(size=19))
    for index, (color, label) in enumerate((("#bd333d", "RED"), ("#288b4a", "GREEN"), ("#305fbd", "BLUE"))):
        y = 160 + index * 190
        draw.rectangle((30, y, WIDTH - 31, y + 165), fill=color)
        draw.text((48, y + 64), label, fill=FOREGROUND, font=ImageFont.load_default(size=28))
    draw.text((30, 895), "BOTTOM", fill=SECONDARY, font=ImageFont.load_default(size=19))
    return encode_frame(image)


def dashboard(metrics):
    image = Image.new("RGB", SIZE, BACKGROUND)
    draw = ImageDraw.Draw(image)
    draw.text((30, 56), "PC MONITOR", fill=FOREGROUND, font=ImageFont.load_default(size=31))
    for index, (label, value) in enumerate((("CPU LOAD", metrics.cpu_percent()), ("MEMORY USED", metrics.memory_percent()))):
        top = 186 + index * 290
        draw.rounded_rectangle((24, top, WIDTH - 25, top + 225), radius=20, fill="#182534")
        draw.text((48, top + 30), label, fill=SECONDARY, font=ImageFont.load_default(size=21))
        draw.text((48, top + 68), "–" if value is None else f"{value}%", fill=FOREGROUND,
                  font=ImageFont.load_default(size=70))
        draw.rounded_rectangle((48, top + 177, WIDTH - 49, top + 191), radius=7, fill="#314556")
        if value:
            right = 48 + round((WIDTH - 97) * value / 100)
            draw.rounded_rectangle((48, top + 177, right, top + 191), radius=7, fill=ACCENT)
    return encode_frame(image)


def load_image(path):
    with Image.open(path) as source:
        source = ImageOps.exif_transpose(source).convert("RGBA")
        background = Image.new("RGB", source.size, BACKGROUND)
        background.paste(source, mask=source.getchannel("A"))
    return encode_frame(ImageOps.pad(background, SIZE, Image.Resampling.LANCZOS, color=BACKGROUND))


def ensure_vendor_closed():
    result = subprocess.run(
        ["tasklist.exe", "/NH", "/FO", "CSV", "/FI", "IMAGENAME eq MARS GAMING.exe"],
        capture_output=True, check=True, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if any(line.lower().startswith(b'"mars gaming.exe",') for line in result.stdout.splitlines()):
        raise VendorAppRunning("Waiting for MARS GAMING to exit. You can close it from the Windows system tray")


@contextmanager
def controller_session():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    kernel.CreateMutexW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.CreateMutexW(None, False, r"Local\MarsLCDController")
    status = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(status)
    try:
        if status == 183:  # ERROR_ALREADY_EXISTS
            raise UnsupportedDisplay("Mars LCD is already running in this Windows session")
        yield
    finally:
        kernel.CloseHandle(handle)


@dataclass(frozen=True)
class LiveFrame:
    packet: bytes
    interval: float = FRAME_INTERVAL


def send_frame(display, frame):
    if isinstance(frame, LiveFrame):
        display.show(frame.packet)
        return frame.interval
    display.show(frame)
    return FRAME_INTERVAL


def stream(video, render, *, seconds, warmup_seconds=0, stop=None, notify=None):
    deadline = None if seconds is None else monotonic() + seconds
    frames_sent = 0
    suspend_clock = WindowsSuspendClock()
    warmup_frame = diagnostic_frame() if warmup_seconds else None
    waiting_for_vendor = False
    wait = stop.wait if stop is not None else sleep
    notify = notify if notify is not None else lambda _: None
    while (stop is None or not stop.is_set()) and (deadline is None or monotonic() < deadline):
        try:
            ensure_vendor_closed()
            waiting_for_vendor = False
            with ExitStack() as resources:
                suspend_at_open = suspend_clock.milliseconds()
                display = Display(resources, video)
                frame = render() if warmup_frame is None else warmup_frame
                interval = send_frame(display, frame)
                frames_sent += 1
                LOG.info("First frame sent to the 360x960 display")
                notify("USB connected · Showing test bars" if warmup_frame is not None else "USB display connected")
                now = monotonic()
                warmup_until = now + warmup_seconds
                warming_up = warmup_frame is not None
                next_frame = now + interval
                next_poll = now + POLL_INTERVAL
                while deadline is None or monotonic() < deadline:
                    wake_at = next_frame if deadline is None else min(next_frame, deadline)
                    if wait(max(0, wake_at - monotonic())):
                        break
                    now = monotonic()
                    if deadline is not None and now >= deadline:
                        break
                    if suspend_clock.milliseconds() - suspend_at_open >= RESUME_THRESHOLD_MS:
                        LOG.info("Windows resumed from sleep. Reopening the display")
                        break
                    live = isinstance(frame, LiveFrame)
                    if now >= next_poll:
                        display.check_output()
                        next_poll = now + POLL_INTERVAL
                        if now >= warmup_until and not live:
                            frame = render()
                            if warming_up:
                                LOG.info("Warmup complete. Switching from color bars to the dashboard")
                                notify("USB display connected")
                                warming_up = False
                    if live:
                        frame = render()
                    # The panel can return to Welcome while an unchanged image is idle.
                    interval = send_frame(display, frame)
                    frames_sent += 1
                    next_frame = now + interval
        except VendorAppRunning as error:
            if deadline is not None:
                raise
            if not waiting_for_vendor:
                LOG.warning("%s", error)
                notify("Waiting for Mars Gaming to exit")
            waiting_for_vendor = True
            wait(VENDOR_RETRY_INTERVAL)
        except OSError as error:
            if deadline is not None:
                raise
            LOG.warning("%s. Retrying in %.0f seconds", error, POLL_INTERVAL)
            notify(f"USB retry · {error}")
            wait(POLL_INTERVAL)
    LOG.info("Run finished after sending %d frame(s)", frames_sent)


def positive_seconds(value):
    seconds = float(value)
    if not 0 < seconds < float("inf"):
        raise argparse.ArgumentTypeError("duration must be a positive number of seconds")
    return seconds


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("probe", help="identify the USB display without changing its mode")
    test = commands.add_parser("test", help="show a static color and orientation test")
    test.add_argument("--seconds", type=positive_seconds, default=15)
    image = commands.add_parser("image", help="show a static image")
    image.add_argument("path", type=Path)
    image.add_argument("--seconds", type=positive_seconds)
    metrics = commands.add_parser("dashboard", help="show CPU and physical memory usage")
    metrics.add_argument("--seconds", type=positive_seconds)
    metrics.add_argument("--warmup-seconds", type=positive_seconds, default=0,
                         help="show color bars for this long before starting the dashboard")
    args = parser.parse_args(argv)
    logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)

    if sys.platform != "win32":
        parser.exit(2, "This controller requires Windows and libusb-win32.\n")
    try:
        if args.command == "probe":
            with ExitStack() as resources:
                display = Display(resources, UsbVideo(), claim=False)
                print(f"345F:9132 - {display.identify()}, USB video driver accessible")
                print(f"Panel timing: {display.panel_timing()}")
        else:
            if args.command == "dashboard":
                render = partial(dashboard, WindowsMetrics())
            else:
                frame = diagnostic_frame() if args.command == "test" else load_image(args.path)
                render = lambda: frame
            with controller_session():
                stream(UsbVideo(), render, seconds=args.seconds, warmup_seconds=getattr(args, "warmup_seconds", 0))
    except KeyboardInterrupt:
        return 130
    except (OSError, UnsupportedDisplay, subprocess.CalledProcessError) as error:
        LOG.error("%s", error)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
