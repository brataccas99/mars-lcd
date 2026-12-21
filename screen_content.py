"""Saved scene settings and rendering for case screens and desktop previews."""

from dataclasses import asdict, dataclass
from datetime import datetime
from functools import lru_cache
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
from threading import Event, Thread
from time import monotonic, time

import psutil
from PIL import Image, ImageColor, ImageDraw, ImageFont, ImageOps

from hardware_sensors import read_cpu_temperature


MODES = ("Dashboard", "Image", "Video")
FITS = ("Fill", "Fit")
ROTATIONS = (0, 90, 180, 270)
CARD_SIZES = ("Fill screen", "Large", "Compact")
CARD_GAPS = {"Tight": 7, "Normal": 12, "Wide": 19}
TEXT_SIZES = (80, 100, 120, 140)
BACKGROUNDS = {
    "Midnight": ("#14253b", "#0c1421"),
    "Deep ocean": ("#24515a", "#101f2a"),
    "Copper dusk": ("#512f39", "#171826"),
    "Graphite": ("#343945", "#161a22"),
}
CARD_LABELS = {
    "cpu": "CPU load", "memory": "Memory", "cpu_temp": "CPU temperature", "gpu": "GPU load", "gpu_temp": "GPU temperature",
    "storage": "System drive", "network": "Network", "clock": "Clock", "uptime": "Uptime",
}


@dataclass
class DisplaySettings:
    mode: str = "Dashboard"
    background: str = "Midnight"
    color: str = "#172638"
    wallpaper: str = ""
    image: str = ""
    video: str = ""
    fit: str = "Fill"
    rotation: int = 0
    cards: tuple[str, ...] = ("cpu", "memory", "gpu", "gpu_temp", "storage", "clock")
    loop: bool = True
    target: str = "usb"
    keep_running_on_close: bool = True
    cpu_log_folder: str = ""
    heading: str = ""
    columns: int = 0
    card_size: str = "Fill screen"
    card_gap: str = "Normal"
    text_size: int = 100
    accent: str = "#ffc28b"
    wide_cards: tuple[str, ...] = ()

    @classmethod
    def load(cls, path):
        settings = cls()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return settings
        except (OSError, ValueError):
            logging.warning("Could not read the saved display settings. Using defaults")
            return settings
        if not isinstance(data, dict):
            return settings
        for field in ("wallpaper", "image", "video", "target", "cpu_log_folder"):
            if isinstance(data.get(field), str):
                setattr(settings, field, data[field])
        if isinstance(data.get("heading"), str):
            settings.heading = data["heading"].partition("\n")[0][:64]
        for field, options in (("mode", MODES), ("background", (*BACKGROUNDS, "Color", "Wallpaper")),
                               ("fit", FITS), ("rotation", ROTATIONS), ("columns", (0, 1, 2, 3, 4)),
                               ("card_size", CARD_SIZES), ("card_gap", tuple(CARD_GAPS)), ("text_size", TEXT_SIZES)):
            value = data.get(field)
            if not isinstance(value, bool) and value in options:
                setattr(settings, field, value)
        for field in ("color", "accent"):
            if isinstance(data.get(field), str):
                try:
                    setattr(settings, field, "#%02x%02x%02x" % ImageColor.getcolor(data[field], "RGB"))
                except ValueError:
                    pass
        for field in ("cards", "wide_cards"):
            if isinstance(data.get(field), list):
                cards = tuple(dict.fromkeys(card for card in data[field]
                                            if isinstance(card, str) and card in CARD_LABELS))
                setattr(settings, field, cards)
        for field in ("loop", "keep_running_on_close"):
            if isinstance(data.get(field), bool):
                setattr(settings, field, data[field])
        return settings

    def save(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        pending = path.with_suffix(".tmp")
        pending.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        pending.replace(path)


def load_still(path):
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source)
        image.thumbnail((2560, 2560), Image.Resampling.LANCZOS)
        return image.convert("RGBA")


def fit_image(image, size, fit, color="#0b1420"):
    if image.mode == "RGBA":
        base = Image.new("RGB", image.size, color)
        base.paste(image, mask=image.getchannel("A"))
    else:
        base = image.convert("RGB")
    if fit == "Fit":
        return ImageOps.pad(base, size, Image.Resampling.LANCZOS, color=color)
    return ImageOps.fit(base, size, Image.Resampling.LANCZOS)


def scene_size(output_size, rotation):
    return output_size[::-1] if rotation in (90, 270) else output_size


def orient(image, rotation):
    transforms = {90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180,
                  270: Image.Transpose.ROTATE_90}
    return image.transpose(transforms[rotation]) if rotation else image


@dataclass(frozen=True)
class Reading:
    value: str = "—"
    detail: str = ""
    percent: float | None = None


def percent(value, detail=""):
    return Reading(f"{value:.0f}%", detail, value)


def rate_label(value):
    return f"{value / 1e6:.1f} MB/s" if value >= 1e6 else f"{value / 1e3:.0f} kB/s"


