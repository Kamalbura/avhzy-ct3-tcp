import tkinter as tk
from tkinter import ttk, messagebox
import socket
import threading
import time

class StreamCaptureAnalyzer(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Stream Capture Analyzer")
        self.geometry("450x400")

        self.capturing = False
        self.capture_thread = None

        conn_frame = ttk.Frame(self, padding=10)
        conn_frame.pack(fill=tk.X)
        
        ttk.Label(conn_frame, text="Proxy IP:").pack(side=tk.LEFT)
        self.ip_var = tk.StringVar(value="127.0.0.1")
        ttk.Entry(conn_frame, textvariable=self.ip_var, width=15).pack(side=tk.LEFT, padx=5)
        
        ttk.Label(conn_frame, text="Port:").pack(side=tk.LEFT)
        self.port_var = tk.IntVar(value=1001)
        ttk.Entry(conn_frame, textvariable=self.port_var, width=7).pack(side=tk.LEFT, padx=5)

        self.start_button = ttk.Button(self, text="Start Capture", command=self.start_capture)
        self.start_button.pack(pady=10)

        self.status_var = tk.StringVar(value="Status: Idle")
        ttk.Label(self, textvariable=self.status_var, font=("Helvetica", 10)).pack(pady=5)
        
        results_frame = ttk.LabelFrame(self, text="Results", padding=10)
        results_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)
        self.results_text = tk.Text(results_frame, height=11, state=tk.DISABLED, font=("Courier", 9))
        self.results_text.pack(fill=tk.BOTH, expand=True)

    def start_capture(self):
        if self.capturing:
            return
        self.capturing = True
        self.start_button.config(state=tk.DISABLED, text="Capturing...")

        self.results_text.config(state=tk.NORMAL)
        self.results_text.delete("1.0", tk.END)
        self.results_text.config(state=tk.DISABLED)

        self.capture_thread = threading.Thread(
            target=self._run_capture_finite_stream,
            args=(self.ip_var.get(), self.port_var.get()),
            daemon=True
        )
        self.capture_thread.start()

    def _run_capture_finite_stream(self, host, port):
        """
        Connects and reads the entire data stream until the connection is closed.
        This is designed for devices that capture data internally and then dump it.
        """
        raw_data_rows = []
        buffer = ""
        wall_start, wall_end = None, None

        try:
            self.after(0, lambda: self.status_var.set(f"Status: Connecting to {host}:{port}..."))
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.settimeout(10.0) # Wait up to 10s for the initial connection
                sock.connect((host, port))
                # Set a long timeout, as we wait for the device to finish its own 30s capture
                sock.settimeout(40.0) 
                self.after(0, lambda: self.status_var.set("Status: Connected. Waiting for data dump..."))

                # Start the wall-clock timer now. It will measure the time until the connection closes.
                wall_start = time.monotonic()
                
                # Loop to receive all the data from the dump
                while True:
                    chunk = sock.recv(16384) # Use a large buffer size
                    if not chunk:
                        # An empty chunk means the device has finished sending and closed the connection.
                        break
                    
                    self.after(0, lambda: self.status_var.set("Status: Receiving data dump..."))
                    buffer += chunk.decode('utf-8', errors='replace')
        
        except socket.timeout:
             self.after(0, lambda: self._show_error("Error: Timed out waiting for data dump."))
             return
        except Exception as e:
            self.after(0, lambda e=e: self._show_error(f"Error: {e}"))
            return
        finally:
            wall_end = time.monotonic()
            
            # Now that we have the entire buffer, parse all the lines at once.
            lines = buffer.strip().split('\n')
            for line in lines:
                try:
                    parts = line.strip().split(',')
                    if len(parts) == 4:
                        row = (int(parts[0]), float(parts[1]), float(parts[2]), float(parts[3]))
                        raw_data_rows.append(row)
                except (ValueError, IndexError):
                    continue # Skip any malformed lines
            
            self.after(0, lambda: self._finalize_capture(raw_data_rows, wall_start, wall_end))

    def _analyze_data(self, data_rows, wall_start, wall_end):
        if len(data_rows) < 2:
            return None
            
        rows = sorted(data_rows, key=lambda r: r[0])
        total_energy_Ws = 0.0
        
        for i in range(1, len(rows)):
            t_prev, _, _, p_prev = rows[i - 1]
            t_curr, _, _, p_curr = rows[i]
            delta_t_s = (t_curr - t_prev) / 1_000_000.0
            if delta_t_s > 0:
                avg_power_interval = (p_prev + p_curr) / 2.0
                total_energy_Ws += avg_power_interval * delta_t_s

        device_duration_s = (rows[-1][0] - rows[0][0]) / 1_000_000.0
        wall_duration_s = (wall_end - wall_start) if wall_start and wall_end else 0.0
        avg_power_W = total_energy_Ws / device_duration_s if device_duration_s > 0 else 0.0

        return {
            "readings_count": len(rows),
            "device_duration_s": device_duration_s,
            "wall_duration_s": wall_duration_s,
            "avg_power_W": avg_power_W,
            "total_energy_Ws": total_energy_Ws
        }

    def _finalize_capture(self, raw_data_rows, wall_start, wall_end):
        self.status_var.set("Status: Complete. Analyzing data...")
        metrics = self._analyze_data(raw_data_rows, wall_start, wall_end)

        self.results_text.config(state=tk.NORMAL)
        self.results_text.delete("1.0", tk.END)

        if metrics:
            result_string = (
                f"--- Final Measurement Results ---\n\n"
                f"{'Number of Readings:':<22}{metrics['readings_count']}\n"
                f"{'Device Duration:':<22}{metrics['device_duration_s']:.6f} s\n"
                f"{'Wall-Clock Dump Time:':<22}{metrics['wall_duration_s']:.6f} s\n\n"
                f"{'Total Energy:':<22}{metrics['total_energy_Ws']:.4f} Joules\n"
                f"{'Average Power:':<22}{metrics['avg_power_W']:.4f} W"
            )
            self.results_text.insert("1.0", result_string)
        else:
            self.results_text.insert("1.0", "Capture finished, but no valid data was received.")

        self.results_text.config(state=tk.DISABLED)
        self.status_var.set("Status: Idle")
        self.capturing = False
        self.start_button.config(state=tk.NORMAL, text="Start Capture")

    def _show_error(self, message):
        self.status_var.set(message)
        self.capturing = False
        self.start_button.config(state=tk.NORMAL, text="Start Capture")


if __name__ == "__main__":
    app = StreamCaptureAnalyzer()
    app.mainloop()