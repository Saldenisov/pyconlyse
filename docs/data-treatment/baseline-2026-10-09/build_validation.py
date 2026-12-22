"""Reconcile source hashes, selected graph UIDs and unmodified native captures."""

import csv
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent
BG = Path(r"C:\dev\TRANCON\dependecies\BG_corrSD.vi")
CALLER = Path(r"C:\dev\TRANCON\Classes\Control\Control-Client\BG correction.vi")
SG = Path(r"C:\Program Files (x86)\National Instruments\LabVIEW 2020\vi.lib\Analysis\3filter.llb\Savitzky-Golay Filter (DBL).vi")
EXPECTED = {
    BG: "fd598d757b70af95e25020ccb759d963e7dee0a35e887c51a4bc9ed027b73e39",
    CALLER: "4147f59abe781cd41f3e70e3f1fee7dc4c50a81fe616c25906d4f9d6bc46f67e",
    SG: "8bf46ea080f91ff1aae9d3b7c67bfb26c3ce1fd59b5393f1665f7b857752a487",
}
EXPORTS = {
    BG: ROOT / "upstream-baseline.json",
    CALLER: Path(r"C:\dev\TRANCON-analysis\reports\client-corpus\Classes__Control__Control-Client__BG_correction.vi.json"),
}
SELECTED_UIDS = {
    BG: [257, 1579, 1607, 1778, 990, 43, 77, 1444, 2207, 200],
    CALLER: [8374, 1008, 2307, 2806, 815, 8204, 8304, 310],
}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def collect_uids(value):
    found = set()
    if isinstance(value, dict):
        if "uid" in value:
            found.add(str(value["uid"]))
        for child in value.values():
            found.update(collect_uids(child))
    elif isinstance(value, list):
        for child in value:
            found.update(collect_uids(child))
    return found


observations = {
    "BG_corrSD_Aver_full.png": ("Aver default case, initial native viewport", "1444;2207", ""),
    "BG_corrSD_Aver_visible.png": ("Native Aver wires with Data and pixel labels visible", "43;77;1444;2207", ""),
    "BG_corrSD_Aver_background_indexing.png": ("Background tunnel menu: Disable Indexing; auto-indexing enabled", "2207;2380;2377", "791,160"),
    "BG_corrSD_SG_visible.png": ("SG globals wired to filter; filtered vector to subtraction loop", "1444;200;800;829", ""),
    "BG_corrSD_SG_background_passthrough.png": ("Background tunnel menu: Enable Indexing; auto-indexing disabled", "200;1321;601", "1045,199"),
    "BG_corrSD_SG_dependency_panel.png": ("Caller and opened NI SG dependency panel; defaults are not caller values", "", ""),
    "SG_DBL_dependency_panel.png": ("NI SG panel: side points 6, order 3 saved/displayed; caller globals override", "", ""),
    "SG_DBL_dependency_wires.png": ("NI SG arithmetic and numerical library call; no execution", "", ""),
    "BG_correction_Change_true.png": ("Change True contains OD setter and name/comment/saved refresh chain", "2307;2806;815;310", ""),
    "BG_correction_Change_false.png": ("Change False passthrough; preview precedes branch", "1008;2307", ""),
}

sources = []
for source, expected in EXPECTED.items():
    actual = sha(source)
    if actual != expected:
        raise RuntimeError(f"Source changed: {source}: {actual} != {expected}")
    sources.append({"path": str(source), "sha256": actual, "matches_preinspection_source": True})

uid_checks = []
for source, export in EXPORTS.items():
    data = json.loads(export.read_text(encoding="utf-8-sig"))
    available = collect_uids(data["body"])
    missing = sorted(set(map(str, SELECTED_UIDS[source])) - available)
    if missing:
        raise RuntimeError(f"Missing source-scoped graph UIDs for {source}: {missing}")
    uid_checks.append({"source": str(source), "export": str(export), "export_sha256": sha(export), "uids": SELECTED_UIDS[source], "missing": missing})

# Sky returns native JPEG pixels. Correct initial extension without re-encoding.
native_root = (ROOT / "native").resolve()
for old in native_root.glob("*.png"):
    destination = old.with_suffix(".jpg").resolve()
    if not destination.is_relative_to(native_root) or destination.exists():
        raise RuntimeError(f"Unsafe or conflicting capture rename: {destination}")
    if Image.open(old).format != "JPEG":
        raise RuntimeError(f"Unexpected capture format: {old}")
    before = sha(old)
    old.rename(destination)
    if sha(destination) != before:
        raise RuntimeError(f"Capture bytes changed: {destination}")
