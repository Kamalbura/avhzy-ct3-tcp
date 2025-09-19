import os
import re
import csv
import time
import socket
import queue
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

        # TCP Proxy tab
        self.proxy_tab = ttk.Frame(self.nb)
        self.nb.add(self.proxy_tab, text="TCP Proxy")
        self._build_proxy_tab(self.proxy_tab)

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

        # Buttons
        btns = ttk.Frame(frm)
        btns.pack(fill=tk.X, pady=(8, 4))
        self.start_btn = ttk.Button(btns, text="Start 30s Capture", command=self.on_start)
        self.start_btn.pack(side=tk.LEFT)
        ttk.Button(btns, text="Load CSV…", command=self.on_load_csv).pack(side=tk.LEFT, padx=8)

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

    # -------- Proxy Tab --------
    def _build_proxy_tab(self, parent):
        # Defaults per spec
        self.proxy_server_ip_var = tk.StringVar(value="127.0.0.1")
        self.proxy_server_port_var = tk.IntVar(value=1001)
        self.proxy_local_bind_var = tk.StringVar(value="0.0.0.0")
        self.proxy_local_port_var = tk.IntVar(value=3454)
        self.proxy_reconnect_delay_var = tk.DoubleVar(value=2.0)
        self.proxy_enabled_var = tk.BooleanVar(value=True)  # default ON

        # Internal proxy state
        self._proxy_stop_event = None
        self._proxy_threads = []
        self._proxy_forward_queue = queue.Queue(maxsize=1000)
        self._proxy_clients = set()
        self._proxy_clients_lock = threading.Lock()
        self._proxy_server_sock = None
        self._proxy_bytes_forwarded = 0
        self._proxy_last_status = 0

        outer = ttk.Frame(parent, padding=10)
        outer.pack(fill=tk.BOTH, expand=True)

        # Config rows
        cfg = ttk.LabelFrame(outer, text="Proxy Configuration")
        cfg.pack(fill=tk.X)
        grid = ttk.Frame(cfg)
        grid.pack(fill=tk.X, padx=8, pady=6)

        # Upstream
        ttk.Label(grid, text="Upstream IP:").grid(row=0, column=0, sticky=tk.W)
        self.proxy_up_ip_entry = ttk.Entry(grid, textvariable=self.proxy_server_ip_var, width=18)
        self.proxy_up_ip_entry.grid(row=0, column=1, sticky=tk.W)
        ttk.Label(grid, text="Port:").grid(row=0, column=2, sticky=tk.W, padx=(12, 4))
        self.proxy_up_port_entry = ttk.Entry(grid, textvariable=self.proxy_server_port_var, width=8)
        self.proxy_up_port_entry.grid(row=0, column=3, sticky=tk.W)

        # Local bind
        ttk.Label(grid, text="Local Bind:").grid(row=1, column=0, sticky=tk.W, pady=(6, 0))
        self.proxy_loc_bind_entry = ttk.Entry(grid, textvariable=self.proxy_local_bind_var, width=18)
        self.proxy_loc_bind_entry.grid(row=1, column=1, sticky=tk.W, pady=(6, 0))
        ttk.Label(grid, text="Port:").grid(row=1, column=2, sticky=tk.W, padx=(12, 4), pady=(6, 0))
        self.proxy_loc_port_entry = ttk.Entry(grid, textvariable=self.proxy_local_port_var, width=8)
        self.proxy_loc_port_entry.grid(row=1, column=3, sticky=tk.W, pady=(6, 0))

        # Other
        ttk.Label(grid, text="Reconnect Delay (s):").grid(row=0, column=4, sticky=tk.W, padx=(18, 4))
        self.proxy_reconnect_entry = ttk.Entry(grid, textvariable=self.proxy_reconnect_delay_var, width=8)
        self.proxy_reconnect_entry.grid(row=0, column=5, sticky=tk.W)

        # Toggle and status
        controls = ttk.Frame(cfg)
        controls.pack(fill=tk.X, padx=8, pady=(0, 6))
        self.proxy_toggle_btn = ttk.Button(controls, text="Stop Proxy" if self.proxy_enabled_var.get() else "Start Proxy", command=self._proxy_toggle)
        self.proxy_toggle_btn.pack(side=tk.LEFT)
        self.proxy_status_var = tk.StringVar(value="Running" if self.proxy_enabled_var.get() else "Stopped")
        ttk.Label(controls, textvariable=self.proxy_status_var).pack(side=tk.LEFT, padx=12)

        # Preview panel (connects to local dest port)
        prev = ttk.LabelFrame(outer, text="Local Preview (verifies downstream streaming)")
        prev.pack(fill=tk.BOTH, expand=True, pady=(8, 0))
        pgrid = ttk.Frame(prev)
        pgrid.pack(fill=tk.X, padx=8, pady=6)
        ttk.Label(pgrid, text="Host:").grid(row=0, column=0, sticky=tk.W)
        self.proxy_preview_host_var = tk.StringVar(value="127.0.0.1")
        ttk.Entry(pgrid, textvariable=self.proxy_preview_host_var, width=18).grid(row=0, column=1, sticky=tk.W)
        ttk.Label(pgrid, text="Port:").grid(row=0, column=2, sticky=tk.W, padx=(12, 4))
        self.proxy_preview_port_entry = ttk.Entry(pgrid, width=8)
        self.proxy_preview_port_entry.grid(row=0, column=3, sticky=tk.W)
        # keep preview port synced to local port
        self.proxy_preview_port_entry.insert(0, str(self.proxy_local_port_var.get()))
        def _sync_prev_port(*_):
            try:
                self.proxy_preview_port_entry.delete(0, tk.END)
                self.proxy_preview_port_entry.insert(0, str(int(self.proxy_local_port_var.get())))
            except Exception:
                pass
        self.proxy_local_port_var.trace_add('write', lambda *a: _sync_prev_port())

        pbtns = ttk.Frame(prev)
        pbtns.pack(fill=tk.X, padx=8)
        ttk.Button(pbtns, text="Connect", command=self._proxy_preview_connect).pack(side=tk.LEFT)
        ttk.Button(pbtns, text="Disconnect", command=self._proxy_preview_disconnect).pack(side=tk.LEFT, padx=8)
        ttk.Button(pbtns, text="Clear", command=lambda: self.proxy_preview_text.delete('1.0', tk.END)).pack(side=tk.LEFT, padx=8)

        self.proxy_preview_text = tk.Text(prev, height=12)
        self.proxy_preview_text.pack(fill=tk.BOTH, expand=True, padx=8, pady=(6, 10))

        # Start immediately if enabled by default
        if self.proxy_enabled_var.get():
            self._proxy_start()

    def _proxy_toggle(self):
        if self._proxy_stop_event is None:
            # currently stopped; start
            self.proxy_enabled_var.set(True)
            self._proxy_start()
        else:
            # currently running; stop
            self.proxy_enabled_var.set(False)
            self._proxy_stop()
        self.proxy_toggle_btn.config(text="Stop Proxy" if self.proxy_enabled_var.get() else "Start Proxy")

    def _proxy_set_cfg_enabled(self, enabled: bool):
        state = (tk.NORMAL if enabled else tk.DISABLED)
        for w in [self.proxy_up_ip_entry, self.proxy_up_port_entry, self.proxy_loc_bind_entry, self.proxy_loc_port_entry, self.proxy_reconnect_entry]:
            try:
                w.config(state=state)
            except Exception:
                pass

    def _proxy_start(self):
        if self._proxy_stop_event is not None:
            return
        self._proxy_stop_event = threading.Event()
        self._proxy_forward_queue = queue.Queue(maxsize=1000)
        self._proxy_clients = set()
        self._proxy_bytes_forwarded = 0
        self._proxy_last_status = 0
        self.proxy_status_var.set("Running")
        self._proxy_set_cfg_enabled(False)

        # Build and start threads
        self._proxy_threads = [
            threading.Thread(target=self._proxy_upstream_reader, daemon=True),
            threading.Thread(target=self._proxy_downstream_acceptor, daemon=True),
            threading.Thread(target=self._proxy_forwarder, daemon=True),
        ]
        for t in self._proxy_threads:
            t.start()

    def _proxy_stop(self):
        if self._proxy_stop_event is None:
            return
        self._proxy_stop_event.set()
        # Close listening socket to break accept
        try:
            if self._proxy_server_sock:
                self._proxy_server_sock.close()
        except Exception:
            pass
        # Close clients
        self._proxy_shutdown_all_clients()
        self._proxy_stop_event = None
        self._proxy_threads = []
        self.proxy_status_var.set("Stopped")
        self._proxy_set_cfg_enabled(True)

    def _proxy_shutdown_all_clients(self):
        with self._proxy_clients_lock:
            for c in list(self._proxy_clients):
                try:
                    c.close()
                except Exception:
                    pass
            self._proxy_clients.clear()

    def _proxy_upstream_reader(self):
        stop_event = self._proxy_stop_event
        while stop_event and not stop_event.is_set():
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(5.0)
                host = self.proxy_server_ip_var.get().strip()
                port = int(self.proxy_server_port_var.get())
                s.connect((host, port))
                s.settimeout(None)
                try:
                    while not stop_event.is_set():
                        data = s.recv(4096)
                        if not data:
                            break
                        try:
                            self._proxy_forward_queue.put_nowait(data)
                        except queue.Full:
                            # drop to avoid memory blowup
                            pass
                finally:
                    try:
                        s.close()
                    except Exception:
                        pass
            except Exception:
                # silently wait and retry
                time.sleep(float(self.proxy_reconnect_delay_var.get() or 2.0))

    def _proxy_downstream_acceptor(self):
        stop_event = self._proxy_stop_event
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._proxy_server_sock = server
        try:
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            bind_addr = self.proxy_local_bind_var.get().strip()
            bind_port = int(self.proxy_local_port_var.get())
            server.bind((bind_addr, bind_port))
            server.listen(5)
            server.settimeout(1.0)
            while stop_event and not stop_event.is_set():
                try:
                    conn, _addr = server.accept()
                except socket.timeout:
                    continue
                with self._proxy_clients_lock:
                    self._proxy_clients.add(conn)
        finally:
            try:
                server.close()
            except Exception:
                pass
            self._proxy_server_sock = None

    def _proxy_forwarder(self):
        stop_event = self._proxy_stop_event
        while stop_event and not stop_event.is_set():
            try:
                data = self._proxy_forward_queue.get(timeout=1.0)
            except queue.Empty:
                # update status periodically
                self._proxy_maybe_update_status()
                continue
            removed = []
            with self._proxy_clients_lock:
                for c in list(self._proxy_clients):
                    try:
                        c.sendall(data)
                    except Exception:
                        removed.append(c)
                for c in removed:
                    try:
                        self._proxy_clients.remove(c)
                    except KeyError:
                        pass
                    try:
                        c.close()
                    except Exception:
                        pass
            self._proxy_bytes_forwarded += len(data)
            self._proxy_maybe_update_status()

    def _proxy_maybe_update_status(self):
        now = time.time()
        if now - self._proxy_last_status < 0.5:
            return
        self._proxy_last_status = now
        with self._proxy_clients_lock:
            n = len(self._proxy_clients)
        bytes_kb = self._proxy_bytes_forwarded / 1024.0
        self._after_ui(lambda n=n, kb=bytes_kb: self.proxy_status_var.set(f"Running — clients: {n}, forwarded: {kb:.1f} KiB"))

    # Preview client
    def _proxy_preview_connect(self):
        if getattr(self, '_proxy_preview_sock', None):
            return
        host = self.proxy_preview_host_var.get().strip()
        try:
            port = int(self.proxy_preview_port_entry.get())
        except Exception:
            messagebox.showerror("Preview", "Invalid port")
            return
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(3.0)
            s.connect((host, port))
            s.settimeout(1.0)
            self._proxy_preview_sock = s
            self._proxy_preview_thread = threading.Thread(target=self._proxy_preview_loop, daemon=True)
            self._proxy_preview_thread.start()
        except Exception as e:
            messagebox.showerror("Preview", f"Connect failed: {e}")

    def _proxy_preview_disconnect(self):
        if getattr(self, '_proxy_preview_sock', None):
            try:
                self._proxy_preview_sock.close()
            except Exception:
                pass
            self._proxy_preview_sock = None

    def _proxy_preview_loop(self):
        s = self._proxy_preview_sock
        buf_count = 0
        while s is self._proxy_preview_sock:
            try:
                data = s.recv(4096)
                if not data:
                    break
                txt = data.decode('utf-8', errors='ignore')
                self._after_ui(lambda t=txt: (self.proxy_preview_text.insert(tk.END, t), self.proxy_preview_text.see(tk.END)))
                buf_count += len(data)
                # throttle text updates a bit
                if buf_count > 65536:
                    time.sleep(0.05)
                    buf_count = 0
            except socket.timeout:
                continue
            except Exception:
                break
        self._after_ui(lambda: self.proxy_preview_text.insert(tk.END, "\n[Preview disconnected]\n"))
        self._after_ui(lambda: self.proxy_preview_text.see(tk.END))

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
