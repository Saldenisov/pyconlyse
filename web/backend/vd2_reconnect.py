"""Manual VD2 recovery. Never change PDU, grating, timing, lamp permit or shutter."""
from flask import current_app, jsonify, request

HEAD = "vd2/head/c13410"
KYMERA_UNAVAILABLE = "Kymera must be powered and initialized through Tango"


def _kymera_link_error(message):
    return ("SHAMROCK_COMMUNICATION_ERROR" in message or KYMERA_UNAVAILABLE in message) and not any(
        reason in message for reason in ("API_DeviceTimedOut", "API_CommandTimedOut", "TRANSIENT_CallTimedout")
    )


def _state(device):
    return str(device.state()).split(".")[-1].upper()


def _optics(device):
    # Wavelength and grating are cached by the Tango DS. These two reads use USB.
    shutter = device.read_attribute("shutter").value
    mirror = device.read_attribute("exit_mirror").value
    if shutter not in {"Open", "Closed", "External BNC"} or mirror not in {"Front", "Side"}:
        raise RuntimeError("Kymera returned invalid shutter or mirror readback")
    return shutter, mirror


def reconnect_kymera(device):
    state = _state(device)
    if state not in {"ON", "OFF", "STANDBY", "FAULT"}:
        raise RuntimeError(f"Kymera is {state}. Wait until it is idle.")
    if state == "ON":
        try:
            return _optics(device)
        except Exception as exc:
            # Do not replay an uncertain Tango call or close a busy SDK.
            if not _kymera_link_error(str(exc)):
                raise
        # A failed USB read can already have released the SDK handle.
        current = _state(device)
        if current == "ON":
            device.command_inout("turn_off")
            current = _state(device)
        if current not in {"OFF", "FAULT"}:
            raise RuntimeError("Kymera SDK close not confirmed")
    device.set_timeout_millis(240000)
    device.command_inout("turn_on")
    if _state(device) != "ON":
        raise RuntimeError("Kymera SDK did not open. Check its USB connection and power.")
    return _optics(device)


def _error(exc):
    if "SHAMROCK_COMMUNICATION_ERROR" in str(exc):
        return "Kymera USB communication failed (20201). Check USB and power before retrying."
    if "API_DeviceTimedOut" in str(exc) or "TRANSIENT_CallTimedout" in str(exc):
        return "Tango timed out. The command may still be running. Wait and refresh before retrying."
    errors = getattr(exc, "args", ())
    return str(getattr(errors[0], "desc", exc) if errors else exc).splitlines()[0][:240] or "No device reply"


def _reconnect(api, instrument, proxy, state):
    if instrument == "spectrograph":
        ky = proxy(api.KYMERA_DEVICE, 10000)
        shutter, mirror = reconnect_kymera(ky)
        wavelength = float(ky.read_attribute("wavelength_nm").value)
        grating = int(ky.read_attribute("grating").value)
        warnings = []
        if wavelength <= 0:
            warnings.append("Zero order. Set the central wavelength before measuring.")
        try:
            slit = ky.read_attribute("active_input_slit_um").value
            if slit is None:
                raise RuntimeError("Missing slit readback")
        except Exception as exc:
            if "Cannot identify the active Kymera input slit" not in str(exc):
                raise
            warnings.append("Active input slit not identified.")
        return {"message": f"Kymera · grating {grating} · {wavelength:g} nm · shutter {shutter} · mirror {mirror}",
                "warning": " ".join(warnings)}
    if instrument == "timing":
        dg = proxy(api.DG645_DEVICE, 10000)
        # recover uses the DS transport's built-in reconnect on a failed *IDN? query.
        dg.command_inout("recover")
        identity = str(dg.command_inout("scpi_query", "*IDN?")).strip()
        if _state(dg) != "ON" or "DG645" not in identity.upper():
            raise RuntimeError("DG645 identity not confirmed")
        return {"message": "DG645 connected · identity verified"}
    if instrument == "camera":
        if state.get("camera_backend", "dcam") != "dcam":
            raise RuntimeError("Select DCAM for this connection check.")
        camera = proxy(api.VD2_COORDINATOR_CCD, 8000)
        if _state(camera) != "ON" or camera.read_attribute("AcquisitionActive").value != False:
            raise RuntimeError("DCAM is not ready and idle. Check camera power and VD2 preparation.")
        # ReadMode opens a fresh C13410 USB handle, reads the head, then closes it.
        # The parked DCAM owner and its ROI must survive the head reconnect.
        mode = proxy(HEAD, 10000).command_inout("ReadMode")
        if mode not in {"Operate", "Focus"}:
            raise RuntimeError("Streak head mode not confirmed")
        return {"message": f"C13410 connected · {mode} · DCAM idle"}
    if instrument == "arduino":
        reading = api._flash_lamp.reconnect_monitor()
        if not reading.get("connected") or reading.get("mode") != "automatic":
            raise RuntimeError("Arduino did not confirm the new monitor connection")
        return {"message": "Arduino Ethernet monitor connected · STATUS verified"}
    raise ValueError("Unknown instrument")