observations = {name.replace(".png", ".jpg"): value for name, value in observations.items()}
rows = []
native_files = sorted(native_root.glob("*.jpg"))
if set(path.name for path in native_files) != set(observations):
    raise RuntimeError("Native screenshot manifest does not cover all captures")
for path in native_files:
    with Image.open(path) as capture:
        if capture.format != "JPEG":
            raise RuntimeError(f"Not a JPEG: {path}")
        width, height = capture.size
    if path.name.startswith("SG_DBL_"):
        source = SG
        title = "NI_AALBase.lvlib:Savitzky-Golay Filter (DBL).vi"
    elif path.name.startswith("BG_correction_"):
        source = CALLER
        title = "Control-Client.lvclass:BG correction.vi Block Diagram on TRANCON.lvproj/My Computer"
    else:
        source = BG
        title = "BG_corrSD.vi Block Diagram on TRANCON.lvproj/My Computer"
    observation, uids, tunnel_pixel = observations[path.name]
    rows.append({
        "file": str(path), "sha256": sha(path), "width": width, "height": height,
        "file_saved_at_utc": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
        "source": str(source), "source_sha256": EXPECTED[source], "window_title": title,
        "source_scoped_uids": uids, "tunnel_pixel_xy": tunnel_pixel,
        "observation": observation, "native_capture": True, "image_modified": False,
        "vi_run": False, "vi_saved": False, "hardware_io": False,
    })
with (ROOT / "native-manifest.csv").open("w", newline="", encoding="utf-8") as stream:
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)

report_path = ROOT / "TRANCON_BASELINE_GRAPHS_2026-10-09.md"
report = report_path.read_text(encoding="utf-8").replace(".png", ".jpg")
for key, filename in (("BASELINE", "baseline.mmd"), ("PREVIEW", "preview-apply.mmd")):
    graph = (ROOT / filename).read_text(encoding="utf-8").strip()
    start, end = f"<!-- graph:{key}:begin -->", f"<!-- graph:{key}:end -->"
    inserted = f"{start}\n```mermaid\n{graph}\n```\n{end}"
    placeholder = "{{" + key + "_GRAPH}}"
    if placeholder in report:
        report = report.replace(placeholder, inserted)
    else:
        report, count = re.subn(re.escape(start) + r".*?" + re.escape(end), lambda _: inserted, report, flags=re.S)
        if count != 1:
            raise RuntimeError(f"Missing graph marker {key}")
report_path.write_text(report, encoding="utf-8")

test_log = ROOT / "static-subset-tests.log"
if "4 passed" not in test_log.read_text(encoding="utf-8-sig"):
    raise RuntimeError("Focused subset test receipt missing")
result = {
    "date": "2026-10-09", "sources": sources, "source_mismatches": 0,
    "selected_graph_uid_checks": uid_checks,
    "native_screenshots": len(rows), "native_image_changes": 0,
    "native_wire_confirmed": {"Aver_background_indexing": True, "SG_background_passthrough": True, "preview_before_change_guard": True, "OD_setter_in_True_only": True},
    "native_numeric_execution": False, "numeric_equivalence": False,
    "hardware_io": False, "VI_saved": False,
    "parser_warnings_retained": str(ROOT / "static-baseline-parser.log"),
    "focused_subset_tests_passed": 4, "test_log_sha256": sha(test_log),
    "subset_patch_sha256": sha(ROOT / "static-subset-fix.patch"),
    "subset_patch_replay_receipt_sha256": sha(ROOT / "static-subset-patch-check.log"),
    "static_contract_sha256": sha(ROOT / "static-contract.json"),
    "static_evidence_sha256": sha(ROOT / "static-evidence.csv"),
    "full_VI_codegen_qualified": False, "Web_V0_baseline_qualified": False,
}
(ROOT / "validation.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps({"sources": len(sources), "source_mismatches": 0, "graph_uids": sum(map(len, SELECTED_UIDS.values())), "native_screenshots": len(rows), "subset_tests_passed": 4, "numeric_equivalence": False}))
