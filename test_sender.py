#!/usr/bin/env python3
"""
test_sender.py
A small TCP server that accepts one connection and streams sample lines to the client.
Default: bind localhost:1001. Each line is: device_ts_us,voltage,current,power\n
Options:
  --host HOST (default localhost)
  --port PORT (default 1001)
  --rate N   (samples per second; use 0 for "max" tight loop)
  --duration SECS (optional runtime)

Example:
  python test_sender.py --port 1001 --rate 1000 --duration 30

"""
import socket
import time
import argparse
import random
import sys

DEFAULT_HOST = '127.0.0.1'
DEFAULT_PORT = 1001


def run(host, port, rate, duration=None):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((host, port))
        srv.listen(1)
        print(f"Listening on {host}:{port}, waiting for one client...")
        conn, addr = srv.accept()
        print(f"Client connected from {addr}")
        with conn:
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            start = time.time()
            sent = 0
            seq = 0
            try:
                if rate and rate > 0:
                    interval = 1.0 / float(rate)
                else:
                    interval = 0.0

                while True:
                    now = time.time()
                    if duration is not None and (now - start) >= duration:
                        break

                    # device timestamp in microseconds since start
                    device_ts_us = int((now - start) * 1_000_000)
                    # generate some fake readings
                    voltage = 230.0 + random.uniform(-1.0, 1.0)
                    current = 5.0 + random.uniform(-0.5, 0.5)
                    power = voltage * current

                    line = f"{device_ts_us},{voltage:.2f},{current:.3f},{power:.3f}\n"
                    try:
                        conn.sendall(line.encode('utf-8'))
                    except BrokenPipeError:
                        print('Client disconnected')
                        break

                    sent += 1
                    seq += 1

                    # if rate==0 then tight loop (as fast as possible)
                    if interval > 0:
                        # sleep a bit - use time.sleep for simplicity
                        time.sleep(interval)

            except KeyboardInterrupt:
                print('\nStopped by user')

            finally:
                print(f"Sent {sent} samples, duration={(time.time()-start):.2f}s")


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--host', default=DEFAULT_HOST)
    p.add_argument('--port', type=int, default=DEFAULT_PORT)
    p.add_argument('--rate', type=float, default=0.0,
                   help='Samples per second (0 => send as fast as possible)')
    p.add_argument('--duration', type=float, default=None,
                   help='Optional duration in seconds to run')
    args = p.parse_args()

    try:
        run(args.host, args.port, args.rate, args.duration)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
