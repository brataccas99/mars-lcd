"""Desktop controls, live preview, and output for the Mars LCD case screen."""

import logging
from pathlib import Path
from queue import Empty, SimpleQueue
import subprocess
from threading import Event, Thread
import tkinter as tk
from tkinter import colorchooser, filedialog, ttk
import webbrowser

import pystray
from PIL import Image, ImageDraw, ImageOps, ImageTk

from hardware_sensors import read_cpu_temperature
from mars_lcd import FRAME_INTERVAL, LiveFrame, controller_session, stream
from msdisplay import HEIGHT, WIDTH, UnsupportedDisplay, UsbVideo, encode_frame
from screen_content import (
    BACKGROUNDS, CARD_GAPS, CARD_LABELS, CARD_SIZES, FITS, MODES, ROTATIONS, TEXT_SIZES, DisplaySettings, MetricsSampler,
    dashboard_boxes, dashboard_image, fit_image, load_still, move_card, orient, orient_box, scene_size,
)
from video_player import VideoPlayer
from windows_display import DesktopInstance, enable_dpi_awareness, monitor_list, position_window


BASE = "#172332"
RAIL = "#223246"
BAY = "#0f1b2b"
FIELD = "#2d4056"
INK = "#f2f5f9"
MUTED = "#b0c2d4"
ACCENT = "#ffc28b"
BLUE = "#afd6fa"
USB_SIZE = (WIDTH, HEIGHT)
VIDEO_INTERVAL = 1 / 8
IMAGE_TYPES = [("Images", "*.png *.jpg *.jpeg *.webp *.bmp *.gif *.tiff"), ("All files", "*.*")]
VIDEO_TYPES = [("Video and animation", "*.mp4 *.mkv *.webm *.mov *.avi *.m4v *.gif *.apng"), ("All files", "*.*")]


class USBOutput:
    def __init__(self, frame, events):
        self.frame = frame
        self.events = events
        self.stop = Event()
        self.thread = Thread(target=self._send, name="Case display USB", daemon=True)
        self.thread.start()

    def _send(self):
        try:
            with controller_session():
                stream(UsbVideo(), lambda: self.frame, seconds=None, warmup_seconds=12, stop=self.stop,
                       notify=lambda message: self.events.put(("usb", self, message)))
        except (OSError, UnsupportedDisplay, subprocess.CalledProcessError) as error:
            logging.error("Could not start the USB display: %s", error)
            self.events.put(("usb-error", self, str(error)))
        finally:
            self.events.put(("usb-closed", self, ""))


class MonitorOutput:
    def __init__(self, parent, monitor, on_close):
        self.monitor = monitor
        self.window = tk.Toplevel(parent, bg="black")
        self.window.withdraw()
        self.window.overrideredirect(True)
        self.window.configure(takefocus=True)
        self.label = tk.Label(self.window, bg="black", borderwidth=0)
        self.label.pack(fill="both", expand=True)
        self.window.bind("<Escape>", lambda _: on_close())
        self.window.protocol("WM_DELETE_WINDOW", on_close)
        try:
            self.window.update_idletasks()
            self.window.deiconify()
            position_window(self.window, monitor)
        except (OSError, tk.TclError):
            self.window.destroy()
            raise

    def show(self, frame):
        size = self.monitor.width, self.monitor.height
        if frame.size != size:
            frame = frame.resize(size, Image.Resampling.BILINEAR)
        self.photo = ImageTk.PhotoImage(frame, master=self.window)
        self.label.configure(image=self.photo)

    def close(self):
        self.window.destroy()


