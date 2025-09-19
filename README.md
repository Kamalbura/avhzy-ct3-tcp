# AVHzY CT-3 TCP Data Streamer

This project provides a simple, reliable way to stream real-time voltage, current, and power data from an **AVHzY CT-3 USB Power Meter** to a PC over a TCP connection. It uses a small Lua script running on the meter (via the Shizuku Toolbox) and a Python client on the PC to receive and display the data.

This is ideal for logging charge cycles, monitoring power consumption, or building custom power analysis or visualization tools.

## How it works

There are two components in the system:

1.  Lua script (runs on the meter, executed through Shizuku Toolbox) — reads VBUS voltage and current, computes power, and sends formatted lines over TCP.
2.  Python client (runs on your PC) — connects to the TCP server exposed by Shizuku Toolbox and prints or logs the incoming data.

The repository contains two example files that you can adapt:

- `tcp-30s.lua`  — example Lua script for the meter (30 second streaming demo)
- `avhzy-readings.py` — example Python receiver script

## Images

Here are example images you can replace with photos from your setup. Place your actual PNGs in the `images/` folder.

![AVHzY CT-3](images/ct3.png)

![Lua page in Shizuku Toolbox](images/lua-page.png)

## Prerequisites

- AVHzY CT-3 USB Power Meter
- Shizuku Toolbox (PC application) with the TCP server feature enabled
- Python 3.6+ on the PC

## Quick start

Follow these steps to get data streaming in minutes.

### 1) Enable the TCP server in Shizuku Toolbox

1. Open Shizuku Toolbox on your PC.
2. Go to Settings / Network / TCP Server and enable it.
3. Set the listening port to `1000` (or another free port) and note it down.

> Tip: If you run the Lua script and the Python client on the same PC, you can use `127.0.0.1` (localhost) as the server address.

### 2) Upload and run the Lua script on the meter

1. Open the Lua Executor tab in Shizuku Toolbox.
2. Load `tcp-30s.lua` and execute it.
3. The script will open a TCP pipe to the Toolbox and stream newline-separated lines like:

```
Voltage: 5.00 V, Current: 0.123 A, Power: 0.62 W
```

The example script runs for 30 seconds by default; you can extend or remove the timeout inside the script.

### 3) Run the Python receiver on the PC

1. Open a terminal/PowerShell in the project folder.
2. Run the Python script (update SERVER_IP and SERVER_PORT inside the script if needed):

```powershell
python avhzy-readings.py
```

The script will connect to the TCP server and print each received line to the console.

## Files in this repo

- `tcp-30s.lua` — Lua script modified from the example in the README. Streams voltage/current/power for a fixed duration.
- `avhzy-readings.py` — Python receiver that connects to the TCP server and prints received lines.

If you want to rename these files, update paths referenced in the README and the scripts accordingly.

## About the AVHzY CT-3

The AVHzY CT-3 is a compact USB power meter commonly used to measure and log USB power characteristics. Typical features and notes:

- Measurements: VBUS voltage, IBUS current, instantaneous power (calculated as V * I), accumulated energy (mAh / mWh) on some firmware variants.
- Ranges & accuracy: depends on the firmware and hardware revision — commonly supports 0–30 V range on VBUS (device-limited) and mA–A range for current, with millivolt and milliamp resolution. Check your meter's model sticker or manual for exact limits and accuracy specs.
- Interface: The meter supports on-device display, a Lua scripting interface (when used with Shizuku Toolbox), and a TCP pipe to stream data to a PC.
- Use caution: Do not exceed the device's voltage or current ratings. For safety and measurement accuracy, avoid connecting power sources that go beyond the meter's published limits.
- Calibration and firmware: Different firmware versions may change available API calls and features. If you rely on precise measurements, verify firmware version and consider calibration against a trusted reference.

Tips:

- When streaming data, run short tests first to confirm the reading stability and units.
- Use a stable USB power source for repeatable measurements; noisy sources can make readings jump.
- If your Lua scripts fail to connect, check the Shizuku Toolbox TCP server setting and that no firewall is blocking the chosen port.

## Example `tcp-30s.lua` behavior
## Interactive 30s capture UI

If you prefer to click a button and get a 30-second report (Average V/I/P and Total Energy), use `ct3_ui.py` together with the updated `tcp-30s.lua`:

- The Lua script now understands simple commands sent over the same TCP socket:
	- `START` — begin newline-delimited streaming
	- `STOP` — stop streaming early (it also auto-stops after 30s per START)

Steps:
1) On the Raspberry Pi or host running Shizuku Toolbox, load `tcp-30s.lua` and run it. You should see it print `READY` once it’s listening for commands.
2) On your Windows PC, run the UI and point it to the Pi’s IP and TCP port (default 1000):

	 - Connect
	 - Click “Start 30s Capture”
	 - After 30 seconds, the UI computes average power and total energy via trapezoidal integration and shows the report

Notes:
- The UI parses lines like: `Voltage: 5.123 V, Current: 0.456 A, Power: 2.345 W`.
- Measurements are also displayed live in the UI while capturing.
- You can change the capture duration if needed (default is 30s).

- `ct3_ui.py` — Simple Tkinter UI that connects to the Shizuku TCP server, sends START, captures 30 seconds of readings, computes average power and total energy, then shows a small report.

The script reads the meter API (e.g. `meter.get_vbus()` and `meter.get_ibus()`), sends formatted lines over the open TCP pipe, and closes the connection after the configured duration. If the TCP server is not enabled, the script exits immediately.

## Example `avhzy-readings.py` behavior

The Python script connects to the TCP server (default `127.0.0.1:1000`), reads incoming bytes, decodes UTF-8, and prints each complete line received. It gracefully handles server disconnects and common errors.

## Troubleshooting

- Connection refused: verify Shizuku Toolbox TCP server is enabled and the port matches the Python client configuration.
- Garbled/non-UTF-8 output: the Lua side should send simple ASCII/UTF-8 text. If you see strange characters, try forcing ASCII-safe output or change the receiver to handle different encodings.
- Data not updating: ensure the Lua executor is running on the meter and the meter is connected to the Shizuku Toolbox.

## Extending this project

- Add CSV or JSON logging to the Python client.
- Build a simple web dashboard to plot voltage/current in real time (WebSocket + small web server).
- Add command-line arguments to the Python script to configure server IP/port and output file.

## Contributing

Contributions welcome. Open an issue to discuss changes or submit a pull request.

## License

This project is provided under the MIT License. See `LICENSE` for details.