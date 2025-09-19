import os
import re
import csv
import time
import socket
import threading
from datetime import datetime

try:
    import tkinter as tk
    from tkinter import ttk, messagebox
except Exception:  # pragma: no cover
    raise SystemExit("Tkinter is required to run this UI.")

# Optional plotting
HAVE_MPL = False
try:
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
    HAVE_MPL = True
except Exception:
    HAVE_MPL = False


PATTERN = re.compile(
    r"Voltage:\s*([0-9]+\.?[0-9]*)\s*V,\s*Current:\s*([0-9]+\.?[0-9]*)\s*A,\s*Power:\s*([0-9]+\.?[0-9]*)\s*W"
)


class CaptureApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("CT-3 30s Capture")
        self.geometry("780x540")
        self.resizable(True, True)

        self.host_var = tk.StringVar(value="127.0.0.1")
        self.port_var = tk.IntVar(value=1000)
        self.name_var = tk.StringVar(value="test")
        self.duration_var = tk.IntVar(value=30)

        self._build_ui()
        self.capturing = False
        self.capture_thread = None

    def _build_ui(self):
        frm = ttk.Frame(self, padding=10)
        frm.pack(fill=tk.BOTH, expand=True)

        grid = ttk.Frame(frm)
        grid.pack(fill=tk.X)

        # Row 0
        ttk.Label(grid, text="Host:").grid(row=0, column=0, sticky=tk.W, padx=4, pady=4)
        ttk.Entry(grid, textvariable=self.host_var, width=18).grid(row=0, column=1, sticky=tk.W)

        ttk.Label(grid, text="Port:").grid(row=0, column=2, sticky=tk.W, padx=12)
        ttk.Entry(grid, textvariable=self.port_var, width=8).grid(row=0, column=3, sticky=tk.W)

        ttk.Label(grid, text="Capture name:").grid(row=0, column=4, sticky=tk.W, padx=12)
        ttk.Entry(grid, textvariable=self.name_var, width=18).grid(row=0, column=5, sticky=tk.W)

        ttk.Label(grid, text="Duration (s):").grid(row=0, column=6, sticky=tk.W, padx=12)
        ttk.Entry(grid, textvariable=self.duration_var, width=6).grid(row=0, column=7, sticky=tk.W)

        # Buttons
        btns = ttk.Frame(frm)
        btns.pack(fill=tk.X, pady=(8, 4))
        self.start_btn = ttk.Button(btns, text="Start 30s Capture", command=self.on_start)
        self.start_btn.pack(side=tk.LEFT)

        # Status
        status = ttk.LabelFrame(frm, text="Status / Live")
        status.pack(fill=tk.X, pady=(8, 8))
        self.live_var = tk.StringVar(value="Idle")
        ttk.Label(status, textvariable=self.live_var).pack(anchor=tk.W, padx=8, pady=6)

        # Results and plot
        res = ttk.LabelFrame(frm, text="Results")
        res.pack(fill=tk.BOTH, expand=True)
        self.results_text = tk.Text(res, height=6)
        self.results_text.pack(fill=tk.X, padx=8, pady=6)

        plot_frame = ttk.Frame(res)
        plot_frame.pack(fill=tk.BOTH, expand=True)
        self.plot_frame = plot_frame
        if HAVE_MPL:
            self.fig = Figure(figsize=(6, 3), dpi=100)
            self.ax = self.fig.add_subplot(111)
            self.ax.set_title("Power (V×I) vs Time")
            self.ax.set_xlabel("Time (s)")
            self.ax.set_ylabel("Power (W)")
            self.canvas = FigureCanvasTkAgg(self.fig, master=self.plot_frame)
            self.canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
        else:
            ttk.Label(self.plot_frame, text="matplotlib not installed — skipping plot.").pack(pady=12)

    @staticmethod
    def _sanitize_name(name: str) -> str:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", name.strip())
        return safe or "capture"

    def on_start(self):
        if self.capturing:
            return
        host = self.host_var.get().strip()
        port = int(self.port_var.get())
        name = self._sanitize_name(self.name_var.get())
        duration = int(self.duration_var.get())
        if not host or port <= 0:
            messagebox.showerror("Error", "Please provide a valid host and port.")
            return
        if duration <= 0:
            messagebox.showerror("Error", "Duration must be positive.")
            return
        self.capturing = True
        self.start_btn.config(state=tk.DISABLED)
        self.live_var.set(f"Connecting to {host}:{port}…")
        self.results_text.delete("1.0", tk.END)

        self.capture_thread = threading.Thread(
            target=self._run_capture, args=(host, port, name, duration), daemon=True
        )
        self.capture_thread.start()

    def _run_capture(self, host: str, port: int, name: str, duration: int):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(1.0)
        try:
            sock.connect((host, port))
        except Exception as e:
            self._after_ui(lambda: self._done_with_error(f"Connect failed: {e}"))
            return

        self._after_ui(lambda: self.live_var.set("Connected — capturing…"))

        # Prepare capture folder and file
        os.makedirs("captures", exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        csv_path = os.path.join("captures", f"{name}_{timestamp}.csv")

        # Integration state
        buf = ""
        rows = []  # (t_rel, V, I, P_vi, P_reported)
        energy_Wh = 0.0
        last_t = None
        last_p_vi = None

        start_mono = time.monotonic()
        deadline = start_mono + duration

        try:
            while time.monotonic() < deadline:
                try:
                    chunk = sock.recv(8192)
                    if not chunk:
                        break
                    buf += chunk.decode("utf-8", errors="ignore")
                except socket.timeout:
                    pass

                # Extract all complete records from buffer via regex
                for m in list(PATTERN.finditer(buf)):
                    V = float(m.group(1))
                    I = float(m.group(2))
                    P_reported = float(m.group(3))
                    t_rel = time.monotonic() - start_mono
                    P_vi = V * I

                    # integrate energy using trapezoidal rule on P_vi
                    if last_t is not None:
                        dt = t_rel - last_t
                        if dt > 0:
                            energy_Wh += (0.5 * (last_p_vi + P_vi) * dt) / 3600.0
                    last_t = t_rel
                    last_p_vi = P_vi

                    rows.append((t_rel, V, I, P_vi, P_reported))

                    # Live update (sparse)
                    if len(rows) % 10 == 0:
                        self._after_ui(lambda v=V, i=I, p=P_vi: self.live_var.set(
                            f"V={v:.3f} V, I={i:.3f} A, P(V×I)={p:.3f} W"
                        ))

                # Trim processed part of the buffer to the last match's end
                last_match = None
                for last_match in PATTERN.finditer(buf):
                    pass
                if last_match is not None:
                    buf = buf[last_match.end():]

            elapsed = max(0.0, time.monotonic() - start_mono)
        finally:
            try:
                sock.close()
            except Exception:
                pass

        # Compute metrics
        if elapsed <= 0 or len(rows) == 0:
            self._after_ui(lambda: self._done_with_error("No samples captured."))
            return

        if len(rows) >= 2 and last_t is not None and last_t > 0:
            avg_power_W = (energy_Wh * 3600.0) / elapsed
        else:
            # Fallback: single-sample capture
            avg_power_W = rows[-1][3]

        # Write CSV
        try:
            with open(csv_path, "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["t_rel_s", "voltage_V", "current_A", "power_vi_W", "power_reported_W"])
                for r in rows:
                    w.writerow([f"{r[0]:.6f}", f"{r[1]:.6f}", f"{r[2]:.6f}", f"{r[3]:.6f}", f"{r[4]:.6f}"])
        except Exception as e:
            self._after_ui(lambda: self._done_with_error(f"Failed to write CSV: {e}"))
            return

        # Update results + plot
        def finalize():
            self.start_btn.config(state=tk.NORMAL)
            self.capturing = False
            self.live_var.set("Capture complete.")
            self.results_text.delete("1.0", tk.END)
            self.results_text.insert(
                tk.END,
                (
                    f"Saved: {csv_path}\n"
                    f"Samples: {len(rows)}\n"
                    f"Duration: {elapsed:.3f} s\n"
                    f"Total Energy (V×I): {energy_Wh*1000:.3f} mWh\n"
                    f"Average Power (Energy/Duration): {avg_power_W:.3f} W\n"
                ),
            )

            if HAVE_MPL:
                t_vals = [r[0] for r in rows]
                p_vals = [r[3] for r in rows]  # P_vi
                self.ax.clear()
                self.ax.plot(t_vals, p_vals, lw=1.0)
                self.ax.set_title("Power (V×I) vs Time")
                self.ax.set_xlabel("Time (s)")
                self.ax.set_ylabel("Power (W)")
                self.ax.grid(True, alpha=0.3)
                self.canvas.draw_idle()

        self._after_ui(finalize)

    def _done_with_error(self, msg: str):
        self.start_btn.config(state=tk.NORMAL)
        self.capturing = False
        self.live_var.set("Idle")
        messagebox.showerror("Capture error", msg)

    def _after_ui(self, fn):
        try:
            self.after(0, fn)
        except RuntimeError:
            # App likely closed
            pass


if __name__ == "__main__":
    app = CaptureApp()
    app.mainloop()
