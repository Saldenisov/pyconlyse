"""Validate a VD2 paired run before creating a worker or accessing hardware."""

from dataclasses import dataclass
import math
from pathlib import Path

from vd2_measurement_protocol import Vd2MeasurementProtocol
from vd2_paired_analysis import DetectorROI
from vd2_paired_kinetics import METHODS, SpectralBand
from vd2_paired_spectral import METHOD as SPECTRAL_METHOD, PRECISION_AXES
from vd2_project_manifest import is_bruit_id


MAX_PAIRS = 10_000
TRIGGER_SOURCES = {"internal": 0, "external_rising": 1, "external_falling": 2}


def target_error(value):
    if type(value) not in {int, float} or not math.isfinite(value) or not 0 < value <= 1000:
        raise ValueError("Target error must be above 0 and at most 1000 mOD")
    return float(value)


@dataclass(frozen=True)
class PairedRequest:
    output_root: str
    sample_name: str
    reuse_bruit: str
    mode: str
    first_map_with_electrons: bool
    pair_limit: int | None
    target_mod: float | None
    trigger_source: str
    roi: DetectorROI | None
    band: SpectralBand | None = None
    method: str = "mean_pair_od"
    sam_surface_percent: float = 3.0
    native_sequence: bool = False
    sample_description: str = ""
    delay_range: tuple[float, float] | None = None
    precision_axis: str = "kinetics"
    guided: bool = False
    reference_calibration_key: str | None = None
    sample_voice: dict | None = None
    photodiode_mode: str = "off"
    expected_mcp_gain: int | None = None
    cherenkov: dict | None = None

    @classmethod
    def from_payload(cls, payload, allowed_root):
        photodiode = payload.get("photodiode_mode", "off")
        if photodiode not in ("off", "auto", "record", "correct"):
            raise ValueError("Select a valid photodiode capture mode")
        mode = payload["mode"]
        if mode not in ("fixed", "precision"):
            raise ValueError("Choose fixed pairs or ROI precision")
        first = payload["first_map_with_electrons"]
        if type(first) is not bool:
            raise ValueError("Select whether the first frame has electrons")
        limit = payload["pair_limit"]
        if not (mode == "precision" and limit is None) and (type(limit) is not int or not 1 <= limit <= MAX_PAIRS):
            raise ValueError(f"Pair limit must be an integer between 1 and {MAX_PAIRS}")
        source = payload["trigger_source"]
        if source not in tuple(TRIGGER_SOURCES):
            raise ValueError("Select a supported 5 Hz trigger source")
        if type(payload["output_root"]) is not str or type(payload["sample_name"]) is not str:
            raise ValueError("Select a project folder and sample name")
        root = allowed_root(payload["output_root"])
        run = Vd2MeasurementProtocol._build_request("ABSORPTION", 2 * (limit or 1), root, payload["sample_name"],
                                                   payload.get("sample_description", ""), sample_voice=payload.get("sample_voice"),
                                                   expected_mcp_gain=payload.get("expected_mcp_gain"))
        folder = Path(run.output_root).resolve()
        if not folder.is_dir() or not (folder / run.run_name).resolve().is_relative_to(folder):
            raise ValueError("Sample path must be inside an existing project folder")
        noise = payload["reuse_bruit"]
        if noise not in ("latest", "none") and not is_bruit_id(noise):
            raise ValueError("Select a supported Noise Source")
        roi = DetectorROI.from_payload(payload["roi"]) if payload["roi"] is not None else None
        method = payload.get("method", "mean_pair_od")
        band_payload = payload.get("band")
        axis, delay = "kinetics", None
        if method == SPECTRAL_METHOD and isinstance(band_payload, dict):
            band_payload = band_payload.copy()
            axis = band_payload.pop("precision_axis", axis)
            delay = band_payload.pop("delay_range", delay)
        band = SpectralBand.from_payload(band_payload) if band_payload is not None else None
        if method not in (*METHODS, SPECTRAL_METHOD) or (band is None and method != "mean_pair_od"):
            raise ValueError("Choose an OD method and a calibrated spectral band")
        if axis not in PRECISION_AXES:
            raise ValueError("Select kinetics, spectrum, or both for the precision target")
        if delay is not None:
            if (not isinstance(delay, (tuple, list)) or len(delay) != 2
                    or any(type(value) not in (int, float) or not math.isfinite(value) for value in delay)
                    or delay[0] >= delay[1]):
                raise ValueError("Enter an increasing, finite delay range")
            delay = tuple(map(float, delay))
        surface = payload.get("sam_surface_percent", 3.0)
        if type(surface) not in (int, float) or not math.isfinite(surface) or not 0 < surface <= 100:
            raise ValueError("SAM surface threshold must be above 0 and at most 100%")
        if mode == "precision" and roi is None and band is None:
            raise ValueError("Select a calibrated spectral band or a camera ROI")
        threshold = target_error(payload["target_mod"]) if mode == "precision" else None
        return cls(
            output_root=str(folder),
            sample_name=run.run_name,
            reuse_bruit=noise,
            mode=mode,
            first_map_with_electrons=first,
            pair_limit=limit,
            target_mod=threshold,
            trigger_source=source,
            roi=roi,
            band=band,
            method=method,
            sam_surface_percent=float(surface),
            native_sequence=mode == "fixed",
            sample_description=run.sample_description,
            delay_range=delay,
            precision_axis=axis,
            sample_voice=run.sample_voice,
            photodiode_mode=photodiode,
            expected_mcp_gain=run.expected_mcp_gain,
        )
