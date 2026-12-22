"""VD2 Web commands and response fields. Conversion is independent of Flask and Tango."""


LIVE_COMMANDS = {
    "/command/StartLive": "StartLive",
    "/command/StopAcquisition": "StopLive",
    "/alignment/start": "StartAlignment",
    "/command/StartLiveWithShutters": "StartLiveWithShutters",
    "/coordinator/prepare-measurement": "PrepareMeasurement",
    "/command/SaveDg645M9": "SaveDg645M9",
}


def exposure_ms(value):
    return float(str(value).strip().removesuffix(" ms"))


PARAMETERS = {
    "/parameter/camera_backend": ("SetCameraBackend", str),
    "/parameter/measurement_rate": ("SetRate", int),
    "/parameter/alignment_burst": ("SetAlignmentBurst", bool),
    "/parameter/dg645_burst": ("SetDg645Burst", bool),
    "/parameter/dg645_trigger_source": ("SetDg645TriggerSource", str),
    "/parameter/time_range": ("SetTimeRange", str),
    "/parameter/save_timing_profile": ("SaveTimingProfile", str),
    "/parameter/streak_mode": ("SetStreakMode", str),
    "/parameter/gate_mode": ("SetGateMode", str),
    "/parameter/streak_trigger_mode": ("SetStreakTriggerMode", str),
    "/parameter/streak_trigger_status": ("ResetStreakTrigger", str),
    "/parameter/live_exposure_time": ("SetLiveExposure", exposure_ms),
    "/parameter/wavelength_nm": ("SetWavelength", float),
    "/parameter/grating_index": ("SetGrating", int),
    "/parameter/mcp_gain": ("SetOperatingMcpGain", int),
    "/parameter/streak_shutter": ("SetStreakShutter", str),
    "/parameter/spectrograph_shutter": ("SetSpectrographShutter", str),
    **{f"/parameter/delay_{channel}": ("SetDelay", str, channel) for channel in "abcdefgh"},
}
HEAD_COMMAND_CHOICES = {
    "SetGateMode": ("Normal", "Gate", "Open Fixed"),
    "SetStreakTriggerMode": ("Single", "Cont"),
    "ResetStreakTrigger": ("Do Reset",),
}
PREVIEW_ADJUSTMENTS = {
    "SetCameraBackend",
    "SetWavelength", "SetGrating", "SetSpectrographShutter", "SetOperatingMcpGain", "SetDelay", "SetRate",
    "SetStreakShutter", "SetLiveExposure", "SetTimeRange", "SetStreakMode", "SetAlignmentBurst",
    "SetDg645Burst", "SetDg645TriggerSource",
    "SetGateMode", "SetStreakTriggerMode", "ResetStreakTrigger",
}
ADJUSTMENT_CONFLICTS = {
    "Unprepare VD2 before changing the camera server",
    "Close the DCAM readout before switching camera servers",
    "Close the LIMA readout before switching camera servers",
    "LIMA requires the Hamamatsu detector backend",
    "LIMA dark checkout requires closed shutters",
    "LIMA dark checkout requires closed shutters and external CCD triggers",
    "LIMA dark checkout requires 5 Hz",
    "Manual head controls are disabled for LIMA dark checkout",
    "Finish the VD2 measurement before adjusting Kymera",
    "Kymera must be ON before adjusting its controls",
    "Cannot read the Kymera shutter. Refresh the instrument status and retry.",
    "Select Open or Closed on the Kymera shutter before changing the optics",
    "Could not confirm the Kymera shutter closed. Check the shutter and retry.",
    "Kymera did not confirm the new setting. Its shutter was left closed.",
    "Kymera moved, but shutter reopening is unverified. Check the shutter.",
    "Kymera settings changed. Live calibration is unavailable. Restart Live to retry.",
    "Finish the VD2 measurement before adjusting II-Gain",
    "Prepare standard VD2 before setting II-Gain",
    "Start VD2 Live before adjusting II-Gain",
    "Wait for verified Live settings before adjusting II-Gain",
    "II-Gain is outside the configured VD2 Live range",
    "Finish the VD2 measurement before changing Live settings",
    "Prepare the 1 us VD2 sweep before saving M9",
    "DG645 Burst requires standard VD2 preparation",
    "Start Alignment Live before enabling Burst",
    "Select an external DG645 trigger for Burst",
    "Use DG645 Output to take control before enabling Burst",
    "Turn off DG645 Burst before selecting Internal",
    "Pairing requires zero burst delay and T0 on both pulses",
    "Pairing requires DG645 output prescales of one",
    "Turn DG645 Output off before clearing Burst in standby",
    "VD2 Live is no longer active. Stop Live and retry.",
    "DG645 delay must be between 0 and 2000 seconds",
    "Enter a numerical DG645 delay in seconds",
    "VD2 Live exposure must be between 1 and 25 ms",
    "Set II-Gain to zero before opening the streak shutter",
    "Stop Live before changing the streak camera mode",
    "Choose 5 or 10 Hz",
    "Select Operate before opening the shutters for Live",
    "Stop Focus preview before changing synchronized Live settings",
    "Switch the VD2 flashlamp supply off before dark checkout",
    "Stop VD2 Live or finish the measurement before changing manual DG645 Output",
    "Finish the VD2 measurement before changing manual DG645 Output",
    "Release the retained VD2 devices before changing manual DG645 Output",
    "Manual DG645 Output requires standard VD2 preparation",
    "DG645 is using another trigger source",
    "Turn off DG645 Burst before enabling manual Output",
    "DG645 rate does not match the configured VD2 rate",
    "DG645 must be in standby",
    "DG645 must be ON with Burst off",
}


