import socket
import threading
import time
import selectors

# Config
SERVER_IP = "127.0.0.1"
SERVER_PORT = 1001
LOCAL_BIND = "0.0.0.0"
LOCAL_PORT = 3454
BUFFER_SIZE = 1024 * 1024  # 1MB circular buffer
RECONNECT_DELAY = 2.0

# Circular buffer
class CircularBuffer:
    def __init__(self, size):
        self.buffer = bytearray(size)
        self.size = size
        self.head = 0
        self.tail = 0
        self.lock = threading.Lock()

    def write(self, data: bytes):
        with self.lock:
            for b in data:
                self.buffer[self.head] = b
                self.head = (self.head + 1) % self.size
                if self.head == self.tail:
                    # overwrite oldest
                    self.tail = (self.tail + 1) % self.size

    def read_all(self):
        with self.lock:
            if self.head >= self.tail:
                return self.buffer[self.tail:self.head]
            else:
                return self.buffer[self.tail:] + self.buffer[:self.head]

cbuf = CircularBuffer(BUFFER_SIZE)

# Clients
sel = selectors.DefaultSelector()
clients_lock = threading.Lock()
clients = {}

def upstream_reader(stop_event):
    """Read continuously from upstream and write to circular buffer."""
    while not stop_event.is_set():
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.connect((SERVER_IP, SERVER_PORT))
                s.settimeout(None)
                while not stop_event.is_set():
                    data = s.recv(65536)
                    if not data:
                        break
                    cbuf.write(data)
        except Exception:
            time.sleep(RECONNECT_DELAY)

def downstream_acceptor(stop_event):
    """Accept downstream connections and register them with selector."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((LOCAL_BIND, LOCAL_PORT))
    server.listen(100)
    server.setblocking(False)
    sel.register(server, selectors.EVENT_READ)

    while not stop_event.is_set():
        events = sel.select(timeout=1.0)
        for key, mask in events:
            if key.fileobj is server:
                conn, addr = server.accept()
                conn.setblocking(False)
                with clients_lock:
                    clients[conn] = len(cbuf.read_all())  # start pointer
                sel.register(conn, selectors.EVENT_WRITE)

def forwarder(stop_event):
    """Send buffered data to all clients without blocking."""
    while not stop_event.is_set():
        snapshot = cbuf.read_all()
        with clients_lock:
            to_remove = []
            for conn, pos in list(clients.items()):
                try:
                    if pos < len(snapshot):
                        sent = conn.send(snapshot[pos:])
                        clients[conn] += sent
                except BlockingIOError:
                    continue
                except Exception:
                    to_remove.append(conn)

            for c in to_remove:
                sel.unregister(c)
                c.close()
                del clients[c]

def shutdown_all():
    with clients_lock:
        for c in list(clients.keys()):
            try:
                sel.unregister(c)
                c.close()
            except Exception:
                pass
        clients.clear()

def main():
    stop_event = threading.Event()
    threads = [
        threading.Thread(target=upstream_reader, args=(stop_event,), daemon=True),
        threading.Thread(target=downstream_acceptor, args=(stop_event,), daemon=True),
        threading.Thread(target=forwarder, args=(stop_event,), daemon=True),
    ]

    for t in threads:
        t.start()

    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        stop_event.set()
        shutdown_all()
        time.sleep(0.2)

if __name__ == "__main__":
    main()
