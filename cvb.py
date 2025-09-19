#!/usr/bin/env python3
"""
Sample Counter for Lua Data Capture
Connects to localhost:1001 and counts samples over 30 seconds
"""

import socket
import time
from collections import defaultdict

class SampleCounter:
    def __init__(self, host='localhost', port=1001):
        self.host = host
        self.port = port
        self.sock = None
        self.sample_count = 0
        self.block_count = 0
        self.current_block_samples = 0
        self.in_block = False
        self.start_time = None
        self.duration = 30  # seconds
        
    def connect(self):
        """Establish TCP connection"""
        try:
            self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.sock.connect((self.host, self.port))
            print(f"Connected to {self.host}:{self.port}")
            return True
        except Exception as e:
            print(f"Connection failed: {e}")
            return False
    
    def parse_line(self, line):
        """Parse each line of data"""
        line = line.strip()
        
        if line.startswith("BLOCK,"):
            # BLOCK,seq_num,sample_count
            parts = line.split(',')
            if len(parts) >= 3:
                self.block_count += 1
                self.current_block_samples = int(parts[2])
                self.in_block = True
                print(f"Block {parts[1]} started with {parts[2]} samples")
                
        elif line == "END":
            if self.in_block:
                self.in_block = False
                print(f"Block ended")
                
        elif line.startswith("==="):
            # Capture start/end markers
            print(f"Marker: {line}")
            
        elif self.in_block and line:
            # This is a data sample: timestamp,voltage,current,power
            self.sample_count += 1
            # If this is the first sample overall, use it as the trigger to start the 30s window
            if self.start_time is None:
                self.start_time = time.time()
                print(f"First sample received — starting {self.duration}s monitoring window")

            if self.sample_count % 1000 == 0:
                elapsed = time.time() - (self.start_time or time.time())
                print(f"Received {self.sample_count} samples in {elapsed:.2f}s")
    
    def run(self):
        """Main monitoring loop"""
        if not self.connect():
            return
            
        print(f"Monitoring for {self.duration} seconds...")
        print("Press Ctrl+C to stop early")
        print("-" * 50)
        
        self.start_time = time.time()
        end_time = self.start_time + self.duration
        
        try:
            buffer = ""
            while time.time() < end_time:
                # Receive data with timeout
                self.sock.settimeout(1.0)
                try:
                    data = self.sock.recv(4096).decode('utf-8')
                    if not data:
                        break
                    buffer += data
                    
                    # Process complete lines
                    while '\n' in buffer:
                        line, buffer = buffer.split('\n', 1)
                        self.parse_line(line)
                        
                except socket.timeout:
                    # Continue checking time
                    continue
                except Exception as e:
                    print(f"Receive error: {e}")
                    break
                    
        except KeyboardInterrupt:
            print("\nStopped by user")
        finally:
            self.close()
            
        self.print_results()
    
    def print_results(self):
        """Print final statistics"""
        elapsed = time.time() - self.start_time
        actual_duration = min(elapsed, self.duration)
        
        print("\n" + "="*50)
        print("FINAL RESULTS")
        print("="*50)
        print(f"Monitoring duration: {actual_duration:.2f} seconds")
        print(f"Total samples received: {self.sample_count}")
        print(f"Total blocks received: {self.block_count}")
        print(f"Average samples per second: {self.sample_count/actual_duration:.2f}")
        print(f"Average samples per block: {self.sample_count/max(1, self.block_count):.2f}")
        
        # Expected values for 1000 samples/sec
        expected_samples = 1000 * actual_duration
        efficiency = (self.sample_count / expected_samples) * 100 if expected_samples > 0 else 0
        
        print(f"\nExpected samples (@1000/s): {expected_samples:.0f}")
        print(f"Capture efficiency: {efficiency:.1f}%")
        
        if efficiency < 90:
            print("⚠️  Warning: Low sample rate detected!")
            print("Possible issues:")
            print("- Network congestion")
            print("- Hardware limitations")
            print("- Sensor response time")
            print("- Processing overhead")
    
    def close(self):
        """Clean up connection"""
        if self.sock:
            self.sock.close()
            self.sock = None

if __name__ == "__main__":
    counter = SampleCounter('localhost', 1001)
    counter.run()