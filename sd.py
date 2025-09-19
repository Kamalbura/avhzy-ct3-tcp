import socket
import time
import sys

# --- Configuration ---
HOST = "127.0.0.1"
PORT = 1001
# Generate a unique filename based on the current time
OUTPUT_FILENAME = f"capture_{int(time.time())}.csv"
# -------------------

def run_collection():
    """Connects to the proxy and saves the entire data dump to a CSV file."""
    print(f"Connecting to {HOST}:{PORT}...")
    
    try:
        # Create and connect the socket
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            # Wait up to 10 seconds for the initial connection to the proxy
            sock.settimeout(10.0) 
            sock.connect((HOST, PORT))
            
            # After connecting, wait up to 45 seconds for the FIRST byte of data.
            # This covers the 30s capture time on the device plus some buffer.
            sock.settimeout(45.0)
            
            print("Connected. Waiting for the data dump to begin...")
            
            # Open the output file in binary write mode
            with open(OUTPUT_FILENAME, 'wb') as f:
                start_time = time.monotonic()
                total_bytes = 0
                
                # This is the main receive loop
                while True:
                    try:
                        # Read a large chunk of data.
                        chunk = sock.recv(32768) 
                        
                        # --- THIS IS THE CRITICAL FIX ---
                        # If recv returns an empty byte string, it means the other
                        # end (the proxy) has closed the connection cleanly.
                        if not chunk:
                            break # Exit the loop, the transfer is complete.
                        
                        # If we received data, write it to the file
                        f.write(chunk)
                        total_bytes += len(chunk)
                        
                        # Print a progress dot without a newline
                        print(".", end="", flush=True)

                    except socket.timeout:
                        # This will now only happen if the data dump doesn't start
                        # within the initial 45-second window.
                        print("\nError: Timed out waiting for the data stream to start.")
                        break
            
            wall_time = time.monotonic() - start_time
            print(f"\n\nCapture complete.")
            print(f"Saved {total_bytes / 1024:.2f} KB of data to '{OUTPUT_FILENAME}'")
            print(f"Total Wall-Clock Dump Time: {wall_time:.2f} seconds")

    except Exception as e:
        print(f"\nAn error occurred: {e}")

if __name__ == "__main__":
    run_collection()