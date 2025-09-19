#!/usr/bin/env python3
"""
High-rate sensor data monitor for the optimized Lua script
"""

import socket
import time
import threading

class HighRateMonitor:
    def __init__(self, host='localhost', port=1001):
        self.host = host
        self.port = port
        self.sock = None
        self.total_samples = 0
        self.total_batches = 0
        self.running = True
        
    def connect(self):
        try:
            self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.sock.connect((self.host, self.port))
            print(f"Connected to {self.host}:{self.port}")
            return True
        except Exception as e:
            print(f"Connection failed: {e}")
            return False
    
    def rate_calculator(self):
        """Calculate and display real-time sampling rate"""
        last_count = 0
        while self.running:
            time.sleep(1)
            current_count = self.total_samples
            rate = current_count - last_count
            last_count = current_count
            if rate > 0:
                print(f"Real-time rate: {rate} samples/sec, Total: {current_count}")
    
    def parse_data(self, data):
        lines = data.split('\n')
        for line in lines:
            line = line.strip()
            if not line:
                continue
                
            if line.startswith('BATCH,'):
                # BATCH,seq_num,sample_count,timestamp
                parts = line.split(',')
                if len(parts) >= 4:
                    self.total_batches += 1
                    samples_in_batch = int(parts[2])
                    print(f"Batch {parts[1]} with {samples_in_batch} samples")
                    
            elif line == 'END':
                # End of batch
                pass
                
            elif line and line[0].isdigit():
                # Data sample: timestamp,voltage,current,power
                parts = line.split(',')
                if len(parts) >= 4:
                    self.total_samples += 1
                    # Optional: process individual samples here
                    if self.total_samples % 500 == 0:
                        print(f"Processed {self.total_samples} samples...")
    
    def monitor(self):
        if not self.connect():
            return
            
        print("Monitoring high-rate sensor data...")
        print("Press Ctrl+C to stop")
        print("-" * 50)
        
        # Start rate calculation thread
        rate_thread = threading.Thread(target=self.rate_calculator)
        rate_thread.daemon = True
        rate_thread.start()
        
        try:
            buffer = ""
            while self.running:
                try:
                    data = self.sock.recv(4096).decode('utf-8')
                    if not data:
                        break
                    buffer += data
                    
                    # Process complete messages
                    while '\n' in buffer:
                        line, buffer = buffer.split('\n', 1)
                        self.parse_data(line)
                        
                except socket.timeout:
                    continue
                except Exception as e:
                    print(f"Error: {e}")
                    break
                    
        except KeyboardInterrupt:
            print("\nStopped by user")
        finally:
            self.running = False
            self.sock.close()
            print(f"\nFinal totals: {self.total_samples} samples, {self.total_batches} batches")

if __name__ == "__main__":
    monitor = HighRateMonitor('localhost', 1001)
    monitor.monitor()