class SystemReadings:
    def __init__(self):
        self.drive = Path.home().anchor
        self.previous_net = None
        self.nvidia = shutil.which("nvidia-smi")
        if self.nvidia is None:
            path = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvidia-smi.exe"
            self.nvidia = str(path) if path.is_file() else None

    def graphics(self):
        if self.nvidia:
            try:
                result = subprocess.run(
                    [self.nvidia, "--query-gpu=utilization.gpu,temperature.gpu", "--format=csv,noheader,nounits"],
                    capture_output=True, text=True, timeout=1.5, check=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                load, temp = result.stdout.splitlines()[0].split(",")
                return percent(float(load), "NVIDIA"), Reading(f"{float(temp):.0f}°C", "NVIDIA")
            except (OSError, subprocess.SubprocessError, ValueError, IndexError):
                pass
        return Reading(detail="Unavailable"), Reading(detail="Unavailable")

    def network(self):
        stats = psutil.net_io_counters()
        now = monotonic()
        previous, self.previous_net = self.previous_net, (stats, now)
        if stats is None or previous is None or previous[0] is None:
            return Reading(detail="Download / upload")
        old, before = previous
        seconds = max(now - before, 0.001)
        down = max(0, stats.bytes_recv - old.bytes_recv) / seconds
        up = max(0, stats.bytes_sent - old.bytes_sent) / seconds
        return Reading(rate_label(down), f"↓ download   ↑ {rate_label(up)}")

    def sample(self, *, cpu_temperature=False, cpu_log_folder=""):
        memory = psutil.virtual_memory()
        disk = psutil.disk_usage(self.drive)
        gpu, gpu_temp = self.graphics()
        cpu_temp = read_cpu_temperature(cpu_log_folder) if cpu_temperature else None
        uptime_minutes = max(0, int((time() - psutil.boot_time()) / 60))
        days, hours = divmod(uptime_minutes // 60, 24)
        uptime = f"{days}d {hours}h" if days else f"{hours}h {uptime_minutes % 60:02d}m"
        now = datetime.now()
        return {
            "cpu": percent(psutil.cpu_percent(), "Processor"),
            "cpu_temp": Reading(f"{cpu_temp.celsius:.0f}°C", cpu_temp.detail)
            if cpu_temp is not None and cpu_temp.celsius is not None
            else Reading(detail=cpu_temp.detail if cpu_temp is not None else "Local sensor source needed"),
            "memory": percent(memory.percent, f"{memory.used / 2**30:.1f} of {memory.total / 2**30:.1f} GiB"),
            "gpu": gpu, "gpu_temp": gpu_temp,
            "storage": percent(disk.percent, f"{disk.free / 2**30:.0f} GiB free"),
            "network": self.network(), "clock": Reading(now.strftime("%H:%M"), now.strftime("%a %d %b")),
            "uptime": Reading(uptime, "Since Windows started"),
        }


class MetricsSampler:
    def __init__(self, *, cpu_temperature=False, cpu_log_folder=""):
        self.latest = {}
        self.cpu_temperature = cpu_temperature
        self.cpu_log_folder = cpu_log_folder
        self._stop = Event()
        self._thread = Thread(target=self._sample, name="System metrics", daemon=True)
        self._thread.start()

    def _sample(self):
        reader = SystemReadings()
        while not self._stop.is_set():
            try:
                self.latest = reader.sample(cpu_temperature=self.cpu_temperature, cpu_log_folder=self.cpu_log_folder)
            except (OSError, psutil.Error):
                logging.warning("Windows metrics are temporarily unavailable")
            self._stop.wait(2)

    def close(self):
        self._stop.set()


@lru_cache(maxsize=64)
def font(size, bold=False):
    filename = "bahnschrift.ttf" if bold else "segoeui.ttf"
    try:
        return ImageFont.truetype(filename, size)
    except OSError:
        return ImageFont.load_default(size=size)


def background_image(size, settings, wallpaper):
    if settings.background == "Wallpaper" and wallpaper is not None:
        return Image.blend(fit_image(wallpaper, size, settings.fit), Image.new("RGB", size, "#0b1524"), 0.26)
    if settings.background == "Color":
        return Image.new("RGB", size, settings.color)
    colors = BACKGROUNDS.get(settings.background, BACKGROUNDS["Midnight"])
    return ImageOps.colorize(Image.linear_gradient("L").resize(size), *colors)


def card_grid(cards, columns, wide_cards):
    row, column = 0, 0
    for key in cards:
        span = 2 if columns > 1 and key in wide_cards else 1
        if column + span > columns:
            row, column = row + 1, 0
        yield key, row, column, span
        column += span


def move_card(cards, source, target):
    if source == target or source not in cards or target not in cards:
        return cards
    index = cards.index(target)
    ordered = list(cards)
    ordered.remove(source)
    ordered.insert(index, source)
    return tuple(ordered)


def orient_box(bounds, size, rotation):
    left, top, right, bottom = bounds
    width, height = size
    if rotation == 90:
        return height - bottom, left, height - top, right
    if rotation == 180:
        return width - right, height - bottom, width - left, height - top
    if rotation == 270:
        return top, width - right, bottom, width - left
    return bounds


def fitted_text(draw, text, size, maximum, *, bold=False):
    for candidate in range(size, 7, -1):
        face = font(candidate, bold)
        if draw.textlength(text, font=face) <= maximum:
            return text, face
    face = font(8, bold)
    while text and draw.textlength(text + "…", font=face) > maximum:
        text = text[:-1]
    return text + "…" if text else "", face


def dashboard_boxes(size, settings):
    if not settings.cards:
        return {}
    width, height = size
    scale = min(width, height) / 360
    margin = max(8, round(17 * scale))
    gap = max(4, round(CARD_GAPS[settings.card_gap] * scale))
    top = margin * 2 + max(14, round(28 * scale)) if settings.heading.strip() else margin
    columns = min(len(settings.cards), settings.columns or (4 if width >= height * 1.65 else 2))
    placements = list(card_grid(settings.cards, columns, settings.wide_cards))
    rows = placements[-1][1] + 1
    if rows > 1:
        gap = min(gap, max(2, (height - top - margin - 24 * rows) // (rows - 1)))
    card_width = (width - 2 * margin - (columns - 1) * gap) // columns
    card_height = (height - top - margin - (rows - 1) * gap) // rows
    if settings.card_size != "Fill screen":
        limit = 175 if settings.card_size == "Large" else 119
        card_height = min(card_height, round(limit * scale))
    if card_width < 15 or card_height < 16:
        return {}
    boxes = {}
    for key, row, column, span in placements:
        left = margin + column * (card_width + gap)
        top_edge = top + row * (card_height + gap)
        actual_width = span * card_width + (span - 1) * gap
        boxes[key] = (left, top_edge, left + actual_width, top_edge + card_height)
    return boxes


def dashboard_image(size, settings, readings, wallpaper=None):
    image = background_image(size, settings, wallpaper)
    draw = ImageDraw.Draw(image, "RGBA")
    width, height = size
    scale = min(width, height) / 360
    margin = max(8, round(17 * scale))
    if settings.heading.strip():
        heading = max(14, round(28 * scale))
        start = margin + 11 * scale
        text, face = fitted_text(draw, settings.heading.strip(), heading, width - margin - start, bold=True)
        draw.rectangle((margin, margin, margin + 3 * scale, margin + face.size), fill=settings.accent)
        draw.text((start, margin), text, font=face, fill="#f6f7fa")
    factor = settings.text_size / 100
    for key, (x, y, right, bottom) in dashboard_boxes(size, settings).items():
        actual_width, card_height = right - x, bottom - y
        label_size = max(8, min(round(14 * scale * factor), card_height // 5))
        value_size = max(10, min(round(49 * scale * factor), card_height // 2, card_height - label_size - 8))
        inset = max(3, min(round(14 * scale), card_height // 7))
        text_width = actual_width - 2 * inset
        reading = readings.get(key, Reading())
        draw.rounded_rectangle((x, y, right, bottom), radius=max(4, round(11 * scale)),
                               fill=(9, 20, 33, 224), outline=(124, 160, 191, 100))
        if card_height < inset * 2 + label_size + value_size + 4:
            label, label_font = fitted_text(draw, CARD_LABELS[key].upper(), label_size, text_width * 0.53)
            value, value_font = fitted_text(draw, reading.value, value_size, text_width * 0.43, bold=True)
            middle = y + card_height / 2
            draw.text((x + inset, middle), label, fill="#a8bfd3", font=label_font, anchor="lm")
            draw.text((x + actual_width - inset, middle), value, fill="#f5f8fc", font=value_font, anchor="rm")
            continue
        label, label_font = fitted_text(draw, CARD_LABELS[key].upper(), label_size, text_width)
        value, value_font = fitted_text(draw, reading.value, value_size, text_width, bold=True)
        draw.text((x + inset, y + inset), label, fill="#a8bfd3", font=label_font, anchor="lt")
        value_y = max(y + inset + label_font.size + 3, y + (card_height - value_font.size) // 2)
        draw.text((x + inset, value_y), value, fill="#f5f8fc", font=value_font, anchor="lt")
        detail_y = y + card_height - inset - label_font.size - 4
        if reading.detail and detail_y >= value_y + value_font.size + 3:
            detail, detail_font = fitted_text(draw, reading.detail, max(8, label_font.size - 1), text_width)
            draw.text((x + inset, detail_y), detail, fill="#84a6bd", font=detail_font, anchor="lt")
        if reading.percent is not None and card_height >= 58 * scale:
            bar_max = text_width
            bar = bar_max * max(0, min(100, reading.percent)) / 100
            bar_y = y + card_height - max(4, inset // 2)
            draw.rectangle((x + inset, bar_y, x + inset + bar_max, bar_y + 2), fill="#364b61")
            if bar:
                draw.rectangle((x + inset, bar_y, x + inset + bar, bar_y + 2), fill=settings.accent)
    return image
