#!/usr/bin/env python3
"""
Power Meter TCP Client
Sends START commands every 1 minute to trigger 30-second data captures.
Analyzes received data for power consumption metrics.
"""

import socket
import time
import threading
import statistics
from datetime import datetime

# Configuration
HOST = "127.0.0.1"  # Change to your power meter's IP
PORT = 1001
INTERVAL_SECONDS = 60  # Send START command every 60 seconds
CAPTURE_TIMEOUT = 45   # Wait up to 45 seconds for data after START

class PowerMeterClient:
    def __init__(self, host, port):
        self.host = host
        self.port = port
        self.running = False
        self.capture_results = []
        
    def parse_data_line(self, line):
        """Parse a line like 'Voltage: 12.34 V, Current: 1.23 A, Power: 15.18 W'"""
        try:
            parts = line.strip().split(', ')
            voltage = float(parts[0].split(': ')[1].split(' ')[0])
            current = float(parts[1].split(': ')[1].split(' ')[0])
            power = float(parts[2].split(': ')[1].split(' ')[0])
            return voltage, current, power
        except (ValueError, IndexError):
            return None
            
    def analyze_capture_data(self, readings, pc_start_time, pc_end_time):
        """Analyze captured readings and calculate metrics"""
        if not readings:
            return None
            
        powers = [r[2] for r in readings]  # Extract power values
        voltages = [r[0] for r in readings]
        currents = [r[1] for r in readings]
        
        # Calculate metrics
        avg_power = statistics.mean(powers)
        total_energy_wh = avg_power * (30 / 3600)  # 30 seconds in hours
        
        pc_duration = pc_end_time - pc_start_time
        
        return {
            'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'readings_count': len(readings),
            'pc_duration_s': pc_duration,
            'avg_voltage_v': statistics.mean(voltages),
            'avg_current_a': statistics.mean(currents),
            'avg_power_w': avg_power,
            'total_energy_wh': total_energy_wh,
            'first_reading': readings[0],
            'last_reading': readings[-1]
        }
    
    def perform_capture(self):
        """Send START command and collect 30 seconds of data"""
        print(f"\n[{datetime.now().strftime('%H:%M:%S')}] Initiating capture...")
        
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.settimeout(10.0)
                sock.connect((self.host, self.port))
                
                # Send START command
                pc_start_time = time.time()
                sock.send(b"START\n")
                print("START command sent, waiting for data...")
                
                # Set longer timeout for data reception
                sock.settimeout(CAPTURE_TIMEOUT)
                
                readings = []
                buffer = ""
                data_start_time = None
                
                while True:
                    try:
                        chunk = sock.recv(4096)
                        if not chunk:
                            break
                            
                        # Record when first data arrives
                        if data_start_time is None:
                            data_start_time = time.time()
                            
                        buffer += chunk.decode('utf-8', errors='replace')
                        
                        # Process complete lines
                        while '\n' in buffer:
                            line, buffer = buffer.split('\n', 1)
                            
                            # Check for session end marker
                            if "SESSION:30S_DONE" in line:
                                pc_end_time = time.time()
                                print(f"Session completed. Received {len(readings)} readings.")
                                
                                # Analyze the data
                                if readings:
                                    analysis = self.analyze_capture_data(readings, pc_start_time, pc_end_time)
                                    if analysis:
                                        self.capture_results.append(analysis)
                                        self.print_analysis(analysis)
                                        return analysis
                                return None
                            
                            # Parse data line
                            parsed = self.parse_data_line(line)
                            if parsed:
                                readings.append(parsed)
                                if len(readings) % 100 == 0:  # Progress indicator
                                    print(f"Received {len(readings)} readings...", end='\r')
                                    
                    except socket.timeout:
                        print("\nTimeout waiting for data. Capture may have completed.")
                        break
                        
                # Handle case where session didn't end cleanly
                if readings:
                    pc_end_time = time.time()
                    analysis = self.analyze_capture_data(readings, pc_start_time, pc_end_time)
                    if analysis:
                        self.capture_results.append(analysis)
                        self.print_analysis(analysis)
                        return analysis
                        
        except Exception as e:
            print(f"Error during capture: {e}")
            return None
    
    def print_analysis(self, analysis):
        """Print detailed analysis of a capture session"""
        print(f"\n--- Capture Analysis [{analysis['timestamp']}] ---")
        print(f"Readings Count:    {analysis['readings_count']}")
        print(f"PC Duration:       {analysis['pc_duration_s']:.3f} seconds")
        print(f"Average Voltage:   {analysis['avg_voltage_v']:.3f} V")
        print(f"Average Current:   {analysis['avg_current_a']:.3f} A")
        print(f"Average Power:     {analysis['avg_power_w']:.3f} W")
        print(f"Total Energy:      {analysis['total_energy_wh']:.6f} Wh")
        print(f"First Reading:     V={analysis['first_reading'][0]:.3f}, I={analysis['first_reading'][1]:.3f}, P={analysis['first_reading'][2]:.3f}")
        print(f"Last Reading:      V={analysis['last_reading'][0]:.3f}, I={analysis['last_reading'][1]:.3f}, P={analysis['last_reading'][2]:.3f}")
        print("-" * 50)
    
    def generate_summary_report(self):
        """Generate a summary report of all captures"""
        if not self.capture_results:
            print("No capture data available for summary.")
            return
            
        print(f"\n{'='*60}")
        print("SUMMARY REPORT")
        print(f"{'='*60}")
        print(f"Total Captures: {len(self.capture_results)}")
        
        # Calculate statistics across all captures
        avg_powers = [r['avg_power_w'] for r in self.capture_results]
        reading_counts = [r['readings_count'] for r in self.capture_results]
        
        print(f"\nPower Statistics:")
        print(f"  Mean Power:     {statistics.mean(avg_powers):.3f} W")
        print(f"  Std Deviation:  {statistics.stdev(avg_powers) if len(avg_powers) > 1 else 0:.3f} W")
        print(f"  Min Power:      {min(avg_powers):.3f} W")
        print(f"  Max Power:      {max(avg_powers):.3f} W")
        
        print(f"\nReading Count Statistics:")
        print(f"  Mean Count:     {statistics.mean(reading_counts):.1f}")
        print(f"  Min Count:      {min(reading_counts)}")
        print(f"  Max Count:      {max(reading_counts)}")
        
        # Save to file
        report_filename = f"power_summary_{int(time.time())}.txt"
        with open(report_filename, 'w') as f:
            f.write("Power Meter Capture Summary Report\n")
            f.write(f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n")
            
            for i, result in enumerate(self.capture_results, 1):
                f.write(f"Capture {i} [{result['timestamp']}]:\n")
                f.write(f"  Readings: {result['readings_count']}\n")
                f.write(f"  Duration: {result['pc_duration_s']:.3f}s\n")
                f.write(f"  Avg Power: {result['avg_power_w']:.3f}W\n")
                f.write(f"  Total Energy: {result['total_energy_wh']:.6f}Wh\n\n")
                
        print(f"\nDetailed report saved to: {report_filename}")
    
    def run_continuous(self, max_captures=None):
        """Run continuous captures every INTERVAL_SECONDS"""
        self.running = True
        capture_count = 0
        
        print(f"Starting continuous power monitoring...")
        print(f"Capture interval: {INTERVAL_SECONDS} seconds")
        print(f"Target: {HOST}:{PORT}")
        print("Press Ctrl+C to stop\n")
        
        try:
            while self.running:
                if max_captures and capture_count >= max_captures:
                    break
                    
                self.perform_capture()
                capture_count += 1
                
                if self.running:
                    print(f"\nWaiting {INTERVAL_SECONDS} seconds until next capture...")
                    time.sleep(INTERVAL_SECONDS)
                    
        except KeyboardInterrupt:
            print("\nStopping continuous monitoring...")
            self.running = False
            
        self.generate_summary_report()

def main():
    client = PowerMeterClient(HOST, PORT)
    
    print("Power Meter TCP Client")
    print("1. Single capture")
    print("2. Continuous captures (Ctrl+C to stop)")
    print("3. Limited captures (specify count)")
    
    choice = input("\nSelect option (1-3): ").strip()
    
    if choice == "1":
        result = client.perform_capture()
        if result:
            client.generate_summary_report()
    elif choice == "2":
        client.run_continuous()
    elif choice == "3":
        try:
            count = int(input("Enter number of captures: "))
            client.run_continuous(max_captures=count)
        except ValueError:
            print("Invalid number entered.")
    else:
        print("Invalid choice.")

if __name__ == "__main__":
    main()
