-- Open TCP connection
tcp.open()

-- Continuous send loop
while true do
    local voltage = meter.readVoltage()
    local current = meter.readCurrent()
    local power   = meter.readPower()

    local dataString = string.format("Voltage: %.2f V, Current: %.2f A, Power: %.2f W",
                                     voltage, current, power)
    tcp.write(dataString)
end
