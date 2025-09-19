#!/usr/bin/env python3
# cvb_fixed.py — low-overhead receiver for CT-3 stream

import socket, time, sys

HOST = 'localhost'
PORT = 1001
DURATION = 30.0
EXPECTED_SPS = 500  # set to 1000 if you run at 1 kHz

def main():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)

    # 4 MB recv buffer so Windows doesn’t apply backpressure too early
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
    except OSError:
        pass

    s.connect((HOST, PORT))
    print(f"Connected to {HOST}:{PORT}")
    print(f"Monitoring for {DURATION:.0f} seconds...")

    start_time = None
    deadline = None  # will be set to start_time + DURATION when first sample arrives
    in_block = False
    block_declared = 0
    block_recv = 0
    block_lines = 0
    total_samples = 0
    first_device_ts = None
    last_device_ts = None
    first_arrival = None
    last_arrival = None

    buf = ""
    last_progress = time.time()

    try:
        while True:
            s.settimeout(1.0)
            try:
                chunk = s.recv(65536)
                if not chunk:
                    break
                buf += chunk.decode('utf-8', errors='replace')

                while True:
                    nl = buf.find('\n')
                    if nl < 0:
                        break
                    line = buf[:nl].strip()
                    buf = buf[nl+1:]

                    if line.startswith("BLOCK,"):
                        # BLOCK,seq,count
                        parts = line.split(',')
                        if len(parts) >= 3:
                            in_block = True
                            block_declared = int(parts[2])
                            block_lines = 0

                    elif line == "END":
                        in_block = False
                        block_recv += 1

                    elif line.startswith("==="):
                        # markers (START/END CAPTURE) - do not start the
                        # monitoring timer here. The user requested the
                        # window start to be triggered by the first actual
                        # data sample, so leave start_time untouched.
                        pass

                    elif in_block and line:
                        parts = line.split(',')
                        # expect: device_ts,voltage,current,power
                        if len(parts) >= 1:
                            try:
                                device_ts = int(parts[0])
                            except Exception:
                                device_ts = None

                        # first actual sample received -> start the monitoring window
                        now = time.time()
                        if start_time is None:
                            start_time = now

                        # set first/last device and arrival timestamps
                        if 'device_ts' in locals() and device_ts is not None:
                            if first_device_ts is None:
                                first_device_ts = device_ts
                                first_arrival = now
                            last_device_ts = device_ts
                            last_arrival = now

                        total_samples += 1
                        block_lines += 1

            except socket.timeout:
                pass

            # If we have seen the first sample, set the deadline relative
            # to that sample. Then break the outer loop when the deadline
            # is reached. If no samples ever arrive, we'll keep waiting
            # until the user interrupts.
            if start_time is not None and deadline is None:
                deadline = start_time + DURATION

            # very light progress every ~2 s (no per-block prints)
            now = time.time()
            if now - last_progress > 2.0 and start_time is not None:
                elapsed = now - start_time
                if elapsed > 0:
                    print(f"{int(total_samples)} samples in {elapsed:.1f}s "
                          f"({total_samples/elapsed:.1f} sps), "
                          f"blocks: {block_recv}")
                last_progress = now

            # stop when the monitoring window has expired
            if deadline is not None and time.time() >= deadline:
                break

    except KeyboardInterrupt:
        print("\nStopped by user")

    finally:
        s.close()

    if start_time is None:
        # no samples were received; keep previous behavior and report
        # a full-duration monitoring window for consistency
        start_time = time.time() - DURATION

    # compute end time as the earlier of now or the deadline (if set)
    end_time = time.time()
    if deadline is not None:
        end_time = min(end_time, deadline)

    elapsed = max(0.001, end_time - start_time)
    print("\n" + "="*50)
    print("FINAL RESULTS")
    print("="*50)
    print(f"Monitoring duration: {elapsed:.2f} seconds")
    print(f"Total samples received: {total_samples}")
    print(f"Total blocks received: {block_recv}")
    print(f"Average samples per second: {total_samples/elapsed:.2f}")
    if EXPECTED_SPS:
        exp = EXPECTED_SPS * elapsed
        eff = 100.0 * total_samples / exp
        print(f"\nExpected samples (@{EXPECTED_SPS}/s): {int(exp)}")
        print(f"Capture efficiency: {eff:.1f}%")
        if eff < 90:
            print("⚠  Warning: Low sample rate detected (receiver bottleneck or device cadence).")

    # --- Device vs arrival timing analysis ---
    if first_device_ts is not None and last_device_ts is not None and first_arrival is not None and last_arrival is not None:
        device_span_us = last_device_ts - first_device_ts
        arrival_span_us = int((last_arrival - first_arrival) * 1_000_000)
        expected_us = int(DURATION * 1_000_000)

        def fmt_us(us):
            return f"{us/1_000_000:.6f}s ({us} µs)"

        print("\nTiming comparison:")
        print(f"  Device span:  {fmt_us(device_span_us)}")
        print(f"  Arrival span: {fmt_us(arrival_span_us)}")
        print(f"  Expected:     {fmt_us(expected_us)}")

        dev_diff = (device_span_us - expected_us) / 1_000_000.0
        arr_diff = (arrival_span_us - expected_us) / 1_000_000.0
        print(f"  Device vs expected:  {dev_diff:+.6f}s")
        print(f"  Arrival vs expected: {arr_diff:+.6f}s")
    else:
        print('\nTiming comparison: not enough sample timing info (need >=1 sample)')


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped by user")
    except Exception as e:
        # Print a short error and exit non-zero so CI/automation can see failures
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
