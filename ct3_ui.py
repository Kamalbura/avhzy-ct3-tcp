import socket
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox
from dataclasses import dataclass
from typing import List, Tuple, Optional

# Default connection target (Raspberry Pi or host running Shizuku Toolbox)
DEFAULT_HOST = "127.0.0.1"  # set to Pi's IP, e.g., "192.168.1.50"
DEFAULT_PORT = 1000          # Shizuku TCP port used by lua tcp.open()

LINESEP = b"\n"

@dataclass
class Sample:
    t: float   # seconds since capture start
    v: float   # volts
    i: float   # amps
    p: float   # watts


class CT3UI:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("AVHzY CT-3 - 30s Capture & Report")
        self.root.geometry("900x600")

        # State
        self.sock: Optional[socket.socket] = None
        self.reader_thread: Optional[threading.Thread] = None
        self.stop_event = threading.Event()
        self.capturing = False
        self.samples: List[Sample] = []
        self.capture_start_monotonic = 0.0
        self.duration_s = tk.IntVar(value=30)

        # UI
        self._build_ui()

    def _build_ui(self):
        wrap = ttk.Frame(self.root, padding=10)
        wrap.pack(fill=tk.BOTH, expand=True)

        conn = ttk.LabelFrame(wrap, text="Connection")
        conn.pack(fill=tk.X, pady=6)

        ttk.Label(conn, text="Host:").grid(row=0, column=0, padx=6, pady=6, sticky=tk.W)
        self.host_var = tk.StringVar(value=DEFAULT_HOST)
        ttk.Entry(conn, textvariable=self.host_var, width=24).grid(row=0, column=1, padx=6, pady=6)

        ttk.Label(conn, text="Port:").grid(row=0, column=2, padx=6, pady=6, sticky=tk.W)
        self.port_var = tk.IntVar(value=DEFAULT_PORT)
        ttk.Entry(conn, textvariable=self.port_var, width=10).grid(row=0, column=3, padx=6, pady=6)

        ttk.Label(conn, text="Duration (s):").grid(row=0, column=4, padx=6, pady=6, sticky=tk.W)
        ttk.Entry(conn, textvariable=self.duration_s, width=6).grid(row=0, column=5, padx=6, pady=6)

        self.connect_btn = ttk.Button(conn, text="Connect", command=self.on_connect)
        self.connect_btn.grid(row=0, column=6, padx=6, pady=6)
        self.disconnect_btn = ttk.Button(conn, text="Disconnect", command=self.on_disconnect, state=tk.DISABLED)
        self.disconnect_btn.grid(row=0, column=7, padx=6, pady=6)

        ctrl = ttk.LabelFrame(wrap, text="Control")
        ctrl.pack(fill=tk.X, pady=6)

        self.start_btn = ttk.Button(ctrl, text="Start 30s Capture", command=self.on_start, state=tk.DISABLED)
        self.start_btn.grid(row=0, column=0, padx=6, pady=6)
        self.stop_btn = ttk.Button(ctrl, text="Stop", command=self.on_stop, state=tk.DISABLED)
        self.stop_btn.grid(row=0, column=1, padx=6, pady=6)

        self.status_var = tk.StringVar(value="Disconnected")
        ttk.Label(ctrl, textvariable=self.status_var).grid(row=0, column=2, padx=12)

        out = ttk.LabelFrame(wrap, text="Live Readings")
        out.pack(fill=tk.BOTH, expand=True, pady=6)
        self.text = tk.Text(out, height=18)
        self.text.pack(fill=tk.BOTH, expand=True)

        rep = ttk.LabelFrame(wrap, text="30s Report")
        rep.pack(fill=tk.BOTH, expand=True, pady=6)
        self.report = tk.Text(rep, height=12)
        self.report.pack(fill=tk.BOTH, expand=True)

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    # Networking helpers
    def _connect(self, host: str, port: int) -> None:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(5.0)
        s.connect((host, port))
        s.settimeout(None)
        self.sock = s

    def _send_line(self, text: str) -> None:
        if not self.sock:
            return
        self.sock.sendall((text.strip() + "\n").encode("utf-8"))

    # UI events
    def on_connect(self):
        host = self.host_var.get().strip()
        port = int(self.port_var.get())
        try:
            self._connect(host, port)
        except Exception as e:
            messagebox.showerror("Connection failed", str(e))
            return
        self.status_var.set(f"Connected to {host}:{port}")
        self.connect_btn.config(state=tk.DISABLED)
        self.disconnect_btn.config(state=tk.NORMAL)
        self.start_btn.config(state=tk.NORMAL)
        # Read initial READY/acks non-blocking in a short helper
        threading.Thread(target=self._drain_initial_banner, daemon=True).start()

    def _drain_initial_banner(self):
        try:
            self.sock.settimeout(0.2)
            try:
                data = self.sock.recv(4096)
                if data:
                    self._append_text(data.decode("utf-8", errors="ignore"))
            except Exception:
                pass
        finally:
            self.sock.settimeout(None)

    def on_disconnect(self):
        self.on_stop()
        if self.sock:
            try:
                self.sock.close()
            except Exception:
                pass
        self.sock = None
        self.status_var.set("Disconnected")
        self.connect_btn.config(state=tk.NORMAL)
        self.disconnect_btn.config(state=tk.DISABLED)
        self.start_btn.config(state=tk.DISABLED)

    def on_start(self):
        if not self.sock or self.capturing:
            return
        self.samples = []
        self.capture_start_monotonic = time.monotonic()
        self.stop_event.clear()
        self.capturing = True
        self.text.delete("1.0", tk.END)
        self.report.delete("1.0", tk.END)
        self.status_var.set("Capturing... (30s)")
        self.start_btn.config(state=tk.DISABLED)
        self.stop_btn.config(state=tk.NORMAL)

        # Start reader thread
        self.reader_thread = threading.Thread(target=self._reader_loop, daemon=True)
        self.reader_thread.start()
        # Send START to device
        self._send_line("START")
        # Schedule automatic stop after duration
        self.root.after(self.duration_s.get() * 1000, self.on_stop)

    def on_stop(self):
        if not self.capturing:
            return
        self.capturing = False
        self.stop_event.set()
        try:
            self._send_line("STOP")
        except Exception:
            pass
        self.status_var.set("Processing report...")
        # Compute and display
        self.root.after(10, self._finalize_report)

    def on_close(self):
        self.on_disconnect()
        self.root.destroy()

    # Reader and parsing
    def _reader_loop(self):
        buf = b""
        try:
            # Make recv interruptible so we can stop cleanly
            try:
                self.sock.settimeout(0.5)
            except Exception:
                pass
            while not self.stop_event.is_set():
                try:
                    chunk = self.sock.recv(4096)
                except socket.timeout:
                    continue
                if not chunk:
                    break
                buf += chunk
                while True:
                    idx = buf.find(LINESEP)
                    if idx < 0:
                        break
                    line = buf[:idx]
                    buf = buf[idx+1:]
                    self._handle_line(line.decode("utf-8", errors="ignore"))
        except Exception as e:
            self._append_text(f"[Reader error] {e}\n")

    def _handle_line(self, line: str):
        line = line.strip()
        if not line:
            return
        # Show live
        self._append_text(line + "\n")
        if line.startswith("ACK:") or line.startswith("ERR:") or line.startswith("READY") or line.startswith("SESSION:"):
            return
        # Parse measurement lines
        v, i, p = self._parse_measurement(line)
        if v is None:
            return
        t_rel = time.monotonic() - self.capture_start_monotonic
        self.samples.append(Sample(t=t_rel, v=v, i=i, p=p))

    def _parse_measurement(self, line: str) -> Tuple[Optional[float], Optional[float], Optional[float]]:
        # Expected: "Voltage: X V, Current: Y A, Power: Z W"
        try:
            parts = line.replace(" ", "").split(",")
            kv = {}
            for part in parts:
                if ":" in part:
                    k, v = part.split(":", 1)
                    kv[k.lower()] = v
            v = float(kv.get("voltage", "").replace("v", ""))
            i = float(kv.get("current", "").replace("a", ""))
            # Compute power from V and I to ensure we use both channels (ignore reported power)
            p = v * i
            return v, i, p
        except Exception:
            return None, None, None

    # Compute metrics
    def _finalize_report(self):
        if not self.samples:
            self.status_var.set("No data captured")
            self.start_btn.config(state=tk.NORMAL)
            self.stop_btn.config(state=tk.DISABLED)
            return
        # Sort by time
        self.samples.sort(key=lambda s: s.t)
        # Trim to requested duration window just in case
        dur = float(self.duration_s.get())
        trimmed = [s for s in self.samples if 0 <= s.t <= dur + 0.1]
        if len(trimmed) >= 2:
            energy_wh = 0.0
            for a, b in zip(trimmed[:-1], trimmed[1:]):
                dt = max(0.0, b.t - a.t)
                p_avg = (a.p + b.p) / 2.0
                energy_wh += p_avg * dt / 3600.0
            # Compute average power from integrated energy over duration
            avg_power = energy_wh / (dur / 3600.0) if dur > 0 else 0.0
            v_avg = sum(s.v for s in trimmed) / len(trimmed)
            i_avg = sum(s.i for s in trimmed) / len(trimmed)
        else:
            energy_wh = 0.0
            avg_power = 0.0
            v_avg = trimmed[0].v if trimmed else 0.0
            i_avg = trimmed[0].i if trimmed else 0.0

        rep = []
        rep.append("30s Capture Report")
        rep.append("===================")
        rep.append(f"Samples: {len(trimmed)}")
        rep.append(f"Average Voltage: {v_avg:.4f} V")
        rep.append(f"Average Current: {i_avg:.6f} A")
        rep.append(f"Average Power:   {avg_power:.6f} W")
        rep.append(f"Total Energy:    {energy_wh:.8f} Wh ({energy_wh*1000:.5f} mWh)")
        rep.append("")
        rep.append("Algorithm: trapezoidal integration of power over time")

        self.report.delete("1.0", tk.END)
        self.report.insert(tk.END, "\n".join(rep))

        self.status_var.set("Ready")
        self.start_btn.config(state=tk.NORMAL)
        self.stop_btn.config(state=tk.DISABLED)

    # UI helpers
    def _append_text(self, text: str):
        self.text.insert(tk.END, text)
        self.text.see(tk.END)


def main():
    root = tk.Tk()
    app = CT3UI(root)
    root.mainloop()


if __name__ == "__main__":
    main()
