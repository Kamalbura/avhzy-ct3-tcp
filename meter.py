import socket
import time

# Meter TCP connection settings
HOST = "127.0.0.1"  # Replace with your meter's IP
PORT = 1001

def main():
    # Create TCP socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.connect((HOST, PORT))
        print(f"Connected to {HOST}:{PORT}")

        s.settimeout(1.0)  # Non-blocking read with timeout

        count = 0
        start_time = time.time()

        while True:
            try:
                data = s.recv(1024)  # Read incoming data
                if not data:
                    continue

                # Count number of newline-separated readings
                lines = data.decode().split("\n")
                count += len([line for line in lines if line.strip() != ""])

                # Every second, print the reading rate
                elapsed = time.time() - start_time
                if elapsed >= 1.0:
                    print(f"Readings per second: {count}")
                    count = 0
                    start_time = time.time()

            except socket.timeout:
                pass  # No data received during this short period

if __name__ == "__main__":
    main()
