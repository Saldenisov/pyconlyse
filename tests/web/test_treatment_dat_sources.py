import sys
from pathlib import Path

from flask import Flask
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "web" / "backend"))
import vd2_project_manifest as project
from treatment_api import treatment_api


@pytest.fixture
def browser(tmp_path, monkeypatch):
    monkeypatch.setenv("PYCONLYSE_TREATMENT_ROOT", str(tmp_path))
    app = Flask(__name__)
    app.register_blueprint(treatment_api)
    return app.test_client()


def listing(browser, root):
    response = browser.get("/api/treatment/files", query_string={"folder": str(root)})
    assert response.status_code == 200
    return {f["name"]: f.get("source_h5_paths") for f in response.json["files"]}


def artifact(name, phase, h5):
    return {"id":name, "sample":"PS", "phase":phase, "status":"completed", "h5":{"path": "PS/" + h5}}


def test_dat_links_point_to_recorded_signal_not_latest_or_dark(tmp_path, browser):
    folder = tmp_path / "PS"
    folder.mkdir()
    manifest = tmp_path / project.MANIFEST_NAME
    sample = {"name":"PS", "folder":"PS", "phases":{},
              "paired_runs":[{"job_id":n,"status":"completed","h5":{"path":"PS/" + n + ".h5"}}
                             for n in ("first","last")],
              "treatments":[{"dat":{"path":"avg.dat"}, "artifact_ids":{"ABS+BASE":"first","NOISE":"bg"}},
                            {"dat":{"path":"PS/other.dat"}, "artifact_ids":{"ABS":"a","BASE":"b","NOISE":"bg"}}]}
    data = {"schema":project.SCHEMA, "version":1,"project_id":"project","samples":{"PS":sample},
            "artifacts":{"a":artifact("a","ABSORPTION","ABS.h5"),"b":artifact("b","BASE","BASE.h5"),
                         "bg":artifact("bg","BRUIT","BRUIT.h5"),
                         "f":dict(artifact("f","FLUORESCENCE",".versions/FLUORESCENCE/2/FLUORESCENCE.h5"),
                                  dat_paths={"fluorescence":r"E:\original\result.dat"})}}
    project._write(manifest, data)
    for name in ("avg.dat","PS/other.dat","result.dat","unknown.dat"):
        (tmp_path / name).touch()
    rows = listing(browser,tmp_path)
    assert rows["avg.dat"] == [str(folder / "first.h5")]
    assert rows["result.dat"] == [str(folder / ".versions/FLUORESCENCE/2/FLUORESCENCE.h5")]
    assert rows["unknown.dat"] is None
    assert listing(browser,folder)["other.dat"] == [str(folder / "ABS.h5"),str(folder / "BASE.h5")]
    sample["treatments"].append({"dat":{"path":"avg.dat"},"artifact_ids":{"ABS+BASE":"last"}})
    project._write(manifest,data)
    assert listing(browser,tmp_path)["avg.dat"] == []
    manifest.write_text("invalid",encoding="utf-8")
    assert listing(browser,tmp_path)["avg.dat"] is None
