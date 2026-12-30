"""Treatment selection previews, averaged exports and bounds."""

import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
from treatment_preview_ranges import resolve_locked_ranges
from treatment_selection_averages import AverageAxis, average_table
from treatment_selection_frames import check_index
from utilities.dataio import ASCIIOpener, H5Opener


@dataclass(frozen=True)
class _Selection:
    role: str
    path: Path
    index: int
    info: object
    data: np.ndarray
    axes: object
    is_abs: bool = False
    calculated: bool = False


def _publish_average(path, payload):
    """Keep the previous text file visible until its replacement is complete."""
    staged = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent, mode="w", prefix=".selection-", suffix=".tmp", delete=False
        ) as stream:
            staged = Path(stream.name)
            np.savetxt(stream, payload, delimiter="\t", fmt="%1.3f")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(staged, path)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


class TreatmentSelection:
    def _selection_frame(self, session_id, path, index, first_abs):
        """Return file metadata, pixels, plot axes and the ABS reference flag.

        Desktop readers may return per-frame axes distinct from the file metadata.
        """
        opener = self._get_opener(path)
        if H5Opener is not None and isinstance(opener, H5Opener):
            info, data, is_abs = self._selection_frames.read(
                session_id, path, opener, index, first_abs
            )
            return info, data, info, is_abs

        is_abs = index % 2 == (0 if first_abs else 1)
        if session_id and isinstance(opener, ASCIIOpener) and path.suffix == ".dat":
            check_index(index, 1)
            try:
                info, data = opener.preview_map(path)
            except OSError as exc:
                raise ValueError(f"Could not read DAT file '{path}'") from exc
            return info, data, info, is_abs

        opener, info = self._get_opener_and_info(path)
        check_index(index, info.number_maps)
        measurement, comments = opener.read_map(path, index)
        if measurement is False:
            raise ValueError(comments or "Could not read selected map")
        return info, measurement.data, measurement, is_abs

    def _selection_source(self, session_id, session_state, *, for_export=False):
        """Use the displayed detector map or the session's calculated OD map."""
        active_data_type = str(session_state.get("active_data_type") or "").strip()
        if active_data_type == "OD":
            with self._lock:
                runtime = self._runtimes.get(session_id) if session_id else None
                if runtime and runtime["result"] is not None and runtime["result_info"] is not None:
                    source = runtime["result_source_path"]
                    if for_export and not source:
                        raise ValueError("No source path is available for the calculated OD result")
                    info = runtime["result_info"]
                    return _Selection(
                        "OD", Path(str(source or "calculated_od.dat")), 0, info,
                        np.asarray(runtime["result"], dtype=float), info, calculated=True,
                    )
            if for_export:
                raise ValueError("No calculated OD result is available to export")

        preview_state = session_state
        if active_data_type == "DAT" and session_state.get("dat_preview_path"):
            preview_state = {**session_state, "paths": {"DAT": session_state["dat_preview_path"]}}
        resolved_active_data_type, file_path = self._resolve_active_path(preview_state)
        map_index = int(session_state.get("map_index") or 0)
        first_abs = None
        if resolved_active_data_type == "ABS+BASE":
            first_abs = bool(session_state.get("first_map_with_electrons", True))
        info, pixels, axes, is_abs = self._selection_frame(
            session_id, file_path, map_index, first_abs
        )
        return _Selection(
            resolved_active_data_type, file_path, map_index, info,
            np.asarray(pixels, dtype=float), axes, is_abs,
        )

    def get_selection_view(
        self,
        session_state: Dict[str, object],
        session_id: Optional[str] = None,
        *,
        locked_ranges: Optional[Dict[str, object]] = None,
    ) -> Dict[str, object]:
        selected = self._selection_source(session_id, session_state)
        resolved_active_data_type = selected.role
        file_path, map_index = selected.path, selected.index
        data, info, axes = selected.data, selected.info, selected.axes
        wavelengths = np.asarray(axes.wavelengths, dtype=float)
        timedelays = np.asarray(axes.timedelays, dtype=float)
        time_scale = getattr(axes, "time_scale", getattr(info, "scaling_yunit", "")) or ""
        file_info = self._format_file_info(file_path, info, data.shape)
        if selected.calculated:
            file_info["number_maps"] = 1
        # VD2 fluorescence exports keep the calibrated direct-recording axis in µs.
        if resolved_active_data_type == "DAT" and re.search(r"_(?:fluo|fluorescence(?:_v\d+)?)\.dat$", file_path.name, re.I):
            time_scale = "us"
            file_info["measurement_type"] = "fluorescence"
            file_info["signal_unit"] = "counts"
        paths = session_state.get("paths") or {}
        sources = session_state.get("path_sources") or {}
        reference_source = None
        if resolved_active_data_type == "ABS":
            reference_source = sources.get("ABS") or paths.get("ABS")
        elif resolved_active_data_type == "ABS+BASE" and selected.is_abs:
            reference_source = sources.get("ABS+BASE") or paths.get("ABS+BASE")
        selection_state = session_state.get("selection")
        lock_status = None
        if locked_ranges is not None:
            locked_indexes, lock_status = resolve_locked_ranges(locked_ranges, wavelengths, timedelays, time_scale)
            if locked_indexes is not None:
                selection_state = locked_indexes
        cursor_state = self._normalize_selection(selection_state, data.shape)

        x1 = cursor_state["x1"]
        x2 = cursor_state["x2"]
        y1 = cursor_state["y1"]
        y2 = cursor_state["y2"]

        kinetics = self._finite_mean(data[x1:x2], axis=0)
        spectrum = self._finite_mean(data[:, y1:y2], axis=1)
        heatmap_sample, heatmap_wavelengths, heatmap_timedelays = self._downsample_heatmap(
            data,
            wavelengths,
            timedelays,
        )

        assigned_data_types = [
            data_type
            for data_type, assigned_path in (session_state.get("paths") or {}).items()
            if assigned_path
        ]
        if selected.calculated and session_state.get("v0_preview"):
            assigned_data_types = ["OD"]
        elif selected.calculated:
            assigned_data_types = ["OD", *assigned_data_types]
        if session_state.get("dat_preview_path"):
            assigned_data_types = ["DAT", *assigned_data_types]

        return {
            "selection_ready": True,
            "locked_ranges_status": lock_status,
            "active_data_type": resolved_active_data_type,
            "assigned_data_types": assigned_data_types,
            "map_index": map_index,
            "spectral_reference_source": reference_source,
            "spectral_reference": session_state.get("spectral_reference"),
            "file_info": file_info,
            "heatmap": {
                "z": self._finite_list(heatmap_sample),
                "wavelengths": heatmap_wavelengths.tolist(),
                "timedelays": heatmap_timedelays.tolist(),
            },
            "cursors": {
                "x1": x1,
                "x2": x2,
                "y1": y1,
                "y2": y2,
                "x1_value": float(wavelengths[x1]),
                "x2_value": float(wavelengths[min(x2, len(wavelengths) - 1)]),
                "y1_value": float(timedelays[y1]),
                "y2_value": float(timedelays[min(y2, len(timedelays) - 1)]),
            },
            "kinetics": {
                "x": timedelays.tolist(),
                "y": self._finite_list(kinetics),
                "time_scale": time_scale,
            },
            "spectrum": {
                "x": wavelengths.tolist(),
                "y": self._finite_list(spectrum),
            },
        }

    def export_selection_average(
        self,
        session_state: Dict[str, object],
        user_type: str,
        ranges_text: str,
        *,
        session_id: Optional[str] = None,
    ) -> Dict[str, object]:
        parsed_ranges = self._parse_average_ranges(ranges_text)
        if not parsed_ranges:
            raise ValueError(
                'Provide at least one range using "value+-range" or "value range", '
                'for example: "500+-10; 600+-5".'
            )

        if user_type not in ("kinetics", "spectra"):
            raise ValueError(f"Unsupported user_type '{user_type}'")

        selected = self._selection_source(session_id, session_state, for_export=True)
        file_path, axes = selected.path, selected.axes
        if user_type == "kinetics":
            variables = np.asarray(axes.wavelengths, dtype=float)
            x_values = np.asarray(axes.timedelays, dtype=float)
            axis = 0
            output_path = file_path.parent / f"{file_path.stem}_kinetics.txt"
        else:
            variables = np.asarray(axes.timedelays, dtype=float)
            x_values = np.asarray(axes.wavelengths, dtype=float)
            axis = 1
            output_path = file_path.parent / f"{file_path.stem}_spectra.txt"

        payload, normalized_ranges = average_table(selected.data, variables, x_values, axis, parsed_ranges)
        try:
            _publish_average(output_path, payload)
        except OSError as exc:
            raise ValueError(f"Could not save selection to '{output_path}': {exc}") from exc

        return {
            "user_type": user_type,
            "active_data_type": selected.role,
            "map_index": selected.index,
            "file_path": str(file_path),
            "output_path": str(output_path),
            "rows": int(payload.shape[0]),
            "cols": int(payload.shape[1]),
            "ranges": normalized_ranges,
        }

    @staticmethod
    def _parse_average_ranges(ranges_text: str) -> List[Tuple[float, float]]:
        parsed: List[Tuple[float, float]] = []
        for chunk in str(ranges_text or "").split(";"):
            item = chunk.strip()
            if not item:
                continue

            plus_minus_match = re.match(
                r"^\s*([-+]?\d*\.?\d+)\s*\+\-\s*([-+]?\d*\.?\d+)\s*$",
                item,
            )
            if plus_minus_match:
                center = float(plus_minus_match.group(1))
                width = abs(float(plus_minus_match.group(2)))
                parsed.append((center, width))
                continue

            parts = item.split()
            if len(parts) == 1:
                center = float(parts[0])
                parsed.append((center, 3.0))
                continue
            if len(parts) == 2:
                center = float(parts[0])
                width = abs(float(parts[1]))
                parsed.append((center, width))
                continue

            raise ValueError(
                f'Invalid range "{item}". Use "value+-range" or "value range".'
            )

        return parsed

    @staticmethod
    def _resolve_average_range_bounds(
        variables: np.ndarray,
        center: float,
        width: float,
    ) -> Optional[Tuple[int, int, float]]:
        return AverageAxis(variables).bounds(center, width)

    @classmethod
    def _normalize_selection(
        cls,
        selection_state: Optional[Dict[str, object]],
        data_shape: Tuple[int, int],
    ) -> Dict[str, int]:
        if len(data_shape) != 2:
            raise ValueError("Selection tools require 2D treatment data")

        selection_state = selection_state or {}
        x1, x2 = cls._normalize_bounds(
            selection_state.get("x1"),
            selection_state.get("x2"),
            int(data_shape[0]),
        )
        y1, y2 = cls._normalize_bounds(
            selection_state.get("y1"),
            selection_state.get("y2"),
            int(data_shape[1]),
        )
        return {"x1": x1, "x2": x2, "y1": y1, "y2": y2}

    @staticmethod
    def _normalize_bounds(start, end, length: int) -> Tuple[int, int]:
        if length <= 0:
            raise ValueError("Selection cannot be created for empty data")

        if length == 1:
            return 0, 1

        default_start = max(0, int(length * 0.2))
        default_end = min(length - 1, max(default_start + 1, int(length * 0.8)))

        start_idx = default_start if start is None else int(start)
        end_idx = default_end if end is None else int(end)

        start_idx = max(0, min(start_idx, length - 2))
        end_idx = max(1, min(end_idx, length - 1))
        if start_idx > end_idx:
            start_idx, end_idx = end_idx, start_idx
        if start_idx == end_idx:
            if end_idx < length - 1:
                end_idx += 1
            else:
                start_idx -= 1
        return start_idx, end_idx
