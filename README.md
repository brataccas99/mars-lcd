# Mars LCD

Mars LCD is an independent Windows project for embedded PC case displays. Its desktop controls show a live preview and can send a dashboard, an image, or a looping video to the selected display. It can also use case screens that Windows recognizes as desktop monitors. The verified direct USB profile is the **360 × 960 MS912C** display sold by Mars Gaming.

## Compatibility

For HDMI, DisplayPort, or another screen that appears in Windows Display Settings, extend the desktop to that display and choose it in **Output**. Mars LCD opens a borderless window on that monitor. Use **Disconnect display** or Escape to close the output window.

For direct USB, the initial test unit reported USB `345F:9132`, an `MS912C` chip, and panel port `6`. Its EDID reports a 360 × 960 active image, 472 × 996 total pixels, and a 28.20 MHz pixel clock. The local vendor SDK log confirms mode `0xA0` for this unit. The USB ID is shared by other display sizes and chip revisions. Use direct USB output with a 360 × 960 panel that matches the `probe` result. The retail case model is still unconfirmed. Keep the vendor driver installed and exit the **MARS GAMING** app from the Windows system tray before sending frames.

## Run on Windows

Use 64-bit Python 3.11 or newer. Run the setup commands from PowerShell in this directory.

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe mars_lcd.py probe
.\.venv\Scripts\pythonw.exe windows_launcher.py
```

Choose a source in the desktop controls.

- **Dashboard** shows your choice of CPU load and temperature, memory, NVIDIA GPU load and temperature, system drive usage, network throughput, clock, and uptime. Choose a preset, a custom color, or an image wallpaper. Drag cards in the live preview to reorder them. Open **Customize** for an optional heading, columns, card size, spacing, text size, keyboard-accessible move buttons, wider cards, and accent color. By default the heading is blank and the cards fill the screen.
- **Image** opens local photos and graphics. **Fill** crops the edges to cover the screen. **Fit** keeps the whole image visible.
- **Video** opens local videos and animated GIFs. Use Play/Pause, Restart, the timeline, and Loop. Playback is silent. The direct USB output is limited to 8 frames per second to leave room for the panel's frame transfer.

Rotation applies to every source. Mars LCD saves your selection locally in `%LOCALAPPDATA%\MarsLCD\settings.json`. **Keep running when closed** is on by default, so clicking X hides the controls and leaves the display in the background. **Hide to tray** does the same on demand. Reopen the controls from the tray or by launching Mars LCD again. Uncheck the setting to exit when you close the window, or use **Exit Mars LCD** in the tray menu.

**CPU temperature** reads package or die temperature from Libre Hardware Monitor. Enable **Options → Log Sensors** with a short logging interval, then select the monitor's log folder under **CPU sensor… → Choose log folder**. Mars LCD follows the latest CSV and marks stale readings unavailable. It can also read a local HTTP feed at `http://127.0.0.1:8085/data.json` if one is already configured. [Libre Hardware Monitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor)

For a direct USB diagnostic from PowerShell, exit both desktop controllers and run the 15-second color test.

```powershell
.\.venv\Scripts\python.exe mars_lcd.py test
```

`dashboard` displays CPU and physical memory usage. `image` fits a static image to the panel, preserving its aspect ratio. Press Ctrl+C to stop either command, or pass `--seconds 60` for a timed run. To switch back, start the vendor app again.

```powershell
.\.venv\Scripts\python.exe mars_lcd.py dashboard
.\.venv\Scripts\python.exe mars_lcd.py image .\picture.png
```

If the dashboard opens to a blank panel or Welcome screen, `dashboard --warmup-seconds 12` shows the color bars first and switches to the dashboard over the same USB connection. This is the sequence that displayed both images on the test unit.

## Standalone executable and sign-in startup