class ControlPanel:
    def __init__(self, root, instance, settings_file, *, background, preview_only, startup=None):
        self.root = root
        self.instance = instance
        self.settings_file = settings_file
        self.startup = startup
        self.settings = DisplaySettings.load(settings_file)
        self.events = SimpleQueue()
        self.usb = None
        self.monitor_output = None
        self.video = None
        self.metrics = MetricsSampler(cpu_temperature="cpu_temp" in self.settings.cards,
                                      cpu_log_folder=self.settings.cpu_log_folder)
        self.status = tk.StringVar(value="Preview only")
        self.media_status = tk.StringVar(value="")
        self.revision = 0
        self.last_scene_key = None
        self.last_media = None
        self.last_readings = None
        self.frame = None
        self.packet = None
        self.preview_cards = {}
        self.drag_source = None
        self.drag_target = None
        self.exiting = False
        self.scrubbing = False
        self.wanted_output = False
        self.monitors = []
        self.image = self._saved_image(self.settings.image)
        self.wallpaper = self._saved_image(self.settings.wallpaper)
        self._setup_window()
        self._build_layout()
        self._refresh_monitors()
        self._show_controls()
        if self.settings.mode == "Video":
            self._open_saved_video()
        self.tray = self._start_tray()
        if background:
            root.withdraw()
        else:
            root.deiconify()
        root.protocol("WM_DELETE_WINDOW", self._close_controls)
        self._tick()
        if not preview_only:
            root.after(100, self._connect)

    def _setup_window(self):
        root = self.root
        root.title("Mars LCD · Case display")
        root.geometry("1040x790")
        root.minsize(850, 680)
        root.configure(bg=BASE)
        root.bind("<Control-q>", lambda _: self._exit())
        root.bind("<Escape>", lambda _: self._disconnect() if self.monitor_output else None)
        root.option_add("*TCombobox*Listbox.background", FIELD)
        root.option_add("*TCombobox*Listbox.foreground", INK)
        root.option_add("*TCombobox*Listbox.selectBackground", BLUE)
        root.option_add("*TCombobox*Listbox.selectForeground", BAY)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("TButton", font=("Segoe UI", 10, "bold"), padding=(12, 8),
                        background=FIELD, foreground=INK, bordercolor=FIELD, focuscolor=BLUE)
        style.map("TButton", background=[("active", "#405873"), ("disabled", RAIL)],
                  foreground=[("disabled", MUTED)])
        style.configure("Accent.TButton", background=ACCENT, foreground=BAY, bordercolor=ACCENT, padding=(17, 8))
        style.map("Accent.TButton", background=[("active", "#ffdab3"), ("disabled", RAIL)],
                  foreground=[("disabled", MUTED)])
        style.configure("Selected.TButton", background=BLUE, foreground=BAY, bordercolor=BLUE)
        style.map("Selected.TButton", background=[("active", "#d2e8ff")], foreground=[("active", BAY)])
        style.configure("TCombobox", padding=(6, 5), arrowcolor=INK, fieldbackground=FIELD,
                        background=FIELD, foreground=INK, bordercolor=FIELD, selectforeground=INK,
                        selectbackground=FIELD)
        style.map("TCombobox", fieldbackground=[("readonly", FIELD)], foreground=[("readonly", INK)])
        style.configure("TCheckbutton", font=("Segoe UI", 10), background=RAIL, foreground=INK,
                        indicatorbackground=FIELD, indicatorforeground=BAY, focuscolor=BLUE)
        style.map("TCheckbutton", background=[("active", RAIL)], indicatorbackground=[("selected", BLUE)])
        style.configure("Horizontal.TScale", background=RAIL, troughcolor=FIELD)

    @staticmethod
    def _label(parent, text="", *, bg=RAIL, fg=INK, size=10, bold=False, variable=None):
        family = "Bahnschrift" if bold else "Segoe UI"
        return tk.Label(parent, text=text, textvariable=variable, bg=bg, fg=fg,
                        font=(family, size, "bold" if bold else "normal"), anchor="w")

    def _build_layout(self):
        header = tk.Frame(self.root, bg=BASE)
        header.pack(fill="x", padx=24, pady=(18, 14))
        self._label(header, "Mars LCD", bg=BASE, size=25, bold=True).pack(side="left")
        self.power_button = ttk.Button(header, text="Connect display", style="Accent.TButton", command=self._toggle)
        self.power_button.pack(side="right")
        ttk.Button(header, text="Hide to tray", command=self._hide).pack(side="right", padx=(0, 7))
        status = self._label(header, bg=BASE, fg=MUTED, variable=self.status)
        status.configure(wraplength=440, justify="right")
        status.pack(side="right", padx=(12, 16))

        body = tk.Frame(self.root, bg=BASE)
        body.pack(fill="both", expand=True, padx=24, pady=(0, 20))
        self.rail = tk.Frame(body, bg=RAIL, width=330, highlightthickness=1, highlightbackground=FIELD)
        self.rail.pack(side="left", fill="y", padx=(0, 14))
        self.rail.pack_propagate(False)
        bay = tk.Frame(body, bg=BAY, highlightthickness=1, highlightbackground=FIELD)
        bay.pack(side="left", fill="both", expand=True)
        preview_header = tk.Frame(bay, bg=BAY)
        preview_header.pack(fill="x", padx=20, pady=14)
        self._label(preview_header, "Live preview", bg=BAY, size=14, bold=True).pack(side="left")
        self.preview_format = self._label(preview_header, bg=BAY, fg=MUTED)
        self.preview_format.pack(side="right")
        self.preview_help = self._label(preview_header, bg=BAY, fg=MUTED)
        self.preview_help.pack(side="right", padx=(10, 16))
        self.canvas = tk.Canvas(bay, bg=BAY, borderwidth=0, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self.canvas.bind("<Configure>", lambda _: self._draw_preview())
        self.canvas.bind("<Motion>", self._card_cursor)
        self.canvas.bind("<ButtonPress-1>", self._begin_card_drag)
        self.canvas.bind("<B1-Motion>", self._drag_card)
        self.canvas.bind("<ButtonRelease-1>", self._drop_card)

        output = tk.Frame(self.rail, bg=RAIL)
        output.pack(fill="x", padx=15, pady=(14, 12))
        row = tk.Frame(output, bg=RAIL)
        row.pack(fill="x")
        self._label(row, "Output", bold=True, size=12).pack(side="left")
        ttk.Button(row, text="Refresh", command=self._refresh_monitors).pack(side="right")
        self.target_var = tk.StringVar()
        self.target_box = ttk.Combobox(output, textvariable=self.target_var, state="readonly")
        self.target_box.pack(fill="x", pady=(7, 0))
        self.target_box.bind("<<ComboboxSelected>>", self._change_output)

        nav = tk.Frame(self.rail, bg=RAIL)
        nav.pack(fill="x", padx=15, pady=(0, 12))
        self.tabs = {}
        for column, mode in enumerate(MODES):
            nav.columnconfigure(column, weight=1)
            button = ttk.Button(nav, text=mode, command=lambda name=mode: self._set_mode(name))
            button.grid(row=0, column=column, sticky="ew", padx=(0, 4) if column < 2 else 0)
            self.tabs[mode] = button

        self.content_controls = tk.Frame(self.rail, bg=RAIL)
        self.content_controls.pack(fill="both", expand=True, padx=15)
        options = tk.Frame(self.rail, bg=RAIL)
        options.pack(fill="x", padx=15, pady=(10, 15))
        self._label(options, "Screen layout", bold=True, size=12).pack(anchor="w")
        fields = tk.Frame(options, bg=RAIL)
        fields.pack(fill="x", pady=(6, 0))
        fields.columnconfigure((0, 1), weight=1)
        self.fit_var = tk.StringVar(value=self.settings.fit)
        self.angle_var = tk.StringVar(value=f"{self.settings.rotation}°")
        fit = ttk.Combobox(fields, values=FITS, textvariable=self.fit_var, state="readonly", width=12)
        rotation = ttk.Combobox(fields, values=[f"{angle}°" for angle in ROTATIONS],
                                textvariable=self.angle_var, state="readonly", width=12)
        self._label(fields, "Image fit", fg=MUTED).grid(row=0, column=0, sticky="w")
        self._label(fields, "Rotation", fg=MUTED).grid(row=0, column=1, sticky="w")
        fit.grid(row=1, column=0, sticky="ew", padx=(0, 8))
        rotation.grid(row=1, column=1, sticky="ew")
        fit.bind("<<ComboboxSelected>>", self._change_layout)
        rotation.bind("<<ComboboxSelected>>", self._change_layout)
        self.startup_var = tk.BooleanVar(value=self.startup is not None and self.startup.enabled())
        self.startup_check = ttk.Checkbutton(options, text="Start with Windows", variable=self.startup_var,
                                             command=self._change_startup,
                                             state="normal" if self.startup is not None else "disabled")
        self.startup_check.pack(anchor="w", pady=(10, 0))
        self.keep_running_var = tk.BooleanVar(value=self.settings.keep_running_on_close)
        ttk.Checkbutton(options, text="Keep running when closed", variable=self.keep_running_var,
                        command=self._change_close_behavior).pack(anchor="w", pady=(5, 0))
        self.startup_error = self._label(options, fg=ACCENT)
        self.startup_error.configure(wraplength=290, justify="left")

    def _show_controls(self):
        for widget in self.content_controls.winfo_children():
            widget.destroy()
        for name, button in self.tabs.items():
            button.configure(style="Selected.TButton" if name == self.settings.mode else "TButton")
        pane = self.content_controls
        self.media_status.set("")
        self.preview_help.configure(text="Drag cards to reorder" if self.settings.mode == "Dashboard" else "")
        if self.settings.mode == "Dashboard":
            self._dashboard_controls(pane)
        elif self.settings.mode == "Image":
            self._label(pane, "Still image", size=15, bold=True).pack(anchor="w", pady=(0, 9))
            ttk.Button(pane, text="Open image…", command=lambda: self._choose_image(False)).pack(fill="x")
            self._file_label(pane, self.settings.image, "Choose an image for the display")
        else:
            self._video_controls(pane)
        error = self._label(pane, variable=self.media_status, fg=ACCENT)
        error.configure(wraplength=290, justify="left")
        error.pack(fill="x", pady=(5, 0))

    def _dashboard_controls(self, pane):
        heading = tk.Frame(pane, bg=RAIL)
        heading.pack(fill="x", pady=(0, 6))
        self._label(heading, "Dashboard cards", size=14, bold=True).pack(side="left")
        ttk.Button(heading, text="Customize…", command=self._dashboard_layout).pack(side="right")
        choices = tk.Frame(pane, bg=RAIL)
        choices.pack(fill="x")
        choices.columnconfigure((0, 1), weight=1)
        self.card_vars = {key: tk.BooleanVar(value=key in self.settings.cards) for key in CARD_LABELS}
        for index, (key, name) in enumerate(CARD_LABELS.items()):
            ttk.Checkbutton(choices, text=name, variable=self.card_vars[key], command=self._change_cards).grid(
                row=index // 2, column=index % 2, sticky="w", pady=2,
            )
        background_row = tk.Frame(pane, bg=RAIL)
        background_row.pack(fill="x", pady=(12, 6))
        self._label(background_row, "Background", size=14, bold=True).pack(side="left")
        ttk.Button(background_row, text="CPU sensor…", command=self._show_cpu_sensor).pack(side="right")
        self.background_var = tk.StringVar(value=self.settings.background)
        choices = ttk.Combobox(pane, values=(*BACKGROUNDS, "Color", "Wallpaper"),
                               textvariable=self.background_var, state="readonly")
        choices.pack(fill="x")
        choices.bind("<<ComboboxSelected>>", self._choose_background)
        row = tk.Frame(pane, bg=RAIL)
        row.pack(fill="x", pady=(8, 0))
        row.columnconfigure((0, 1), weight=1)
        ttk.Button(row, text="Pick color…", command=self._pick_color).grid(row=0, column=0, sticky="ew", padx=(0, 5))
        ttk.Button(row, text="Open wallpaper…", command=lambda: self._choose_image(True)).grid(row=0, column=1, sticky="ew")
        if self.settings.background == "Wallpaper":
            self._file_label(pane, self.settings.wallpaper, "Choose a wallpaper")

    def _video_controls(self, pane):
        self._label(pane, "Video playback", size=15, bold=True).pack(anchor="w", pady=(0, 9))
        ttk.Button(pane, text="Open video…", command=self._choose_video).pack(fill="x")
        self._file_label(pane, self.settings.video, "Choose a video or animated GIF")
        row = tk.Frame(pane, bg=RAIL)
        row.pack(fill="x", pady=(8, 4))
        self.play_button = ttk.Button(row, text="Pause", command=self._toggle_play)
        self.play_button.pack(side="left", padx=(0, 6))
        self.restart_button = ttk.Button(row, text="Restart", command=lambda: self._seek(0))
        self.restart_button.pack(side="left")
        self.loop_var = tk.BooleanVar(value=self.settings.loop)
        ttk.Checkbutton(row, text="Loop", variable=self.loop_var, command=self._change_loop).pack(side="right")
        self.timeline = ttk.Scale(pane, from_=0, to=1, orient="horizontal")
        self.timeline.pack(fill="x", pady=(8, 0))
        self.timeline.bind("<ButtonPress-1>", self._begin_seek)
        self.timeline.bind("<ButtonRelease-1>", self._end_seek)
        self.timeline.bind("<KeyRelease>", self._end_seek)
        self.time_label = self._label(pane, "0:00", fg=MUTED)
        self.time_label.pack(fill="x", pady=(5, 0))

    def _file_label(self, parent, path, empty):
        label = self._label(parent, Path(path).name if path else empty, fg=MUTED)
        label.configure(wraplength=289, justify="left")
        label.pack(fill="x", pady=(7, 0))

    def _refresh_monitors(self):
        try:
            self.monitors = monitor_list()
        except OSError as error:
            logging.warning("Could not list Windows monitors: %s", error)
            self.monitors = []
        self.targets = {"usb": "USB case panel · 360 × 960", **{monitor.device: monitor.label for monitor in self.monitors}}
        self.target_box.configure(values=list(self.targets.values()))
        self.target_var.set(self.targets.get(self.settings.target, "Saved monitor is unavailable"))
        if self.monitor_output:
            monitor = self._monitor()
            if monitor is None:
                self._disconnect()
                self.status.set("The selected monitor is unavailable")
            elif monitor != self.monitor_output.monitor:
                try:
                    position_window(self.monitor_output.window, monitor)
                    self.monitor_output.monitor = monitor
                except OSError:
                    self._disconnect()
                    self.status.set("Windows could not move the display window")
        self.revision += 1

    def _change_output(self, _event):
        target = next(key for key, label in self.targets.items() if label == self.target_var.get())
        self._disconnect()
        self.settings.target = target
        self._save()

    def _change_cards(self):
        enabled = [key for key, variable in self.card_vars.items() if variable.get()]
        previous = tuple(key for key in self.settings.cards if key in enabled)
        self.settings.cards = previous + tuple(key for key in enabled if key not in previous)
        self.metrics.cpu_temperature = "cpu_temp" in self.settings.cards
        self._save()

    def _dashboard_layout(self):
        window = tk.Toplevel(self.root, bg=RAIL)
        window.title("Customize dashboard")
        window.transient(self.root)
        window.resizable(False, False)
        content = tk.Frame(window, bg=RAIL, padx=18, pady=14)
        content.pack(fill="both", expand=True)
        content.columnconfigure((0, 1), weight=1)
        heading = tk.StringVar(value=self.settings.heading)
        columns = tk.StringVar(value=str(self.settings.columns) if self.settings.columns else "Auto")
        sizing = tk.StringVar(value=self.settings.card_size)
        spacing = tk.StringVar(value=self.settings.card_gap)
        text_size = tk.StringVar(value=f"{self.settings.text_size}%")

        def apply(*_):
            self.settings.heading = heading.get()
            self.settings.columns = 0 if columns.get() == "Auto" else int(columns.get())
            self.settings.card_size = sizing.get()
            self.settings.card_gap = spacing.get()
            self.settings.text_size = int(text_size.get().rstrip("%"))
            self._save()

        self._label(content, "Heading (optional)", bold=True).grid(row=0, column=0, columnspan=2, sticky="w")
        entry = ttk.Entry(content, textvariable=heading, validate="key", width=44,
                          validatecommand=(window.register(lambda value: len(value) <= 64), "%P"))
        entry.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(3, 10))
        heading.trace_add("write", apply)

        fields = (
            (2, 0, "Columns", columns, ("Auto", "1", "2", "3", "4")),
            (2, 1, "Card size", sizing, CARD_SIZES),
            (4, 0, "Spacing", spacing, tuple(CARD_GAPS)),
            (4, 1, "Text size", text_size, tuple(f"{size}%" for size in TEXT_SIZES)),
        )
        for row, column, label, variable, choices in fields:
            padx = (0, 6) if column == 0 else (6, 0)
            self._label(content, label, fg=MUTED).grid(row=row, column=column, sticky="w", padx=padx)
            box = ttk.Combobox(content, textvariable=variable, values=choices, state="readonly", width=16)
            box.grid(row=row + 1, column=column, sticky="ew", padx=padx, pady=(3, 10))
            box.bind("<<ComboboxSelected>>", apply)

        order = tk.Listbox(content, height=6, exportselection=False, bg=BAY, fg=INK, selectbackground=BLUE,
                           selectforeground=BAY, font=("Segoe UI", 10), borderwidth=0, highlightthickness=1,
                           highlightbackground=FIELD, highlightcolor=BLUE)
        self._label(content, "Visible card order", bold=True).grid(row=6, column=0, columnspan=2, sticky="w")
        order.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(4, 8))
        wide = tk.BooleanVar()
        tools = tk.Frame(content, bg=RAIL)
        tools.grid(row=8, column=0, columnspan=2, sticky="ew")

        def pick_accent():
            _, color = colorchooser.askcolor(self.settings.accent, parent=window, title="Card accent color")
            if color:
                self.settings.accent = color
                self._save()

        def selection():
            selected = order.curselection()
            return selected[0] if selected else None

        def update_selection(_event=None):
            index = selection()
            wide.set(index is not None and self.settings.cards[index] in self.settings.wide_cards)
            wide_button.configure(state="normal" if index is not None else "disabled")
            up.configure(state="normal" if index is not None and index > 0 else "disabled")
            down.configure(state="normal" if index is not None and index + 1 < len(self.settings.cards) else "disabled")

        def refresh_order(index):
            order.delete(0, tk.END)
            for key in self.settings.cards:
                suffix = " · Wide" if key in self.settings.wide_cards else ""
                order.insert(tk.END, CARD_LABELS[key] + suffix)
            if index is not None and self.settings.cards:
                order.selection_set(index)
                order.see(index)
            update_selection()

        def move(offset):
            index = selection()
            if index is None or not 0 <= index + offset < len(self.settings.cards):
                return
            cards = list(self.settings.cards)
            cards[index + offset], cards[index] = cards[index], cards[index + offset]
            self.settings.cards = tuple(cards)
            self._save()
            refresh_order(index + offset)

        def change_width():
            index = selection()
            if index is None:
                return
            key = self.settings.cards[index]
            widths = set(self.settings.wide_cards)
            if wide.get():
                widths.add(key)
            else:
                widths.discard(key)
            self.settings.wide_cards = tuple(card for card in CARD_LABELS if card in widths)
            self._save()
            refresh_order(index)

        up = ttk.Button(tools, text="Move up", command=lambda: move(-1))
        down = ttk.Button(tools, text="Move down", command=lambda: move(1))
        wide_button = ttk.Checkbutton(tools, text="Wide card", variable=wide, command=change_width)
        up.pack(side="left", padx=(0, 4))
        down.pack(side="left", padx=(0, 8))
        wide_button.pack(side="left")
        ttk.Button(content, text="Accent color…", command=pick_accent).grid(row=9, column=0, sticky="w", pady=(12, 0))
        ttk.Button(content, text="Done", style="Accent.TButton", command=window.destroy).grid(row=9, column=1,
                                                                                              sticky="e", pady=(12, 0))
        order.bind("<<ListboxSelect>>", update_selection)
        refresh_order(0 if self.settings.cards else None)
        window.bind("<Escape>", lambda _: window.destroy())
        window.grab_set()
        entry.focus_set()

    def _change_layout(self, _event):
        self.settings.fit = self.fit_var.get()
        self.settings.rotation = int(self.angle_var.get().rstrip("°"))
        self._save()

    def _change_close_behavior(self):
        self.settings.keep_running_on_close = self.keep_running_var.get()
        self._save()

    def _show_cpu_sensor(self):
        window = tk.Toplevel(self.root, bg=RAIL)
        window.title("CPU temperature")
        window.transient(self.root)
        window.resizable(False, False)
        body = tk.Frame(window, bg=RAIL, padx=19, pady=16)
        body.pack(fill="both", expand=True)
        status = tk.StringVar(value="Checking the local sensor feed…")
        self._label(body, "CPU package temperature", size=16, bold=True).pack(fill="x")
        self._label(body, variable=status, fg=ACCENT, size=12, bold=True).pack(fill="x", pady=(7, 8))
        source = self._label(body, fg=BLUE)
        source.configure(wraplength=348, justify="left")
        source.pack(fill="x", pady=(0, 7))
        guidance = self._label(body, "In Libre Hardware Monitor, enable Options → Log Sensors, choose a short "
                               "logging interval, then select the folder that contains its CSV logs.", fg=MUTED)
        guidance.configure(wraplength=348, justify="left")
        guidance.pack(fill="x", pady=(0, 10))
        buttons = tk.Frame(body, bg=RAIL)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="Choose log folder…", command=lambda: choose_folder()).pack(side="left", padx=(0, 5))
        retry = ttk.Button(buttons, text="Check again")
        retry.pack(side="left", padx=(0, 5))
        ttk.Button(buttons, text="Done", command=window.destroy).pack(side="right")
        links = tk.Frame(body, bg=RAIL)
        links.pack(fill="x", pady=(7, 0))
        ttk.Button(links, text="Get Libre Hardware Monitor", command=lambda: webbrowser.open(
            "https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases/latest",
        )).pack(side="left", padx=(0, 5))
        ttk.Button(links, text="Use local HTTP feed", command=lambda: set_folder("")).pack(side="left")
        window.bind("<Escape>", lambda _: window.destroy())
        readings = SimpleQueue()

        def display_result():
            try:
                reading = readings.get_nowait()
            except Empty:
                window.after(70, display_result)
                return
            status.set(f"{reading.celsius:.0f}°C · {reading.detail}" if reading.celsius is not None else reading.detail)
            retry.configure(state="normal")

        def check():
            retry.configure(state="disabled")
            status.set("Checking the local sensor feed…")
            folder = self.settings.cpu_log_folder
            source.configure(text=folder or "Source: local HTTP feed")
            Thread(target=lambda: readings.put(read_cpu_temperature(folder)), name="Probe CPU sensor", daemon=True).start()
            window.after(70, display_result)

        def set_folder(folder):
            self.settings.cpu_log_folder = folder
            self.metrics.cpu_log_folder = folder
            self._save()
            check()

        def choose_folder():
            folder = filedialog.askdirectory(parent=window, title="Select Libre Hardware Monitor log folder")
            if folder:
                set_folder(folder)

        retry.configure(command=check)
        check()

    def _change_startup(self):
        if self.startup is None:
            return
        enabled = self.startup_var.get()
        self.startup_check.configure(state="disabled")
        self.startup_error.pack_forget()

        def update():
            error = ""
            try:
                self.startup.set_enabled(enabled)
            except (OSError, subprocess.SubprocessError) as problem:
                error = str(problem)
                logging.warning("Could not change the Windows Startup shortcut: %s", error)
            self.events.put(("startup", self.startup.enabled(), error))

        Thread(target=update, name="Update Windows Startup", daemon=True).start()

    def _choose_background(self, _event):
        name = self.background_var.get()
        if name == "Color":
            self._pick_color()
        elif name == "Wallpaper" and self.wallpaper is None:
            self._choose_image(True)
        else:
            self.settings.background = name
            self._save()
            self._show_controls()
        self.background_var.set(self.settings.background)

    def _pick_color(self):
        _, value = colorchooser.askcolor(self.settings.color, parent=self.root, title="Dashboard background")
        if value:
            self.settings.color = value
            self.settings.background = "Color"
            self._save()
            self._show_controls()

    def _choose_image(self, wallpaper):
        path = filedialog.askopenfilename(parent=self.root, title="Open wallpaper" if wallpaper else "Open image",
                                          filetypes=IMAGE_TYPES)
        if not path:
            return
        try:
            image = load_still(path)
        except (OSError, ValueError, Image.DecompressionBombError):
            self.media_status.set("Could not open that image. Choose a supported image file.")
            return
        if wallpaper:
            self.wallpaper = image
            self.settings.wallpaper = path
            self.settings.background = "Wallpaper"
        else:
            self.image = image
            self.settings.image = path
        self._save()
        self._show_controls()

    @staticmethod
    def _saved_image(path):
        if path:
            try:
                return load_still(path)
            except (OSError, ValueError, Image.DecompressionBombError):
                logging.warning("A saved image is unavailable")
        return None

    def _set_mode(self, mode):
        if mode == self.settings.mode:
            return
        self.settings.mode = mode
        if self.video:
            self.video.close()
            self.video = None
        self._save()
        self._show_controls()
        if mode == "Video":
            self._open_saved_video()

    def _choose_video(self):
        path = filedialog.askopenfilename(parent=self.root, title="Open video", filetypes=VIDEO_TYPES)
        if path:
            self.settings.video = path
            self._save()
            self._show_controls()
            self._open_saved_video()

    def _open_saved_video(self):
        if self.video:
            self.video.close()
        self.video = VideoPlayer(self.settings.video, loop=self.settings.loop) if self.settings.video else None
        self.revision += 1

    def _toggle_play(self):
        if self.video:
            self.video.play(not self.video.playing)

    def _seek(self, seconds):
        if self.video:
            self.video.seek(seconds)

    def _begin_seek(self, _event):
        self.scrubbing = True

    def _end_seek(self, _event):
        self.scrubbing = False
        self._seek(self.timeline.get())

    def _change_loop(self):
        self.settings.loop = self.loop_var.get()
        if self.video:
            self.video.set_loop(self.settings.loop)
        self._save()

    def _save(self):
        self.revision += 1
        try:
            self.settings.save(self.settings_file)
        except OSError:
            logging.exception("Could not save display settings")
            self.media_status.set("Windows could not save these settings")

    def _monitor(self):
        return next((monitor for monitor in self.monitors if monitor.device == self.settings.target), None)

    def _toggle(self):
        if self.wanted_output:
            self._disconnect()
        else:
            self._connect()

    def _connect(self):
        if self.exiting or self.wanted_output:
            return
        if self.usb is not None:
            self.status.set("Finishing the previous USB session. Try again in a moment.")
            return
        if self.settings.target == "usb":
            self._render_if_changed()
            self.status.set("Connecting to USB display…")
            self.usb = USBOutput(LiveFrame(self.packet), self.events)
        else:
            monitor = self._monitor()
            if monitor is None:
                self.status.set("Choose an available display")
                return
            try:
                self.monitor_output = MonitorOutput(self.root, monitor, self._disconnect)
                self._render_if_changed()
                self.monitor_output.show(self.frame)
            except (OSError, tk.TclError) as error:
                logging.warning("Could not open %s: %s", monitor.device, error)
                self.status.set("Windows could not open this display")
                return
            self.status.set(f"Connected · {monitor.label}")
        self.wanted_output = True
        self.power_button.configure(text="Disconnect display")

    def _disconnect(self):
        self.wanted_output = False
        if self.usb is not None:
            self.usb.stop.set()
        if self.monitor_output:
            self.monitor_output.close()
            self.monitor_output = None
        self.status.set("Preview only")
        self.power_button.configure(text="Connect display")

    def _size(self):
        monitor = self._monitor()
        if monitor is None:
            return USB_SIZE
        scale = min(1.0, 1440 / max(monitor.width, monitor.height))
        return round(monitor.width * scale), round(monitor.height * scale)

    def _render_if_changed(self):
        size = self._size()
        logical = scene_size(size, self.settings.rotation)
        snapshot = self.video.state if self.video is not None and self.settings.mode == "Video" else None
        media = self.image if self.settings.mode == "Image" else snapshot.image if snapshot else None
        readings = self.metrics.latest
        key = self.revision, size
        if key == self.last_scene_key and media is self.last_media and (media is not None or readings is self.last_readings):
            return
        scene = (fit_image(media, logical, self.settings.fit) if media is not None
                 else dashboard_image(logical, self.settings, readings, self.wallpaper))
        self.frame = orient(scene, self.settings.rotation)
        self.last_scene_key = key
        self.last_media = media
        self.last_readings = readings
        if self.settings.target == "usb":
            self.packet = encode_frame(self.frame)
        if self.monitor_output:
            self.monitor_output.show(self.frame)
        self._draw_preview()

    def _draw_preview(self):
        if self.frame is None or self.root.state() == "withdrawn":
            return
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        if width < 64 or height < 52:
            return
        picture = ImageOps.contain(self.frame, (width - 48, height - 34), Image.Resampling.LANCZOS)
        self.preview_photo = ImageTk.PhotoImage(picture, master=self.canvas)
        x, y = width / 2, height / 2
        w, h = picture.size
        self.canvas.delete("all")
        self.canvas.create_rectangle(x-w/2-9, y-h/2-9, x+w/2+9, y+h/2+9, fill="#080f1a", outline=FIELD, width=2)
        self.canvas.create_image(x, y, image=self.preview_photo)
        self.preview_cards.clear()
        if self.settings.mode == "Dashboard":
            rotation = self.settings.rotation
            logical = scene_size(self.frame.size, rotation)
            scale_x, scale_y = w / self.frame.width, h / self.frame.height
            for key, box in dashboard_boxes(logical, self.settings).items():
                left, top, right, bottom = orient_box(box, logical, rotation)
                self.preview_cards[key] = (x - w/2 + left * scale_x, y - h/2 + top * scale_y,
                                           x - w/2 + right * scale_x, y - h/2 + bottom * scale_y)
        self._mark_card_drag()
        monitor = self._monitor()
        physical = (monitor.width, monitor.height) if monitor else USB_SIZE
        self.preview_format.configure(text=f"{physical[0]} × {physical[1]} · {self.settings.rotation}°")

    def _card_at(self, x, y):
        return next((key for key, (left, top, right, bottom) in self.preview_cards.items()
                     if left <= x < right and top <= y < bottom), None)

    def _card_cursor(self, event):
        self.canvas.configure(cursor="fleur" if self._card_at(event.x, event.y) else "")

    def _begin_card_drag(self, event):
        self.drag_source = self._card_at(event.x, event.y)
        self.drag_target = None
        self._mark_card_drag()

    def _drag_card(self, event):
        if self.drag_source is None:
            return
        self.drag_target = self._card_at(event.x, event.y)
        self._mark_card_drag()

    def _mark_card_drag(self):
        self.canvas.delete("card-drag")
        for key, color, outline in ((self.drag_source, BLUE, 2), (self.drag_target, ACCENT, 3)):
            if key is not None and key in self.preview_cards:
                self.canvas.create_rectangle(*self.preview_cards[key], outline=color, width=outline, tags="card-drag")

    def _drop_card(self, event):
        if self.drag_source is not None:
            cards = move_card(self.settings.cards, self.drag_source, self._card_at(event.x, event.y))
            if cards != self.settings.cards:
                self.settings.cards = cards
                self._save()
                self._render_if_changed()
        self.drag_source = self.drag_target = None
        self._mark_card_drag()

    @staticmethod
    def _timestamp(seconds):
        mins, secs = divmod(int(seconds), 60)
        return f"{mins}:{secs:02d}"

    def _refresh_video_controls(self):
        if self.settings.mode != "Video":
            return
        enabled = "normal" if self.video else "disabled"
        self.play_button.configure(state=enabled, text="Pause" if self.video and self.video.playing else "Play")
        self.restart_button.configure(state=enabled)
        if self.video:
            state = self.video.state
            self.media_status.set(state.error)
            self.timeline.configure(state="normal" if state.duration else "disabled", to=state.duration or 1)
            if not self.scrubbing:
                self.timeline.set(state.position)
            duration = f" / {self._timestamp(state.duration)}" if state.duration else ""
            self.time_label.configure(text=f"{self._timestamp(state.position)}{duration}")
        else:
            self.timeline.configure(state="disabled")

    def _start_tray(self):
        icon = Image.new("RGBA", (64, 64))
        draw = ImageDraw.Draw(icon)
        draw.rounded_rectangle((12, 4, 51, 59), radius=9, fill="#263a50", outline=BLUE, width=3)
        draw.rectangle((20, 17, 43, 21), fill=ACCENT)
        draw.rectangle((20, 27, 38, 31), fill=BLUE)
        draw.rectangle((20, 37, 43, 41), fill=BLUE)
        tray = pystray.Icon("MarsLCD", icon, "Mars LCD", pystray.Menu(
            pystray.MenuItem("Open controls", lambda: self.events.put(("show", None, "")), default=True),
            pystray.MenuItem("Exit Mars LCD", lambda: self.events.put(("exit", None, ""))),
        ))
        Thread(target=tray.run, name="Windows tray", daemon=True).start()
        return tray

    def _show(self):
        self.root.deiconify()
        self.root.lift()
        self._draw_preview()

    def _hide(self):
        self.root.withdraw()

    def _close_controls(self):
        if self.settings.keep_running_on_close:
            self._hide()
        else:
            self._exit()

    def _exit(self):
        if self.exiting:
            return
        self.exiting = True
        self._disconnect()
        if self.video:
            self.video.close()
        self.metrics.close()
        self.tray.stop()
        self.root.withdraw()
        self._finish_exit()

    def _finish_exit(self):
        if self.usb is not None and self.usb.thread.is_alive():
            self.root.after(70, self._finish_exit)
            return
        self.root.destroy()

    def _events(self):
        while True:
            try:
                action, source, message = self.events.get_nowait()
            except Empty:
                break
            if action == "exit":
                self._exit()
                break
            if action == "show":
                self._show()
            if action == "startup":
                self.startup_var.set(source)
                self.startup_check.configure(state="normal")
                if message:
                    self.startup_error.configure(text=message)
                    self.startup_error.pack(fill="x", pady=(4, 0))
            if source is self.usb and self.usb is not None:
                if action == "usb" and self.wanted_output:
                    self.status.set(message)
                elif action == "usb-error":
                    self.status.set(message)
                elif action == "usb-closed":
                    self.usb = None
                    self.wanted_output = False
                    self.power_button.configure(text="Connect display")

    def _tick(self):
        self._events()
        if self.exiting:
            return
        if self.instance.requested():
            self._show()
        self._render_if_changed()
        playing = self.settings.mode == "Video" and self.video is not None and self.video.playing
        if self.usb is not None and self.wanted_output and self.packet is not None:
            self.usb.frame = LiveFrame(self.packet, VIDEO_INTERVAL if playing else FRAME_INTERVAL)
        if self.root.state() != "withdrawn":
            self._refresh_video_controls()
        self.root.after(65 if playing else 150, self._tick)


def run(settings_file, *, background=False, preview_only=False, startup=None):
    instance = DesktopInstance()
    try:
        if instance.existing:
            if not background:
                instance.request_window()
            return 0
        enable_dpi_awareness()
        root = tk.Tk()
        root.withdraw()
        panel = ControlPanel(root, instance, settings_file, background=background, preview_only=preview_only,
                             startup=startup)
        try:
            root.mainloop()
        finally:
            if not panel.exiting:
                panel._exit()
        return 0
    finally:
        instance.close()
