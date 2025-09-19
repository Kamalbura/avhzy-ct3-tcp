"""
Socket utilities for CT-3 capture application.
Provides reliable socket handling with select-based I/O.
"""
import socket
import select
import time
import logging
import threading
from threading import Event

logger = logging.getLogger("CT3Capture.Socket")

class SelectableSocket:
    """
    Wrapper for socket that supports non-blocking I/O with select
    """
    def __init__(self, host=None, port=None, timeout=1.0, sock=None):
        """
        Initialize socket wrapper
        
        Args:
            host: Host to connect to (None if using existing socket)
            port: Port to connect to (None if using existing socket)
            timeout: Socket timeout in seconds
            sock: Existing socket to wrap (None to create new)
        """
        self.host = host
        self.port = port
        self.timeout = timeout
        self.socket = sock
        self.connected = False
        self.error = None
        
    def connect(self):
        """
        Connect to specified host:port
        
        Returns:
            True if successful, False otherwise
        """
        if self.socket is not None:
            return self.connected
            
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(self.timeout)
            s.connect((self.host, self.port))
            self.socket = s
            self.connected = True
            self.error = None
            return True
        except Exception as e:
            self.error = str(e)
            logger.error(f"Connection error to {self.host}:{self.port}: {e}")
            return False
            
    def close(self):
        """Close the socket"""
        if self.socket:
            try:
                self.socket.close()
            except Exception as e:
                logger.error(f"Error closing socket: {e}")
            finally:
                self.socket = None
                self.connected = False
                
    def recv_with_timeout(self, bufsize=4096, timeout=None):
        """
        Receive data with timeout using select
        
        Args:
            bufsize: Buffer size for receiving
            timeout: Timeout in seconds (None uses instance timeout)
            
        Returns:
            Data received or None if timeout/error
            
        Raises:
            socket.error: If socket error occurs
        """
        if not self.socket or not self.connected:
            return None
            
        if timeout is None:
            timeout = self.timeout
            
        try:
            ready = select.select([self.socket], [], [], timeout)
            if ready[0]:
                return self.socket.recv(bufsize)
            return b''  # No data available (timeout)
        except Exception as e:
            self.error = str(e)
            logger.error(f"Socket error during recv: {e}")
            self.connected = False
            raise
            
    def send_all(self, data):
        """
        Send all data with reliable handling
        
        Args:
            data: Data to send
            
        Returns:
            Number of bytes sent or -1 if error
            
        Raises:
            socket.error: If socket error occurs
        """
        if not self.socket or not self.connected:
            return -1
            
        try:
            return self.socket.sendall(data)
        except Exception as e:
            self.error = str(e)
            logger.error(f"Socket error during send: {e}")
            self.connected = False
            raise


class SocketPool:
    """
    Manages a pool of client sockets with efficient I/O
    """
    def __init__(self, max_clients=100):
        self.clients = set()
        self.max_clients = max_clients
        self.lock = threading.Lock()
        
    def add_client(self, sock):
        """Add client socket to pool"""
        with self.lock:
            if len(self.clients) >= self.max_clients:
                logger.warning(f"Client pool full ({self.max_clients}), rejecting new client")
                try:
                    sock.close()
                except:
                    pass
                return False
                
            self.clients.add(sock)
            return True
            
    def remove_client(self, sock):
        """Remove client from pool"""
        with self.lock:
            try:
                self.clients.remove(sock)
            except KeyError:
                pass
                
    def broadcast(self, data, stop_event=None):
        """
        Broadcast data to all clients
        
        Args:
            data: Data to send
            stop_event: Optional event to check for stopping
            
        Returns:
            (sent_count, failed_count)
        """
        to_remove = []
        sent_count = 0
        
        with self.lock:
            client_list = list(self.clients)
            
        for client in client_list:
            if stop_event and stop_event.is_set():
                break
                
            try:
                client.sendall(data)
                sent_count += 1
            except Exception as e:
                logger.debug(f"Error sending to client: {e}")
                to_remove.append(client)
                
        # Remove failed clients
        for client in to_remove:
            self.remove_client(client)
            try:
                client.close()
            except:
                pass
                
        return sent_count, len(to_remove)
        
    def close_all(self):
        """Close all client connections"""
        with self.lock:
            for client in list(self.clients):
                try:
                    client.close()
                except:
                    pass
            self.clients.clear()


def accept_clients(server_socket, client_pool, stop_event=None, timeout=0.5):
    """
    Accept client connections with non-blocking handling
    
    Args:
        server_socket: Server socket listening for connections
        client_pool: SocketPool to add clients to
        stop_event: Event to check for stopping
        timeout: Select timeout
        
    Returns:
        True if should continue, False if stopped
    """
    if stop_event and stop_event.is_set():
        return False
        
    try:
        ready = select.select([server_socket], [], [], timeout)
        if ready[0]:
            client, addr = server_socket.accept()
            logger.info(f"Client connected from {addr[0]}:{addr[1]}")
            client_pool.add_client(client)
    except socket.timeout:
        pass
    except Exception as e:
        if not (stop_event and stop_event.is_set()):
            logger.error(f"Error accepting client: {e}")
    
    return True