def adjustment_conflict(exc):
    descriptions = [str(error.desc) for error in exc.args if hasattr(error, "desc")]
    for description in descriptions or [str(exc)]:
        for line in description.splitlines():
            message = line.strip().removeprefix("RuntimeError: ").removeprefix("ValueError: ")
            if message in ADJUSTMENT_CONFLICTS:
                return message
    return None


def camera_backend(state):
    # Older coordinators only implement DCAM. Never accept device names from clients.
    backend = state.get("camera_backend", "dcam")
    if backend not in ("dcam", "lima"):
        raise RuntimeError("Unknown VD2 camera server")
    return backend


def camera_device(state, dcam):
    return "vd2/camera/lima" if camera_backend(state) == "lima" else dcam


def status_payload(state, device, gratings):
    active = state["state"] == "RUNNING"
    return {
        "success": True,
        "device": device,
        "state": state["state"],
        "status": state["error"],
        "connected": state["state"] != "FAULT",
        "application_running": state["state"] != "FAULT",
        "acquisition_status": "busy" if active else "idle",
        "acquisition_mode": "Live" if active else None,
        "remoteex_status": "busy" if active else "idle",
        "readout_backend": "tango",
        "live_display_protocol": 3,
        "od_profiles_on_counts": camera_backend(state) == "dcam",
        "dg645_manual_burst": True,
        "spectral_reference_protocol": 3,
        "coordinator": state,
        "values": {
            "time_range": state["time_range"],
            "trigger_rate_hz": state.get("trigger_rate_hz"),
            "streak_mode": "Operate" if active else None,
            "live_exposure_time": "10 ms" if active else None,
            **state.get("optics", {}),
            **state.get("values", {}),
            "camera_backend": camera_backend(state),
            "operating_mcp_gain": state.get("operating_mcp_gain"),
            "plan_sample_reference": bool(state.get("accelerator_sync") and state.get("prepared")
                                          and not state.get("dark_checkout") and camera_backend(state) == "dcam"),
            "grating_options": [
                {"value": index, "label": f"{index} · Blaze {blaze} nm"}
                for index, blaze in gratings.items()
            ],
        },
    }


def command_arguments(command, converter, channel, payload):
    if converter is None:
        args = []
    else:
        raw_value = payload.get("value")
        if command == "SetCameraBackend" and (set(payload) != {"value"} or raw_value not in ("dcam", "lima")):
            raise ValueError("Choose DCAM or LIMA")
        if converter is bool:
            if type(raw_value) is not bool:
                raise ValueError("Choose value true or false")
        elif raw_value is None or isinstance(raw_value, bool):
            raise ValueError("A parameter value is required")
        if converter is int and not (type(raw_value) is int or
                                     isinstance(raw_value, str) and raw_value.isdecimal()):
            raise ValueError("An integer parameter value is required")
        args = [converter(raw_value)]
        if command in HEAD_COMMAND_CHOICES and args[0] not in HEAD_COMMAND_CHOICES[command]:
            raise ValueError(f"Choose one of {', '.join(HEAD_COMMAND_CHOICES[command])}")
        if command == "SetDg645TriggerSource" and args[0] not in {"Internal", "Ext. rising", "Ext. falling"}:
            raise ValueError("Choose Internal, Ext. rising or Ext. falling")
        if channel is not None:
            args = [[channel, args[0]]]
    return args
