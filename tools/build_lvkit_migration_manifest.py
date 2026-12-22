"""Export the local project evidence as input data for `lvkit verify`."""

from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path

from DeviceServers.control.elyse_acq.vi_simulation.deviation_helpers import (
    compare_line_cluster,
)
from qualify_acq_lvkit import differential_fixtures
from validate_acq_deviation_helpers import PROFILES

REPO = Path(__file__).resolve().parents[1]


def artifact(path: Path, sha256: str) -> dict[str, str]:
    return {"path": str(path), "sha256": sha256}


def value(item):
    if isinstance(item, tuple):
        return {"$tuple": [value(element) for element in item]}
    if isinstance(item, float) and not math.isfinite(item):
        return {"$float": str(item)}
    return item


def comparison_checks(acq: Path):
    source_folder = acq / "offline/extracted/ACQUISITION_VIs"
    names = {
        "direct": ("voie_directe_entrée", "voie_directe_sortie"),
        "deviated": ("voie_déviée_in", "voie_déviée_out"),
    }
    for mode, (input_name, output_name) in names.items():
        profile = PROFILES[mode]
        cases = []
        for i, (threshold, cluster) in enumerate(
            differential_fixtures(profile["channels"])
        ):
            expected = compare_line_cluster(cluster, threshold, direct=mode == "direct")
            case = {
                "inputs": {
                    "ecart_lu__écrit_": value(threshold),
                    input_name: value(cluster),
                },
                "output": {output_name: value(expected)},
            }
            if i == 1:
                case["writes"] = [
                    [output_name, value(cluster)],
                    [output_name, value(expected)],
                ]
            cases.append(case)
        yield {
            "kind": "python",
            "name": f"Acquisition {mode} comparison",
            "source": artifact(source_folder / profile["member"], profile["sha256"]),
            "frames": ["0", "1"],
            "cases": cases,
        }


def manifest(acq: Path, trancon: Path) -> dict:
    extracted = acq / "offline/extracted"
    reviewed = extracted / "ACQUISITION_VIs_verified"
    sup_vi = REPO / "Supervision/extracted/PILOTAGE_ELYSE_SUP/SUPERVISION_VIs"
    sup_images = REPO / "Supervision/analysis/screenshots"
    acq_images = acq / "runs/20260922-085500-+0200/images"
    archive_inventory = json.loads(
        (extracted / "chr62000_VIs/extraction_manifest.json").read_text(
            encoding="utf-8"
        )
    )
    archive = acq / "source/10.20.30.10/chr62000/chr62000.llb"
    members = {m["name"]: m["sha256"] for m in archive_inventory["members"]}
    task = trancon / "Classes/DAQmxTasks"
    checks = [
        {
            "kind": "query",
            "name": "Acquisition stop is read in five loops",
            "sources": [
                artifact(
                    reviewed / "0_ACQ_ELYSE.vi",
                    "053dd2409dc27bd8587b3c5905dc346431bdef2aa394d3d3409a047fc568b815",
                )
            ],
            "load_mode": "none",
            "evidence": [
                artifact(
                    acq_images / "EV-ACQ-0012-runtime-parallel-loops-overview.png",
                    "5d6cb4ebbee37c1612049887b7da44fa399de4e58a7da3cae1064b64d2abbec3",
                )
            ],
            "sql": (
                "SELECT substr(parent_uid, length(vi_path)+3), "
                "substr(variable_id, length(vi_path)+3) FROM node "
                "WHERE kind='local_variable' AND name='stop' "
                "AND variable_access='read' "
                "ORDER BY 1"
            ),
            "rows": [
                [uid, "1734"] for uid in ["102", "203", "20601", "47483", "59483"]
            ],
        },
        {
            "kind": "query",
            "name": "Supervision Faraday event source",
            "sources": [
                artifact(
                    sup_vi / "0_SUP_ELYSE.vi",
                    "2257c86ff6285e1e144bcc5039b4ca5455a34e0db95b8a15d4da8503c3a8686b",
                )
            ],
            "load_mode": "none",
            "evidence": [
                artifact(
                    sup_images / "0_SUP_ELYSE_outer_frame_2_event_case_04_full.png",
                    "676ae8699713d70008e22ecffeb965ee57231a2962a0e125e8c2b61221cc2448",
                )
            ],
            "sql": (
                "SELECT frame, type_code, source_ddo_uid, "
                "substr(source_terminal_id, length(vi_path)+3) FROM event_source "
                "WHERE frame=4 AND substr(structure_uid, length(vi_path)+3)='5909'"
            ),
            "rows": [[4, 1073741826, "30328", "30376"]],
        },
        {
            "kind": "query",
            "name": "TRANCON same-named VIs",
            "sources": [
                artifact(
                    task / "Read Value.vi",
                    "2f529759bd424ca53e439ca82138d64f1648a262a3d611dafef78e8440dccfd9",
                ),
                artifact(
                    task / "DAQmxTaskAICurrent/Read Value.vi",
                    "eb1f08457c1b16d8bea3410ddb1235ac0aa2fd590919be92e68541639dc97ce8",
                ),
            ],
            "load_mode": "none",
            "sql": "SELECT count(DISTINCT path) FROM vi WHERE name = 'Read Value.vi'",
            "rows": [[2]],
        },
        {
            "kind": "archive",
            "name": "Vendor LLB inventory",
            "source": artifact(archive, archive_inventory["source_sha256"]),
            "members": members,
        },
        {
            "kind": "dependencies",
            "name": "Acquisition vendor dependencies",
            "source": artifact(
                reviewed / "1_Focales ON.vi",
                "c1655c84a782ca76f835aa25949d251a14400f408aa1916a8dd82cfd0b4ce070",
            ),
            "expected": [
                {
                    "match": {
                        "recorded_path": f"<instrlib>/chr62000/chr62000.llb/{name}"
                    },
                    "fields": {"status": "resolved", "sha256": members[name]},
                }
                for name in [
                    "chr62000 Close.vi",
                    "chr62000 Initialize.vi",
                    "chr62000 Set Current.vi",
                    "chr62000 Set Output.vi",
                    "chr62000 Set Voltage.vi",
                ]
            ],
        },
        *comparison_checks(acq),
    ]
    return {"version": 1, "checks": checks}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--acquisition",
        type=Path,
        default=Path(
            os.environ.get("ELYSE_ACQ_EVIDENCE_ROOT", r"C:\dev\ELYSE-ACQ-analysis")
        ),
    )
    parser.add_argument(
        "--trancon",
        type=Path,
        default=Path(os.environ.get("TRANCON_EVIDENCE_ROOT", r"C:\dev\TRANCON")),
    )
    args = parser.parse_args()
    data = manifest(args.acquisition.resolve(), args.trancon.resolve())
    args.output.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
