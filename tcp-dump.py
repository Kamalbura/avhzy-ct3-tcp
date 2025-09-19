#!/usr/bin/env python3
"""
Enhanced Sample Counter with Real-time Rate Calculation
"""

import socket
import time
import threading
import numpy as np

class EnhancedSampleCounter:
    def __init__(self, host='localhost', port=1001):
        self.host = host
        self.port = port
        self.sock = None
        self.sample_count = 0
        self.block_count = 0
        self.start_time = None
        self.duration = 30
        self.rates = []
        self.running = True
        
    def connect(self):
        """Establish TCP connection"""
        try:
            self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.sock.settimeout(5)
            self.sock.connect((self.host, self.port))
            print(f"Connected to {self.host}:{self.port}")
            return True
        except Exception as e:
            print(f"Connection failed: {e}")
            return False
    
    def rate_monitor(self):
        """Monitor sample rate in real-time"""
        last_count = 0
        while self.running:
            time.sleep(1)
            if self.start_time:
                current_count = self.sample_count
                rate = current_count - last_count
                last_count = current_count
                self.rates.append(rate)
                elapsed = time.time() - self.start_time
                print(f"Real-time rate: {rate} samples/sec, Total: {current_count}, Elapsed: {elapsed:.1f}s")
    
    def parse_line(self, line):
        """Parse each line of data"""
        line = line.strip()
        
        if line.startswith("BLOCK,"):
            parts = line.split(',')
            if len(parts) >= 3:
                self.block_count += 1
                samples_in_block = int(parts[2])
                self.sample_count += samples_in_block
                print(f"Block {parts[1]} with {samples_in_block} samples (Total: {self.sample_count})")
                
        elif line == "END":
            pass  # Block ended
                
        elif line.startswith("==="):
            print(f"Marker: {line}")
            
        elif line and any(c.isdigit() for c in line):
            # This is a data sample
            if self.start_time is None:
                self.start_time = time.time()
                print(f"First sample received - starting monitoring")
    
    def run(self):
        """Main monitoring loop"""
        if not self.connect():
            return
            
        print(f"Monitoring for {self.duration} seconds...")
        print("Press Ctrl+C to stop early")
        print("-" * 50)
        
        # Start rate monitoring thread
        monitor_thread = threading.Thread(target=self.rate_monitor)
        monitor_thread.daemon = True
        monitor_thread.start()
        
        end_time = time.time() + self.duration if self.start_time is None else self.start_time + self.duration
        
        try:
            buffer = ""
            while time.time() < end_time:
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
                    continue
                except Exception as e:
                    print(f"Receive error: {e}")
                    break
                    
        except KeyboardInterrupt:
            print("\nStopped by user")
        finally:
            self.running = False
            self.close()
            self.print_results()
    
    def print_results(self):
        """Print comprehensive statistics"""
        if not self.rates:
            print("No data received")
            return
            
        elapsed = time.time() - self.start_time if self.start_time else 0
        actual_duration = min(elapsed, self.duration)
        
        rates = np.array(self.rates)
        avg_rate = np.mean(rates)
        std_rate = np.std(rates)
        min_rate = np.min(rates)
        max_rate = np.max(rates)
        
        print("\n" + "="*60)
        print("COMPREHENSIVE PERFORMANCE ANALYSIS")
        print("="*60)
        print(f"Monitoring duration: {actual_duration:.2f} seconds")
        print(f"Total samples received: {self.sample_count}")
        print(f"Total blocks received: {self.block_count}")
        print(f"Average samples per second: {avg_rate:.2f} ± {std_rate:.2f}")
        print(f"Minimum rate: {min_rate:.2f}, Maximum rate: {max_rate:.2f}")
        print(f"Rate consistency: {(1 - (std_rate/avg_rate)) * 100:.1f}%")
        
        # Stability assessment
        if std_rate < avg_rate * 0.1:
            stability = "Excellent"
        elif std_rate < avg_rate * 0.2:
            stability = "Good"
        elif std_rate < avg_rate * 0.3:
            stability = "Fair"
        else:
            stability = "Poor"
            
        print(f"Stability assessment: {stability}")
        
        if avg_rate < 200:
            print("\n⚠️  Hardware may be limiting sampling rate")
            print("Suggestions:")
            print("- Reduce sampling interval in Lua code")
            print("- Check sensor read performance")
            print("- Verify TCP connection stability")
    
    def close(self):
        """Clean up connection"""
        if self.sock:
            self.sock.close()
            self.sock = None

if __name__ == "__main__":
    counter = EnhancedSampleCounter('localhost', 1001)
    counter.run()