"""
Efficient buffer handling for CT-3 capture application.
Provides thread-safe buffer processing with pattern matching.
"""
import re
import threading
from collections import deque
import logging

logger = logging.getLogger("CT3Capture.Buffer")

class PatternBuffer:
    """
    Thread-safe buffer for accumulating data and extracting patterns.
    Efficiently handles partial patterns at buffer boundaries.
    """
    def __init__(self, pattern, max_size=1024*1024, overlap=100):
        """
        Initialize buffer with given regex pattern
        
        Args:
            pattern: Compiled regex pattern to match
            max_size: Maximum buffer size before truncation
            overlap: Characters to keep when truncating to preserve partial matches
        """
        self.pattern = pattern
        self.max_size = max_size
        self.overlap = overlap
        self.buffer = ""
        self.lock = threading.Lock()
        self.match_count = 0
        
    def add_data(self, data):
        """
        Add data to buffer (thread-safe)
        
        Args:
            data: String data to add
            
        Returns:
            Current buffer size
        """
        with self.lock:
            self.buffer += data
            buffer_len = len(self.buffer)
            
            # Check if buffer exceeds maximum size
            if buffer_len > self.max_size:
                self._truncate_buffer()
                
            return buffer_len
    
    def _truncate_buffer(self):
        """Truncate buffer while preserving potential partial matches"""
        # Find last complete match
        last_match_end = 0
        for m in self.pattern.finditer(self.buffer):
            last_match_end = m.end()
            
        if last_match_end > 0:
            # Keep overlap characters to preserve partial matches
            preserve_point = max(0, last_match_end - self.overlap)
            self.buffer = self.buffer[preserve_point:]
            logger.debug(f"Buffer truncated from {last_match_end} to {len(self.buffer)} bytes")
        else:
            # No matches found, keep the last portion in case of partial match
            keep_size = min(len(self.buffer) // 2, self.max_size // 2)
            self.buffer = self.buffer[-keep_size:]
            logger.debug(f"Buffer truncated to {len(self.buffer)} bytes (no matches)")
    
    def extract_matches(self):
        """
        Extract all matches from buffer and truncate
        
        Returns:
            List of match objects
        """
        with self.lock:
            matches = list(self.pattern.finditer(self.buffer))
            self.match_count += len(matches)
            
            # Find the last match end position
            if matches:
                last_match_end = matches[-1].end()
                # Keep overlap characters to preserve partial matches
                preserve_point = max(0, last_match_end - self.overlap)
                self.buffer = self.buffer[preserve_point:]
            
            return matches
    
    def clear(self):
        """Clear the buffer"""
        with self.lock:
            self.buffer = ""
            
    def get_stats(self):
        """Get buffer statistics"""
        with self.lock:
            return {
                "buffer_size": len(self.buffer),
                "match_count": self.match_count
            }


class CircularDataBuffer:
    """
    Thread-safe circular buffer optimized for time-series data storage
    with efficient memory usage and downsampling capabilities.
    """
    def __init__(self, max_points=10000):
        self.max_points = max_points
        self.buffer = deque(maxlen=max_points)
        self.lock = threading.Lock()
        self.total_points = 0
        
    def add_point(self, time, values):
        """
        Add a data point (thread-safe)
        
        Args:
            time: Time value (x-axis)
            values: Tuple of values (y-axis)
        """
        with self.lock:
            self.buffer.append((time, values))
            self.total_points += 1
            
    def add_points(self, points):
        """
        Add multiple points at once (thread-safe)
        
        Args:
            points: List of (time, values) tuples
        """
        with self.lock:
            for point in points:
                self.buffer.append(point)
            self.total_points += len(points)
            
    def get_data(self, max_points=None):
        """
        Get data with optional downsampling
        
        Args:
            max_points: Maximum number of points to return (None for all)
            
        Returns:
            (times, values) where times is a list of time points and values is a list of value tuples
        """
        with self.lock:
            if not self.buffer:
                return [], []
                
            # If max_points is specified and less than buffer size, downsample
            if max_points and max_points < len(self.buffer):
                stride = len(self.buffer) // max_points
                samples = list(self.buffer)[::stride]
            else:
                samples = list(self.buffer)
                
            # Unzip the samples
            times = [s[0] for s in samples]
            values = [s[1] for s in samples]
            
            return times, values
            
    def clear(self):
        """Clear the buffer"""
        with self.lock:
            self.buffer.clear()
            self.total_points = 0
            
    def get_stats(self):
        """Get buffer statistics"""
        with self.lock:
            return {
                "buffer_size": len(self.buffer),
                "total_points": self.total_points
            }
