import socket

SERVER_IP = "127.0.0.1"
SERVER_PORT = 1001

sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
sock.connect((SERVER_IP, SERVER_PORT))
print(f"Connected to {SERVER_IP}:{SERVER_PORT}")

while True:
    data = sock.recv(65536)  # bigger buffer for batch
    if not data:
        break

    lines = data.decode(errors="ignore").strip().split("\n")
    print(f"Received {len(lines)} samples this batch")
