"""Read-only validation shared by V0 checkpoint discovery and continuation."""

import hashlib
import json
from dataclasses import dataclass

import h5py
import numpy as np

from pump_probe_v0_processing import OD_ALGORITHM, float32_detector_counts


@dataclass(frozen=True)
class Checkpoint:
    waves: np.ndarray
    delays: np.ndarray
    positions: np.ndarray
    counts: np.ndarray
    next_point: int | None
    next_shot: int | None
    parent: str
    status: str


def read_checkpoint(cls, source, config, expected_plan, expected_wavelengths=None):
    """Check all authoritative datasets before a child file can be created."""
    required = {"raw_data", "frame_counts", "wavelength_nm", "delay_ps", "position_mm",
                "raw_group_names", "od", "metadata/run_id",
                "metadata/raw_layout", "metadata/od_algorithm", "metadata/scan_plan_json",
                "metadata/scan_plan_fingerprint"}
    if any(name not in source for name in required):
        raise ValueError("Stopped run lacks resumable scan-plan metadata")
    status = cls._checkpoint_status(source)
    cls._check_checkpoint_plan(source, expected_plan)
    return _validate_slots(cls, source, config, expected_plan, status, expected_wavelengths, allow_full=False)


def read_terminal_slots(cls, source, config, plan):
    """Check a finished writer without making its completed shots resumable."""
    status = cls._text(source["metadata/run_status"][()])
    if status not in {"completed", "stopped", "fault"}:
        raise ValueError("Expected a finalized V0 recording")
    saved = _validate_slots(cls, source, config, plan, status, None, allow_full=True)
    if status == "completed" and saved.next_point is not None:
        raise ValueError("Completed run has missing shots")
    return saved


def _validate_slots(cls, source, config, expected_plan, status, expected_wavelengths, *, allow_full):
    groups = tuple(cls._text(v) for v in source["raw_group_names"])
    if (groups != tuple(cls.raw_groups) or cls._text(source["metadata/raw_layout"][()]) != cls.raw_layout
            or cls._text(source["metadata/od_algorithm"][()]) != OD_ALGORITHM):
        raise ValueError("Stopped run RAW layout or OD algorithm is incompatible")
    waves = np.asarray(source["wavelength_nm"], dtype=np.float64)
    delays = np.asarray(source["delay_ps"], dtype=np.float64)
    positions = np.asarray(source["position_mm"], dtype=np.float64)
    raw = source["raw_data"]
    counts = np.asarray(source["frame_counts"])
    if (waves.ndim != 1 or not waves.size or not np.isfinite(waves).all()
            or not cls._same_axis(delays, expected_plan.delays)
            or not cls._same_axis(positions, expected_plan.positions)
            or raw.shape != (len(delays), len(cls.raw_groups), expected_plan.shots_per_point, len(waves))
            or raw.dtype != np.dtype("float32")
            or source["od"].shape != (len(waves), len(delays))):
        raise ValueError("Stopped run axes, RAW dimensions or frame counts are invalid")
    if expected_wavelengths is not None and not cls._same_axis(waves, expected_wavelengths):
        raise ValueError("Stopped run wavelength axis differs from the active spectrometer")
    next_point, next_shot = cls._checkpoint_position(counts, expected_plan, allow_full=allow_full)
    counts = counts.astype(np.int32)
    if allow_full:
        validate_tango_transport(cls, source, config, counts, verify_derived=True)
    else:
        cls._validate_resume_extra(source, config, counts)
    parent = cls._text(source["metadata/run_id"][()])
    if not parent:
        raise ValueError("Stopped run has no parent run identity")
    return Checkpoint(waves, delays, positions, counts, next_point, next_shot, parent, status)


def raw_digest(frames):
    return hashlib.sha256(np.asarray(frames, dtype="<f4").tobytes()).hexdigest()


