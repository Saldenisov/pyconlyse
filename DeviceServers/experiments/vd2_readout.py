"""Map VD2 readbacks to operator-facing values without changing hardware or cached state."""


def kymera_values(kymera):
    names = ["grating", "wavelength_nm", "lines_per_mm", "blaze_wavelength_nm", "exit_mirror",
             "focus_mirror", "turret", "side_entry_iris", "shutter", "active_input_slit_um"]
    return {item.name.lower(): item.value for item in kymera.read_attributes(names)}


def optics_values(values):
    return dict(grating_index=int(values["grating"]), blaze=float(values["blaze_wavelength_nm"]),
                wavelength_nm=float(values["wavelength_nm"]), exit_mirror=values["exit_mirror"],
                focus_mirror=values["focus_mirror"], slit_width_um=values["active_input_slit_um"],
                spectrograph_shutter=values["shutter"], ruling=values["lines_per_mm"])


def operating_values(camera, *, gate, trigger, gain_limit, dark_checkout, dark, recording):
    values = dict(streak_mode="Operate", gate_mode=gate, streak_trigger_mode=trigger,
                  mcp_gain=camera.get("mcp_gain", 0), live_mcp_gain_max=gain_limit,
                  operating_mcp_gain_max=0 if dark_checkout else gain_limit,
                  acquire_exposure_time=f'{camera["exposure_ms"]:.9g} ms',
                  ccd_trigger_source="Software" if dark else "External")
    if not recording:
        values["live_exposure_time"] = values["acquire_exposure_time"]
    return values


def camera_phase(state, frames, *, focus, remaining, warmup_frame, required_frames):
    if remaining is not None:
        if remaining:
            return "warming"
        return "measurement_ready" if frames - warmup_frame >= required_frames else "waiting_for_trigger"
    phase = {"ON": "idle", "RUNNING": "live", "FAULT": "fault"}.get(state, state.lower())
    if phase == "live" and not frames and not focus:
        return "waiting_for_trigger"
    return phase


def live_display(*, recording_phase, warming, stream_id, dark_checkout, alternating_first_frame,
                 burst_first_frame, accelerator_sync, burst, first_valid_frame):
    return {
        "available": recording_phase is None and not warming,
        "paired": recording_phase == "PAIRED",
        "od": bool(stream_id and not dark_checkout and recording_phase != "BRUIT"),
        "stream_id": stream_id,
        "alternating_first_frame": alternating_first_frame,
        "burst_first_frame": burst_first_frame,
        "burst_first_abs": (accelerator_sync and burst and burst_first_frame is not None and recording_phase is None),
        "first_valid_frame": first_valid_frame,
    }
