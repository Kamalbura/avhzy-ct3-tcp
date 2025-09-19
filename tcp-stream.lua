-- Robust TCP streamer for AVHzY CT-3 via Shizuku
-- Modes:
-- 1) AUTO_STREAM = true  -> stream continuously until script stopped
-- 2) AUTO_STREAM = false -> wait for incoming data (tcp.onReceived) and then send 30s burst

-- Config
local AUTO_STREAM = false
local DURATION_S = 30
local PACE_MS = 10  -- milliseconds between samples (10ms ~ 100Hz)

tcp.open()

local running = false

local function emit_once()
    local v = meter.readVoltage()
    local i = meter.readCurrent()
    local p = nil
    if meter.readPower ~= nil then
        p = meter.readPower()
    else
        p = v * i
    end
    -- ensure newline termination
    tcp.write(string.format("Voltage: %.3f V, Current: %.3f A, Power: %.3f W\n", v, i, p))
end

local function send_burst(duration_s)
    if running then return end
    running = true
    local start_ts = os.time()
    while running and (os.time() - start_ts) < duration_s do
        emit_once()
        delay.ms(PACE_MS)
    end
    running = false
    tcp.write("SESSION:30S_DONE\n")
end

-- callback invoked when data arrives from host
function tcp_callback(data)
    -- If AUTO_STREAM is false, use incoming activity to trigger a burst
    if not AUTO_STREAM then
        send_burst(DURATION_S)
    end
end

-- Attach callback
tcp.onReceived(tcp_callback)

-- If auto stream is desired, run in background
if AUTO_STREAM then
    while true do
        if not running then
            send_burst(DURATION_S)
        end
        -- small sleep so the event loop and other callbacks can run
        delay.ms(50)
    end
else
    -- Idle loop: keep the script alive so callbacks keep working
    while true do
        delay.ms(200)
    end
end
-- Continuous TCP streaming for AVHzY CT-3 via Shizuku
-- Behavior:
--  - Opens TCP once, then streams voltage/current/power lines continuously
--  - No commands, no auto-stop; runs until you stop the script
--  - Uses os.sleep(0) to yield without throttling (adjust if needed)

tcp.open()

-- Helper to format one reading line
local function emit()
    local v = meter.readVoltage()
    local i = meter.readCurrent()
    local p
    if meter.readPower ~= nil then
        p = meter.readPower()
    else
        p = v * i
    end
    tcp.write(string.format("Voltage: %.3f V, Current: %.3f A, Power: %.3f W\n", v, i, p))
end

-- Stream at full potential; yield minimally so the VM stays responsive
while true do
    emit()
    -- Yield without adding delay; set to 0.01 for ~100 Hz if you need to ease CPU or bandwidth
    os.sleep(0)
end
