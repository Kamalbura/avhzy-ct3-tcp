import os
import re
import csv
import time
import socket
import threading
import subprocess
import sys
import queue
import logging
import importlib
import importlib.util
from datetime import datetime
from collections import deque

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler("ct3_capture.log"),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger("CT3Capture")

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

# Constants
DEFAULT_SOCKET_TIMEOUT = 1.0
PROXY_QUEUE_SIZE = 10000  # Increased from 1000
MAX_BUFFER_SIZE = 1024 * 1024  # 1MB max buffer size
DATA_BATCH_SIZE = 8192  # Socket receive buffer size
UI_UPDATE_INTERVAL = 0.1  # Seconds between UI updates


class CircularBuffer:
    """Thread-safe circular buffer for live data viewing"""
    def __init__(self, max_size=1000):
        self.buffer = deque(maxlen=max_size)
        self.lock = threading.Lock()
    
    def add(self, item):
        with self.lock:
            self.buffer.append(item)
    
    def get_all(self):
        with self.lock:
            return list(self.buffer)
    
    def clear(self):
        with self.lock:
            self.buffer.clear()


# Import the new buffer handling module
try:
    from buffer_handler import PatternBuffer, CircularDataBuffer
    HAVE_BUFFER_HANDLER = True
except ImportError:
    HAVE_BUFFER_HANDLER = False
    logger.warning("buffer_handler module not available, using fallback buffer handling")


class CaptureApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("CT-3 30s Capture")
        self.geometry("1100x760")
        self.resizable(True, True)

        # Create circular buffer for live data
        self.live_data_buffer = CircularBuffer(max_size=5000)
        
        # Resource monitoring
        self.resource_monitor = {
            "active_connections": 0,
            "active_threads": 0,
            "memory_usage": 0,
            "dropped_packets": 0,
            "last_update": time.time()
        }
        self.resource_lock = threading.Lock()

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

        # Proxy + Algorithm state (for new tab)
        self.proxy_server_ip_var = tk.StringVar(value="127.0.0.1")
        self.proxy_server_port_var = tk.IntVar(value=1001)
        self.proxy_local_bind_var = tk.StringVar(value="0.0.0.0")
        self.proxy_local_port_var = tk.IntVar(value=3454)
        self.proxy_reconnect_delay_var = tk.DoubleVar(value=2.0)
        self.proxy_enabled_var = tk.BooleanVar(value=True)  # default ON
        self.proxy_status_var = tk.StringVar(value="Stopped")
        self._proxy_stop_event = None
        self._proxy_threads = []
        self._proxy_forward_queue = queue.Queue(maxsize=PROXY_QUEUE_SIZE)  # Increased queue size
        self._proxy_clients = set()
        self._proxy_clients_lock = threading.Lock()
        self._proxy_bytes_forwarded = 0
        self._proxy_dropped_packets = 0
        self._proxy_server_sock = None
        self._proxy_last_status = 0
        self._viewer_thread = None
        self._viewer_stop_event = None
        self._proxy_buffer_warning = False

        # Algorithm processes
        self._alg_process = None
        self._alg_reader_thread = None
        self._alg_selected = None  # filename or None for No Algo

        # Load persisted settings before building UI
        try:
            self._load_settings()
        except Exception:
            pass

        # Build UI last so all state exists
        self._build_ui()
        self.capturing = False
        self.capture_thread = None
        
        # Start resource monitoring
        self.resource_update_thread = threading.Thread(target=self._monitor_resources, daemon=True)
        self.resource_update_thread.start()

        # Handle app close
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        # Create efficient buffers
        if HAVE_BUFFER_HANDLER:
            self.pattern_buffer = PatternBuffer(PATTERN, max_size=MAX_BUFFER_SIZE, overlap=100)
            self.data_buffer = CircularDataBuffer(max_points=10000)
        else:
            self.pattern_buffer = None
            self.data_buffer = None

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

        # Proxy tab
        self.proxy_tab = ttk.Frame(self.nb)
        self.nb.add(self.proxy_tab, text="Proxy")
        self._build_proxy_tab(self.proxy_tab)

        # Analysis tab
        self.analysis_tab = ttk.Frame(self.nb)
        self.nb.add(self.analysis_tab, text="Analysis")
        self._build_analysis_tab(self.analysis_tab)

        # MQTT Tester tab
        self.mqtt_tab = ttk.Frame(self.nb)
        self.nb.add(self.mqtt_tab, text="MQTT Tester")
        self._build_mqtt_tab(self.mqtt_tab)

        # Algorithms tab
        self.alg_tab = ttk.Frame(self.nb)
        self.nb.add(self.alg_tab, text="Algorithms")
        self._build_algorithms_tab(self.alg_tab)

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

    def on_start(self):
        """Start capture in a background thread using current UI settings."""
        if self.capturing:
            return
        host = self.host_var.get().strip()
        try:
            port = int(self.port_var.get())
        except Exception:
            messagebox.showerror("Capture", "Invalid port")
            return
        name = self.name_var.get().strip() or "capture"
        try:
            duration = max(1, int(self.duration_var.get()))
        except Exception:
            messagebox.showerror("Capture", "Invalid duration")
            return
        self.capturing = True
        self.start_btn.config(state=tk.DISABLED)
        t = threading.Thread(target=self._run_capture, args=(host, port, name, duration), daemon=True)
        self.capture_thread = t
        t.start()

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

    def _build_algorithms_tab(self, parent):
        outer = ttk.Frame(parent, padding=10)
        outer.pack(fill=tk.BOTH, expand=True)

        # Layout: Left 30% (algorithms), Right 70% (output + plot)
        columns = ttk.Frame(outer)
        columns.pack(fill=tk.BOTH, expand=True)
        columns.columnconfigure(0, weight=3)  # left
        columns.columnconfigure(1, weight=7)  # right

        # Left panel
        left = ttk.Frame(columns)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))

        # Algorithm buttons
        alg_frame = ttk.LabelFrame(left, text="Algorithms")
        alg_frame.pack(fill=tk.BOTH, expand=False)
        # Discover algorithms (exclude ip_config.py)
        algs = []
        try:
            for fn in sorted(os.listdir(os.getcwd())):
                if not fn.lower().endswith('.py'):
                    continue
                if fn == 'ip_config.py':
                    continue
                if fn.startswith('gcs_'):
                    algs.append(fn)
        except Exception:
            pass

        btns = ttk.Frame(alg_frame)
        btns.pack(fill=tk.X, padx=8, pady=6)
        ttk.Button(btns, text="No Algo", command=lambda: self._alg_select(None)).pack(side=tk.LEFT, padx=(0, 8))
        # Put remaining as a vertical list below
        vlist = ttk.Frame(alg_frame)
        vlist.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))
        for fn in algs:
            ttk.Button(vlist, text=fn, command=lambda f=fn: self._alg_select(f)).pack(fill=tk.X, pady=2)

        # Right panel: top (algorithm output), bottom (live plot from local proxy)
        right = ttk.Frame(columns)
        right.grid(row=0, column=1, sticky="nsew")
        right.rowconfigure(0, weight=1)
        right.rowconfigure(1, weight=1)

        out_box = ttk.LabelFrame(right, text="Algorithm Output")
        out_box.grid(row=0, column=0, sticky="nsew")
        self.alg_output_text = tk.Text(out_box, height=14)
        self.alg_output_text.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)
        self.alg_output_text.insert("1.0", "No algorithm selected.\n")

        plot_box = ttk.LabelFrame(right, text="Live Power (from localhost:3454)")
        plot_box.grid(row=1, column=0, sticky="nsew")
        if HAVE_MPL:
            self.alg_fig = Figure(figsize=(6, 3), dpi=100)
            self.alg_ax = self.alg_fig.add_subplot(111)
            self.alg_ax.set_title("Power (V×I) vs Time — Proxy Stream")
            self.alg_ax.set_xlabel("Time (s)")
            self.alg_ax.set_ylabel("Power (W)")
            self.alg_canvas = FigureCanvasTkAgg(self.alg_fig, master=plot_box)
            self.alg_canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
        else:
            ttk.Label(plot_box, text="matplotlib not installed — no live plot.").pack(pady=8)

        # Start viewer to plot from local port
        self._start_viewer()

    # -------- Proxy Tab --------
    def _build_proxy_tab(self, parent):
        # Use state created in __init__
        # Ensure forward queue has reasonable bound
        try:
            # Replace with bounded queue if unbounded
            if getattr(self._proxy_forward_queue, 'maxsize', 0) == 0:
                self._proxy_forward_queue = queue.Queue(maxsize=PROXY_QUEUE_SIZE)
        except Exception:
            self._proxy_forward_queue = queue.Queue(maxsize=PROXY_QUEUE_SIZE)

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

        # Queue settings (new)
        ttk.Label(grid, text="Queue Size:").grid(row=1, column=4, sticky=tk.W, padx=(18, 4), pady=(6, 0))
        self.proxy_queue_size_var = tk.IntVar(value=PROXY_QUEUE_SIZE)
        ttk.Entry(grid, textvariable=self.proxy_queue_size_var, width=8).grid(row=1, column=5, sticky=tk.W, pady=(6, 0))

        # Toggle and status
        controls = ttk.Frame(cfg)
        controls.pack(fill=tk.X, padx=8, pady=(0, 6))
        self.proxy_toggle_btn = ttk.Button(controls, text="Stop Proxy" if self.proxy_enabled_var.get() else "Start Proxy", command=self._proxy_toggle)
        self.proxy_toggle_btn.pack(side=tk.LEFT)
        # initialize status label text
        self.proxy_status_var.set("Running" if self.proxy_enabled_var.get() else "Stopped")
        ttk.Label(controls, textvariable=self.proxy_status_var).pack(side=tk.LEFT, padx=12)
        
        # Resource monitoring section (new)
        resources = ttk.LabelFrame(outer, text="Resource Monitoring")
        resources.pack(fill=tk.X, pady=(8, 0))
        self.resource_var = tk.StringVar(value="No data")
        ttk.Label(resources, textvariable=self.resource_var).pack(anchor=tk.W, padx=8, pady=6)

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
        try:
            new_queue_size = max(100, int(self.proxy_queue_size_var.get()))
            self._proxy_forward_queue = queue.Queue(maxsize=new_queue_size)
            logger.info(f"Proxy started with queue size: {new_queue_size}")
        except Exception:
            self._proxy_forward_queue = queue.Queue(maxsize=PROXY_QUEUE_SIZE)
            logger.info(f"Proxy started with default queue size: {PROXY_QUEUE_SIZE}")
            
        self._proxy_clients = set()
        self._proxy_bytes_forwarded = 0
        self._proxy_dropped_packets = 0
        self._proxy_last_status = 0
        self._proxy_buffer_warning = False
        self.proxy_status_var.set("Running")
        self._proxy_set_cfg_enabled(False)

        # Build and start threads
        self._proxy_threads = [
            threading.Thread(target=self._proxy_upstream_reader, daemon=True, name="ProxyUpstreamReader"),
            threading.Thread(target=self._proxy_downstream_acceptor, daemon=True, name="ProxyDownstreamAcceptor"),
            threading.Thread(target=self._proxy_forwarder, daemon=True, name="ProxyForwarder"),
        ]
        with self.resource_lock:
            self.resource_monitor["active_threads"] += len(self._proxy_threads)
            
        for t in self._proxy_threads:
            t.start()

    def _proxy_stop(self):
        if self._proxy_stop_event is None:
            return
        logger.info("Stopping proxy server...")
        self._proxy_stop_event.set()
        # Close listening socket to break accept
        try:
            if self._proxy_server_sock:
                self._proxy_server_sock.close()
        except Exception as e:
            logger.warning(f"Error closing proxy server socket: {e}")
            
        # Close clients
        self._proxy_shutdown_all_clients()
        
        # Wait for threads to terminate
        for t in self._proxy_threads:
            try:
                t.join(timeout=2.0)
                logger.debug(f"Thread {t.name} joined")
            except Exception as e:
                logger.warning(f"Error joining thread {t.name}: {e}")
                
        with self.resource_lock:
            self.resource_monitor["active_threads"] -= len(self._proxy_threads)
            
        self._proxy_stop_event = None
        self._proxy_threads = []
        self.proxy_status_var.set("Stopped")
        self._proxy_set_cfg_enabled(True)
        logger.info("Proxy server stopped")

    def _proxy_shutdown_all_clients(self):
        """Close and remove all downstream client sockets safely."""
        removed = []
        with self._proxy_clients_lock:
            for c in list(self._proxy_clients):
                try:
                    c.shutdown(socket.SHUT_RDWR)
                except Exception:
                    pass
                try:
                    c.close()
                except Exception:
                    pass
                removed.append(c)
            for c in removed:
                try:
                    self._proxy_clients.remove(c)
                except KeyError:
                    pass
        if removed:
            with self.resource_lock:
                try:
                    self.resource_monitor["active_connections"] -= len(removed)
                except Exception:
                    pass

    def _proxy_upstream_reader(self):
        """
        Reads data from upstream server with improved error handling and flow control
        """
        stop_event = self._proxy_stop_event
        retry_count = 0
        buf = ""
        
        while stop_event and not stop_event.is_set():
            s = None
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(DEFAULT_SOCKET_TIMEOUT * 2)  # Longer timeout for initial connection
                host = self.proxy_server_ip_var.get().strip()
                port = int(self.proxy_server_port_var.get())
                
                logger.info(f"Connecting to upstream server {host}:{port}")
                s.connect((host, port))
                s.settimeout(DEFAULT_SOCKET_TIMEOUT)  # Use consistent timeout
                
                with self.resource_lock:
                    self.resource_monitor["active_connections"] += 1
                    
                retry_count = 0  # Reset retry counter on successful connection
                logger.info(f"Connected to upstream server {host}:{port}")
                
                try:
                    while not stop_event.is_set():
                        try:
                            data = s.recv(DATA_BATCH_SIZE)
                            if not data:
                                logger.info("Upstream connection closed by server")
                                break
                                
                            # Try to add to queue with back-pressure mechanism
                            queue_full = False
                            try:
                                # Use a small timeout to implement back-pressure
                                self._proxy_forward_queue.put(data, timeout=0.1)
                            except queue.Full:
                                queue_full = True
                                with self.resource_lock:
                                    self.resource_monitor["dropped_packets"] += 1
                                    self._proxy_dropped_packets += 1
                                
                                # Log dropped packets, but not too frequently
                                if not self._proxy_buffer_warning:
                                    logger.warning(f"Proxy queue full, dropping packet ({len(data)} bytes)")
                                    self._proxy_buffer_warning = True
                                    
                            # Reset warning flag once queue has space
                            if not queue_full and self._proxy_buffer_warning:
                                self._proxy_buffer_warning = False
                                
                        except socket.timeout:
                            # Just a timeout, keep trying
                            continue
                        except socket.error as e:
                            logger.error(f"Socket error in upstream reader: {e}")
                            break
                finally:
                    try:
                        s.close()
                        with self.resource_lock:
                            self.resource_monitor["active_connections"] -= 1
                    except Exception:
                        pass
            except ConnectionRefusedError:
                logger.warning(f"Connection refused to {host}:{port}, retrying...")
                retry_count += 1
            except Exception as e:
                logger.error(f"Error in upstream reader: {e}")
                retry_count += 1
                
            # Exponential backoff for reconnection
            delay = min(30.0, float(self.proxy_reconnect_delay_var.get() or 2.0) * (1.2 ** min(retry_count, 10)))
            logger.info(f"Reconnecting to upstream in {delay:.1f} seconds (attempt {retry_count+1})")
            
            # Check if we should stop before sleeping
            if stop_event.is_set():
                break
                
            # Wait with periodic checks for stop event
            wait_start = time.time()
            while time.time() - wait_start < delay:
                if stop_event.is_set():
                    break
                time.sleep(0.1)

    def _proxy_forwarder(self):
        """
        Forwards data from queue to clients with improved monitoring
        """
        stop_event = self._proxy_stop_event
        batch_mode = False
        batch_data = []
        
        while stop_event and not stop_event.is_set():
            try:
                # Use timeout to regularly update status and check stop event
                data = self._proxy_forward_queue.get(timeout=0.5)
                
                # Process data
                with self._proxy_clients_lock:
                    client_count = len(self._proxy_clients)
                    
                    # If we have multiple clients, collect data in batch mode
                    # to reduce lock contention
                    if client_count > 1 and not batch_mode:
                        batch_mode = True
                        batch_data = [data]
                        continue
                    
                    # If in batch mode, add to batch
                    if batch_mode:
                        batch_data.append(data)
                        # Process if batch gets large or queue is mostly empty
                        if len(batch_data) >= 10 or self._proxy_forward_queue.qsize() < 2:
                            combined_data = b''.join(batch_data)
                            self._send_to_clients(combined_data, len(combined_data))
                            batch_data = []
                            batch_mode = False
                    else:
                        # Normal mode - send directly
                        self._send_to_clients(data, len(data))
                        
            except queue.Empty:
                # If in batch mode, send remaining data
                if batch_mode and batch_data:
                    combined_data = b''.join(batch_data)
                    self._send_to_clients(combined_data, len(combined_data))
                    batch_data = []
                    batch_mode = False
                
                # Update status periodically
                self._proxy_maybe_update_status()
                continue
                
            except Exception as e:
                logger.error(f"Error in proxy forwarder: {e}")
                # Short sleep to avoid busy-waiting in case of persistent errors
                time.sleep(0.1)

    def _send_to_clients(self, data, data_len):
        """Helper to send data to all clients with proper error handling"""
        removed = []
        with self._proxy_clients_lock:
            for c in list(self._proxy_clients):
                try:
                    c.sendall(data)
                except Exception as e:
                    logger.debug(f"Error sending to client: {e}")
                    removed.append(c)
                    
            # Remove failed clients
            for c in removed:
                try:
                    self._proxy_clients.remove(c)
                    with self.resource_lock:
                        self.resource_monitor["active_connections"] -= 1
                except KeyError:
                    pass
                try:
                    c.close()
                except Exception:
                    pass
                    
            # Update stats
            self._proxy_bytes_forwarded += data_len
            # Add to circular buffer for live viewing
            self.live_data_buffer.add(data)

    def _proxy_downstream_acceptor(self):
        """Accept downstream client connections with improved error handling"""
        stop_event = self._proxy_stop_event
        server = None
        
        try:
            server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            
            bind_addr = self.proxy_local_bind_var.get().strip()
            bind_port = int(self.proxy_local_port_var.get())
            
            logger.info(f"Starting proxy server on {bind_addr}:{bind_port}")
            server.bind((bind_addr, bind_port))
            server.listen(5)
            server.settimeout(DEFAULT_SOCKET_TIMEOUT)
            
            self._proxy_server_sock = server
            
            while stop_event and not stop_event.is_set():
                try:
                    conn, addr = server.accept()
                    logger.info(f"New client connection from {addr[0]}:{addr[1]}")
                    
                    # Configure client socket
                    conn.settimeout(DEFAULT_SOCKET_TIMEOUT)
                    
                    # Add to clients list
                    with self._proxy_clients_lock:
                        self._proxy_clients.add(conn)
                    
                    with self.resource_lock:
                        self.resource_monitor["active_connections"] += 1
                        
                except socket.timeout:
                    continue
                except Exception as e:
                    if not stop_event.is_set():
                        logger.error(f"Error accepting client connection: {e}")
                    # Short sleep to avoid busy-waiting in case of persistent errors
                    time.sleep(0.1)
                    
        except Exception as e:
            logger.error(f"Error in proxy server: {e}")
        finally:
            self._proxy_server_sock = None
            try:
                if server:
                    server.close()
                    logger.info("Proxy server socket closed")
            except Exception as e:
                logger.error(f"Error closing server socket: {e}")

    def _proxy_maybe_update_status(self):
        """Update proxy status with more detailed information"""
        now = time.time()
        if now - self._proxy_last_status < 0.5:
            return
            
        self._proxy_last_status = now
        
        with self._proxy_clients_lock:
            client_count = len(self._proxy_clients)
            
        queue_size = self._proxy_forward_queue.qsize()
        queue_percent = (queue_size / self._proxy_forward_queue.maxsize) * 100
        bytes_kb = self._proxy_bytes_forwarded / 1024.0
        
        status = (
            f"Running — clients: {client_count}, "
            f"forwarded: {bytes_kb:.1f} KiB, "
            f"queue: {queue_size}/{self._proxy_forward_queue.maxsize} "
            f"({queue_percent:.1f}%)"
        )
        
        if self._proxy_dropped_packets > 0:
            status += f", dropped: {self._proxy_dropped_packets} packets"
            
        self._after_ui(lambda s=status: self.proxy_status_var.set(s))

    def _monitor_resources(self):
        """Monitor system resources and update UI periodically"""
        try:
            import psutil
            have_psutil = True
        except ImportError:
            have_psutil = False
            logger.warning("psutil not available, resource monitoring will be limited")
            
        while True:
            try:
                # Get basic stats from our tracking
                with self.resource_lock:
                    connections = self.resource_monitor["active_connections"]
                    threads = self.resource_monitor["active_threads"]
                    dropped = self.resource_monitor["dropped_packets"]
                    
                # Get memory usage
                if have_psutil:
                    process = psutil.Process()
                    memory_mb = process.memory_info().rss / (1024 * 1024)
                    cpu_percent = process.cpu_percent()
                    
                    resource_text = (
                        f"Memory: {memory_mb:.1f} MB, CPU: {cpu_percent:.1f}%, "
                        f"Connections: {connections}, Active threads: {threads}"
                    )
                    
                    if dropped > 0:
                        resource_text += f", Dropped packets: {dropped}"
                else:
                    resource_text = f"Connections: {connections}, Active threads: {threads}"
                    if dropped > 0:
                        resource_text += f", Dropped packets: {dropped}"
                        
                self._after_ui(lambda text=resource_text: self.resource_var.set(text))
                
            except Exception as e:
                logger.error(f"Error in resource monitor: {e}")
                
            # Sleep with check for application exit
            try:
                time.sleep(2.0)
            except Exception:
                break

    def _run_capture(self, host: str, port: int, name: str, duration: int):
        """Improved capture function with better error handling and memory management"""
        logger.info(f"Starting capture: {host}:{port}, name={name}, duration={duration}s")
        
        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(DEFAULT_SOCKET_TIMEOUT * 2)  # Longer timeout for initial connection
            
            self._after_ui(lambda: self.live_var.set(f"Connecting to {host}:{port}…"))
            sock.connect((host, port))
            sock.settimeout(DEFAULT_SOCKET_TIMEOUT)  # Use consistent timeout
            
            self._after_ui(lambda: self.live_var.set("Connected — capturing…"))
            logger.info(f"Connected to {host}:{port}")

            # Prepare capture folder and file
            os.makedirs("captures", exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            csv_path = os.path.join("captures", f"{name}_{timestamp}.csv")

            # Integration state
            buf = ""
            rows = []  # Store in chunks to manage memory better
            chunk_size = 1000  # Maximum rows per chunk
            row_chunks = []
            current_chunk = []
            
            energy_Wh = 0.0
            last_t = None
            last_p_vi = None
            match_count = 0
            total_bytes = 0

            start_mono = time.monotonic()
            deadline = start_mono + duration
            last_ui_update = start_mono

            try:
                if HAVE_BUFFER_HANDLER and self.pattern_buffer:
                    self.pattern_buffer.clear()
                    self.data_buffer.clear()
                    
                    while time.monotonic() < deadline:
                        try:
                            chunk = sock.recv(DATA_BATCH_SIZE)
                            if not chunk:
                                break
                                
                            total_bytes += len(chunk)
                            
                            # Add to pattern buffer
                            text = chunk.decode("utf-8", errors="ignore")
                            self.pattern_buffer.add_data(text)
                            
                            # Extract matches
                            matches = self.pattern_buffer.extract_matches()
                            for m in matches:
                                match_count += 1
                                
                                V = float(m.group(1))
                                I = float(m.group(2))
                                P_reported = float(m.group(3))
                                t_rel = time.monotonic() - start_mono
                                P_vi = V * I
                                
                                # Add to data buffer
                                self.data_buffer.add_point(t_rel, (V, I, P_vi, P_reported))
                                
                                # Integrate energy using trapezoidal rule on P_vi
                                if last_t is not None:
                                    dt = t_rel - last_t
                                    if dt > 0:
                                        energy_Wh += (0.5 * (last_p_vi + P_vi) * dt) / 3600.0
                                last_t = t_rel
                                last_p_vi = P_vi

                                # Live update (less frequently)
                                now = time.monotonic()
                                if now - last_ui_update > UI_UPDATE_INTERVAL:
                                    self._after_ui(lambda v=V, i=I, p=P_vi, t=t_rel, n=match_count: self.live_var.set(
                                        f"t={t:.1f}s, V={v:.3f} V, I={i:.3f} A, P(V×I)={p:.3f} W, samples={n}"
                                    ))
                                    last_ui_update = now
                        
                        except socket.timeout:
                            # Update UI during timeouts
                            now = time.monotonic()
                            if now - last_ui_update > UI_UPDATE_INTERVAL:
                                elapsed = max(0.0, now - start_mono)
                                self._after_ui(lambda t=elapsed, n=match_count: 
                                    self.live_var.set(f"Capturing: {t:.1f}s elapsed, {n} samples collected"))
                                last_ui_update = now
                            continue
                        except socket.error as e:
                            logger.error(f"Socket error during capture: {e}")
                            break

                    # Get data from buffer for further processing
                    times, values = self.data_buffer.get_data()
                    rows = [(times[i], values[i][0], values[i][1], values[i][2], values[i][3]) 
                           for i in range(len(times))]
    
                else:
                    while time.monotonic() < deadline:
                        try:
                            chunk = sock.recv(DATA_BATCH_SIZE)
                            if not chunk:
                                break
                                
                            total_bytes += len(chunk)
                            
                            # Check buffer size limit
                            if len(buf) > MAX_BUFFER_SIZE:
                                logger.warning(f"Buffer exceeded maximum size ({len(buf)} bytes), truncating")
                                # Keep the last half in case we're in the middle of a pattern
                                buf = buf[len(buf)//2:]
                                
                            # Decode with error handling
                            try:
                                text = chunk.decode("utf-8", errors="ignore")
                                buf += text
                            except Exception as e:
                                logger.error(f"Error decoding chunk: {e}")
                                continue
                                
                        except socket.timeout:
                            # Update UI during timeouts
                            now = time.monotonic()
                            if now - last_ui_update > UI_UPDATE_INTERVAL:
                                elapsed = max(0.0, now - start_mono)
                                self._after_ui(lambda t=elapsed, n=match_count: 
                                    self.live_var.set(f"Capturing: {t:.1f}s elapsed, {n} samples collected"))
                                last_ui_update = now
                            continue
                        except socket.error as e:
                            logger.error(f"Socket error during capture: {e}")
                            break

                        # Extract all complete records from buffer via regex
                        for m in list(PATTERN.finditer(buf)):
                            match_count += 1
                            
                            try:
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

                                # Store in chunks to manage memory better
                                current_chunk.append((t_rel, V, I, P_vi, P_reported))
                                if len(current_chunk) >= chunk_size:
                                    row_chunks.append(current_chunk)
                                    current_chunk = []

                                # Live update (less frequently)
                                now = time.monotonic()
                                if now - last_ui_update > UI_UPDATE_INTERVAL:
                                    self._after_ui(lambda v=V, i=I, p=P_vi, t=t_rel, n=match_count: self.live_var.set(
                                        f"t={t:.1f}s, V={v:.3f} V, I={i:.3f} A, P(V×I)={p:.3f} W, samples={n}"
                                    ))
                                    last_ui_update = now
                            except Exception as e:
                                logger.error(f"Error processing match: {e}")

                    # Process buffer: more robust approach for partial matches
                    # Find the last complete match
                    last_match_end = 0
                    for m in PATTERN.finditer(buf):
                        last_match_end = m.end()
                        
                    # Keep a reasonable portion of the buffer to handle partial matches
                    if last_match_end > 0:
                        # Keep last 100 chars in case we're in the middle of a pattern
                        buffer_tail = min(100, len(buf) - last_match_end)
                        buf = buf[last_match_end:] if buffer_tail == 0 else buf[last_match_end - buffer_tail:]

                # Add any remaining rows to chunks
                if current_chunk:
                    row_chunks.append(current_chunk)
                    
                # Flatten chunks for final processing
                rows = [row for chunk in row_chunks for row in chunk]
                elapsed = max(0.0, time.monotonic() - start_mono)
                
                logger.info(f"Capture complete: {len(rows)} samples, {elapsed:.2f}s, {total_bytes} bytes received")
                
            finally:
                try:
                    if sock:
                        sock.close()
                except Exception:
                    pass

            # Compute metrics
            if elapsed <= 0 or len(rows) == 0:
                logger.warning("No samples captured")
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
                logger.info(f"Capture data saved to {csv_path}")
            except Exception as e:
                logger.error(f"Failed to write CSV: {e}")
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
                        f"Sample rate: {len(rows)/elapsed:.1f} samples/sec\n"
                        f"Total Energy (V×I): {energy_Wh*1000:.3f} mWh\n"
                        f"Average Power (Energy/Duration): {avg_power_W:.3f} W\n"
                    ),
                )

                if HAVE_MPL:
                    # For plotting, use downsampling if needed
                    max_plot_points = 5000
                    t_vals = [r[0] for r in rows]
                    p_vals = [r[3] for r in rows]  # P_vi
                    
                    # Downsample if too many points
                    if len(rows) > max_plot_points:
                        stride = len(rows) // max_plot_points
                        t_vals = t_vals[::stride]
                        p_vals = p_vals[::stride]
                        
                    self.ax.clear()
                    self.ax.plot(t_vals, p_vals, lw=1.0)
                    self.ax.set_title("Power (V×I) vs Time")
                    self.ax.set_xlabel("Time (s)")
                    self.ax.set_ylabel("Power (W)")
                    self.ax.grid(True, alpha=0.3)
                    self._apply_capture_ylim()
                    self.canvas.draw_idle()

            self._after_ui(finalize)
            
        except Exception as e:
            logger.error(f"Capture error: {e}", exc_info=True)
            self._after_ui(lambda: self._done_with_error(f"Capture error: {e}"))
        finally:
            try:
                if sock:
                    sock.close()
            except Exception:
                pass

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
        """Improved application cleanup"""
        logger.info("Application shutting down, cleaning up resources...")
        
        # Set flags to stop all threads
        self.capturing = False
        self.auto_running = False
        
        # Create a list of cleanup tasks
        cleanup_tasks = []
        
        # Stop algorithm process
        if self._alg_process is not None:
            cleanup_tasks.append(("Algorithm process", lambda: self._alg_stop()))
            
        # Stop proxy and viewer
        if self._viewer_stop_event is not None:
            cleanup_tasks.append(("Viewer", lambda: self._stop_viewer()))
            
        if self._proxy_stop_event is not None:
            cleanup_tasks.append(("Proxy", lambda: self._proxy_stop()))
            
        # Close sockets
        if self.tx_sock is not None:
            cleanup_tasks.append(("TX socket", lambda: self.tx_sock.close()))
            
        if self.rx_sock is not None:
            cleanup_tasks.append(("RX socket", lambda: self.rx_sock.close()))
        
        # Execute all cleanup tasks with proper error handling
        for name, task in cleanup_tasks:
            try:
                logger.debug(f"Cleaning up: {name}")
                task()
            except Exception as e:
                logger.error(f"Error cleaning up {name}: {e}")
                
        # Save settings on exit
        try:
            self._save_settings()
        except Exception:
            pass
        
        logger.info("Cleanup complete, exiting application")
        self.destroy()

    # -------- Algorithms + Proxy: Algorithm controls --------
    def _alg_select(self, filename: str | None):
        # Stop existing
        self._alg_stop()
        self._alg_selected = filename
        if not filename:
            self._after_ui(lambda: self.alg_output_text.insert(tk.END, "[No Algo selected]\n"))
            return
        path = os.path.join(os.getcwd(), filename)
        self._after_ui(lambda f=filename: self.alg_output_text.insert(tk.END, f"\n[Starting algorithm: {f}]\n"))
        try:
            self._alg_process = subprocess.Popen(
                [sys.executable, "-u", path],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                cwd=os.getcwd(),
                text=True,
                bufsize=1,
            )
            self._alg_reader_thread = threading.Thread(target=self._alg_reader_loop, daemon=True)
            self._alg_reader_thread.start()
        except Exception as e:
            self._after_ui(lambda: self.alg_output_text.insert(tk.END, f"Failed to start {filename}: {e}\n"))

    def _alg_reader_loop(self):
        p = self._alg_process
        if not p or not p.stdout:
            return
        try:
            for line in p.stdout:
                self._after_ui(lambda l=line.rstrip('\n'): (self.alg_output_text.insert(tk.END, l + "\n"), self.alg_output_text.see(tk.END)))
        except Exception:
            pass

    def _alg_stop(self):
        if self._alg_process is None:
            return
        try:
            self._alg_process.terminate()
            try:
                self._alg_process.wait(timeout=2.0)
            except Exception:
                self._alg_process.kill()
        except Exception:
            pass
        self._alg_process = None
        self._alg_reader_thread = None

    # -------- Algorithms + Proxy: Local viewer for live plot --------
    def _start_viewer(self):
        if not HAVE_MPL:
            return
        if self._viewer_thread is not None:
            return
        self._viewer_stop_event = threading.Event()
        self._viewer_thread = threading.Thread(target=self._viewer_loop, daemon=True)
        self._viewer_thread.start()

    def _stop_viewer(self):
        ev = self._viewer_stop_event
        if ev is None:
            return
        ev.set()
        self._viewer_stop_event = None
        self._viewer_thread = None

    def _viewer_loop(self):
        start_time = None
        buf = ""
        while self._viewer_stop_event and not self._viewer_stop_event.is_set():
            s = None
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(2.0)
                s.connect(("127.0.0.1", int(self.proxy_local_port_var.get())))
                s.settimeout(1.0)
                start_time = time.monotonic()
                while self._viewer_stop_event and not self._viewer_stop_event.is_set():
                    try:
                        chunk = s.recv(8192)
                        if not chunk:
                            break
                        buf += chunk.decode('utf-8', errors='ignore')
                        for m in list(PATTERN.finditer(buf)):
                            V = float(m.group(1)); I = float(m.group(2))
                            P_vi = V * I
                            t_rel = (time.monotonic() - start_time) if start_time else 0.0
                            # Update plot
                            def _upd(tr=t_rel, pv=P_vi):
                                if getattr(self, 'alg_ax', None) is None:
                                    return
                                line = getattr(self, '_alg_line', None)
                                if line is None:
                                    self._alg_t = [tr]
                                    self._alg_p = [pv]
                                    (self._alg_line,) = self.alg_ax.plot(self._alg_t, self._alg_p, lw=1.0)
                                else:
                                    self._alg_t.append(tr)
                                    self._alg_p.append(pv)
                                    self._alg_line.set_data(self._alg_t, self._alg_p)
                                self.alg_ax.set_title("Power (V×I) vs Time — Proxy Stream")
                                self.alg_ax.set_xlabel("Time (s)")
                                self.alg_ax.set_ylabel("Power (W)")
                                self.alg_ax.grid(True, alpha=0.3)
                                # Apply Y policy
                                if self.yauto_var.get():
                                    self.alg_ax.set_ylim(auto=True)
                                else:
                                    ymax = max(0.1, float(self.ymax_var.get()))
                                    self.alg_ax.set_ylim(0, ymax)
                                # X autoscale to data
                                self.alg_ax.set_xlim(left=0, right=max(1.0, tr))
                                self.alg_canvas.draw_idle()
                            self._after_ui(_upd)
                        # Trim processed part
                        last = None
                        for last in PATTERN.finditer(buf):
                            pass
                        if last is not None:
                            buf = buf[last.end():]
                    except socket.timeout:
                        continue
            except Exception:
                time.sleep(1.0)
            finally:
                try:
                    if s:
                        s.close()
                except Exception:
                    pass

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
    def _build_analysis_tab(self, parent):
        """Build the Analysis tab UI: table of captures on the left, plot on the right."""
        outer = ttk.Frame(parent, padding=10)
        outer.pack(fill=tk.BOTH, expand=True)

        outer.columnconfigure(0, weight=2)
        outer.columnconfigure(1, weight=3)
        outer.rowconfigure(1, weight=1)

        # Controls row
        ctrl = ttk.Frame(outer)
        ctrl.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        ttk.Button(ctrl, text="Refresh", command=self._analysis_refresh).pack(side=tk.LEFT)
        ttk.Button(ctrl, text="Open captures folder", command=self._open_captures_folder).pack(side=tk.LEFT, padx=8)
        ttk.Button(ctrl, text="Export plot (PNG)", command=lambda: self._analysis_export_plot()).pack(side=tk.LEFT, padx=8)
        ttk.Button(ctrl, text="Export metrics (JSON)", command=lambda: self._analysis_export_metrics()).pack(side=tk.LEFT, padx=8)

        # Table of captures
        left = ttk.Frame(outer)
        left.grid(row=1, column=0, sticky="nsew", padx=(0, 8))
        cols = ("file", "samples", "duration", "avg_W", "energy_mWh")
        self.analysis_tv = ttk.Treeview(left, columns=cols, show="headings", height=18)
        for c, txt, w in [
            ("file", "File", 260),
            ("samples", "Samples", 80),
            ("duration", "Duration (s)", 100),
            ("avg_W", "Avg (W)", 80),
            ("energy_mWh", "Energy (mWh)", 110),
        ]:
            self.analysis_tv.heading(c, text=txt)
            self.analysis_tv.column(c, width=w, anchor=tk.W)
        self.analysis_tv.pack(fill=tk.BOTH, expand=True)
        self.analysis_tv.bind("<<TreeviewSelect>>", lambda e: self._analysis_plot_selected())

        # Plot area
        right = ttk.LabelFrame(outer, text="Plot")
        right.grid(row=1, column=1, sticky="nsew")
        if HAVE_MPL:
            from matplotlib.figure import Figure  # local import to avoid hard dep if unavailable
            self.analysis_fig = Figure(figsize=(6, 3), dpi=100)
            self.analysis_ax = self.analysis_fig.add_subplot(111)
            self.analysis_ax.set_title("Power vs Time — Analysis")
            self.analysis_ax.set_xlabel("Time (s)")
            self.analysis_ax.set_ylabel("Power (W)")
            self.analysis_canvas = FigureCanvasTkAgg(self.analysis_fig, master=right)
            self.analysis_canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
        else:
            ttk.Label(right, text="matplotlib not installed — no plot.").pack(pady=8)

        # Cache for loaded rows (path -> rows)
        if not hasattr(self, 'analysis_rows_cache'):
            self.analysis_rows_cache = {}

        # Initial load
        self._analysis_refresh()

    def _analysis_refresh(self):
        """Scan the captures folder and populate the table with summary metrics."""
        # Clear table
        for i in getattr(self, 'analysis_tv', []).get_children() if hasattr(self, 'analysis_tv') else []:
            self.analysis_tv.delete(i)
        self.analysis_rows_cache = {}
        capdir = os.path.join(os.getcwd(), "captures")
        if not os.path.isdir(capdir):
            try:
                os.makedirs(capdir, exist_ok=True)
            except Exception:
                pass
            return

        # List CSV files and compute lightweight metrics
        for fname in sorted(os.listdir(capdir)):
            if not fname.lower().endswith('.csv'):
                continue
            fpath = os.path.join(capdir, fname)
            rows = self._analysis_load_rows_quick(fpath, max_lines=50000)
            if not rows:
                continue
            # Compute summary metrics
            try:
                metrics = self._compute_metrics_from_rows(rows)
            except Exception:
                continue
            self.analysis_rows_cache[fpath] = rows
            vals = (
                fname,
                metrics.get('samples', len(rows)),
                f"{metrics.get('duration', 0.0):.3f}",
                f"{metrics.get('avg_W', 0.0):.3f}",
                f"{metrics.get('energy_mWh', 0.0):.3f}",
            )
            self.analysis_tv.insert('', tk.END, values=vals)

    def _analysis_plot_selected(self):
        """Plot the selected capture in the Analysis tab."""
        if not HAVE_MPL:
            messagebox.showwarning("Plot", "matplotlib not installed")
            return
        sel = self.analysis_tv.selection() if hasattr(self, 'analysis_tv') else []
        if not sel:
            return
        item = self.analysis_tv.item(sel[0])
        fname = item['values'][0]
        fpath = os.path.join(os.path.join(os.getcwd(), "captures"), fname)
        rows = self.analysis_rows_cache.get(fpath)
        if not rows:
            rows = self._analysis_load_rows_quick(fpath, max_lines=None)
            if not rows:
                messagebox.showerror("Plot", "Failed to read selected CSV")
                return
            self.analysis_rows_cache[fpath] = rows
        t_vals = [r[0] for r in rows]
        p_vals = [r[3] for r in rows]
        self.analysis_ax.clear()
        self.analysis_ax.plot(t_vals, p_vals, lw=1.0)
        self.analysis_ax.set_title(f"Power vs Time — {fname}")
        self.analysis_ax.set_xlabel("Time (s)")
        self.analysis_ax.set_ylabel("Power (W)")
        self.analysis_ax.grid(True, alpha=0.3)
        # Reuse y-axis policy from capture
        if getattr(self, 'yauto_var', None) and self.yauto_var.get():
            self.analysis_ax.set_ylim(auto=True)
        elif getattr(self, 'ymax_var', None):
            try:
                self.analysis_ax.set_ylim(0.0, float(self.ymax_var.get()))
            except Exception:
                pass
        self.analysis_canvas.draw_idle()

    # ----- Analysis helpers -----
    def _analysis_load_rows_quick(self, fpath: str, max_lines: int | None = 50000):
        """Load rows from CSV with basic tolerance. Returns list of (t, V, I, P)."""
        rows = []
        count = 0
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                for line in f:
                    if max_lines is not None and count >= max_lines:
                        break
                    count += 1
                    line = line.strip()
                    if not line or line.lower().startswith('t,') or line.lower().startswith('time'):
                        continue
                    parts = [p.strip() for p in line.split(',')]
                    if len(parts) < 4:
                        continue
                    try:
                        t = float(parts[0]); v = float(parts[1]); i = float(parts[2]); p = float(parts[3])
                        rows.append((t, v, i, p))
                    except Exception:
                        continue
        except Exception:
            return []
        return rows

    def _analysis_export_plot(self):
        """Export the current analysis plot to a PNG file."""
        if not HAVE_MPL or not hasattr(self, 'analysis_fig'):
            messagebox.showwarning("Export", "No plot to export")
            return
        try:
            from tkinter import filedialog
            fpath = filedialog.asksaveasfilename(
                title="Export plot as PNG",
                defaultextension=".png",
                filetypes=[("PNG", "*.png"), ("All Files", "*.*")],
            )
        except Exception:
            messagebox.showerror("Export", "File dialog not available")
            return
        if not fpath:
            return
        try:
            self.analysis_fig.savefig(fpath, dpi=150)
            messagebox.showinfo("Export", f"Saved plot to {fpath}")
        except Exception as e:
            messagebox.showerror("Export", f"Failed to save: {e}")

    def _analysis_export_metrics(self):
        """Export metrics for the selected capture to a JSON file."""
       
        sel = self.analysis_tv.selection() if hasattr(self, 'analysis_tv') else []
        if not sel:
            messagebox.showwarning("Export", "Select a file first")
            return
        item = self.analysis_tv.item(sel[0])
        fname = item['values'][0]
        fpath = os.path.join(os.path.join(os.getcwd(), "captures"), fname)
        rows = self.analysis_rows_cache.get(fpath) or self._analysis_load_rows_quick(fpath, max_lines=None)
        if not rows:
            messagebox.showerror("Export", "Could not load rows for metrics")
            return
        try:
            metrics = self._compute_metrics_from_rows(rows)
        except Exception as e:
            messagebox.showerror("Export", f"Compute failed: {e}")
            return
        try:
            from tkinter import filedialog
            out = filedialog.asksaveasfilename(
                title="Export metrics JSON",
                defaultextension=".json",
                filetypes=[("JSON", "*.json"), ("All Files", "*.*")],
            )
        except Exception:
            messagebox.showerror("Export", "File dialog not available")
            return
        if not out:
            return
        try:
            with open(out, 'w', encoding='utf-8') as f:
                import json
                json.dump({"file": fname, **metrics}, f, indent=2)
            messagebox.showinfo("Export", f"Saved metrics to {out}")
        except Exception as e:
            messagebox.showerror("Export", f"Save failed: {e}")

    def _open_captures_folder(self):
        """Open the captures folder in the system file explorer."""
        path = os.path.join(os.getcwd(), 'captures')
        try:
            os.makedirs(path, exist_ok=True)
            if sys.platform.startswith('win'):
                os.startfile(path)  # type: ignore[attr-defined]
            elif sys.platform == 'darwin':
                subprocess.Popen(['open', path])
            else:
                subprocess.Popen(['xdg-open', path])
        except Exception:
            messagebox.showerror("Open Folder", f"Unable to open: {path}")

    def _proxy_preview_connect(self):
        """Connect to the local downstream port and display incoming data as a preview."""
        if getattr(self, '_proxy_preview_sock', None):
            return
        host = self.proxy_preview_host_var.get().strip()
        try:
            port = int(self.proxy_preview_port_entry.get())
        except Exception:
            messagebox.showerror("Preview", "Invalid preview port")
            return
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.connect((host, port))
            s.settimeout(1.0)
            self._proxy_preview_sock = s
            self._proxy_preview_stop = threading.Event()
            self._proxy_preview_thread = threading.Thread(target=self._proxy_preview_loop, daemon=True)
            self._proxy_preview_thread.start()
            messagebox.showinfo("Preview", f"Connected to {host}:{port}")
        except Exception as e:
            messagebox.showerror("Preview", f"Connect failed: {e}")

    def _proxy_preview_disconnect(self):
        ev = getattr(self, '_proxy_preview_stop', None)
        if ev:
            ev.set()
        s = getattr(self, '_proxy_preview_sock', None)
        if s:
            try:
                s.close()
            except Exception:
                pass
        self._proxy_preview_sock = None

    def _proxy_preview_loop(self):
        s = getattr(self, '_proxy_preview_sock', None)
        ev = getattr(self, '_proxy_preview_stop', None)
        if not s or not ev:
            return
        buf = ""
        while not ev.is_set():
            try:
                chunk = s.recv(4096)
                if not chunk:
                    break
                text = chunk.decode('utf-8', errors='ignore')
                buf += text
                # Append safe sized text to widget
                out = buf[-8000:]
                self._after_ui(lambda t=out: (self.proxy_preview_text.delete('1.0', tk.END), self.proxy_preview_text.insert(tk.END, t), self.proxy_preview_text.see(tk.END)))
            except socket.timeout:
                continue
            except Exception:
                break
        self._after_ui(lambda: self.proxy_preview_text.insert(tk.END, "\n[Preview disconnected]\n"))
        self._after_ui(lambda: self.proxy_preview_text.see(tk.END))

    # -------- MQTT Tab --------
    def _build_mqtt_tab(self, parent):
        """Build MQTT Tester tab UI and wire actions."""
        outer = ttk.Frame(parent, padding=10)
        outer.pack(fill=tk.BOTH, expand=True)

        cfg = ttk.LabelFrame(outer, text="Broker")
        cfg.pack(fill=tk.X)
        grid = ttk.Frame(cfg)
        grid.pack(fill=tk.X, padx=8, pady=6)
        ttk.Label(grid, text="Host:").grid(row=0, column=0, sticky=tk.W)
        ttk.Entry(grid, textvariable=self.mqtt_host_var, width=20).grid(row=0, column=1, sticky=tk.W)
        ttk.Label(grid, text="Port:").grid(row=0, column=2, sticky=tk.W, padx=(12, 4))
        ttk.Entry(grid, textvariable=self.mqtt_port_var, width=8).grid(row=0, column=3, sticky=tk.W)
        ttk.Checkbutton(grid, text="mTLS (8883)", variable=self.mtls_var, command=self._on_mtls_toggle).grid(row=0, column=4, sticky=tk.W, padx=(12, 4))
        ttk.Label(grid, text="Cert dir:").grid(row=1, column=0, sticky=tk.W)
        ttk.Entry(grid, textvariable=self.mqtt_certdir_var, width=40).grid(row=1, column=1, columnspan=2, sticky=tk.W)
        ttk.Button(grid, text="Browse…", command=self._browse_cert_dir).grid(row=1, column=3, sticky=tk.W, padx=(6, 0))
        btns = ttk.Frame(cfg)
        btns.pack(fill=tk.X, padx=8)
        ttk.Button(btns, text="Connect", command=self._mqtt_connect).pack(side=tk.LEFT)
        ttk.Button(btns, text="Disconnect", command=self._mqtt_disconnect).pack(side=tk.LEFT, padx=8)

        subs = ttk.LabelFrame(outer, text="Subscriptions")
        subs.pack(fill=tk.X, pady=(8, 0))
        sgrid = ttk.Frame(subs); sgrid.pack(fill=tk.X, padx=8, pady=6)
        ttk.Label(sgrid, text="Topic 1:").grid(row=0, column=0, sticky=tk.W)
        ttk.Entry(sgrid, textvariable=self.topic1_var, width=30).grid(row=0, column=1, sticky=tk.W)
        ttk.Label(sgrid, text="Topic 2:").grid(row=0, column=2, sticky=tk.W, padx=(12, 4))
        ttk.Entry(sgrid, textvariable=self.topic2_var, width=30).grid(row=0, column=3, sticky=tk.W)
        ttk.Label(sgrid, text="Topic 3:").grid(row=0, column=4, sticky=tk.W, padx=(12, 4))
        ttk.Entry(sgrid, textvariable=self.topic3_var, width=30).grid(row=0, column=5, sticky=tk.W)
        # output text boxes
        self.sub1_text = tk.Text(subs, height=6); self.sub1_text.pack(fill=tk.BOTH, expand=True, padx=8, pady=(4, 4))
        self.sub2_text = tk.Text(subs, height=6); self.sub2_text.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 4))
        self.sub3_text = tk.Text(subs, height=6); self.sub3_text.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))

        pub = ttk.LabelFrame(outer, text="Publish")
        pub.pack(fill=tk.X, pady=(0, 8))
        pgrid = ttk.Frame(pub); pgrid.pack(fill=tk.X, padx=8, pady=6)
        ttk.Label(pgrid, text="Topic:").grid(row=0, column=0, sticky=tk.W)
        ttk.Entry(pgrid, textvariable=self.publish_topic_var, width=40).grid(row=0, column=1, sticky=tk.W)
        self.publish_entry = ttk.Entry(pgrid, width=60)
        self.publish_entry.grid(row=0, column=2, sticky=tk.W, padx=(8, 4))
        ttk.Button(pgrid, text="Publish", command=self._mqtt_publish).grid(row=0, column=3, sticky=tk.W)

    def _on_mtls_toggle(self):
        # If enabling mTLS, set default 8883; else 1883 (does not override user changes later)
        try:
            if self.mtls_var.get():
                if int(self.mqtt_port_var.get()) == 1883:
                    self.mqtt_port_var.set(8883)
            else:
                if int(self.mqtt_port_var.get()) == 8883:
                    self.mqtt_port_var.set(1883)
        except Exception:
            pass

    def _browse_cert_dir(self):
        try:
            from tkinter import filedialog
        except Exception:
            messagebox.showerror("MQTT", "tkinter.filedialog not available")
            return
        d = filedialog.askdirectory(title="Select certificates directory")
        if d:
            self.mqtt_certdir_var.set(d)

    def _mqtt_connect(self):
        if not HAVE_MQTT:
            messagebox.showerror("MQTT", "paho-mqtt not installed. Please install paho-mqtt.")
            return
        if self.mqtt_client is not None:
            messagebox.showinfo("MQTT", "Already connected")
            return
        try:
            mqtt = importlib.import_module('paho.mqtt.client')
        except Exception as e:
            messagebox.showerror("MQTT", f"paho-mqtt not available: {e}")
            return
        host = self.mqtt_host_var.get().strip()
        port = int(self.mqtt_port_var.get())
        try:
            cli = mqtt.Client()
            if self.mtls_var.get():
                import ssl, os
                certdir = self.mqtt_certdir_var.get().strip()
                cafile = os.path.join(certdir, 'ca.crt')
                certfile = os.path.join(certdir, 'client.crt')
                keyfile = os.path.join(certdir, 'client.key')
                if os.path.isfile(cafile):
                    cli.tls_set(ca_certs=cafile, certfile=certfile if os.path.isfile(certfile) else None,
                                keyfile=keyfile if os.path.isfile(keyfile) else None,
                                cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLS)
            cli.on_message = self._on_mqtt_message
            cli.connect(host, port, keepalive=30)
            # Subscribe to topics if provided
            for t in [self.topic1_var.get().strip(), self.topic2_var.get().strip(), self.topic3_var.get().strip()]:
                if t:
                    try:
                        cli.subscribe(t, qos=0)
                    except Exception:
                        pass
            cli.loop_start()
            self.mqtt_client = cli
            messagebox.showinfo("MQTT", f"Connected to {host}:{port}")
        except Exception as e:
            messagebox.showerror("MQTT", f"Connect failed: {e}")

    def _mqtt_disconnect(self):
        if self.mqtt_client is None:
            messagebox.showinfo("MQTT", "Not connected")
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
            widget.insert(tk.END, line + "\n"); widget.see(tk.END)
        if msg.topic == t1:
            self._after_ui(lambda: append(self.sub1_text, text))
        elif msg.topic == t2:
            self._after_ui(lambda: append(self.sub2_text, text))
        elif msg.topic == t3:
            self._after_ui(lambda: append(self.sub3_text, text))
        else:
            self._after_ui(lambda: append(self.sub1_text, f"{msg.topic}: {text}"))

    def _mqtt_publish(self):
        if self.mqtt_client is None:
            messagebox.showerror("MQTT", "Not connected")
            return
        topic = self.publish_topic_var.get().strip()
        if not topic:
            messagebox.showerror("MQTT", "Enter a topic")
            return
        payload = self.publish_entry.get().encode('utf-8')
        try:
            self.mqtt_client.publish(topic, payload, qos=0, retain=False)
        except Exception as e:
            messagebox.showerror("MQTT", f"Publish failed: {e}")

    # -------- Settings persistence --------
    def _load_settings(self, path: str | None = None):
        import json
        if path is None:
            path = os.path.join(os.getcwd(), 'settings.json')
        if not os.path.isfile(path):
            return
        try:
            with open(path, 'r', encoding='utf-8') as f:
                cfg = json.load(f)
        except Exception:
            return
        # Basic fields
        self.host_var.set(cfg.get('host', self.host_var.get()))
        self.port_var.set(cfg.get('port', self.port_var.get()))
        self.name_var.set(cfg.get('name', self.name_var.get()))
        self.duration_var.set(cfg.get('duration', self.duration_var.get()))
        self.yauto_var.set(cfg.get('yauto', self.yauto_var.get()))
        self.ymax_var.set(cfg.get('ymax', self.ymax_var.get()))
        # Proxy
        self.proxy_server_ip_var.set(cfg.get('proxy_up_ip', self.proxy_server_ip_var.get()))
        self.proxy_server_port_var.set(cfg.get('proxy_up_port', self.proxy_server_port_var.get()))
        self.proxy_local_bind_var.set(cfg.get('proxy_bind', self.proxy_local_bind_var.get()))
        self.proxy_local_port_var.set(cfg.get('proxy_port', self.proxy_local_port_var.get()))
        self.proxy_reconnect_delay_var.set(cfg.get('proxy_reconnect', self.proxy_reconnect_delay_var.get()))
        # MQTT
        self.mtls_var.set(cfg.get('mqtt_mtls', self.mtls_var.get()))
        self.mqtt_host_var.set(cfg.get('mqtt_host', self.mqtt_host_var.get()))
        self.mqtt_port_var.set(cfg.get('mqtt_port', self.mqtt_port_var.get()))
        self.mqtt_certdir_var.set(cfg.get('mqtt_certdir', self.mqtt_certdir_var.get()))
        self.topic1_var.set(cfg.get('topic1', self.topic1_var.get()))
        self.topic2_var.set(cfg.get('topic2', self.topic2_var.get()))
        self.topic3_var.set(cfg.get('topic3', self.topic3_var.get()))
        self.publish_topic_var.set(cfg.get('pub_topic', self.publish_topic_var.get()))

    def _save_settings(self, path: str | None = None):
        import json
        if path is None:
            path = os.path.join(os.getcwd(), 'settings.json')
        cfg = {
            'host': self.host_var.get(),
            'port': int(self.port_var.get()),
            'name': self.name_var.get(),
            'duration': int(self.duration_var.get()),
            'yauto': bool(self.yauto_var.get()),
            'ymax': float(self.ymax_var.get()),
            'proxy_up_ip': self.proxy_server_ip_var.get(),
            'proxy_up_port': int(self.proxy_server_port_var.get()),
            'proxy_bind': self.proxy_local_bind_var.get(),
            'proxy_port': int(self.proxy_local_port_var.get()),
            'proxy_reconnect': float(self.proxy_reconnect_delay_var.get()),
            'mqtt_mtls': bool(self.mtls_var.get()),
            'mqtt_host': self.mqtt_host_var.get(),
            'mqtt_port': int(self.mqtt_port_var.get()),
            'mqtt_certdir': self.mqtt_certdir_var.get(),
            'topic1': self.topic1_var.get(),
            'topic2': self.topic2_var.get(),
            'topic3': self.topic3_var.get(),
            'pub_topic': self.publish_topic_var.get(),
        }
        try:
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(cfg, f, indent=2)
        except Exception:
            pass


def main():
    """Start the CT-3 Capture UI application."""
    app = CaptureApp()
    app.mainloop()


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        # Log and re-raise to help diagnose startup issues
        logger.exception("Failed to start CT-3 UI: %s", e)
        raise
