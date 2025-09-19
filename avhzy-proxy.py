import socket
import threading
import queue
import time

# Configuration - update if needed
SERVER_IP = "127.0.0.1"
SERVER_PORT = 1001
LOCAL_BIND = "0.0.0.0"
LOCAL_PORT = 3454
RECONNECT_DELAY = 2.0

# Internal structures
forward_queue = queue.Queue()
clients = set()
clients_lock = threading.Lock()


def upstream_reader(stop_event):
    """Continuously connect to the upstream server and push received data into forward_queue."""
    while not stop_event.is_set():
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.settimeout(5.0)
                s.connect((SERVER_IP, SERVER_PORT))
                s.settimeout(None)

                while not stop_event.is_set():
                    data = s.recv(4096)
                    if not data:
                        break
                    # Non-blocking put (drop if queue full to avoid memory blowup)
                    try:
                        forward_queue.put_nowait(data)
                    except queue.Full:
                        # silently drop if full
                        pass
        except Exception:
            # silently ignore and retry after a short delay
            time.sleep(RECONNECT_DELAY)


def downstream_acceptor(stop_event):
    """Accept downstream client connections and add them to the clients set."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((LOCAL_BIND, LOCAL_PORT))
    server.listen(5)
    server.settimeout(1.0)
    try:
        while not stop_event.is_set():
            try:
                conn, addr = server.accept()
            except socket.timeout:
                continue
            with clients_lock:
                clients.add(conn)
    finally:
        try:
            server.close()
        except Exception:
            pass


def forwarder(stop_event):
    """Read from forward_queue and write to all connected downstream clients."""
    while not stop_event.is_set():
        try:
            data = forward_queue.get(timeout=1.0)
        except queue.Empty:
            continue

        with clients_lock:
            to_remove = []
            for c in list(clients):
                try:
                    c.sendall(data)
                except Exception:
                    to_remove.append(c)

            for c in to_remove:
                try:
                    clients.remove(c)
                except KeyError:
                    pass
                try:
                    c.close()
                except Exception:
                    pass


def shutdown_all():
    with clients_lock:
        for c in list(clients):
            try:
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
        # Graceful shutdown (no console output)
        stop_event.set()
        shutdown_all()
        # allow threads to exit
        time.sleep(0.2)


if __name__ == "__main__":
    main()