Build the 64-bit Windows executable from PowerShell in this directory.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --onefile --windowed --name MarsLCD --specpath build windows_launcher.py
```

Run `dist\MarsLCD.exe` to open the desktop controls. The verified USB panel uses a 12-second color-bar warmup before showing your content. The executable bundles Python and its dependencies and uses the installed USB display driver for direct USB output. Logs are written to `%LOCALAPPDATA%\MarsLCD\mars-lcd.log`.

Copy the executable to a stable location, open it, and check **Start with Windows** under **Screen layout**. This creates a shortcut in your Windows Startup folder (`shell:startup`) that launches Mars LCD in the tray at sign-in. Uncheck the option to turn it off. If the vendor app starts too, Mars LCD waits for it to exit before sending USB frames. For an unattended start, turn off the vendor app's automatic launch. On the test PC, the vendor's sign-in task is named `MARS GAMINGPowerBoot`. To switch back, uncheck **Start with Windows** and exit Mars LCD from the tray before opening the vendor app. [Microsoft's Startup folder instructions](https://support.microsoft.com/en-us/windows/configure-startup-applications-in-windows-115a420a-0bff-4a6f-90e0-1934c844e473)

## Reliability investigation

On December 21, 2026, the installed vendor app (`1.0.0.47`) repeatedly logged `List<T>.Add` index errors in `CpuIDData.GetInfo`, collection-modified exceptions in `DisplayInfo.SetValue`, and a null reference in `GetGPUData` during default theme loading. While the panel was dark with the vendor app running, a read-only probe reported an active link and disabled screen output. The vendor SDK also logged USB I/O failures and device recovery attempts on earlier dates. On December 13 at 08:20:15 local time, Windows recorded a wake, followed by a USB error at 08:20:24 and the SDK removing the display at 08:20:25. The cause of the flicker in the dashboard test remains open.

Mars LCD reads CPU and memory usage through Windows every two seconds and sends the current frame to the panel twice per second. During a December 21 retest, the panel showed Welcome while holding one frame, and the next frame transfer timed out. The repeated-frame test sent 80 frames successfully in 40 seconds, and the color bars were visible during the run. The user reported a lit backlight with no image after the vendor app restarted. A standalone dashboard test sent 28 frames while the panel showed only its backlight or Welcome. A follow-up test used one USB session to show color bars, switch to the dashboard, and switch back to the bars. All three images were confirmed visually and all 60 frame transfers completed without a USB error. The reason for the intermittent dashboard start remains open.

Later on December 21, the owner confirmed that the packaged dashboard stayed visible during normal use and reported frequent dropouts with the vendor app. At that check the replacement had been running for about 26 minutes with zero logged USB errors or reconnects.

In continuous mode the controller checks panel status and reopens the USB interfaces after an I/O error, a lost link, or a disabled panel output. It also reopens the display and redraws after a Windows sleep interval. Prolonged visual stability and recovery after a real sleep/wake cycle remain to be verified.

The desktop version successfully sent 77 frames to the verified USB panel, including 29 distinct decoded positions from a local MP4, in a controlled hardware test. The packaged dashboard resumed after the test, and the owner confirmed that it worked. Windows monitor enumeration and window placement were also checked on the primary and portrait desktop monitors.

Run the controller, saved settings, image rendering, and video playback tests with `.\.venv\Scripts\python.exe -m unittest -v` from PowerShell in this directory.

## References

- [MS912C case display wire protocol and timing reference](https://github.com/codehz/msdisplay/blob/main/ms2160/PROTOCOL.md)
- [MS912C EDID and display-link register reference](https://lore-kernel.gnuweeb.org/dri-devel/20261206081017.109737-1-hjf3108%40gmail.com/T/)
- [libusb-win32 Windows USB API header](https://github.com/mcuee/libusb-win32/blob/master/libusb/src/lusb0_usb.h)
- [Windows API for measuring time spent awake](https://learn.microsoft.com/en-us/windows/win32/api/realtimeapiset/nf-realtimeapiset-queryunbiasedinterrupttime)
