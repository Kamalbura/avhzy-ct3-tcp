import socket
import time
import argparse


def run_client(host="localhost", port=1001, idle_timeout=2.0):
    """Connect once and capture sessions triggered by first valid reading.

    A capture session starts when the first valid line is parsed and ends when
    no data is received for `idle_timeout` seconds (idle period), or when the
    connection is closed.
    """
    while True:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.settimeout(1.0)  # short timeout to check idle condition regularly
                s.connect((host, port))
                print(f"Connected to {host}:{port}")

                buffer = ""
                readings = []
                capturing = False
                last_data_time = time.time()

                while True:
                    try:
                        data = s.recv(1024)
                        now = time.time()
                        if data:
                            last_data_time = now
                            buffer += data.decode("utf-8")

                            # Process complete lines
                            while "\n" in buffer:
                                line, buffer = buffer.split("\n", 1)
                                if not line.strip():
                                    continue
                                parts = line.split(",")
                                if len(parts) == 4:
                                    try:
                                        ts = int(parts[0])
                                        v = float(parts[1])
                                        c = float(parts[2])
                                        p = float(parts[3])
                                    except ValueError:
                                        # Malformed numeric fields - ignore this line
                                        continue

                                    # Start capture at first valid reading
                                    if not capturing:
                                        capturing = True
                                        readings = []
                                        print("\n--- Capture started ---")

                                    readings.append((ts, v, c, p))

                        else:
                            # recv returned empty bytes -> connection closed by server
                            print("Connection closed by server.")
                            # If we're in a capture, finalize it using last received readings
                            if capturing and readings:
                                _print_summary(readings)
                                capturing = False
                            return

                    except socket.timeout:
                        # No data received during this interval; check idle timeout
                        if capturing:
                            elapsed = time.time() - last_data_time
                            if elapsed >= idle_timeout:
                                # End of capture due to idle period
                                print(f"Idle timeout ({idle_timeout}s) reached — ending capture.")
                                if readings:
                                    _print_summary(readings)
                                else:
                                    print("No readings captured in this session.")
                                capturing = False
                                readings = []
                        # else: not capturing, keep waiting

        except ConnectionRefusedError:
            print("Could not connect to server. Retrying in 5 seconds...")
            time.sleep(5)
            continue
        except KeyboardInterrupt:
            print("\nInterrupted by user — exiting.")
            break
        except Exception as e:
            print(f"Error: {e}")
            break


def _print_summary(readings):
    print("\n=== Capture Session Complete ===")
    print(f"Total Readings: {len(readings)}")
    print(f"Start Timestamp: {readings[0][0]} µs")
    print(f"End Timestamp:   {readings[-1][0]} µs")
    duration = (readings[-1][0] - readings[0][0]) / 1_000_000
    print(f"Capture Duration: {duration:.6f} seconds")

    # Simple analysis
    avg_v = sum(r[1] for r in readings) / len(readings)
    avg_c = sum(r[2] for r in readings) / len(readings)
    avg_p = sum(r[3] for r in readings) / len(readings)
    print(f"Average Voltage: {avg_v:.4f} V")
    print(f"Average Current: {avg_c:.4f} A")
    print(f"Average Power:   {avg_p:.4f} W")
    print("================================\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Persistent TCP client with idle-timeout captures")
    parser.add_argument("--host", default="localhost", help="server host (default: localhost)")
    parser.add_argument("--port", type=int, default=1001, help="server port (default: 1001)")
    parser.add_argument("--idle-timeout", type=float, default=2.0, help="seconds of idle time that marks end of a capture (default: 2.0)")
    args = parser.parse_args()

    run_client(host=args.host, port=args.port, idle_timeout=args.idle_timeout)
