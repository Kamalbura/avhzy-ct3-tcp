#!/usr/bin/env python3
"""
fast_receiver.py
Connects to localhost:1001, reads lines as fast as possible, counts samples and reports
instant (1s) and average samples/sec. Useful for measuring how many samples per second
are being sent by your Lua TCP client.

Usage: python fast_receiver.py [--host HOST] [--port PORT] [--duration SECS]

"""
import socket
import time
import argparse
import sys

DEFAULT_HOST = 'localhost'
DEFAULT_PORT = 1001


def run(host, port, duration=None):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        # increase recv buffer to reduce OS-level backpressure
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
        except OSError:
            pass

        s.connect((host, port))
        print(f"Connected to {host}:{port}")

        buf = ''
        total = 0
        start = None
        last = time.time()
        last_total = 0

        # duration None => run until Ctrl+C
        while True:
            # optionally stop if duration elapsed
            if duration is not None and start is not None and time.time() - start >= duration:
                break

            try:
                data = s.recv(65536)
                if not data:
                    # remote closed
                    break
                buf += data.decode('utf-8', errors='replace')

                # split lines quickly
                while True:
                    nl = buf.find('\n')
                    if nl == -1:
                        break
                    line = buf[:nl].strip()
                    buf = buf[nl+1:]

                    # treat every non-empty received line as a sample
                    if line:
                        if start is None:
                            start = time.time()

                        total += 1

                # per-second instant rate print
                now = time.time()
                if now - last >= 1.0 and start is not None:
                    interval = now - last
                    interval_count = total - last_total
                    inst_rate = interval_count / interval if interval > 0 else 0.0
                    elapsed = now - start
                    avg_rate = total / elapsed if elapsed > 0 else 0.0
                    print(f"{total} samples, elapsed={elapsed:.2f}s, instant={inst_rate:.1f}/s, avg={avg_rate:.1f}/s")
                    last = now
                    last_total = total

            except socket.timeout:
                continue
            except KeyboardInterrupt:
                break

    finally:
        try:
            s.close()
        except Exception:
            pass

    if start is None:
        print("No samples received")
    else:
        elapsed = time.time() - start
        print("\nFINAL")
        print(f"Total samples: {total}")
        print(f"Elapsed: {elapsed:.2f}s")
        print(f"Average rate: {total/elapsed:.1f}/s")


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--host', default=DEFAULT_HOST)
    p.add_argument('--port', type=int, default=DEFAULT_PORT)
    p.add_argument('--duration', type=float, default=None,
                   help='Optional duration in seconds to run (default: forever until Ctrl+C)')
    args = p.parse_args()

    try:
        run(args.host, args.port, args.duration)
    except KeyboardInterrupt:
        print('\nStopped by user')
        sys.exit(0)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
