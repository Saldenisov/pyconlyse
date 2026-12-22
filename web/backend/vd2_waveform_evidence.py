"""Cross-check terminal photodiode reports after validating the waveform rows."""


def check_waveform_summary(h5, config, summary, traces, frames):
    """Reject contradictions before copying VD2 metadata into a sidecar."""
    recorded_mode = h5["metadata"].attrs.get("photodiode_mode")
    mode = config.get("photodiode_mode", recorded_mode or "off")
    group = h5.get("oscilloscope")
    report = summary.get("photodiode")
    if recorded_mode is not None and recorded_mode != mode:
        raise ValueError("VD2 photodiode mode conflicts with the recording")
    if mode == "off":
        if group is not None or traces or report is not None:
            raise ValueError("Unexpected WaveSurfer evidence with photodiode capture off")
        return

    if report is not None or mode == "auto":
        if (not isinstance(report, dict) or type(report.get("frames")) is not int
                or report["frames"] != traces or not isinstance(report.get("status"), str)
                or not isinstance(report.get("detail"), str)):
            raise ValueError("VD2 photodiode report does not match the verified traces")

    if mode in ("record", "correct"):
        # Older mandatory captures predate both the report and the group status.
        if (group is None or traces != frames or group.attrs.get("status", "complete") != "complete"
                or (report is not None and report["status"] != "complete")):
            raise ValueError("Incomplete mandatory WaveSurfer capture")
        return
    if mode != "auto":
        raise ValueError("Unknown VD2 photodiode mode")

    status = report["status"]
    if group is None:
        if traces or status not in ("not applicable", "unavailable"):
            raise ValueError("VD2 photodiode report requires a WaveSurfer recording")
        return

    stored = group.attrs.get("status")
    if stored == "unverified":
        # A trace length change stops automatic capture before appending the
        # offending row. The group stays unverified while the UI reports loss.
        if status == "unverified":
            return
        if (report["detail"] == "WaveSurfer trace length changed during recording"
                and traces < frames and status == ("partial" if traces else "unavailable")):
            return
        raise ValueError("VD2 photodiode report conflicts with unverified WaveSurfer capture")

    expected = "complete" if traces == frames else ("partial" if traces else "unavailable")
    if stored != expected or status != expected:
        raise ValueError("VD2 photodiode status conflicts with the verified WaveSurfer coverage")
