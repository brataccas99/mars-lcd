# Mars LCD

An independent Windows controller for a **360 × 960 USB case display** sold by Mars Gaming. It can show a PC dashboard, a static image, or a color and orientation test. It uses the installed libusb-win32 driver and Windows HID support.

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

## Reliability investigation

On December 21, 2026, the installed vendor app (`1.0.0.47`) repeatedly logged `List<T>.Add` index errors in `CpuIDData.GetInfo`, collection-modified exceptions in `DisplayInfo.SetValue`, and a null reference in `GetGPUData` during default theme loading. The vendor SDK also logged USB I/O failures and device recovery attempts on earlier dates. On December 13 at 08:20:15 local time, Windows recorded a wake, followed by a USB error at 08:20:24 and the SDK removing the display at 08:20:25. The cause of the flicker in the dashboard test remains open.

Mars LCD reads CPU and memory usage through Windows, retransmits only when the rendered frame changes, and checks panel status while running. In continuous mode it reopens the USB interfaces after an I/O error, a lost link, or a disabled panel output. It also reopens the display and redraws after a Windows sleep interval. On the initial unit, a one-minute dashboard run sent 29 frames without USB errors while the panel still visibly flickered or went black. A 45-second test sent one static frame and passed 22 panel-status checks. Both a 100 ms and a 16 ms frame-trigger delay completed eight transfers with the display gate enabled and the link asserted at every sample. Suppressing the frame trigger during a separate test resulted in a USB timeout. Visual stability and recovery after a real sleep/wake cycle remain to be verified.

Run the frame encoding, EDID parsing, USB reconnect, and simulated Windows resume tests with `.\.venv\Scripts\python.exe -m unittest -v` from PowerShell in this directory.

## References

- [MS912C case display wire protocol and timing reference](https://github.com/codehz/msdisplay/blob/main/ms2160/PROTOCOL.md)
- [MS912C EDID and display-link register reference](https://lore-kernel.gnuweeb.org/dri-devel/20261206081017.109737-1-hjf3108%40gmail.com/T/)
- [libusb-win32 Windows USB API header](https://github.com/mcuee/libusb-win32/blob/master/libusb/src/lusb0_usb.h)
- [Windows API for measuring time spent awake](https://learn.microsoft.com/en-us/windows/win32/api/realtimeapiset/nf-realtimeapiset-queryunbiasedinterrupttime)
