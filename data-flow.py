import socket
import time

SERVER_IP = "127.0.0.1"   # change if server is remote
SERVER_PORT = 1001
BUFFER_SIZE = 65536

def main():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.connect((SERVER_IP, SERVER_PORT))
        print(f"Connected to {SERVER_IP}:{SERVER_PORT}")

        start_time = time.time()
        total_bytes = 0
        total_lines = 0

        try:
            while True:
                data = s.recv(BUFFER_SIZE)
                if not data:
                    break

                total_bytes += len(data)
                lines = data.decode(errors="ignore").splitlines()
                total_lines += len(lines)

                elapsed = time.time() - start_time
                if elapsed >= 1.0:  # update every second
                    rate_bytes = total_bytes / elapsed
                    rate_lines = total_lines / elapsed
                    print(f"Rate: {rate_bytes:.2f} bytes/sec | {rate_lines:.2f} lines/sec")

                    # reset counters
                    start_time = time.time()
                    total_bytes = 0
                    total_lines = 0

        except KeyboardInterrupt:
            print("\nStopped.")

if __name__ == "__main__":
    main()
