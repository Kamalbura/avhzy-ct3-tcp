-- Open TCP connection
tcp.open()

-- Simple command-driven streamer for CT-3 via Shizuku TCP
-- Protocol (line-based, case-insensitive):
--   START -> begin streaming newline-delimited readings
--   STOP  -> stop streaming
-- Auto-stop after 30s per START. Each reading line format:
--   "Voltage: <V> V, Current: <I> A, Power: <P> W\n"

local DURATION_S = 30
local streaming = false
local start_ts = 0 -- real-time seconds (os.time)

-- Trim CR/LF
local function trim_eol(s)
    if s == nil then return nil end
    s = string.gsub(s, "\r", "")
    s = string.gsub(s, "\n", "")
    return s
end

-- Non-blocking read helper: if tcp.read is blocking, consider short commands only
-- In most Shizuku builds, tcp.read() returns immediately with any available data (may be empty)
local function read_command()
    local raw = tcp.read()
    if raw == nil then return nil end
    raw = trim_eol(raw)
    if raw == "" then return nil end
    return string.upper(raw)
end

tcp.write("READY\n")

while true do
    -- Handle incoming command if any
    local cmd = read_command()
    if cmd ~= nil then
        if cmd == "START" then
            streaming = true
            start_ts = os.time() -- use wall clock seconds
            tcp.write("ACK:START\n")
        elseif cmd == "STOP" then
            streaming = false
            tcp.write("ACK:STOP\n")
        else
            tcp.write("ERR:UNKNOWN_CMD\n")
        end
    end

    if streaming then
        local voltage = meter.readVoltage()
        local current = meter.readCurrent()
        -- Prefer direct power reading if available, else compute V*I
        local power = 0
        if meter.readPower ~= nil then
            power = meter.readPower()
        else
            power = voltage * current
        end

        tcp.write(string.format("Voltage: %.3f V, Current: %.3f A, Power: %.3f W\n", voltage, current, power))

        -- Tiny pacing helps some firmware keep scripts alive and avoids CPU hogging
        os.sleep(0.02)

        if os.time() - start_ts >= DURATION_S then
            streaming = false
            tcp.write("SESSION:30S_DONE\n")
        end
    else
        -- Yield a bit when idle so the interpreter doesn't terminate the script
        os.sleep(0.02)
    end
end
