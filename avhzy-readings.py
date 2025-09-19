import socket
import sys
import time

# Change these to match your AVHzY TCP server
SERVER_IP = "127.0.0.1"   # or the IP of the PC running Toolbox / Pi
SERVER_PORT = 1000         # must match tcp.open() in your script

# Behavior flags
AUTO_START = False          # For always-on streams, no need to send START
SEND_STOP_ON_EXIT = True    # Send STOP when exiting via Ctrl+C
SOCKET_TIMEOUT_S = 1.0      # Recv timeout to keep loop responsive
SESSION_HARD_TIMEOUT_S = 40 # Safety timeout in case no end marker is sent

END_MARKERS = (
    "SESSION:30S_DONE",     # From our Lua script
    "Session ended after 30s"  # In case another script uses this text
)


def start_client():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.settimeout(SOCKET_TIMEOUT_S)
        s.connect((SERVER_IP, SERVER_PORT))
        print(f"Connected to {SERVER_IP}:{SERVER_PORT}")

        if AUTO_START:
            try:
                s.sendall(b"START\n")
                print("Sent START — waiting for 30s stream...")
            except OSError as e:
                print(f"Failed to send START: {e}")

        buf = ""
        session_start = time.monotonic()

        while True:
            # Safety hard timeout
            if time.monotonic() - session_start > SESSION_HARD_TIMEOUT_S:
                print("Hard timeout reached; stopping.")
                break

            try:
                chunk = s.recv(4096)
                if not chunk:
                    print("Connection closed by server")
                    break
                buf += chunk.decode("utf-8", errors="ignore")
            except socket.timeout:
                # No data this tick; continue to check timeout/end markers
                pass

            # Process complete lines
            while "\n" in buf:
                line, buf = buf.split("\n", 1)
                line = line.rstrip("\r")
                if not line:
                    continue
                print(line)

                # Stop if we see a session end marker
                if any(marker in line for marker in END_MARKERS):
                    print("Session end detected.")
                    return

    except KeyboardInterrupt:
        print("\nInterrupted by user.")
        if SEND_STOP_ON_EXIT:
            try:
                s.sendall(b"STOP\n")
                print("Sent STOP.")
            except Exception:
                pass
    finally:
        try:
            s.close()
        except Exception:
            pass


if __name__ == "__main__":
    start_client()
