import socket

# Change these to match your AVHzY TCP server
SERVER_IP = "127.0.0.1"   # or the IP of the PC running Toolbox
SERVER_PORT = 1000      # must match tcp.open() in your script

def start_client():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client_socket:
        client_socket.connect((SERVER_IP, SERVER_PORT))
        print(f"Connected to {SERVER_IP}:{SERVER_PORT}")

        try:
            while True:
                data = client_socket.recv(1024)
                if not data:
                    print("Connection closed by server")
                    break
                print(data.decode(errors="ignore").strip())
        except KeyboardInterrupt:
            print("\nClient stopped.")

if __name__ == "__main__":
    start_client()
