"""Read and pulse the commissioned V0 Faraday control with position verification."""

import time

FARADAY_DAQ = "control/DAQ/TRANCON-DAQ"
FARADAY_SIGNAL = "Faraday Cup"


def read_closed(daq):
    bit = daq.command_inout("read_digital_input", FARADAY_SIGNAL + " Status")
    if bit not in (0, 1):
        raise RuntimeError("Faraday position is unknown")
    return bit == 1


def set_closed(daq, closed):
    if read_closed(daq) == closed:
        return
    try:
        daq.command_inout("write_digital_output", [FARADAY_SIGNAL, "1"])
        time.sleep(0.075)
    finally:
        daq.command_inout("write_digital_output", [FARADAY_SIGNAL, "0"])
    deadline = time.monotonic() + 5
    while read_closed(daq) != closed:
        if time.monotonic() >= deadline:
            raise RuntimeError("Faraday did not confirm the requested position")
        time.sleep(0.1)
