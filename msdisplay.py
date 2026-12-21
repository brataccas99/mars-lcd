"""Windows transport for the 360 × 960 MS912C USB display."""

import ctypes
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from time import monotonic, sleep

import hid

WIDTH, HEIGHT = 360, 960
VID, PID = 0x345F, 0x9132
VIDEO_INTERFACE = 3
VIDEO_ENDPOINT = 0x04
MAX_BULK_WRITE = 0x80000
REPORT_SIZE = 9  # HIDAPI includes the leading report ID.
CHIP_SIGNATURE = b"\xb7\x16\x0a"
SCREEN_GATE = 0xF005
SCREEN_GATE_BIT = 0x10
DISPLAY_LINK = 0x0032
EDID_BASE = 0xC000
OUTPUT_MODE = 0xA0  # Matches the vendor SDK trace for this panel.

_FRAME_START = bytes.fromhex("ff 00 00 00 00 16 83 c0")
_FRAME_END = bytes.fromhex("ff c0 00 00 00 00 00 00")
_PIXEL_BYTES = bytes(range(255)) + b"\xfe"


class UnsupportedDisplay(Exception):
    pass


@dataclass(frozen=True)
class PanelTiming:
    width: int
    height: int
    pixel_clock_hz: int
    horizontal_total: int
    vertical_total: int

    def __str__(self):
        return (f"{self.width}x{self.height}, {self.pixel_clock_hz / 1e6:.2f} MHz pixel clock, "
                f"{self.horizontal_total}x{self.vertical_total} total pixels")


def preferred_timing(edid):
    if len(edid) != 128 or edid[:8] != bytes.fromhex("00 ff ff ff ff ff ff 00") or sum(edid) % 256:
        raise OSError("The panel returned an invalid EDID base block")
    for offset in range(54, 126, 18):
        descriptor = edid[offset:offset + 18]
        pixel_clock_hz = int.from_bytes(descriptor[:2], "little") * 10_000
        if pixel_clock_hz:
            width = descriptor[2] + ((descriptor[4] >> 4) << 8)
            height = descriptor[5] + ((descriptor[7] >> 4) << 8)
            horizontal_blanking = descriptor[3] + ((descriptor[4] & 15) << 8)
            vertical_blanking = descriptor[6] + ((descriptor[7] & 15) << 8)
            return PanelTiming(width, height, pixel_clock_hz, width + horizontal_blanking,
                               height + vertical_blanking)
    raise UnsupportedDisplay("The panel did not advertise a detailed timing in its EDID")


# Prefixes of the libusb-win32 1.2.x C structs, using its Windows ABI.
class UsbBus(ctypes.Structure):
    _fields_ = [
        ("next", ctypes.c_void_p),
        ("prev", ctypes.c_void_p),
        ("dirname", ctypes.c_char * 512),
        ("devices", ctypes.c_void_p),
    ]


class UsbDevice(ctypes.Structure):
    _fields_ = [
        ("next", ctypes.c_void_p),
        ("prev", ctypes.c_void_p),
        ("filename", ctypes.c_char * 512),
        ("bus", ctypes.c_void_p),
        ("descriptor", ctypes.c_ubyte * 18),
    ]


def encode_frame(image):
    if image.size != (WIDTH, HEIGHT):
        raise ValueError(f"Expected a {WIDTH}×{HEIGHT} image")
    pixels = image.convert("RGB").tobytes("raw", "BGR").translate(_PIXEL_BYTES)
    return _FRAME_START + pixels + _FRAME_END


class UsbVideo:
    def __init__(self):
        if ctypes.sizeof(ctypes.c_void_p) != 8:
            raise UnsupportedDisplay("Run this controller with 64-bit Python on Windows")
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        system_dir = ctypes.create_unicode_buffer(32768)
        length = kernel.GetSystemDirectoryW(system_dir, len(system_dir))
        if not 0 < length < len(system_dir):
            raise ctypes.WinError(ctypes.get_last_error())
        dll_path = Path(system_dir.value) / "libusb0.dll"
        if not dll_path.is_file():
            raise UnsupportedDisplay("libusb0.dll is missing. Install the Mars Gaming display driver first")
        self.api = ctypes.CDLL(str(dll_path))
        signatures = {
            "usb_init": (None,),
            "usb_find_busses": (ctypes.c_int,),
            "usb_find_devices": (ctypes.c_int,),
            "usb_get_busses": (ctypes.c_void_p,),
            "usb_open": (ctypes.c_void_p, ctypes.c_void_p),
            "usb_close": (ctypes.c_int, ctypes.c_void_p),
            "usb_claim_interface": (ctypes.c_int, ctypes.c_void_p, ctypes.c_int),
            "usb_release_interface": (ctypes.c_int, ctypes.c_void_p, ctypes.c_int),
            "usb_bulk_write": (
                ctypes.c_int, ctypes.c_void_p, ctypes.c_int, ctypes.c_char_p,
                ctypes.c_int, ctypes.c_int,
            ),
            "usb_strerror": (ctypes.c_char_p,),
        }
        for name, (result_type, *argument_types) in signatures.items():
            function = getattr(self.api, name)
            function.restype = result_type
            function.argtypes = argument_types
        self.api.usb_init()

    def check(self, operation, status):
        if status < 0:
            detail = (self.api.usb_strerror() or b"").decode(errors="replace").strip()
            raise OSError(f"{operation} failed ({status}): {detail}")
        return status

    def open(self, resources, *, claim):
        self.check("USB bus enumeration", self.api.usb_find_busses())
        self.check("USB device enumeration", self.api.usb_find_devices())
        matches = []
        bus_address = self.api.usb_get_busses()
        while bus_address:
            bus = UsbBus.from_address(bus_address)
            device_address = bus.devices
            while device_address:
                device = UsbDevice.from_address(device_address)
                descriptor = bytes(device.descriptor)
                if descriptor[8:12] == VID.to_bytes(2, "little") + PID.to_bytes(2, "little"):
                    matches.append(device_address)
                device_address = device.next
            bus_address = bus.next
        if not matches:
            raise OSError("USB video interface 345F:9132 is absent from the libusb-win32 driver")
        if len(matches) != 1:
            raise UnsupportedDisplay("Multiple 345F:9132 video interfaces found. Connect a single panel")
        handle = self.api.usb_open(matches[0])
        if not handle:
            raise OSError("Could not open the display's USB video interface")
        resources.callback(self.api.usb_close, handle)
        if claim:
            self.check("Claiming USB video interface 3", self.api.usb_claim_interface(handle, VIDEO_INTERFACE))
            resources.callback(self.api.usb_release_interface, handle, VIDEO_INTERFACE)
        return handle

    def write(self, handle, packet):
        written = self.check("Writing USB video", self.api.usb_bulk_write(
            handle, VIDEO_ENDPOINT, packet, len(packet), 2000,
        ))
        if written != len(packet):
            raise OSError(f"Incomplete video transfer ({written} of {len(packet)} bytes)")


