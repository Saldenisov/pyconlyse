"""Read the SDK configuration used to identify a V0 acquisition."""

import numpy as np


def read_configuration(camera, *, aborted, wavelengths, axis_source, armed_amplifier=None, unsupported_errors=()):
    """Caller holds the lifecycle lock. Never write camera settings during readback."""
    active = bool(camera.acquisition_in_progress()) and not aborted
    try:
        amplifier = list(camera.get_amp_mode())
    except Exception as exc:
        amplifier = armed_amplifier
        # SDK2 rejects GetPreAmpGain during acquisition. This snapshot is
        # captured immediately before arming, after applying the settings.
        if not active or amplifier is None or "DRV_ACQUIRING" not in str(exc):
            raise
    for method in ("get_frames_status", "get_new_images_range", "read_multiple_images"):
        if not callable(getattr(camera, method, None)):
            raise RuntimeError(f"SDK wrapper lacks indexed read API {method}")
    buffer_size = int(camera.get_frames_status().buffer_size)
    height, width = map(int, camera.get_data_dimensions())
    axis = np.asarray(wavelengths, dtype=np.float64)
    if axis.shape != (width,):
        raise RuntimeError("V0 calibrated axis does not match fresh SDK width")

    def optional_read(method_name):
        method = getattr(camera, method_name, None)
        if not callable(method):
            return {"method_present": False, "value": None}
        try:
            return {"method_present": True, "value": method()}
        except unsupported_errors as exc:
            # Non-EM models expose the SDK2 gain getter but reject this
            # capability. Preserve that distinction in the fingerprint.
            # Communication/SDK failures must still invalidate freshness.
            return {"method_present": True, "value": None,
                    "unsupported": True, "reason": str(exc)}

    configuration = {
        "trigger_mode": str(camera.get_trigger_mode()),
        "read_mode": str(camera.get_read_mode()),
        "acquisition_mode": str(camera.get_acquisition_mode()),
        "track_count": height, "width": width,
        "exposure_seconds": float(camera.get_exposure()),
        "multi_track": list(camera.get_multi_track_mode_parameters()),
        "amplifier": list(amplifier),
        "indexed_buffer_size": buffer_size,
        "wavelengths": axis.tolist(), "axis_source": axis_source,
        # SDK2 get_roi exposes the stored image-mode ROI. Active multi-track
        # sampling is described by multi_track and data dimensions above.
        "image_mode_roi": optional_read("get_roi"),
        "emccd_gain": optional_read("get_EMCCD_gain"),
        "vertical_shift_speed": optional_read("get_vsspeed"),
        "horizontal_shift_speed": optional_read("get_hsspeed"),
        "image_indexing": optional_read("get_image_indexing"),
    }
    return configuration, active
