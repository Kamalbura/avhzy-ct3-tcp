import tkinter as tk
from tkinter import ttk, messagebox
import socket
import threading
import time

class PrecisePowerChecker(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Wall-Clock Power Checker")
        self.geometry("450x400") # Made slightly taller for the new field

        self.capturing = False
        self.capture_thread = None
        self.last_data_time = None

        conn_frame = ttk.Frame(self, padding=10)
        conn_frame.pack(fill=tk.X)

        ttk.Label(conn_frame, text="Device IP:").pack(side=tk.LEFT)
        self.ip_var = tk.StringVar(value="127.0.0.1")
        ttk.Entry(conn_frame, textvariable=self.ip_var, width=15).pack(side=tk.LEFT, padx=5)

        ttk.Label(conn_frame, text="Port:").pack(side=tk.LEFT)
        self.port_var = tk.IntVar(value=1001)
        ttk.Entry(conn_frame, textvariable=self.port_var, width=7).pack(side=tk.LEFT, padx=5)

        self.start_button = ttk.Button(self, text="Start Precise 30s Capture", command=self.start_capture)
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
            target=self._run_capture_self_aware,
            args=(self.ip_var.get(), self.port_var.get()),
            daemon=True
        )
        self.capture_thread.start()

    def _run_capture_self_aware(self, host, port):
        raw_data_rows = []
        buffer = ""
        capture_start_timestamp_us = None
        capture_end_timestamp_us = None

        # --- FIX: Initialize wall-clock timers ---
        wall_start = None
        wall_end = None

        try:
            self.after(0, lambda: self.status_var.set(f"Status: Connecting to {host}:{port}..."))
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.settimeout(5.0)
                sock.connect((host, port))
                sock.settimeout(1.0)
                self.after(0, lambda: self.status_var.set("Status: Connected. Waiting for first reading..."))

                while True:
                    try:
                        chunk = sock.recv(8192)
                        if not chunk:
                            self.after(0, lambda: self._show_error("Device closed connection."))
                            break
                        
                        buffer += chunk.decode('utf-8', errors='replace')

                        while '\n' in buffer:
                            line, buffer = buffer.split('\n', 1)
                            line = line.strip()
                            if not line:
                                continue

                            try:
                                parts = line.split(',')
                                if len(parts) == 4:
                                    row = (int(parts[0]), float(parts[1]), float(parts[2]), float(parts[3]))

                                    if capture_start_timestamp_us is None:
                                        # --- FIX: Start wall-clock timer on first valid packet ---
                                        wall_start = time.monotonic()
                                        
                                        capture_start_timestamp_us = row[0]
                                        capture_end_timestamp_us = capture_start_timestamp_us + 30_000_000
                                        self.after(0, lambda: self.status_var.set("Status: First reading received. Capturing..."))

                                    if row[0] < capture_end_timestamp_us:
                                        raw_data_rows.append(row)
                                    else:
                                        raise TimeoutError("Device timestamp window is complete.")
                            
                            except (ValueError, IndexError):
                                continue

                        self.last_data_time = time.monotonic()

                    except socket.timeout:
                        if capture_start_timestamp_us is None:
                            continue
                        elif self.last_data_time and time.monotonic() - self.last_data_time > 5:
                            self.after(0, lambda: messagebox.showwarning(
                                "Capture Warning", "Data stream stopped. Finalizing with partial data."
                            ))
                            raise TimeoutError("Stream stopped")
                        continue

        except TimeoutError as e:
            self.after(0, lambda msg=e: self.status_var.set(f"Status: {msg} Finalizing..."))
        except Exception as e:
            self.after(0, lambda e=e: self._show_error(f"Error: {e}"))
            return
        finally:
            # --- FIX: Record wall-clock end time regardless of how the loop exits ---
            wall_end = time.monotonic()
            self.after(0, lambda: self._finalize_capture(raw_data_rows, wall_start, wall_end))

    # --- FIX: Update _analyze_data to accept wall-clock times ---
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

        # Duration based on the device's own timestamps
        device_duration_s = (rows[-1][0] - rows[0][0]) / 1_000_000.0
        
        # --- FIX: Calculate actual real-world duration ---
        wall_duration_s = (wall_end - wall_start) if wall_start and wall_end else 0.0

        # IMPORTANT: Average Power should still be calculated over the device's
        # timeline to get the true power during that period.
        avg_power_W = total_energy_Ws / device_duration_s if device_duration_s > 0 else 0.0

        return {
            "readings_count": len(rows),
            "device_duration_s": device_duration_s,
            "wall_duration_s": wall_duration_s,
            "avg_power_W": avg_power_W,
            "total_energy_Ws": total_energy_Ws
        }

    # --- FIX: Update _finalize_capture to pass wall-clock times and display both durations ---
    def _finalize_capture(self, raw_data_rows, wall_start, wall_end):
        self.status_var.set("Status: Complete. Analyzing data...")
        metrics = self._analyze_data(raw_data_rows, wall_start, wall_end)

        self.results_text.config(state=tk.NORMAL)
        self.results_text.delete("1.0", tk.END)

        if metrics:
            result_string = (
                f"--- Precise Measurement Results ---\n\n"
                f"{'Number of Readings:':<22}{metrics['readings_count']}\n"
                f"{'Device Duration:':<22}{metrics['device_duration_s']:.6f} s\n"
                f"{'Wall-Clock Duration:':<22}{metrics['wall_duration_s']:.6f} s\n\n"
                f"{'Total Energy:':<22}{metrics['total_energy_Ws']:.4f} Joules\n"
                f"{'Average Power:':<22}{metrics['avg_power_W']:.4f} W"
            )
            self.results_text.insert("1.0", result_string)
        else:
            self.results_text.insert("1.0", "Capture finished, but no valid data was received.")

        self.results_text.config(state=tk.DISABLED)
        self.status_var.set("Status: Idle")
        self.capturing = False
        self.start_button.config(state=tk.NORMAL, text="Start Precise 30s Capture")

    def _show_error(self, message):
        self.status_var.set(message)
        self.capturing = False
        self.start_button.config(state=tk.NORMAL, text="Start Precise 30s Capture")


if __name__ == "__main__":
    app = PrecisePowerChecker()
    app.mainloop()