def _kymera_shutter_fault(state):
    # GetState may also report a synthetic FAULT while the CCD is running.
    # Only recover an isolated Kymera failure after Live cleanup has finished.
    fault = state.get("error") or ""
    values = state.get("values") or {}
    return (state.get("prepared") is True and state.get("state") == "FAULT"
            and state.get("phase") == "fault" and state.get("frames") == 0
            and state.get("remaining_warmup_s") is None
            and values.get("dg_output") == "Standby" and values.get("delay_burst_mode") == "Off"
            and not state.get("preview_configuration") and not state.get("preview_configuration_pending")
            and _kymera_link_error(fault)
            and (KYMERA_UNAVAILABLE in fault or (
                "ShamrockGetShutter" in fault and "attribute shutter" in fault
                and "Could not stop VD2. Kymera:" in fault))
            and not any(tag in fault for tag in ("DG645:", "DG645 manual output:", "DCAM:", "API_DeviceTimedOut")))


def install_reconnect(api, proxy, status):
    @api.pump_probe_vd2_api.post("/reconnect/<instrument>")
    @api._serialized_vd2_mutation
    def reconnect_instrument(instrument):
        if not api.VD2_COORDINATOR_DEVICE:
            return jsonify(success=False, error="VD2 Tango coordinator is required"), 409
        if current_app.config.get("PYCONLYSE_REQUIRE_WEB_LOGIN"):
            from auth import browser_session
            claims = browser_session()
            if not claims or claims.get("password_change_required") or request.headers.get("Origin") != request.host_url.rstrip("/"):
                return jsonify(success=False, error="Sign in to Pyconlyse again."), 401
        commands = {
            "spectrograph": [(api.KYMERA_DEVICE, "turn_off"), (api.KYMERA_DEVICE, "turn_on"),
                             (api.VD2_COORDINATOR_DEVICE, "RefreshInstrumentValues"),
                             (api.VD2_COORDINATOR_DEVICE, "StopLive")],
            "camera": [(HEAD, "ReadMode")],
            "timing": [(api.DG645_DEVICE, "recover"), (api.DG645_DEVICE, "scpi_query")],
            "arduino": [(api._flash_lamp.target or "unconfigured", "STATUS")],
        }
        if instrument not in commands:
            return jsonify(success=False, error="Unknown VD2 instrument"), 404
        payload, rejected = api._mutation_payload(set())
        if rejected is not None:
            return rejected
        if payload:
            return jsonify(success=False, error="Reconnect takes no parameters"), 400
        blocked = api._approval_or_response("reconnect." + instrument,
            [api._target(*item) for item in commands[instrument]], {}, "vd2.reconnect", set())
        if blocked is not None:
            return blocked
        if api._protocol_hardware_phase() != "idle":
            return jsonify(success=False, error="Finish the current measurement first"), 409
        try:
            coordinator = proxy(api.VD2_COORDINATOR_DEVICE, 12000)
            before = status(coordinator)["coordinator"]
            recover_fault = instrument == "spectrograph" and _kymera_shutter_fault(before)
            if recover_fault:
                if _state(coordinator) != "FAULT":
                    return jsonify(success=False, error="VD2 state changed. Refresh before reconnecting."), 409
            elif before.get("phase") != "idle" or before.get("state") != "ON" or not before.get("prepared"):
                return jsonify(success=False, error="Prepare VD2 and stop Live before reconnecting"), 409
            if instrument in {"timing", "spectrograph"}:
                from pump_probe_v0_api import v0_uses_dg645
                if v0_uses_dg645(api.DG645_DEVICE):
                    return jsonify(success=False, error="DG645 is in use by Pump Probe V0"), 409
            detail = _reconnect(api, instrument, proxy, before)
            if instrument == "spectrograph":
                coordinator.command_inout("RefreshInstrumentValues")
            if recover_fault:
                after = status(coordinator)["coordinator"]
                if (not _kymera_shutter_fault(after) or after["error"] != before["error"]
                        or api._protocol_hardware_phase() != "idle" or _state(coordinator) != "FAULT"):
                    return jsonify(success=False, error="VD2 changed during Kymera recovery. Refresh status."), 409
                # StopLive releases the retained SDK handle without moving shutters.
                coordinator.command_inout("StopLive")
            result = status(coordinator)
            if recover_fault and result["coordinator"].get("state") != "ON":
                return jsonify(success=False, error="Kymera connected but VD2 did not confirm idle."), 503
            return jsonify(**result, reconnection=detail)
        except Exception as exc:
            return jsonify(success=False, error=_error(exc)), 503
