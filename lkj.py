import socket
import statistics
import time

HOST = "127.0.0.1"   # replace with your device IP
PORT = 1001              # replace with your tcp port

def analyze_block(block_id, samples):
    """Perform small analysis on one block of samples."""
    voltages = [s[1] for s in samples]
    currents = [s[2] for s in samples]
    powers   = [s[3] for s in samples]

    print(f"\n=== Analysis for Block {block_id} ===")
    print(f"Samples: {len(samples)}")
    print(f"Voltage: mean={statistics.mean(voltages):.3f}V, min={min(voltages):.3f}, max={max(voltages):.3f}")
    print(f"Current: mean={statistics.mean(currents):.3f}A, min={min(currents):.3f}, max={max(currents):.3f}")
    print(f"Power:   mean={statistics.mean(powers):.3f}W, min={min(powers):.3f}, max={max(powers):.3f}")

    # --- Timing analysis ---
    # Device timestamps (µs from capture start)
    device_times = [s[0] for s in samples]
    # Arrival times (converted to µs relative to block start)
    arrival_times = [s[4] for s in samples]

    # Compute average offset
    offsets = [arrival_times[i] - device_times[i] for i in range(len(samples))]
    print(f"Timing: mean offset={statistics.mean(offsets):.1f} µs, "
          f"min offset={min(offsets):.1f} µs, max offset={max(offsets):.1f} µs")

    # --- Duration comparison ---
    # Device timestamps are in µs; arrival_times are already in µs relative to block start
    if len(device_times) >= 2:
        device_span_us = device_times[-1] - device_times[0]
        arrival_span_us = arrival_times[-1] - arrival_times[0]

        expected_us = 30 * 1_000_000

        def fmt_us(us):
            # format microseconds to seconds with 6 decimal places
            return f"{us/1_000_000:.6f}s"

        print("Duration:")
        print(f"  Device span:  {fmt_us(device_span_us)} ({device_span_us} µs)")
        print(f"  Arrival span: {fmt_us(arrival_span_us)} ({int(arrival_span_us)} µs)")
        print(f"  Expected:     {fmt_us(expected_us)} (30.000000s)")

        dev_diff = device_span_us - expected_us
        arr_diff = arrival_span_us - expected_us
        print(f"  Device vs expected:  {dev_diff/1_000_000:+.6f}s")
        print(f"  Arrival vs expected: {arr_diff/1_000_000:+.6f}s")
    else:
        print("Duration: not enough samples to compute span (need >=2)")

def run_client():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.connect((HOST, PORT))
    print("Connected to server")

    buffer = []
    block_id = None
    block_size = None
    block_start_time = None

    try:
        with sock.makefile("r") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue

                if line.startswith("BLOCK"):
                    # Start of block
                    _, seq, size = line.split(",")
                    block_id = int(seq)
                    block_size = int(size)
                    buffer = []
                    block_start_time = time.time()  # seconds

                elif line == "END":
                    # Block finished
                    if block_id is not None:
                        analyze_block(block_id, buffer)
                    block_id = None
                    block_size = None
                    buffer = []

                else:
                    # Sample line
                    parts = line.split(",")
                    if len(parts) == 4:
                        ts = int(parts[0])  # device timestamp (µs)
                        v = float(parts[1])
                        c = float(parts[2])
                        p = float(parts[3])

                        # Capture arrival time relative to block start in µs
                        now = (time.time() - block_start_time) * 1_000_000
                        buffer.append((ts, v, c, p, now))

    except KeyboardInterrupt:
        print("Stopped by user")
    finally:
        sock.close()

if __name__ == "__main__":
    run_client()