def validate_tango_transport(cls, source, config, counts, *, verify_derived=False):
    expected = cls.profile_fingerprint(config)
    if ("metadata/tango_profile_fingerprint" not in source
            or cls._text(source["metadata/tango_profile_fingerprint"][()]) != expected
            or "metadata/tango_profile_json" not in source
            or cls._text(source["metadata/tango_profile_json"][()]) != cls._json(config["tango_profile"])):
        raise ValueError("Continue requires exactly the same Tango profile and track mapping")
    if "transport/accepted" not in source or "transport/rejected" not in source:
        raise ValueError("Stopped Tango run lacks original transport records")
    committed = int(counts.sum())
    start = raw_hash_from(source, committed)
    accepted = source["transport/accepted"]
    # Only an open writer can leave one pending record after a committed prefix.
    if len(accepted) != committed and not (
        "metadata/run_status" not in source
        and len(accepted) == committed + 1 and f"{committed:08d}" in accepted
    ):
        raise ValueError("Accepted transport does not match the acquired RAW slots")

    checked_packets = {}
    raw = source["raw_data"]
    positions = source["position_mm"][...]
    delays = source["delay_ps"][...]
    if verify_derived:
        means, od = source["mean_spectra"], source["od"]
        if means.shape != (len(counts), len(cls.raw_groups), raw.shape[-1]):
            raise ValueError("Invalid mean spectra shape")
        spectra_sum = np.zeros(means.shape[1:], dtype=np.float64)
        od_sum = np.zeros(raw.shape[-1], dtype=np.float64)
    for index in range(committed):
        name = f"{index:08d}"
        if name not in accepted:
            raise ValueError("Acquired RAW slots lack original transport packets")
        envelope = _verified_envelope(cls, accepted[name], checked_packets)
        cls._validate_cycle_metadata(envelope.get("metadata", {}))
        point, shot = divmod(index, raw.shape[2])
        slot = envelope.get("raw_slot", {})
        if (type(slot.get("delay_index")) is not int or type(slot.get("shot_index")) is not int
                or (slot["delay_index"], slot["shot_index"]) != (point, shot)
                or envelope.get("tango_profile_fingerprint") != expected
                or envelope.get("raw_groups") != list(cls.raw_groups)
                or envelope.get("target_position_mm") != positions[point]
                or envelope.get("delay_ps") != delays[point]):
            raise ValueError("Stored transport RAW slot mapping is invalid")
        frames = float32_detector_counts(raw[point, :, shot, :])
        if (index >= start or "raw_sha256" in envelope) and envelope.get("raw_sha256") != raw_digest(frames):
            raise ValueError("Stored detector RAW hash mismatch")
        if verify_derived:
            # Reuse the rows just verified, in the same order as the live writer.
            spectra_sum += frames
            with np.errstate(invalid="ignore", over="ignore"):
                od_sum += cls._shot_od(frames)
            if shot + 1 == counts[point]:
                if (not np.array_equal((spectra_sum / (shot + 1)).astype(np.float32), means[point], equal_nan=True)
                        or not np.array_equal(od_sum / (shot + 1), od[:, point], equal_nan=True)):
                    raise ValueError(f"V0 final spectra or OD disagree with RAW at point {point}")
                spectra_sum.fill(0)
                od_sum.fill(0)
    if verify_derived:
        for point in np.flatnonzero(counts == 0):
            if not np.isnan(means[point]).all() or not np.isnan(od[:, point]).all():
                raise ValueError(f"V0 empty point {point} contains final data")
    for record in source["transport/rejected"].values():
        _verified_envelope(cls, record, checked_packets)


def raw_hash_from(source, committed):
    """Legacy cycles have no digest. Require it for all newly appended data."""
    if "metadata/raw_hash_from" not in source:
        return committed
    index = source["metadata/raw_hash_from"][()]
    if not isinstance(index, np.integer) or not 0 <= index <= committed:
        raise ValueError("Invalid RAW digest boundary")
    return int(index)


def _verified_envelope(cls, record, checked_packets):
    if "packet" not in record or "envelope_json" not in record or record["packet"].dtype != np.dtype("uint8"):
        raise ValueError("Invalid stored transport record")
    packet_dataset = record["packet"]
    address = h5py.h5o.get_info(packet_dataset.id).addr
    if address not in checked_packets:
        packet = packet_dataset[...].tobytes()
        checked_packets[address] = (hashlib.sha256(packet).hexdigest(), len(packet))
    packet_digest, packet_length = checked_packets[address]
    envelope = json.loads(cls._text(record["envelope_json"][()]))
    if (envelope.get("packet_sha256") != packet_digest or envelope.get("packet_size") != packet_length):
        raise ValueError("Stored transport packet hash/length mismatch")
    return envelope
