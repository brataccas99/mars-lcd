# Mars LCD

Mars LCD is an independent Windows project for embedded PC case displays. The goal is to support panels across brands and controller families. The current build is verified on one **360 × 960 MS912C USB display** sold by Mars Gaming. It can show a PC dashboard, a static image, or a color and orientation test using the installed libusb-win32 driver and Windows HID support.

## Compatibility

The initial test unit reported USB `345F:9132`, an `MS912C` chip, and panel port `6`. Its EDID reports a 360 × 960 active image, 472 × 996 total pixels, and a 28.20 MHz pixel clock. The local vendor SDK log confirms mode `0xA0` for this unit. The USB ID is shared by other display sizes and chip revisions. Use the software only with a 360 × 960 panel that matches the `probe` result. The retail case model is still unconfirmed. Keep the vendor driver installed and exit the **MARS GAMING** app from the Windows system tray before sending frames.

## Run on Windows

Use 64-bit Python 3.11 or newer. Run the setup commands from PowerShell in this directory.

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe mars_lcd.py probe
```

After exiting the Mars Gaming app, run the 15-second color test.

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

Run `dist\MarsLCD.exe` to show the dashboard after a 12-second color-bar warmup. The executable bundles Python and its dependencies and uses the installed display driver. Logs are written to `%LOCALAPPDATA%\MarsLCD\mars-lcd.log`.

For startup, copy the executable to a stable location and put a shortcut to it in your Windows Startup folder (`shell:startup`). If the vendor app starts too, Mars LCD waits for it to exit before sending frames. For an unattended start, turn off the vendor app's automatic launch. On the test PC, the vendor's sign-in task is named `MARS GAMINGPowerBoot`. To switch back, disable the Mars LCD startup entry and end `MarsLCD.exe` from Task Manager before opening the vendor app. [Microsoft's Startup folder instructions](https://support.microsoft.com/en-us/windows/configure-startup-applications-in-windows-115a420a-0bff-4a6f-90e0-1934c844e473)

## Reliability investigation

On December 21, 2026, the installed vendor app (`1.0.0.47`) repeatedly logged `List<T>.Add` index errors in `CpuIDData.GetInfo`, collection-modified exceptions in `DisplayInfo.SetValue`, and a null reference in `GetGPUData` during default theme loading. While the panel was dark with the vendor app running, a read-only probe reported an active link and disabled screen output. The vendor SDK also logged USB I/O failures and device recovery attempts on earlier dates. On December 13 at 08:20:15 local time, Windows recorded a wake, followed by a USB error at 08:20:24 and the SDK removing the display at 08:20:25. The cause of the flicker in the dashboard test remains open.

Mars LCD reads CPU and memory usage through Windows every two seconds and sends the current frame to the panel twice per second. During a December 21 retest, the panel showed Welcome while holding one frame, and the next frame transfer timed out. The repeated-frame test sent 80 frames successfully in 40 seconds, and the color bars were visible during the run. The user reported a lit backlight with no image after the vendor app restarted. A standalone dashboard test sent 28 frames while the panel showed only its backlight or Welcome. A follow-up test used one USB session to show color bars, switch to the dashboard, and switch back to the bars. All three images were confirmed visually and all 60 frame transfers completed without a USB error. The reason for the intermittent dashboard start remains open.

Later on December 21, the owner confirmed that the packaged dashboard stayed visible during normal use and reported frequent dropouts with the vendor app. At that check the replacement had been running for about 26 minutes with zero logged USB errors or reconnects.

In continuous mode the controller checks panel status and reopens the USB interfaces after an I/O error, a lost link, or a disabled panel output. It also reopens the display and redraws after a Windows sleep interval. Prolonged visual stability and recovery after a real sleep/wake cycle remain to be verified.

Run the frame encoding, static refresh, dashboard warmup, EDID parsing, USB reconnect, and simulated Windows resume tests with `.\.venv\Scripts\python.exe -m unittest -v` from PowerShell in this directory.

## References

- [MS912C case display wire protocol and timing reference](https://github.com/codehz/msdisplay/blob/main/ms2160/PROTOCOL.md)
- [MS912C EDID and display-link register reference](https://lore-kernel.gnuweeb.org/dri-devel/20261206081017.109737-1-hjf3108%40gmail.com/T/)
- [libusb-win32 Windows USB API header](https://github.com/mcuee/libusb-win32/blob/master/libusb/src/lusb0_usb.h)
- [Windows API for measuring time spent awake](https://learn.microsoft.com/en-us/windows/win32/api/realtimeapiset/nf-realtimeapiset-queryunbiasedinterrupttime)
