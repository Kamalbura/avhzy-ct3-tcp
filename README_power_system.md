# Power Meter TCP Client-Server System

This system provides precise power measurement capture with a Python client and Lua server setup.

## Files Overview

1. **`power_client.py`** - Python TCP client that sends START commands and analyzes data
2. **`power_meter_server.lua`** - Lua script for your power meter device
3. **`test_power_system.py`** - Mock server for testing the client

## System Architecture

```
Python Client (PC) ←→ TCP Connection ←→ Lua Server (Power Meter)
     |                                        |
     ├─ Sends START every 60s                ├─ Listens for commands
     ├─ Receives 30s data stream             ├─ Captures for exactly 30s
     ├─ Calculates power metrics             ├─ Sends completion signal
     └─ Generates reports                    └─ High-precision timing
```

## Usage Instructions

### For Testing (without actual power meter):

1. **Start the mock server:**
   ```bash
   python test_power_system.py
   ```

2. **In another terminal, run the client:**
   ```bash
   python power_client.py
   ```

### For Real Power Meter:

1. **Upload `power_meter_server.lua` to your power meter**
2. **Run the script on your meter** (it will listen on TCP)
3. **Update the HOST in `power_client.py`** to your meter's IP address
4. **Run the client:**
   ```bash
   python power_client.py
   ```

## Features

### Python Client Features:
- **Automated Scheduling**: Sends START command every 60 seconds
- **Precise Timing**: Tracks PC-side timing from first to last data received
- **Real-time Analysis**: Calculates power metrics during capture
- **Multiple Modes**: Single capture, continuous, or limited count
- **Comprehensive Reports**: Summary statistics across all captures

### Lua Server Features:
- **Command Protocol**: START, STOP, STATUS, PING commands
- **Precise Timing**: Uses high-resolution timers (microsecond precision)
- **Controlled Sampling**: 100Hz sampling rate (configurable)
- **Robust Communication**: Error handling and status reporting
- **Debug Mode**: Optional debug output for troubleshooting

## Data Analysis Metrics

For each 30-second capture, the system calculates:

- **Reading Count**: Total number of samples received
- **PC Duration**: Wall-clock time from START to completion
- **Average Values**: Voltage, Current, and Power
- **Total Energy**: Energy consumption in Wh for the 30s period
- **First/Last Readings**: For timing verification
- **Statistical Analysis**: Mean, std deviation across multiple captures

## Configuration

### Python Client (`power_client.py`):
```python
HOST = "127.0.0.1"        # Power meter IP
PORT = 1001               # TCP port
INTERVAL_SECONDS = 60     # Time between captures
CAPTURE_TIMEOUT = 45      # Max wait time for data
```

### Lua Server (`power_meter_server.lua`):
```lua
local DURATION_S = 30         -- Capture duration
local SAMPLE_RATE_MS = 10     -- 10ms = 100Hz
local DEBUG = true            -- Enable debug output
```

## Protocol Commands

| Command | Description | Response |
|---------|-------------|----------|
| `START` | Begin 30s capture | `ACK:START` + data stream + `SESSION:30S_DONE` |
| `STOP`  | Stop current capture | `ACK:STOP` |
| `STATUS`| Get current status | Status information |
| `PING`  | Connection test | `PONG` |

## Data Format

Each reading line format:
```
Voltage: 12.345 V, Current: 1.234 A, Power: 15.234 W
```

Session completion format:
```
SESSION:30S_DONE samples=3000 duration=30.1s
```

## Troubleshooting

1. **Connection Issues**: Verify IP address and port settings
2. **No Data Received**: Check if Lua script is running on meter
3. **Timing Issues**: Ensure both devices have stable network connection
4. **Missing Readings**: Check sampling rate and network bandwidth

## Example Output

```
[12:34:56] Initiating capture...
START command sent, waiting for data...
Received 100 readings...
Received 200 readings...
...
Session completed. Received 3000 readings.

--- Capture Analysis [2025-01-18 12:35:26] ---
Readings Count:    3000
PC Duration:       30.123 seconds
Average Voltage:   12.345 V
Average Current:   2.456 A
Average Power:     30.345 W
Total Energy:      0.252875 Wh
First Reading:     V=12.340, I=2.450, P=30.233
Last Reading:      V=12.350, I=2.460, P=30.401
```

This system provides precise, automated power measurement with comprehensive analysis and reporting capabilities.
