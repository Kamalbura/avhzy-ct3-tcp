import socket
import statistics

HOST = "127.0.0.1"   # replace with your device IP
PORT = 1001             # replace with your tcp port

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

def run_client():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.connect((HOST, PORT))
    print("Connected to server")

    buffer = []
    block_id = None
    block_size = None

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
                        ts = int(parts[0])
                        v = float(parts[1])
                        c = float(parts[2])
                        p = float(parts[3])
                        buffer.append((ts, v, c, p))

    except KeyboardInterrupt:
        print("Stopped by user")
    finally:
        sock.close()

if __name__ == "__main__":
    run_client()
