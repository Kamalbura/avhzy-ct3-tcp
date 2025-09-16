-- Open TCP connection
tcp.open()

-- Run duration in seconds
local duration = 30
local running = true
local startTime = os.clock()

-- Send loop
while running do
    local voltage = meter.readVoltage()
    local current = meter.readCurrent()
    local power   = meter.readPower()

    local dataString = string.format("Voltage: %.2f V, Current: %.2f A, Power: %.2f W",
                                     voltage, current, power)
    tcp.write(dataString)

    -- Full speed: no artificial delay
    -- Only stop when 30s elapsed
    if os.clock() - startTime >= duration then
        running = false
    end
end

tcp.write("Session ended after 30s\n")
