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

# Optional MQTT
HAVE_MQTT = False
try:
    import importlib.util as _ilutil
    HAVE_MQTT = _ilutil.find_spec('paho.mqtt.client') is not None
except Exception:
    HAVE_MQTT = False


PATTERN = re.compile(
    r"Voltage:\s*([0-9]+\.?[0-9]*)\s*V,\s*Current:\s*([0-9]+\.?[0-9]*)\s*A,\s*Power:\s*([0-9]+\.?[0-9]*)\s*W"
)


class CaptureApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("CT-3 30s Capture")
        self.geometry("1100x760")
        self.resizable(True, True)

        self.host_var = tk.StringVar(value="127.0.0.1")
        self.port_var = tk.IntVar(value=1000)
        self.name_var = tk.StringVar(value="test")
        self.duration_var = tk.IntVar(value=30)
        # Optional fixed-rate resampling (Hz); 0 disables
        self.fix_rate_var = tk.IntVar(value=0)
        # Optional: stop after N samples (0 = use duration)
        self.samples_limit_var = tk.IntVar(value=0)
        # Use device-reported power (instead of V×I) for energy/avg
        self.use_reported_power_var = tk.BooleanVar(value=True)
        # Plot controls
        self.yauto_var = tk.BooleanVar(value=False)
        self.ymax_var = tk.DoubleVar(value=15.0)  # target 15 W for ~3A@5V

        # Console state
        self.tx_host_var = tk.StringVar(value="127.0.0.1")
        self.tx_port_var = tk.IntVar(value=1000)
        self.rx_host_var = tk.StringVar(value="127.0.0.1")
        self.rx_port_var = tk.IntVar(value=1000)
        self.auto_rate_var = tk.IntVar(value=5)
        self.auto_running = False
        self.tx_sock = None
        self.rx_sock = None
        self.rx_thread = None
        self.tx_thread = None

        # Analysis state
        self.analysis_rows_cache = {}
        # MQTT state
        self.mtls_var = tk.BooleanVar(value=False)
        self.mqtt_host_var = tk.StringVar(value="127.0.0.1")
        self.mqtt_port_var = tk.IntVar(value=1883)
        self.mqtt_certdir_var = tk.StringVar(value="")
        self.topic1_var = tk.StringVar(value="topic/one")
        self.topic2_var = tk.StringVar(value="topic/two")
        self.topic3_var = tk.StringVar(value="topic/three")
        self.publish_topic_var = tk.StringVar(value="topic/one")
        self.mqtt_client = None

        # Build UI last so all state exists
        self._build_ui()
        self.capturing = False
        self.capture_thread = None

        # Handle app close
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self):
        # Tabs
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill=tk.BOTH, expand=True)

        # Capture tab
        self.capture_tab = ttk.Frame(self.nb)
        self.nb.add(self.capture_tab, text="Capture 30s")
        self._build_capture_tab(self.capture_tab)

        # Console tab
        self.console_tab = ttk.Frame(self.nb)
        self.nb.add(self.console_tab, text="Console (Send/Receive)")
        self._build_console_tab(self.console_tab)

        # Analysis tab
        self.analysis_tab = ttk.Frame(self.nb)
        self.nb.add(self.analysis_tab, text="Analysis")
        self._build_analysis_tab(self.analysis_tab)

        # MQTT Tester tab
        self.mqtt_tab = ttk.Frame(self.nb)
        self.nb.add(self.mqtt_tab, text="MQTT Tester")
        self._build_mqtt_tab(self.mqtt_tab)

    def _build_capture_tab(self, parent):
        frm = ttk.Frame(parent, padding=10)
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

        ttk.Label(grid, text="Fix rate (Hz):").grid(row=0, column=8, sticky=tk.W, padx=12)
        ttk.Entry(grid, textvariable=self.fix_rate_var, width=6).grid(row=0, column=9, sticky=tk.W)

        ttk.Label(grid, text="Stop after N samples:").grid(row=0, column=10, sticky=tk.W, padx=12)
        ttk.Entry(grid, textvariable=self.samples_limit_var, width=10).grid(row=0, column=11, sticky=tk.W)

        # Buttons
        btns = ttk.Frame(frm)
        btns.pack(fill=tk.X, pady=(8, 4))
        self.start_btn = ttk.Button(btns, text="Start 30s Capture", command=self.on_start)
        self.start_btn.pack(side=tk.LEFT)
        ttk.Button(btns, text="Load CSV…", command=self.on_load_csv).pack(side=tk.LEFT, padx=8)

        # Capture options
        opts = ttk.Frame(frm)
        opts.pack(fill=tk.X, pady=(0, 4))
        ttk.Checkbutton(opts, text="Use device-reported power for energy/avg", variable=self.use_reported_power_var).pack(side=tk.LEFT)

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
            # Y-axis controls
            yctrl = ttk.Frame(res)
            yctrl.pack(fill=tk.X, padx=8, pady=(4, 8))
            ttk.Checkbutton(yctrl, text="Auto Y", variable=self.yauto_var).pack(side=tk.LEFT)
            ttk.Label(yctrl, text="Y max (W):").pack(side=tk.LEFT, padx=(12, 4))
            ttk.Entry(yctrl, textvariable=self.ymax_var, width=8).pack(side=tk.LEFT)
            ttk.Button(yctrl, text="Apply", command=self._apply_capture_ylim).pack(side=tk.LEFT, padx=8)
        else:
            ttk.Label(self.plot_frame, text="matplotlib not installed — skipping plot.").pack(pady=12)

    def _build_console_tab(self, parent):
        outer = ttk.Frame(parent, padding=10)
        outer.pack(fill=tk.BOTH, expand=True)

        # Split into two columns: Sender (left) and Receiver (right)
        columns = ttk.Frame(outer)
        columns.pack(fill=tk.BOTH, expand=True)
        columns.columnconfigure(0, weight=1)
        columns.columnconfigure(1, weight=1)

        # Sender panel
        sender = ttk.LabelFrame(columns, text="Sender")
        sender.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        sgrid = ttk.Frame(sender)
        sgrid.pack(fill=tk.X, padx=8, pady=6)
        ttk.Label(sgrid, text="Host:").grid(row=0, column=0, sticky=tk.W, padx=(0, 4))
        ttk.Entry(sgrid, textvariable=self.tx_host_var, width=18).grid(row=0, column=1, sticky=tk.W)
        ttk.Label(sgrid, text="Port:").grid(row=0, column=2, sticky=tk.W, padx=(12, 4))
        ttk.Entry(sgrid, textvariable=self.tx_port_var, width=8).grid(row=0, column=3, sticky=tk.W)

        sbtns = ttk.Frame(sender)
        sbtns.pack(fill=tk.X, padx=8)
        ttk.Button(sbtns, text="Connect", command=self.tx_connect).pack(side=tk.LEFT)
        ttk.Button(sbtns, text="Disconnect", command=self.tx_disconnect).pack(side=tk.LEFT, padx=6)
        ttk.Button(sbtns, text="Send", command=self.tx_send_once).pack(side=tk.LEFT, padx=6)
        ttk.Label(sbtns, text="Auto (Hz):").pack(side=tk.LEFT, padx=(12, 4))
        ttk.Entry(sbtns, textvariable=self.auto_rate_var, width=6).pack(side=tk.LEFT)
        self.auto_btn = ttk.Button(sbtns, text="Start Auto", command=self.tx_toggle_auto)
        self.auto_btn.pack(side=tk.LEFT, padx=6)

        self.tx_text = tk.Text(sender, height=12)
        self.tx_text.pack(fill=tk.BOTH, expand=True, padx=8, pady=(6, 8))
        self.tx_text.insert("1.0", "START\n")

        # Receiver panel
        receiver = ttk.LabelFrame(columns, text="Receiver")
        receiver.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        rgrid = ttk.Frame(receiver)
        rgrid.pack(fill=tk.X, padx=8, pady=6)
        ttk.Label(rgrid, text="Host:").grid(row=0, column=0, sticky=tk.W, padx=(0, 4))
        ttk.Entry(rgrid, textvariable=self.rx_host_var, width=18).grid(row=0, column=1, sticky=tk.W)
        ttk.Label(rgrid, text="Port:").grid(row=0, column=2, sticky=tk.W, padx=(12, 4))
        ttk.Entry(rgrid, textvariable=self.rx_port_var, width=8).grid(row=0, column=3, sticky=tk.W)

        rbtns = ttk.Frame(receiver)
        rbtns.pack(fill=tk.X, padx=8)
        ttk.Button(rbtns, text="Connect", command=self.rx_connect).pack(side=tk.LEFT)
        ttk.Button(rbtns, text="Disconnect", command=self.rx_disconnect).pack(side=tk.LEFT, padx=6)
        ttk.Button(rbtns, text="Clear", command=self.rx_clear).pack(side=tk.LEFT, padx=6)
        ttk.Button(rbtns, text="Save Log…", command=self.rx_save_log).pack(side=tk.LEFT, padx=6)

        self.rx_text = tk.Text(receiver, height=20)
        self.rx_text.pack(fill=tk.BOTH, expand=True, padx=8, pady=(6, 8))

    def _build_analysis_tab(self, parent):
        outer = ttk.Frame(parent, padding=10)
        outer.pack(fill=tk.BOTH, expand=True)

        # Controls
        ctrl = ttk.Frame(outer)
        ctrl.pack(fill=tk.X)
        ttk.Button(ctrl, text="Refresh", command=self._analysis_refresh).pack(side=tk.LEFT)
        ttk.Button(ctrl, text="Plot Selected", command=self._analysis_plot_selected).pack(side=tk.LEFT, padx=8)
        ttk.Button(ctrl, text="Open Captures Folder", command=self._open_captures_folder).pack(side=tk.LEFT, padx=8)

        # Table
        cols = ("file", "samples", "duration_s", "avg_W", "peak_W", "energy_mWh")
        self.analysis_tv = ttk.Treeview(outer, columns=cols, show="headings", height=12)
        for c, w in zip(cols, (380, 80, 100, 100, 100, 120)):
            self.analysis_tv.heading(c, text=c)
            self.analysis_tv.column(c, width=w, anchor=tk.W)
        self.analysis_tv.pack(fill=tk.BOTH, expand=True, pady=(6, 8))

        # Plot area
        if HAVE_MPL:
            self.analysis_fig = Figure(figsize=(6, 3), dpi=100)
            self.analysis_ax = self.analysis_fig.add_subplot(111)
            self.analysis_ax.set_title("Power (V×I) vs Time — Selected File")
            self.analysis_ax.set_xlabel("Time (s)")
            self.analysis_ax.set_ylabel("Power (W)")
            self.analysis_canvas = FigureCanvasTkAgg(self.analysis_fig, master=outer)
            self.analysis_canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
        else:
            ttk.Label(outer, text="matplotlib not installed — no plot.").pack(pady=8)

        self._analysis_refresh()

    def _build_mqtt_tab(self, parent):
        outer = ttk.Frame(parent, padding=10)
        outer.pack(fill=tk.BOTH, expand=True)

        if not HAVE_MQTT:
            ttk.Label(outer, text="paho-mqtt not installed — MQTT Tester disabled.").pack()
            return

        # Connection settings
        conn = ttk.LabelFrame(outer, text="Connection")
        conn.pack(fill=tk.X)
        grid = ttk.Frame(conn)
        grid.pack(fill=tk.X, padx=8, pady=6)
        ttk.Label(grid, text="Broker IP:").grid(row=0, column=0, sticky=tk.W)
        ttk.Entry(grid, textvariable=self.mqtt_host_var, width=18).grid(row=0, column=1, sticky=tk.W)
        ttk.Label(grid, text="Port:").grid(row=0, column=2, sticky=tk.W, padx=(12, 4))
        ttk.Entry(grid, textvariable=self.mqtt_port_var, width=8).grid(row=0, column=3, sticky=tk.W)
        ttk.Checkbutton(grid, text="Enable mTLS", variable=self.mtls_var, command=self._on_mtls_toggle).grid(row=0, column=4, sticky=tk.W, padx=(12, 4))
        ttk.Label(grid, text="Cert Dir:").grid(row=0, column=5, sticky=tk.W)
        ttk.Entry(grid, textvariable=self.mqtt_certdir_var, width=28).grid(row=0, column=6, sticky=tk.W)
        ttk.Button(grid, text="Browse…", command=self._browse_cert_dir).grid(row=0, column=7, sticky=tk.W, padx=(6, 0))

        btns = ttk.Frame(conn)
        btns.pack(fill=tk.X, padx=8, pady=4)
        ttk.Button(btns, text="Connect", command=self._mqtt_connect).pack(side=tk.LEFT)
        ttk.Button(btns, text="Disconnect", command=self._mqtt_disconnect).pack(side=tk.LEFT, padx=8)

        # Topics config and viewers
        topics = ttk.LabelFrame(outer, text="Topics")
        topics.pack(fill=tk.BOTH, expand=True, pady=(8, 0))

        tgrid = ttk.Frame(topics)
        tgrid.pack(fill=tk.X, padx=8, pady=6)
        ttk.Label(tgrid, text="Topic 1:").grid(row=0, column=0, sticky=tk.W)
        ttk.Entry(tgrid, textvariable=self.topic1_var, width=32).grid(row=0, column=1, sticky=tk.W)
        ttk.Label(tgrid, text="Topic 2:").grid(row=0, column=2, sticky=tk.W, padx=(12, 0))
        ttk.Entry(tgrid, textvariable=self.topic2_var, width=32).grid(row=0, column=3, sticky=tk.W)
        ttk.Label(tgrid, text="Topic 3:").grid(row=0, column=4, sticky=tk.W, padx=(12, 0))
        ttk.Entry(tgrid, textvariable=self.topic3_var, width=32).grid(row=0, column=5, sticky=tk.W)

        viewers = ttk.Frame(topics)
        viewers.pack(fill=tk.BOTH, expand=True)
        self.topic1_text = tk.Text(viewers, height=10)
        self.topic2_text = tk.Text(viewers, height=10)
        self.topic3_text = tk.Text(viewers, height=10)
        self.topic1_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(8, 4), pady=(0, 8))
        self.topic2_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=4, pady=(0, 8))
        self.topic3_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(4, 8), pady=(0, 8))

        # Publish panel
        pub = ttk.LabelFrame(outer, text="Publish")
        pub.pack(fill=tk.X, pady=(8, 0))
        pgrid = ttk.Frame(pub)
        pgrid.pack(fill=tk.X, padx=8, pady=6)
        ttk.Label(pgrid, text="Topic:").grid(row=0, column=0, sticky=tk.W)
        self.publish_topic_combo = ttk.Combobox(pgrid, textvariable=self.publish_topic_var, values=[self.topic1_var.get(), self.topic2_var.get(), self.topic3_var.get()], width=40)
        self.publish_topic_combo.grid(row=0, column=1, sticky=tk.W)
        ttk.Label(pgrid, text="Message:").grid(row=0, column=2, sticky=tk.W, padx=(12, 4))
        self.publish_entry = ttk.Entry(pgrid, width=60)
        self.publish_entry.grid(row=0, column=3, sticky=tk.W)
        self.publish_entry.bind("<Return>", lambda e: self._mqtt_publish())
        ttk.Button(pgrid, text="Publish", command=self._mqtt_publish).grid(row=0, column=4, sticky=tk.W, padx=(8, 0))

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
        fix_rate = int(self.fix_rate_var.get())
        samples_limit = int(self.samples_limit_var.get())
        use_reported_power = bool(self.use_reported_power_var.get())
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
            target=self._run_capture, args=(host, port, name, duration, fix_rate, samples_limit, use_reported_power), daemon=True
        )
        self.capture_thread.start()

    def _run_capture(self, host: str, port: int, name: str, duration: int, fix_rate_hz: int, samples_limit: int, use_reported_power: bool):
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
        base_path = os.path.join("captures", f"{name}_{timestamp}")
        csv_path = base_path + ".csv"  # will be the RESAMPLED file if fix_rate_hz>0
        raw_csv_path = base_path + "_raw.csv"

        # Integration state
        buf = ""
        rows = []  # raw rows: (t_rel, V, I, P_vi, P_reported)
        # Resampling state
        use_fix = isinstance(fix_rate_hz, int) and fix_rate_hz > 0
        bin_dt = (1.0 / float(fix_rate_hz)) if use_fix else None
        expected_bins = int(duration * fix_rate_hz) if use_fix else 0
        resampled = []  # (t_bin, V, I, P_vi, P_reported)
        next_emit_time = 0.0  # next bin boundary time
        prev_t = None
        prev_V = prev_I = prev_Pr = None
        energy_Wh = 0.0
        last_t = None
        last_p_vi = None
        last_p_rep = None
        first_t = None
        stop_reason = "duration"
        last_live_update = 0.0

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
                idx = 0
                last_end = None
                while True:
                    m = PATTERN.search(buf, idx)
                    if not m:
                        break
                    V = float(m.group(1))
                    I = float(m.group(2))
                    P_reported = float(m.group(3))
                    t_rel = time.monotonic() - start_mono
                    P_vi = V * I

                    if first_t is None:
                        first_t = t_rel

                    # integrate energy using trapezoidal rule based on selected power
                    if last_t is not None:
                        dt = t_rel - last_t
                        if dt > 0:
                            if use_reported_power:
                                p_prev = last_p_rep if last_p_rep is not None else P_reported
                                p_curr = P_reported
                            else:
                                p_prev = last_p_vi if last_p_vi is not None else P_vi
                                p_curr = P_vi
                            energy_Wh += (0.5 * (p_prev + p_curr) * dt) / 3600.0
                    last_t = t_rel
                    last_p_vi = P_vi
                    last_p_rep = P_reported

                    rows.append((t_rel, V, I, P_vi, P_reported))

                    # Fixed-rate resampling: fill bins up to current t_rel
                    if use_fix:
                        if prev_t is None:
                            prev_t, prev_V, prev_I, prev_Pr = t_rel, V, I, P_reported
                        while len(resampled) < expected_bins and t_rel >= next_emit_time:
                            if prev_t is None or t_rel <= prev_t:
                                Vb, Ib, Prb = V, I, P_reported
                            else:
                                alpha = (next_emit_time - prev_t) / max(1e-9, (t_rel - prev_t))
                                alpha = min(max(alpha, 0.0), 1.0)
                                Vb = prev_V + alpha * (V - prev_V)
                                Ib = prev_I + alpha * (I - prev_I)
                                Prb = prev_Pr + alpha * (P_reported - prev_Pr)
                            Pvb = Vb * Ib
                            resampled.append((next_emit_time, Vb, Ib, Pvb, Prb))
                            next_emit_time += bin_dt
                        prev_t, prev_V, prev_I, prev_Pr = t_rel, V, I, P_reported

                    # Throttle live updates
                    now = time.monotonic()
                    if now - last_live_update >= 0.15:
                        self._after_ui(lambda v=V, i=I, p=(P_reported if use_reported_power else P_vi): self.live_var.set(
                            f"V={v:.3f} V, I={i:.3f} A, P={'reported' if use_reported_power else 'V×I'}={p:.3f} W"
                        ))
                        last_live_update = now

                    # Stop by samples if configured
                    if samples_limit > 0 and len(rows) >= samples_limit:
                        stop_reason = "samples"
                        last_end = m.end()
                        # Trim buffer and break out of loops
                        buf = buf[last_end:]
                        raise StopIteration

                    last_end = m.end()
                    idx = m.end()

                if last_end is not None:
                    buf = buf[last_end:]

                # Trim processed part of the buffer to the last match's end
                last_match = None
                for last_match in PATTERN.finditer(buf):
                    pass
                if last_match is not None:
                    buf = buf[last_match.end():]

            elapsed = max(0.0, (rows[-1][0] - rows[0][0]) if len(rows) >= 2 else (time.monotonic() - start_mono))
        except StopIteration:
            # sample limit reached
            elapsed = max(0.0, (rows[-1][0] - rows[0][0]) if len(rows) >= 2 else (time.monotonic() - start_mono))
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
            if rows:
                avg_power_W = rows[-1][4] if use_reported_power else rows[-1][3]
            else:
                avg_power_W = 0.0

        # If using fixed rate, pad remaining bins with last known sample to reach exact count
        if use_fix:
            # Ensure previous sample exists
            if prev_t is None and rows:
                rt, rV, rI, rP, rPr = rows[-1]
                prev_t, prev_V, prev_I, prev_Pr = rt, rV, rI, rPr
            while len(resampled) < expected_bins:
                Vb = prev_V if prev_V is not None else (rows[-1][1] if rows else 0.0)
                Ib = prev_I if prev_I is not None else (rows[-1][2] if rows else 0.0)
                Prb = prev_Pr if prev_Pr is not None else (rows[-1][4] if rows else 0.0)
                Pvb = Vb * Ib
                resampled.append((next_emit_time, Vb, Ib, Pvb, Prb))
                next_emit_time += bin_dt

        # Write CSV(s)
        try:
            # Always write RAW
            with open(raw_csv_path, "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["t_rel_s", "voltage_V", "current_A", "power_vi_W", "power_reported_W"])
                for r in rows:
                    w.writerow([f"{r[0]:.6f}", f"{r[1]:.6f}", f"{r[2]:.6f}", f"{r[3]:.6f}", f"{r[4]:.6f}"])
            # Preferred output: resampled if enabled, else raw
            if use_fix:
                with open(csv_path, "w", newline="", encoding="utf-8") as f:
                    w = csv.writer(f)
                    w.writerow(["t_rel_s", "voltage_V", "current_A", "power_vi_W", "power_reported_W"])
                    for r in resampled:
                        w.writerow([f"{r[0]:.6f}", f"{r[1]:.6f}", f"{r[2]:.6f}", f"{r[3]:.6f}", f"{r[4]:.6f}"])
            else:
                # When not fixing, primary file equals raw file path
                csv_path = raw_csv_path
        except Exception as e:
            self._after_ui(lambda: self._done_with_error(f"Failed to write CSV: {e}"))
            return

        # Update results + plot
        def finalize():
            self.start_btn.config(state=tk.NORMAL)
            self.capturing = False
            self.live_var.set("Capture complete.")
            self.results_text.delete("1.0", tk.END)
            summary_lines = [
                f"Saved: {csv_path}",
                f"Raw file: {raw_csv_path}",
                f"Duration: {elapsed:.3f} s",
                f"Total Energy (V×I): {energy_Wh*1000:.3f} mWh",
                f"Average Power (Energy/Duration): {avg_power_W:.3f} W",
            ]
            if use_fix:
                summary_lines.insert(2, f"Samples (fixed {fix_rate_hz} Hz): {len(resampled)}")
                summary_lines.insert(3, f"Raw samples: {len(rows)} (stopped by {stop_reason})")
            else:
                summary_lines.insert(2, f"Samples: {len(rows)} (stopped by {stop_reason})")
            self.results_text.insert(tk.END, "\n".join(summary_lines) + "\n")

            if HAVE_MPL:
                if use_fix and resampled:
                    t_vals = [r[0] for r in resampled]
                    p_vals = [r[3] for r in resampled]  # P_vi
                else:
                    t_vals = [r[0] for r in rows]
                    p_vals = [r[4] if use_reported_power else r[3] for r in rows]
                self.ax.clear()
                self.ax.plot(t_vals, p_vals, lw=1.0)
                self.ax.set_title("Power (V×I) vs Time")
                self.ax.set_xlabel("Time (s)")
                self.ax.set_ylabel("Power (W)")
                self.ax.grid(True, alpha=0.3)
                self._apply_capture_ylim()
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

    # -------- CSV Loader --------
    def on_load_csv(self):
        try:
            from tkinter import filedialog
        except Exception:
            messagebox.showerror("Error", "tkinter.filedialog not available")
            return
        initialdir = os.path.join(os.getcwd(), "captures")
        fpath = filedialog.askopenfilename(
            initialdir=initialdir,
            title="Select CSV",
            filetypes=[("CSV Files", "*.csv"), ("All Files", "*.*")],
        )
        if not fpath:
            return

        # Load and recompute metrics
        rows = []
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    try:
                        t = float(row.get("t_rel_s", "0"))
                        V = float(row.get("voltage_V", "0"))
                        I = float(row.get("current_A", "0"))
                        P_vi = float(row.get("power_vi_W", str(V * I)))
                        rows.append((t, V, I, P_vi))
                    except Exception:
                        continue
        except Exception as e:
            messagebox.showerror("Error", f"Failed to read CSV: {e}")
            return

        if len(rows) < 2:
            messagebox.showerror("Error", "Not enough data in CSV.")
            return

        rows.sort(key=lambda r: r[0])
        energy_Wh = 0.0
        for i in range(1, len(rows)):
            t0, _, _, p0 = rows[i - 1]
            t1, _, _, p1 = rows[i]
            dt = max(0.0, t1 - t0)
            energy_Wh += (0.5 * (p0 + p1) * dt) / 3600.0
        elapsed = rows[-1][0] - rows[0][0]
        avg_power_W = (energy_Wh * 3600.0) / elapsed if elapsed > 0 else rows[-1][3]

        # Show in UI
        self.results_text.delete("1.0", tk.END)
        self.results_text.insert(
            tk.END,
            (
                f"Loaded: {fpath}\n"
                f"Samples: {len(rows)}\n"
                f"Duration: {elapsed:.3f} s\n"
                f"Total Energy (V×I): {energy_Wh*1000:.3f} mWh\n"
                f"Average Power (Energy/Duration): {avg_power_W:.3f} W\n"
            ),
        )
        if HAVE_MPL:
            t_vals = [r[0] for r in rows]
            p_vals = [r[3] for r in rows]
            self.ax.clear()
            self.ax.plot(t_vals, p_vals, lw=1.0)
            self.ax.set_title("Power (V×I) vs Time")
            self.ax.set_xlabel("Time (s)")
            self.ax.set_ylabel("Power (W)")
            self.ax.grid(True, alpha=0.3)
            self._apply_capture_ylim()
            self.canvas.draw_idle()

    # -------- Console: Sender --------
    def tx_connect(self):
        if self.tx_sock:
            return
        host = self.tx_host_var.get().strip()
        port = int(self.tx_port_var.get())
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.connect((host, port))
            s.settimeout(1.0)
            self.tx_sock = s
            messagebox.showinfo("Sender", f"Connected to {host}:{port}")
        except Exception as e:
            messagebox.showerror("Sender", f"Connect failed: {e}")

    def tx_disconnect(self):
        self.auto_running = False
        if self.tx_sock:
            try:
                self.tx_sock.close()
            except Exception:
                pass
            self.tx_sock = None
        self.auto_btn.config(text="Start Auto")

    def tx_send_once(self):
        if not self.tx_sock:
            messagebox.showerror("Sender", "Not connected")
            return
        data = self.tx_text.get("1.0", tk.END).encode("utf-8")
        if not data:
            return
        try:
            self.tx_sock.sendall(data)
        except Exception as e:
            messagebox.showerror("Sender", f"Send failed: {e}")

    def tx_toggle_auto(self):
        if not self.tx_sock:
            messagebox.showerror("Sender", "Not connected")
            return
        self.auto_running = not self.auto_running
        self.auto_btn.config(text=("Stop Auto" if self.auto_running else "Start Auto"))
        if self.auto_running:
            self.tx_thread = threading.Thread(target=self._tx_auto_loop, daemon=True)
            self.tx_thread.start()

    def _tx_auto_loop(self):
        rate = max(1, int(self.auto_rate_var.get()))
        interval = 1.0 / float(rate)
        payload = self.tx_text.get("1.0", tk.END).encode("utf-8")
        last_refresh = time.time()
        while self.auto_running and self.tx_sock:
            try:
                self.tx_sock.sendall(payload)
            except Exception:
                break
            time.sleep(interval)
            # Refresh payload occasionally in case user edits text while running
            if time.time() - last_refresh > 1.0:
                payload = self.tx_text.get("1.0", tk.END).encode("utf-8")
                last_refresh = time.time()
        self._after_ui(lambda: self.auto_btn.config(text="Start Auto"))
        self.auto_running = False

    # -------- Console: Receiver --------
    def rx_connect(self):
        if self.rx_sock:
            return
        host = self.rx_host_var.get().strip()
        port = int(self.rx_port_var.get())
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.connect((host, port))
            s.settimeout(1.0)
            self.rx_sock = s
            self.rx_thread = threading.Thread(target=self._rx_loop, daemon=True)
            self.rx_thread.start()
            messagebox.showinfo("Receiver", f"Connected to {host}:{port}")
        except Exception as e:
            messagebox.showerror("Receiver", f"Connect failed: {e}")

    def rx_disconnect(self):
        if self.rx_sock:
            try:
                self.rx_sock.close()
            except Exception:
                pass
            self.rx_sock = None

    def rx_clear(self):
        self.rx_text.delete("1.0", tk.END)

    def rx_save_log(self):
        try:
            from tkinter import filedialog
        except Exception:
            messagebox.showerror("Error", "tkinter.filedialog not available")
            return
        fpath = filedialog.asksaveasfilename(
            title="Save Log",
            defaultextension=".txt",
            filetypes=[("Text Files", "*.txt"), ("All Files", "*.*")],
        )
        if not fpath:
            return
        try:
            with open(fpath, "w", encoding="utf-8") as f:
                f.write(self.rx_text.get("1.0", tk.END))
        except Exception as e:
            messagebox.showerror("Receiver", f"Failed to save: {e}")

    def _rx_loop(self):
        buf = ""
        while self.rx_sock:
            try:
                chunk = self.rx_sock.recv(8192)
                if not chunk:
                    break
                text = chunk.decode("utf-8", errors="ignore")
                self._after_ui(lambda t=text: self.rx_text.insert(tk.END, t))
                self._after_ui(lambda: self.rx_text.see(tk.END))
            except socket.timeout:
                continue
            except Exception:
                break
        self._after_ui(lambda: self.rx_text.insert(tk.END, "\n[Receiver disconnected]\n"))
        self._after_ui(lambda: self.rx_text.see(tk.END))

    # -------- App close --------
    def _on_close(self):
        # Stop capture
        self.capturing = False
        # Stop console threads
        self.auto_running = False
        try:
            if self.tx_sock:
                self.tx_sock.close()
        except Exception:
            pass
        try:
            if self.rx_sock:
                self.rx_sock.close()
        except Exception:
            pass
        self.destroy()

    # -------- Helpers --------
    def _apply_capture_ylim(self):
        if not HAVE_MPL:
            return
        if getattr(self, 'ax', None) is None:
            return
        if self.yauto_var.get():
            self.ax.set_ylim(auto=True)
        else:
            ymax = max(0.1, float(self.ymax_var.get()))
            self.ax.set_ylim(0, ymax)
        self.ax.figure.canvas.draw_idle()

    def _compute_metrics_from_rows(self, rows):
        # rows: list of tuples (t, V, I, P_vi)
        if len(rows) < 2:
            return {"samples": len(rows), "duration": 0.0, "avg_W": rows[-1][3] if rows else 0.0, "peak_W": rows[-1][3] if rows else 0.0, "energy_mWh": 0.0}
        rows = sorted(rows, key=lambda r: r[0])
        energy_Wh = 0.0
        peak_W = 0.0
        for i in range(1, len(rows)):
            t0, _, _, p0 = rows[i - 1]
            t1, _, _, p1 = rows[i]
            dt = max(0.0, t1 - t0)
            energy_Wh += (0.5 * (p0 + p1) * dt) / 3600.0
            if p1 > peak_W:
                peak_W = p1
            if p0 > peak_W:
                peak_W = p0
        duration = rows[-1][0] - rows[0][0]
        avg_W = (energy_Wh * 3600.0) / duration if duration > 0 else rows[-1][3]
        return {"samples": len(rows), "duration": duration, "avg_W": avg_W, "peak_W": peak_W, "energy_mWh": energy_Wh * 1000.0}

    # -------- Analysis actions --------
    def _analysis_refresh(self):
        # Clear table
        for i in self.analysis_tv.get_children():
            self.analysis_tv.delete(i)
        self.analysis_rows_cache = {}
        capdir = os.path.join(os.getcwd(), "captures")
        if not os.path.isdir(capdir):
            return
        for fname in sorted(os.listdir(capdir)):
            if not fname.lower().endswith('.csv'):
                continue
            fpath = os.path.join(capdir, fname)
            rows = []
            try:
                with open(fpath, 'r', encoding='utf-8') as f:
                    reader = csv.DictReader(f)
                    for row in reader:
                        try:
                            t = float(row.get('t_rel_s', '0'))
                            V = float(row.get('voltage_V', '0'))
                            I = float(row.get('current_A', '0'))
                            P_vi = float(row.get('power_vi_W', str(V * I)))
                            rows.append((t, V, I, P_vi))
                        except Exception:
                            continue
            except Exception:
                continue
            self.analysis_rows_cache[fpath] = rows
            m = self._compute_metrics_from_rows(rows)
            self.analysis_tv.insert('', 'end', values=(fname, m['samples'], f"{m['duration']:.3f}", f"{m['avg_W']:.3f}", f"{m['peak_W']:.3f}", f"{m['energy_mWh']:.3f}"))

    def _analysis_plot_selected(self):
        if not HAVE_MPL:
            return
        sel = self.analysis_tv.selection()
        if not sel:
            return
        item = self.analysis_tv.item(sel[0])
        fname = item['values'][0]
        capdir = os.path.join(os.getcwd(), "captures")
        fpath = os.path.join(capdir, fname)
        rows = self.analysis_rows_cache.get(fpath, [])
        if not rows:
            return
        t_vals = [r[0] for r in rows]
        p_vals = [r[3] for r in rows]
        self.analysis_ax.clear()
        self.analysis_ax.plot(t_vals, p_vals, lw=1.0)
        self.analysis_ax.set_title(f"Power vs Time — {fname}")
        self.analysis_ax.set_xlabel("Time (s)")
        self.analysis_ax.set_ylabel("Power (W)")
        self.analysis_ax.grid(True, alpha=0.3)
        # Apply same Y-axis policy as capture tab
        if self.yauto_var.get():
            self.analysis_ax.set_ylim(auto=True)
        else:
            ymax = max(0.1, float(self.ymax_var.get()))
            self.analysis_ax.set_ylim(0, ymax)
        self.analysis_canvas.draw_idle()

    def _open_captures_folder(self):
        path = os.path.join(os.getcwd(), 'captures')
        try:
            os.makedirs(path, exist_ok=True)
            if os.name == 'nt':
                os.startfile(path)
            else:
                import subprocess
                subprocess.Popen(['xdg-open', path])
        except Exception:
            pass

    # -------- MQTT actions --------
    def _on_mtls_toggle(self):
        # If enabling mTLS, set default 8883; else 1883 (does not override user changes later)
        try:
            if self.mtls_var.get() and self.mqtt_port_var.get() == 1883:
                self.mqtt_port_var.set(8883)
            elif not self.mtls_var.get() and self.mqtt_port_var.get() == 8883:
                self.mqtt_port_var.set(1883)
        except Exception:
            pass

    def _browse_cert_dir(self):
        try:
            from tkinter import filedialog
        except Exception:
            messagebox.showerror("Error", "tkinter.filedialog not available")
            return
        d = filedialog.askdirectory(title="Select certificates directory")
        if d:
            self.mqtt_certdir_var.set(d)

    def _mqtt_connect(self):
        if not HAVE_MQTT:
            messagebox.showerror("MQTT", "paho-mqtt not installed")
            return
        if self.mqtt_client is not None:
            messagebox.showinfo("MQTT", "Already connected")
            return
        host = self.mqtt_host_var.get().strip()
        port = int(self.mqtt_port_var.get())
        try:
            import ssl
            import importlib
            mqtt = importlib.import_module('paho.mqtt.client')
            client = mqtt.Client()
            if self.mtls_var.get():
                cdir = self.mqtt_certdir_var.get().strip()
                ca = os.path.join(cdir, 'ca.crt')
                cert = os.path.join(cdir, 'client.crt')
                key = os.path.join(cdir, 'client.key')
                client.tls_set(ca_certs=ca if os.path.isfile(ca) else None,
                               certfile=cert if os.path.isfile(cert) else None,
                               keyfile=key if os.path.isfile(key) else None,
                               tls_version=ssl.PROTOCOL_TLS)
            client.on_message = self._on_mqtt_message
            client.connect(host, port, keepalive=60)
            client.loop_start()
            # Subscribe to configured topics
            topics = [self.topic1_var.get().strip(), self.topic2_var.get().strip(), self.topic3_var.get().strip()]
            for t in topics:
                if t:
                    client.subscribe(t)
            self.mqtt_client = client
            messagebox.showinfo("MQTT", f"Connected to {host}:{port}")
        except Exception as e:
            messagebox.showerror("MQTT", f"Connect failed: {e}")

    def _mqtt_disconnect(self):
        if self.mqtt_client is None:
            return
        try:
            self.mqtt_client.loop_stop()
            self.mqtt_client.disconnect()
        except Exception:
            pass
        self.mqtt_client = None
        messagebox.showinfo("MQTT", "Disconnected")

    def _on_mqtt_message(self, client, userdata, msg):
        text = msg.payload.decode('utf-8', errors='ignore')
        t1 = self.topic1_var.get().strip()
        t2 = self.topic2_var.get().strip()
        t3 = self.topic3_var.get().strip()
        def append(widget, line):
            self._after_ui(lambda w=widget, l=line: (w.insert(tk.END, l + "\n"), w.see(tk.END)))
        if msg.topic == t1:
            append(self.topic1_text, text)
        elif msg.topic == t2:
            append(self.topic2_text, text)
        elif msg.topic == t3:
            append(self.topic3_text, text)
        else:
            # Unconfigured topic; ignore or could add a general log
            pass

    def _mqtt_publish(self):
        if self.mqtt_client is None:
            messagebox.showerror("MQTT", "Not connected")
            return
        topic = self.publish_topic_var.get().strip()
        if not topic:
            messagebox.showerror("MQTT", "Topic is empty")
            return
        payload = self.publish_entry.get().encode('utf-8')
        try:
            self.mqtt_client.publish(topic, payload)
            self.publish_entry.delete(0, tk.END)
        except Exception as e:
            messagebox.showerror("MQTT", f"Publish failed: {e}")


if __name__ == "__main__":
    app = CaptureApp()
    app.mainloop()
