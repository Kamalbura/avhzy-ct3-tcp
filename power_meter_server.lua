-- Power Meter TCP Server Script
-- Listens for START commands and performs precise 30-second data captures
-- Compatible with AVHzY CT-3 via Shizuku TCP implementation

-- Configuration
local DURATION_S = 30
local SAMPLE_RATE_MS = 10  -- 10ms = 100Hz sampling rate
local DEBUG = true

-- State variables
local capturing = false
local start_time = 0
local sample_count = 0

-- Open TCP connection
tcp.open()

-- Helper function for debug output
local function debug_print(msg)
    if DEBUG then
        tcp.write("DEBUG: " .. msg .. "\n")
    end
end

-- Get high-resolution timestamp function
local get_timestamp_us = tmr.now or function() 
    return os.clock() * 1000000 
end

-- Function to read and format sensor data
local function read_sensors()
    local voltage = meter.readVoltage()
    local current = meter.readCurrent()
    local power
    
    -- Use direct power reading if available, otherwise calculate V*I
    if meter.readPower ~= nil then
        power = meter.readPower()
    else
        power = voltage * current
    end
    
    return voltage, current, power
end

-- Function to send a single data sample
local function emit_sample()
    local v, i, p = read_sensors()
    sample_count = sample_count + 1
    
    -- Format: "Voltage: X.XXX V, Current: X.XXX A, Power: X.XXX W"
    local data_line = string.format("Voltage: %.3f V, Current: %.3f A, Power: %.3f W\n", v, i, p)
    tcp.write(data_line)
    
    return v, i, p
end

-- Main capture function - runs for exactly DURATION_S seconds
local function start_capture()
    if capturing then
        tcp.write("ERROR: Already capturing\n")
        return
    end
    
    capturing = true
    sample_count = 0
    start_time = os.time()
    
    debug_print("Starting 30-second capture session")
    tcp.write("ACK:START\n")
    
    -- Get precise start timestamp
    local precise_start = get_timestamp_us()
    local target_end = precise_start + (DURATION_S * 1000000)  -- Convert to microseconds
    
    -- High-speed capture loop
    while capturing and get_timestamp_us() < target_end do
        emit_sample()
        
        -- Small delay to control sampling rate and prevent overwhelming the connection
        if delay and delay.ms then
            delay.ms(SAMPLE_RATE_MS)
        elseif os.sleep then
            os.sleep(SAMPLE_RATE_MS / 1000.0)
        end
        
        -- Safety check - stop if we've been running too long (failsafe)
        if os.time() - start_time > DURATION_S + 5 then
            debug_print("Failsafe timeout triggered")
            break
        end
    end
    
    -- Capture completed
    capturing = false
    local actual_duration = os.time() - start_time
    
    -- Send completion message with statistics
    tcp.write(string.format("SESSION:30S_DONE samples=%d duration=%.1fs\n", sample_count, actual_duration))
    debug_print(string.format("Capture completed: %d samples in %.1f seconds", sample_count, actual_duration))
end

-- Function to handle incoming commands
local function process_command(cmd)
    if cmd == nil or cmd == "" then
        return
    end
    
    -- Remove whitespace and convert to uppercase
    cmd = string.upper(string.gsub(cmd, "%s+", ""))
    
    debug_print("Received command: " .. cmd)
    
    if cmd == "START" then
        start_capture()
    elseif cmd == "STOP" then
        if capturing then
            capturing = false
            tcp.write("ACK:STOP\n")
            debug_print("Capture stopped by command")
        else
            tcp.write("ERROR: Not currently capturing\n")
        end
    elseif cmd == "STATUS" then
        if capturing then
            local elapsed = os.time() - start_time
            tcp.write(string.format("STATUS: Capturing - %d samples, %.1fs elapsed\n", sample_count, elapsed))
        else
            tcp.write("STATUS: Ready for commands\n")
        end
    elseif cmd == "PING" then
        tcp.write("PONG\n")
    else
        tcp.write("ERROR: Unknown command '" .. cmd .. "'\n")
        tcp.write("Available commands: START, STOP, STATUS, PING\n")
    end
end

-- Non-blocking command reader
local function read_command()
    local raw = tcp.read()
    if raw == nil or raw == "" then
        return nil
    end
    
    -- Clean up the command (remove CR/LF)
    raw = string.gsub(raw, "\r", "")
    raw = string.gsub(raw, "\n", "")
    
    return raw
end

-- Send ready message
tcp.write("POWER_METER_READY\n")
debug_print("Power meter server started and ready for commands")

-- Main event loop
while true do
    -- Check for incoming commands
    local cmd = read_command()
    if cmd then
        process_command(cmd)
    end
    
    -- Small sleep to prevent busy-waiting and allow other processes
    if os.sleep then
        os.sleep(0.1)  -- 100ms sleep when idle
    elseif delay and delay.ms then
        delay.ms(100)
    end
    
    -- Yield control to prevent script termination on some Lua implementations
    if coroutine and coroutine.yield then
        coroutine.yield()
    end
end
