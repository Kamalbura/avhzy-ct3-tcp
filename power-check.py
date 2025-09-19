import tkinter as tk
from tkinter import ttk
import socket
import threading
import time

class PowerConsistencyChecker(tk.Tk):
    """
    A simple Tkinter app to connect to a device, capture power data for 30 seconds,
    and calculate key metrics to verify measurement consistency.
    """
    def __init__(self):
        super().__init__()
        self.title("Power Consistency Checker")
        self.geometry("450x350")

        # --- State Variables ---
        self.capturing = False
        self.capture_thread = None

        # --- UI Elements ---
        # Frame for connection details
        conn_frame = ttk.Frame(self, padding=10)
        conn_frame.pack(fill=tk.X)
        
        ttk.Label(conn_frame, text="Device IP:").pack(side=tk.LEFT)
        self.ip_var = tk.StringVar(value="127.0.0.1") # Default to localhost
        ttk.Entry(conn_frame, textvariable=self.ip_var, width=15).pack(side=tk.LEFT, padx=5)
        
        ttk.Label(conn_frame, text="Port:").pack(side=tk.LEFT)
        self.port_var = tk.IntVar(value=1001)
        ttk.Entry(conn_frame, textvariable=self.port_var, width=7).pack(side=tk.LEFT, padx=5)

        # Main control button
        self.start_button = ttk.Button(self, text="Start 30s Capture", command=self.start_capture)
        self.start_button.pack(pady=10)

        # Status label
        self.status_var = tk.StringVar(value="Status: Idle")
        ttk.Label(self, textvariable=self.status_var, font=("Helvetica", 10)).pack(pady=5)
        
        # Results display area
        results_frame = ttk.LabelFrame(self, text="Results", padding=10)
        results_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)
        self.results_text = tk.Text(results_frame, height=8, state=tk.DISABLED)
        self.results_text.pack(fill=tk.BOTH, expand=True)

    def start_capture(self):
        """Starts the data capture process in a new thread."""
        if self.capturing:
            return

        self.capturing = True
        self.start_button.config(state=tk.DISABLED)
        self.status_var.set("Status: Starting...")
        
        # Clear previous results
        self.results_text.config(state=tk.NORMAL)
        self.results_text.delete("1.0", tk.END)
        self.results_text.config(state=tk.DISABLED)
        
        # Run the capture in a background thread to keep the GUI responsive
        self.capture_thread = threading.Thread(
            target=self._run_capture,
            args=(self.ip_var.get(), self.port_var.get()),
            daemon=True
        )
        self.capture_thread.start()

    def _run_capture(self, host, port):
        """The main worker function that connects, receives, and processes data."""
        raw_data_rows = []
        buffer = ""
        
        try:
            self.after(0, lambda: self.status_var.set(f"Status: Connecting to {host}:{port}..."))
            
            # Connect to the device
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.settimeout(5.0) # 5-second connection timeout
                sock.connect((host, port))
                sock.settimeout(1.0) # 1-second read timeout

                self.after(0, lambda: self.status_var.set("Status: Capturing for 30 seconds..."))

                start_time = time.monotonic()
                while time.monotonic() - start_time < 30:
                    try:
                        chunk = sock.recv(4096)
                        if not chunk:
                            break # Connection closed by device
                        
                        buffer += chunk.decode('utf-8', errors='ignore')

                        # Process all complete lines from the buffer
                        while '\n' in buffer:
                            line, buffer = buffer.split('\n', 1)
                            line = line.strip()
                            if not line:
                                continue

                            try:
                                parts = line.split(',')
                                if len(parts) == 4:
                                    # Format: timestamp_us, Voltage, Current, Power
                                    row = (int(parts[0]), float(parts[1]), float(parts[2]), float(parts[3]))
                                    raw_data_rows.append(row)
                            except (ValueError, IndexError):
                                # Silently ignore any corrupted lines
                                pass

                    except socket.timeout:
                        # No data received, just continue the loop until 30s is up
                        continue
        
        except Exception as e:
            # Handle connection or other errors
            self.after(0, lambda e=e: self._show_error(f"Error: {e}"))
            return
        
        finally:
            # This block always runs, ensuring the UI is updated
            self.after(0, lambda: self._finalize_capture(raw_data_rows))

    def _analyze_data(self, data_rows):
        """Calculates total energy and true average power from raw data."""
        if len(data_rows) < 2:
            return None # Not enough data for analysis

        # Sort by timestamp to ensure correct order
        rows = sorted(data_rows, key=lambda r: r[0])

        total_energy_Ws = 0.0 # Watt-seconds
        
        # Integrate using the trapezoidal rule
        for i in range(1, len(rows)):
            t_prev, _, _, p_prev = rows[i - 1]
            t_curr, _, _, p_curr = rows[i]

            delta_t_s = (t_curr - t_prev) / 1000000.0
            if delta_t_s > 0:
                avg_power_interval = (p_prev + p_curr) / 2.0
                total_energy_Ws += avg_power_interval * delta_t_s

        total_duration_s = (rows[-1][0] - rows[0][0]) / 1000000.0
        average_power_W = total_energy_Ws / total_duration_s if total_duration_s > 0 else 0.0

        return {
            "readings_count": len(rows),
            "duration_s": total_duration_s,
            "avg_power_W": average_power_W,
            "total_energy_Ws": total_energy_Ws
        }

    def _finalize_capture(self, raw_data_rows):
        """Called on the main thread after the capture is complete."""
        self.status_var.set("Status: Complete. Analyzing data...")
        
        metrics = self._analyze_data(raw_data_rows)
        
        self.results_text.config(state=tk.NORMAL)
        self.results_text.delete("1.0", tk.END)

        if metrics:
            result_string = (
                f"--- Measurement Results ---\n\n"
                f"Number of Readings:   {metrics['readings_count']}\n\n"
                f"Actual Duration:      {metrics['duration_s']:.3f} s\n"
                f"Total Energy:         {metrics['total_energy_Ws']:.3f} Joules\n"
                f"Average Power:        {metrics['avg_power_W']:.4f} W"
            )
            self.results_text.insert("1.0", result_string)
        else:
            self.results_text.insert("1.0", "Capture finished, but not enough data was received for analysis.")
        
        self.results_text.config(state=tk.DISABLED)
        self.status_var.set("Status: Idle")
        self.capturing = False
        self.start_button.config(state=tk.NORMAL)
    
    def _show_error(self, message):
        """Displays an error message in the UI."""
        self.status_var.set(message)
        self.capturing = False
        self.start_button.config(state=tk.NORMAL)


if __name__ == "__main__":
    app = PowerConsistencyChecker()
    app.mainloop()