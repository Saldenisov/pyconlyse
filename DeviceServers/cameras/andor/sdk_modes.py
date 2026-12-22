"""Translate Newton settings into SDK2 calls. The caller owns the lifecycle lock."""

from typing import Protocol


class ImageGeometry(Protocol):
    offsetX_value: int
    offsetY_value: int
    current_width: int
    current_height: int
    binning_horizontal_value: int
    binning_vertical_value: int


class AmplifierSettings(Protocol):
    ad_channel_value: int
    gain_value: int
    oamp_value: int
    hsspeed_value: int


class AcquisitionTiming(Protocol):
    current_acquisition_mode: str
    n_kinetics: int
    n_average: int
    kinetic_time_local: float
    accumulate_time_local: float


def apply_read_mode(camera, read_mode: str, controls: dict, geometry: ImageGeometry) -> None:
    if read_mode == "multi_track":
        number, height, offset = tuple(controls.get("MultiTrack", (2, 1, 0)))
        camera.setup_multi_track_mode(
            number=max(1, int(number)),
            height=max(1, int(height)),
            offset=max(0, int(offset)),
        )
    elif read_mode == "single_track":
        center, width = tuple(controls.get("SingleTrack", (0, 1)))
        camera.setup_single_track_mode(
            center=max(0, int(center)),
            width=max(1, int(width)),
        )
    elif read_mode == "image":
        camera.setup_image_mode(
            hstart=int(geometry.offsetX_value),
            hend=int(geometry.offsetX_value + geometry.current_width),
            vstart=int(geometry.offsetY_value),
            vend=int(geometry.offsetY_value + geometry.current_height),
            hbin=int(geometry.binning_horizontal_value),
            vbin=int(geometry.binning_vertical_value),
        )
    else:
        camera.set_read_mode(read_mode)


def apply_amplifier_mode(camera, controls: dict, defaults: AmplifierSettings) -> None:
    channel = controls.get("ADChannel", defaults.ad_channel_value)
    preamp = controls.get("PreAmpGain", defaults.gain_value)
    hsspeed_value = controls.get("HSSpeed", (defaults.oamp_value, defaults.hsspeed_value))
    if isinstance(hsspeed_value, (tuple, list)):
        oamp = hsspeed_value[0] if len(hsspeed_value) >= 1 else defaults.oamp_value
        hsspeed = (
            hsspeed_value[1] if len(hsspeed_value) >= 2 else defaults.hsspeed_value
        )
    else:
        oamp = defaults.oamp_value
        hsspeed = hsspeed_value

    camera.set_amp_mode(
        channel=int(channel),
        oamp=int(oamp),
        hsspeed=int(hsspeed),
        preamp=int(preamp),
    )


def apply_acquisition_mode(camera, timing: AcquisitionTiming) -> None:
    acq_mode = str(timing.current_acquisition_mode)
    if acq_mode == "kinetic":
        camera.setup_kinetic_mode(
            num_cycle=max(1, int(timing.n_kinetics)),
            cycle_time=float(timing.kinetic_time_local or 0.0),
            num_acc=max(1, int(timing.n_average)),
            cycle_time_acc=float(timing.accumulate_time_local or 0.0),
        )
    elif acq_mode == "accum":
        camera.setup_accum_mode(
            num_acc=max(1, int(timing.n_average)),
            cycle_time_acc=float(timing.accumulate_time_local or 0.0),
        )
    elif acq_mode == "fast_kinetic":
        camera.setup_fast_kinetic_mode(
            num_acc=max(1, int(timing.n_kinetics)),
            cycle_time_acc=float(timing.accumulate_time_local or 0.0),
        )
    elif acq_mode == "cont":
        camera.setup_cont_mode(cycle_time=float(timing.kinetic_time_local or 0.0))
    else:
        camera.set_acquisition_mode(acq_mode)