class Display:
    def __init__(self, resources: ExitStack, video: UsbVideo, *, claim=True):
        devices = [
            device for device in hid.enumerate(VID, PID)
            if device["interface_number"] == 0 and device["usage_page"] == 0xFF00
        ]
        if not devices:
            raise OSError("The display control interface is absent")
        if len(devices) != 1:
            raise UnsupportedDisplay("Multiple matching display control interfaces found")
        self.control = hid.device()
        self.control.open_path(devices[0]["path"])
        resources.callback(self.control.close)
        self.video = video
        self.handle = video.open(resources, claim=claim)
        self.frame_id = 0
        self.initialized = False
        self.output_enabled = False

    def send_report(self, *payload):
        report = bytes((0, *payload)).ljust(REPORT_SIZE, b"\0")
        if len(report) != REPORT_SIZE:
            raise ValueError("Invalid HID report size")
        if self.control.send_feature_report(report) != REPORT_SIZE:
            raise OSError("Could not send the display control report")

    def read_registers(self, address, size):
        self.send_report(0xB5, address >> 8, address & 0xFF)
        reply = bytes(self.control.get_feature_report(0, REPORT_SIZE))
        if len(reply) != REPORT_SIZE or reply[0] != 0:
            raise OSError(f"Invalid HID response for display register 0x{address:04X}")
        return reply[4:4 + size]

    def write_register(self, address, value):
        self.send_report(0xB6, address >> 8, address & 0xFF, value)

    def identify(self):
        signature = self.read_registers(0xF000, 3)
        port = self.read_registers(0x0031, 1)[0]
        if signature != CHIP_SIGNATURE or port != 6:
            raise UnsupportedDisplay(f"Unknown display profile (chip {signature.hex(' ')}, panel port {port})")
        return f"MS912C, panel port {port}"

    def panel_timing(self):
        edid = b"".join(self.read_registers(EDID_BASE + offset, 4) for offset in range(0, 128, 4))
        return preferred_timing(edid)

    def check_output(self):
        if self.read_registers(DISPLAY_LINK, 1)[0] != 1:
            raise OSError("The panel reported that the display link was down")
        if not self.read_registers(SCREEN_GATE, 1)[0] & SCREEN_GATE_BIT:
            raise OSError("The panel reported that its screen output was off")

    def command(self, operation, arguments, status_register, *, settle=0.02):
        self.send_report(0xA6, operation, *arguments)
        sleep(settle)
        deadline = monotonic() + 1.5
        while monotonic() < deadline:
            if self.read_registers(status_register, 1)[0] == 0:
                return
            sleep(0.01)
        raise OSError(f"Display mode command 0x{operation:02X} timed out")

    def set_gate(self, enabled):
        before = self.read_registers(SCREEN_GATE, 1)[0]
        after = (before | SCREEN_GATE_BIT) if enabled else (before & ~SCREEN_GATE_BIT)
        if before != after:
            self.write_register(SCREEN_GATE, after)

    def initialize(self):
        self.identify()
        timing = self.panel_timing()
        if (timing.width, timing.height) != (WIDTH, HEIGHT):
            raise UnsupportedDisplay(f"The panel advertises {timing.width}x{timing.height}, expected {WIDTH}x{HEIGHT}")
        self.command(0x03, (3,), 0xC558)  # Frame transfer mode.
        self.write_register(0xDEEE, 1)  # Volatile display-session flag.
        self.command(0x07, (1,), 0xC454, settle=0.1)
        self.command(0x05, (0,), 0xC555)
        self.set_gate(False)
        self.command(0x01, (WIDTH >> 8, WIDTH & 0xFF, HEIGHT >> 8, HEIGHT & 0xFF, 0x11), 0xC555)
        self.command(0x02, (OUTPUT_MODE, 0, WIDTH >> 8, WIDTH & 0xFF, HEIGHT >> 8, HEIGHT & 0xFF), 0xC557)
        self.command(0x04, (1,), 0xC555)
        self.initialized = True

    def show(self, frame):
        if not self.initialized:
            self.initialize()
        for offset in range(0, len(frame), MAX_BULK_WRITE):
            self.video.write(self.handle, frame[offset:offset + MAX_BULK_WRITE])
        self.video.write(self.handle, b"")
        self.send_report(0xA6, 0, self.frame_id, 100)
        self.frame_id ^= 1
        if not self.output_enabled:
            self.set_gate(True)
            self.command(0x05, (1,), 0xC555)
            self.output_enabled = True
