import logging
import asyncio
from pymodbus.client import ModbusSerialClient

log = logging.getLogger(__name__)

async def main():
    print("=== Custom I/O Card Relay Tool ===")
    port = input("Enter COM Port (e.g. COM5): ").strip()
    if not port:
        print("COM port is required.")
        return
    if port.isdigit():
        port = f"COM{port}"
        
    slave_id_str = input("Enter Slave ID (default 0x70): ").strip()
    slave_id = int(slave_id_str, 0) if slave_id_str else 0x70
    
    baud_str = input("Enter Baud Rate (default 9600): ").strip()
    baudrate = int(baud_str) if baud_str else 9600
    
    client = ModbusSerialClient(
        port=port,
        baudrate=baudrate,
        bytesize=8,
        parity='N',
        stopbits=1,
        timeout=1
    )
    
    print(f"\nConnecting to {port}...")
    if not client.connect():
        print("Failed to open COM port.")
        return
        
    print("Connected successfully.")
    
    # Read initial state (sync with RelayControl register)
    try:
        res = await asyncio.to_thread(client.read_holding_registers, 0x0000, count=1, device_id=slave_id)
        if res.isError():
            print("Failed to read initial relay state. (Error response)")
            current_state = 0
        else:
            current_state = res.registers[0]
            print(f"\nCurrent relay state (Hex): 0x{current_state:04X}")
            print(f"Current relay state (Bin): {current_state:016b}")
    except Exception as e:
        print(f"Timeout or Error reading initial state: {e}")
        print("Continuing anyway, but the I/O card may be disconnected or on a different Slave ID.")
        current_state = 0
    
    modbus_lock = asyncio.Lock()
    
    async def keepalive():
        while True:
            try:
                async with modbus_lock:
                    await asyncio.to_thread(client.read_input_registers, 0x0001, count=1, device_id=slave_id)
            except Exception:
                log.debug("keep-alive read: a failure is retried 2 s later; the control loop reports real errors", exc_info=True)  # reviewed
            await asyncio.sleep(2.0)
            
    keepalive_task = asyncio.create_task(keepalive())

    try:
        while True:
            print("\nCommands:")
            print("  <bit> <0|1>  : Set specific relay bit using Register (FC 06) (e.g. '3 1')")
            print("  c <bit> <0|1>: Set specific relay bit using Coil (FC 05) (e.g. 'c 3 1')")
            print("  read         : Read and display current relay state (Registers FC 04)")
            print("  rc           : Read and display current relay state (Coils FC 01)")
            print("  q            : Quit")
            
            # Use to_thread so we don't block the keepalive task!
            cmd = await asyncio.to_thread(input, "Enter command: ")
            cmd = cmd.strip().lower()
            
            if cmd == 'q' or cmd == 'quit':
                break
            elif cmd == 'read':
                try:
                    async with modbus_lock:
                        res = await asyncio.to_thread(client.read_input_registers, 0x0001, count=1, device_id=slave_id)
                    if res.isError():
                        print("Failed to read relay state!")
                    else:
                        current_state = res.registers[0]
                        print(f"State (Hex): 0x{current_state:04X} | (Bin): {current_state:016b}")
                except Exception as e:
                    print(f"Error reading state: {e}")
                continue
            elif cmd == 'rc':
                async with modbus_lock:
                    res = await asyncio.to_thread(client.read_coils, 0, count=16, device_id=slave_id)
                if res.isError():
                    print("Failed to read coils!")
                else:
                    bits = res.bits
                    val = 0
                    for i in range(16):
                        if i < len(bits) and bits[i]: val |= (1 << i)
                    current_state = val
                    print(f"Coil State (Hex): 0x{current_state:04X} | (Bin): {current_state:016b}")
                continue
                
            parts = cmd.split()
            if len(parts) == 3 and parts[0] == 'c':
                try:
                    bit = int(parts[1])
                    val = int(parts[2])
                    
                    if not (0 <= bit <= 15):
                        print("Bit must be between 0 and 15.")
                        continue
                    if val not in (0, 1):
                        print("Value must be 0 or 1.")
                        continue
                        
                    async with modbus_lock:
                        write_res = await asyncio.to_thread(client.write_coil, bit, bool(val), device_id=slave_id)
                    if write_res.isError():
                        print(f"Failed to write coil {bit} to {val}!")
                    else:
                        print(f"Successfully set coil {bit} to {val}.")
                        
                except ValueError:
                    print("Invalid format. Use integers, e.g. 'c 3 1'")
                except Exception as e:
                    print(f"Error writing coil: {e}")
                continue
    
            elif len(parts) == 2:
                try:
                    bit = int(parts[0])
                    val = int(parts[1])
                    
                    if not (0 <= bit <= 15):
                        print("Bit must be between 0 and 15.")
                        continue
                    if val not in (0, 1):
                        print("Value must be 0 or 1.")
                        continue
                        
                    if val == 1:
                        current_state |= (1 << bit)
                    else:
                        current_state &= ~(1 << bit)
                        
                    async with modbus_lock:
                        write_res = await asyncio.to_thread(client.write_register, 0x0000, current_state, device_id=slave_id)
                    if write_res.isError():
                        print("Failed to write to relay card!")
                    else:
                        print(f"Successfully set relay {bit} to {val}.")
                        print(f"New state (Hex): 0x{current_state:04X} | (Bin): {current_state:016b}")
                        
                except ValueError:
                    print("Invalid format. Please use integers, e.g. '3 1'")
                except Exception as e:
                    print(f"Error writing register: {e}")
            else:
                print("Unknown command format.")
    finally:
        keepalive_task.cancel()

    client.close()
    print("Disconnected.")

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nExiting...")
