#!/usr/bin/env python3
"""
Test script to simulate the power meter server for testing the client
Run this first, then run power_client.py to test the complete system
"""

import socket
import threading
import time
import random

HOST = "127.0.0.1"
PORT = 1001

class MockPowerMeterServer:
    def __init__(self):
        self.running = False
        
    def generate_mock_reading(self):
        """Generate realistic power meter readings"""
        # Simulate some variation in readings
        base_voltage = 12.0 + random.uniform(-0.5, 0.5)
        base_current = 2.0 + random.uniform(-0.2, 0.2)
        base_power = base_voltage * base_current + random.uniform(-0.1, 0.1)
        
        return base_voltage, base_current, base_power
    
    def handle_client(self, conn, addr):
        """Handle a single client connection"""
        print(f"Client connected from {addr}")
        
        try:
            # Send ready message
            conn.send(b"POWER_METER_READY\n")
            
            while self.running:
                try:
                    # Check for incoming commands
                    conn.settimeout(1.0)
                    data = conn.recv(1024)
                    
                    if not data:
                        break
                        
                    command = data.decode().strip().upper()
                    print(f"Received command: {command}")
                    
                    if command == "START":
                        conn.send(b"ACK:START\n")
                        print("Starting 30-second mock capture...")
                        
                        # Send mock data for 30 seconds at ~100Hz
                        start_time = time.time()
                        sample_count = 0
                        
                        while time.time() - start_time < 30.0 and self.running:
                            v, i, p = self.generate_mock_reading()
                            data_line = f"Voltage: {v:.3f} V, Current: {i:.3f} A, Power: {p:.3f} W\n"
                            conn.send(data_line.encode())
                            sample_count += 1
                            time.sleep(0.01)  # 100Hz sampling
                            
                        # Send completion message
                        duration = time.time() - start_time
                        completion_msg = f"SESSION:30S_DONE samples={sample_count} duration={duration:.1f}s\n"
                        conn.send(completion_msg.encode())
                        print(f"Mock capture completed: {sample_count} samples in {duration:.1f}s")
                        
                    elif command == "STOP":
                        conn.send(b"ACK:STOP\n")
                        
                    elif command == "PING":
                        conn.send(b"PONG\n")
                        
                    else:
                        conn.send(b"ERROR: Unknown command\n")
                        
                except socket.timeout:
                    continue
                except Exception as e:
                    print(f"Error handling client: {e}")
                    break
                    
        except Exception as e:
            print(f"Client handler error: {e}")
        finally:
            conn.close()
            print(f"Client {addr} disconnected")
    
    def start_server(self):
        """Start the mock server"""
        self.running = True
        
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server_sock:
            server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            server_sock.bind((HOST, PORT))
            server_sock.listen(5)
            
            print(f"Mock Power Meter Server listening on {HOST}:{PORT}")
            print("Waiting for client connections...")
            print("Press Ctrl+C to stop\n")
            
            try:
                while self.running:
                    try:
                        server_sock.settimeout(1.0)
                        conn, addr = server_sock.accept()
                        
                        # Handle each client in a separate thread
                        client_thread = threading.Thread(
                            target=self.handle_client, 
                            args=(conn, addr),
                            daemon=True
                        )
                        client_thread.start()
                        
                    except socket.timeout:
                        continue
                        
            except KeyboardInterrupt:
                print("\nShutting down server...")
                self.running = False

def main():
    server = MockPowerMeterServer()
    server.start_server()

if __name__ == "__main__":
    main()
