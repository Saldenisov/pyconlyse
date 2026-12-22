"""A loadable scan settings file beside the live RAW checkpoint."""

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


def build_run_settings(config, plan, run_id, checkpoint, started):
    settings = config.get("settings") or {}
    tango_plan = config.get("tango_run_plan") or {}
    profile = config["tango_profile"]
    conditions = config.get("run_conditions") or {}
    quality = profile.get("reference_quality")
    return {
        "version": 1,
        "experiment": "pump-probe-v0",
        "settings": {
            "scanStartPs": settings.get("scan_start_ps", plan.delays[0]),
            "delayStepPs": settings.get("delay_step_ps", plan.delays[1] - plan.delays[0]),
            "pointCount": len(plan.delays),
            "pulsesPerPoint": plan.shots_per_point,
            "realZeroPs": plan.real_zero_ps,
            "delayPointsPs": settings.get("delay_points_ps", list(plan.delays)),
        },
        "qualityFilter": {"enabled": bool(quality), "maxMod": str(quality["max_mod"] if quality else 5)},
        "diagnosticDark": bool(profile.get("diagnostic_dark")),
        "data": {"sampleName": config.get("sample_name", ""),
                 "folderPath": (tango_plan.get("output_context") or {}).get("output_dir", "")},
        "sampleStage": conditions.get("sample_stage"),
        "hardware": config.get("hardware_config", {}),
        "scanPlan": plan.to_dict(),
        "tangoProfile": profile,
        "conditions": conditions,
        "dg645": config.get("dg645_timing", tango_plan.get("dg645")),
        "run": {"id": run_id, "status": "in_progress", "started_utc": started,
                "checkpoint": Path(checkpoint).name},
    }


def finish_run_settings(manifest, h5_path, status, finished, error, counts, parent, next_point, next_shot):
    """Use the same terminal evidence in the live settings writer and offline repair."""
    filename = Path(h5_path).name
    manifest["run"].update(
        status=status, finished_utc=finished, error=str(error),
        h5=filename, frame_counts=counts, parent_run_id=parent,
        next_point_index=next_point, next_shot_index=next_shot,
        checkpoint=filename if status in {"stopped", "fault"} and next_point is not None else None,
    )


def write_run_settings(path, manifest):
    """Keep the previous complete document if publishing a replacement fails."""
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False,
                                prefix=f".{path.stem}.", suffix=".tmp") as handle:
            temporary = Path(handle.name)
            json.dump(manifest, handle, indent=2, ensure_ascii=False, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
