import socket
import time
import sys
import statistics

# --- Configuration ---
HOST = "127.0.0.1"
PORT = 1001
NUMBER_OF_RUNS = 10  # <<< Set how many tests you want to run automatically
REPORT_FILENAME = "final_power_report.txt"
# -------------------

def analyze_capture_data(data_rows):
    """
    Analyzes a list of raw (timestamp, V, I, P) tuples and returns key metrics.
    This is the core analysis engine.
    """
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

    device_duration_s = (rows[-1][0] - rows[0][0]) / 1_000_000.0
    avg_power_W = total_energy_Ws / device_duration_s if device_duration_s > 0 else 0.0

    return {
        "readings_count": len(rows),
        "device_duration_s": device_duration_s,
        "avg_power_W": avg_power_W,
    }

def run_single_capture():
    """
    Performs one full cycle: connect, wait for data dump, receive all data,
    and return the parsed results.
    """
    print(f"Connecting to {HOST}:{PORT}...")
    raw_data_rows = []
    buffer = ""
    
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(10.0)
        sock.connect((HOST, PORT))
        # Wait up to 45 seconds for the data dump to START
        sock.settimeout(45.0) 
        
        print("Connected. Waiting for data dump...", end="", flush=True)

        while True:
            try:
                chunk = sock.recv(32768)
                if not chunk:
                    break # Connection closed, dump is complete
                buffer += chunk.decode('utf-8', errors='replace')
                print(".", end="", flush=True)
            except socket.timeout:
                print("\nWarning: Timed out waiting for more data. Stream likely finished.")
                break
    
    print(" Done.")

    # Now parse the entire collected buffer
    lines = buffer.strip().split('\n')
    for line in lines:
        try:
            parts = line.strip().split(',')
            if len(parts) == 4:
                row = (int(parts[0]), float(parts[1]), float(parts[2]), float(parts[3]))
                raw_data_rows.append(row)
        except (ValueError, IndexError):
            continue
            
    return raw_data_rows

def main():
    """Main function to orchestrate the test runs and generate a report."""
    all_results = []
    
    print("--- Starting Automated Power Measurement ---")
    print(f"Number of test runs to perform: {NUMBER_OF_RUNS}\n")

    for i in range(NUMBER_OF_RUNS):
        print(f"--- RUN {i + 1}/{NUMBER_OF_RUNS} ---")
        
        # User prompt to ensure the device is ready for the next run
        input("Please start the 30s capture on your device, then press Enter to begin listening...")
        
        # Perform one full capture and collection
        raw_data = run_single_capture()
        
        # Analyze the data from this run
        metrics = analyze_capture_data(raw_data)
        
        if metrics:
            all_results.append(metrics)
            print(f"Analysis for Run {i + 1}:")
            print(f"  - Readings Captured: {metrics['readings_count']}")
            print(f"  - Device Duration:   {metrics['device_duration_s']:.3f} s")
            print(f"  - Average Power:     {metrics['avg_power_W']:.4f} W\n")
        else:
            print("  - FAILED: No valid data was received for this run.\n")
        
        # Small delay to allow the proxy/device to reset cleanly
        if i < NUMBER_OF_RUNS - 1:
            print("Waiting 5 seconds before next run...")
            time.sleep(5)

    # --- Final Report Generation ---
    if not all_results:
        print("No successful runs were completed. Cannot generate a report.")
        return

    print("\n--- FINAL CONSISTENCY REPORT ---")
    
    # Extract lists of values for statistical analysis
    power_readings = [r['avg_power_W'] for r in all_results]
    sample_counts = [r['readings_count'] for r in all_results]

    # Calculate statistics
    avg_power = statistics.mean(power_readings)
    std_dev_power = statistics.stdev(power_readings) if len(power_readings) > 1 else 0
    
    avg_samples = statistics.mean(sample_counts)
    std_dev_samples = statistics.stdev(sample_counts) if len(sample_counts) > 1 else 0

    # Prepare the report content
    report_content = []
    report_content.append("--- Final Automated Power Measurement Report ---")
    report_content.append(f"Timestamp: {time.strftime('%Y-%m-%d %H:%M:%S')}")
    report_content.append(f"Total Runs Performed: {len(all_results)}\n")
    
    report_content.append("--- Consistency Analysis ---")
    report_content.append(f"Average Power:       {avg_power:.4f} W")
    report_content.append(f"Std Deviation (Power): {std_dev_power:.4f} W")
    report_content.append(f"-> Consistency:       {(std_dev_power / avg_power * 100):.2f}% of the mean\n")
    
    report_content.append(f"Average Sample Count:  {avg_samples:.1f}")
    report_content.append(f"Std Deviation (Samples): {std_dev_samples:.1f}\n")

    report_content.append("--- Individual Run Details ---")
    header = f"{'Run #':<6} | {'Avg Power (W)':<15} | {'Sample Count':<14} | {'Device Duration (s)':<20}"
    report_content.append(header)
    report_content.append("-" * len(header))
    
    for i, result in enumerate(all_results):
        line = (f"{i+1:<6} | {result['avg_power_W']:<15.4f} | "
                f"{result['readings_count']:<14} | {result['device_duration_s']:.6f}")
        report_content.append(line)
        
    final_report = "\n".join(report_content)

    # Print report to the console
    print(final_report)

    # Save report to a file
    try:
        with open(REPORT_FILENAME, 'w') as f:
            f.write(final_report)
        print(f"\nReport successfully saved to '{REPORT_FILENAME}'")
    except Exception as e:
        print(f"\nError saving report file: {e}")

if __name__ == "__main__":
    main()