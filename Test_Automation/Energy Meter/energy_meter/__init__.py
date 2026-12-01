"""Energy Meter: Modbus RTU (RS485) reading of Carlo Gavazzi and Selec energy meters.

Layers (each usable without the ones above it):
  config/          meter register maps (JSON, one file per model) + loader / validator
  communication/   Modbus RTU frames, serial transport, block planner, polling engine
  decoders/        register words -> values (types, byte / word order, scaling, units)
  services/        MeterService: config + engine -> standard measurements (for the UI and,
                   later, the EVAC charger calibration jig)
  diagnostics/     request / response monitor, counters, CSV export
  simulator/       a simulated Modbus RTU meter (tests, and the SIM port in the window)
"""
