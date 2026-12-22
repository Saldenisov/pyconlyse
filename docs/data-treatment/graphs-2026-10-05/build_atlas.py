"""Render compact TRANCON behavior graphs; retain source/UID qualification.

These are reduced behavior graphs, not native diagrams or a runtime trace.
Graph edges may aggregate several wires/calls; edge_kind records that boundary.
"""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
DOCS = HERE.parent
LEDGERS = [
    DOCS / "TRANCON_CLIENT_DATAFLOW_EVIDENCE_2026-10-05.csv",
    DOCS / "TRANCON_EXPERIMENT_LIFECYCLE_2026-10-05.csv",
    DOCS / "TRANCON_PROCESSING_INVENTORY_2026-10-05.csv",
]


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def walk(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk(child)


sources = {}
for ledger in LEDGERS:
    with ledger.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            vi = row["source_absolute"]
            export = row.get("report_absolute") or row.get("export_absolute")
            if not vi or not export:
                continue
            record = {
                "source_absolute": vi,
                "source_sha256": row.get("source_sha256") or row["source_sha256_2026_10_05"],
                "export_absolute": export,
                "export_sha256": row.get("report_sha256") or row.get("export_sha256") or row["export_sha256_2026_10_05"],
            }
            if vi in sources:
                assert sources[vi]["source_sha256"] == record["source_sha256"], vi
            else:
                sources[vi] = record

# The previous lifecycle ledger pins this VI but did not persist its IR.
# Capture it now with the same frozen converter; keep its fresh-export status.
import_vi = "C:\\dev\\TRANCON\\dependecies\\Open_abscisseSD.vi"
sources[import_vi] = {
    "source_absolute": import_vi,
    "source_sha256": "d1ae7705ad7ea62ff6965cf1a4589b2ee05813a7f811ed79002a71e6bb183b6f",
    "export_absolute": str(HERE / "Open_abscisseSD.lvkit.json"),
    "export_sha256": digest(HERE / "Open_abscisseSD.lvkit.json"),
}

ALIASES = {
    "main": "TRANCON-Client.vi",
    "start": "Control-Client/Start.vi",
    "execute": "Control-Client/Execute received commands.vi",
    "measure": "Control-Client/Measure_G.vi",
    "read": "Control-Client/ReadDet_G.vi",
    "visual": "Control-Client/Visualize_exp.vi",
    "write": "Control-Client/methods/Write Start Meas.vi",
    "form": "Experiment/Form time_delays.vi",
    "psmm": "additional/convertps-to-mm.vi",
    "import": "dependecies/Open_abscisseSD.vi",
    "calc": "Control-Client/Calc_clean.vi",
    "clean": "dependecies/clean-kinetics-SD.vi",
    "cursor": "Control-Client/CursorKinGraphMove.vi",
    "bg": "Control-Client/BG correction.vi",
    "rawbg": "Control-Client/Raw_BG_correction.vi",
    "scale": "Control-Client/ScaleUp correction.vi",
    "nan": "Control-Client/NaNCorrect.vi",
    "norm": "Control-Client/Norm graph.vi",
    "shift": "Control-Client/Shift X kinetics.vi",
    "vd2": "Control-Client/VD2_TRABS_Calc.vi",
    "merge": "Control-Client/Merge experiments.vi",
    "raw": "dependecies/Raw_data_to_data.vi",
    "average": "Control-Client/Average experiments.vi",
    "average_helper": "dependecies/average_with_corrections_expSD.vi",
    "remove_dev": "dependecies/remove-dev-pointsSD.vi",
}
resolved = {}
for alias, suffix in ALIASES.items():
    matches = [r for p, r in sources.items() if p.replace("\\", "/").endswith(suffix)]
    assert len(matches) == 1, (alias, matches)
    record = dict(matches[0])
    assert digest(record["source_absolute"]) == record["source_sha256"], alias
    assert digest(record["export_absolute"]) == record["export_sha256"], alias
    ir = json.loads(Path(record["export_absolute"]).read_text(encoding="utf-8-sig"))
    record["uids"] = {str(item["uid"]) for item in walk(ir) if "uid" in item}
    resolved[alias] = record


def ref(alias, *uids):
    for uid in uids:
        assert str(uid) in resolved[alias]["uids"], (alias, uid)
    return {"source": alias, "uids": [str(uid) for uid in uids]}


def edge(a, b, label, kind, *refs, uncertain=False):
    return {"from": a, "to": b, "label": label, "kind": kind,
            "refs": refs, "uncertain": uncertain}


graphs = []


def graph(key, title, nodes, edges, boundary, direction="TD"):
    graphs.append(dict(key=key, title=title, nodes=nodes, edges=edges,
                       boundary=boundary, direction=direction))


graph("client-streams", "Потоки клиента", {
    "UI": "UI + replies · loop 3783",
    "C": "Control → outbound · 15008",
    "T": "Аппаратный транспорт",
    "I": "Inbound · 17959 → Data",
    "X": "Execute received commands",
    "R": "ReadDet_G",
    "M": "Current group → measured index",
    "D": "Experiment DVR<br/>OD: SGL[D,W] · RAW: I32[D,6,S,W]",
    "E": "Extra: ADDROW / UPDATE",
    "V": "Visualize_exp<br/>отдельный кэш",
    "G": "Смена группы во время run?",
}, [
    edge("UI", "C", "команды", "event_call_path", ref("main", 3783, 15008)),
    edge("C", "T", "request", "transport_boundary", ref("main", 15008)),
    edge("T", "I", "reply", "transport_boundary", ref("main", 17959)),
    edge("I", "X", "входящая команда", "message_path", ref("main", 17959, 3783)),
    edge("X", "R", "DET:CLIENT:Read", "guarded_call", ref("execute", 6316, 6733, 455)),
    edge("R", "M", "получить владельца", "call_path", ref("read", 1154, 362)),
    edge("M", "D", "последовательные записи", "mutation_path", ref("read", 882, 1364, 1030)),
    edge("R", "E", "row + delays", "payload_path", ref("read", 1107, 1162)),
    edge("UI", "E", "полная карта + оси", "payload_path", ref("write", 1395)),
    edge("E", "V", "кэш / график", "message_path", ref("visual", 359, 842, 672)),
    edge("M", "G", "изоляция не доказана", "unresolved_boundary", ref("read", 1154), uncertain=True),
], "D=delay, W=wavelength, S=shot. ADDROW не содержит run/point/experiment ID. Направления ADDROW и UPDATE требуют native-сверки.")

graph("point-cycle", "Одна точка эксперимента", {
    "S": "Start Meas=True<br/>selected → measured",
    "MV": "Move Axis_G · 1969 / 2451",
    "RP": "DL:CLIENT:MoveAxis",
    "ME": "Measure_G · 3380<br/>scans на одну задержку",
    "DET": "DET:CLIENT:Read",
    "OD": "OD Insert(k) · 882",
    "RAW": "RAW append · 1364",
    "WCM": "WCM append · 1030",
    "Q": "k+1 < N? · case 627",
    "NX": "k ← k+1 · 323",
    "ST": "Start Meas=False · 2313",
    "ERR": "Moved / payload.error<br/>decode позднее · 10363 / 12154",
    "AV": "Extra:ADDROW · 1162",
}, [
    edge("S", "MV", "первый target", "startup_path", ref("write", 238, 1829, 1969)),
    edge("MV", "RP", "reply", "transport_boundary", ref("write", 1969), ref("execute", 6733)),
    edge("RP", "ME", "при Start Meas", "guarded_call", ref("execute", 6316, 6733, 3380)),
    edge("ME", "DET", "CLIENT:DET:Read → reply", "transport_boundary", ref("measure", 1029, 276, 6)),
    edge("DET", "OD", "ReadDet_G · 455", "guarded_call", ref("execute", 455), ref("read", 882)),
    edge("OD", "RAW", "class + error wire", "direct_wire", ref("read", 882, 1364)),
    edge("RAW", "WCM", "class + error wire", "direct_wire", ref("read", 1364, 1030)),
    edge("WCM", "Q", "оси / индекс", "data_path", ref("read", 1030, 409, 1065, 879, 627)),
    edge("Q", "NX", "да", "case_branch", ref("read", 627, 323)),
    edge("NX", "MV", "следующий target", "data_path", ref("read", 323, 487, 2451)),
    edge("Q", "ST", "нет", "case_branch", ref("read", 627, 1258, 2313)),
    edge("Q", "AV", "после ветви", "joined_path", ref("read", 627, 1162)),
    edge("RP", "ERR", "ранний read; поздний decode", "sequence_order_boundary", ref("execute", 10707, 10363, 12154), uncertain=True),
], "Успешное движение не установлено как gate перед read. OD/RAW/WCM не являются одной атомарной записью; duplicate reply может рассогласовать строки.")

graph("delay-axis", "Формирование задержек", {
    "P": "N, start, Δt, z, g",
    "C": "ps → mm<br/>p=−(t+z)·0.299792458/g",
    "F": "Form time_delays · case 3700",
    "NEW": "k=0 OR remake<br/>k ← 0; OD ← пусто",
    "LIN": "tᵢ=start+i·Δt<br/>loop 4371",
    "LIMIT": "p(tᵢ) < min?<br/>остановка без этой точки",
    "OLD": "k>0 AND !remake<br/>prefix[0:k+1] + хвост / обрезка",
    "AX": "Ordered delay axis",
    "TXT": "Импорт таблицы<br/>первый столбец · 270",
    "MAX": "max проверен только перед циклом",
}, [
    edge("P", "C", "калибровка", "data_path", ref("psmm", 152, 43, 66, 131, 167)),
    edge("P", "F", "параметры", "data_path", ref("form", 3700)),
    edge("F", "NEW", "true", "case_branch", ref("form", 3700, 1640, 3938)),
    edge("NEW", "LIN", "новая ось", "data_path", ref("form", 4371, 3653, 3558)),
    edge("LIN", "LIMIT", "physical p", "data_path", ref("form", 1732, 346)),
    edge("LIMIT", "AX", "принятые точки", "mutation_path", ref("form", 586, 794, 6)),
    edge("F", "OLD", "false", "case_branch", ref("form", 3700, 3642, 1163, 4901)),
    edge("OLD", "AX", "prefix сохранён", "mutation_path", ref("form", 5238, 4554, 5135)),
    edge("TXT", "AX", "прямая запись; без sort / unique", "call_path", ref("import", 224, 5, 270), ref("main", 9053, 15300)),
    edge("C", "MAX", "p(start)>max → сдвиг start", "partial_bounds_policy", ref("form", 302, 334, 958), uncertain=True),
], "Limits взяты из DL_param[2]. g — DL_n_passes; значение 2 не предполагалось. Δt=0 даёт повторы, Δt<0 — убывание. RAW/WCM reset в Form time_delays не найден.")

graph("start-resume-stop", "Start / Continue / Overwrite / Stop", {
    "B": "Start Meas input<br/>No Error · case 139",
    "L": "Запись latch · 238 / field 72",
    "T": "True: selected → measured<br/>meas_start_stop(True) · 997",
    "K": "k=0? · case 1295",
    "D": "Dialog · case 1927",
    "FIRST": "delays[0] → Move 1969",
    "CONT": "Continue: target k+1<br/>при k < last; запись k не найдена",
    "OVER": "Overwrite: k=0<br/>OD / RAW / WCM ← пусто",
    "CANCEL": "Cancel: skip Move<br/>сброс latch не найден",
    "STOP": "False: meas_start_stop(False) · 333",
}, [
    edge("B", "L", "до диалога", "guarded_mutation", ref("write", 139, 238)),
    edge("L", "T", "true", "case_branch", ref("write", 194, 1829, 997)),
    edge("L", "STOP", "false", "case_branch", ref("write", 194, 333)),
    edge("T", "K", "текущий point index", "data_path", ref("write", 798, 1295)),
    edge("K", "FIRST", "да", "case_branch", ref("write", 1295, 950, 1969)),
    edge("K", "D", "нет", "case_branch", ref("write", 1295, 4573, 1927)),
    edge("D", "CONT", "Default", "resume_boundary", ref("write", 1927, 560), uncertain=True),
    edge("D", "OVER", "Center", "overwrite_path", ref("write", 1927, 4095, 5886, 858, 1096, 1517)),
    edge("OVER", "FIRST", "после очистки", "data_path", ref("write", 1927, 1969)),
    edge("D", "CANCEL", "Right", "cancel_boundary", ref("write", 1927, 6034), uncertain=True),
], "Latch и meas_start_stop(True) выполняются до диалога. Stop измерения не равен client SHUTDOWN; detector abort / axis stop / remote completion не установлены.")

graph("kinetic-cleaning", "Kinetic cleaning: preview → apply / cancel", {
    "OD": "OD[D,W] + оси",
    "K": "Calc_clean<br/>K[i]=mean выбранных λ",
    "P": "P: delay-pixel range<br/>K вне [ODmin,ODmax]",
    "DEL": "Delete: OD и delays<br/>index=P[j]−j",
    "APP": "Approx: соседи<br/>последовательное обновление",
    "TR": "Helper[W,D] → transpose 348",
    "PRE": "Preview<br/>delay axis уже временно изменена",
    "OK": "Apply · case 984<br/>OD 4539 · suffix −C · saved=False",
    "NO": "Cancel<br/>old delays 5110 · selection 7610",
}, [
    edge("OD", "K", "выбранный λ interval", "call_path", ref("cursor", 348), ref("calc")),
    edge("K", "P", "строгие OD bounds", "numeric_policy", ref("calc")),
    edge("P", "DEL", "mode 0", "case_branch", ref("clean")),
    edge("P", "APP", "mode 1", "case_branch", ref("clean")),
    edge("DEL", "TR", "новые OD + delays", "data_path", ref("clean"), ref("cursor", 348)),
    edge("APP", "TR", "задержки сохранены", "data_path", ref("clean"), ref("cursor", 348)),
    edge("TR", "PRE", "кандидат", "preview_mutation", ref("calc"), ref("cursor", 348)),
    edge("PRE", "OK", "принять", "commit_branch", ref("cursor", 984, 4539, 1887)),
    edge("PRE", "NO", "отменить", "restore_branch", ref("cursor", 5110, 7610)),
], "Approx не взвешивает расстояния ps. NaN не отмечается обычными < и >; ±Inf отмечаются при конечных bounds. Python candidate проверен отдельно, native ещё нет.")

graph("processing-writes", "Обработка: что записывается", {
    "RAW": "Исходный RAW",
    "RB": "RAW background / RAW → OD",
    "OD": "OD выбранного эксперимента",
    "PS": "BG / Scale<br/>preview → apply",
    "KC": "Kinetic Delete / Approx<br/>preview → apply / cancel",
    "NF": "NaNCorrect<br/>selected / current group",
    "DW": "OD write<br/>saved=False; RAW сохранён",
    "DA": "OD + delays write<br/>saved=False; RAW сохранён",
    "NW": "Immediate OD write<br/>dirty write не найден",
    "DRV": "Average / VD2 / Merge",
    "NEW": "Новый Experiment<br/>source RAW не объединяется",
    "XY": "Norm / Shift X",
    "VIEW": "Только XY Graph",
}, [
    edge("RAW", "RB", "detector-layout", "numeric_path", ref("raw"), ref("rawbg")),
    edge("RB", "DW", "apply", "commit_branch", ref("rawbg", 2307, 2806, 310)),
    edge("OD", "PS", "карта", "data_path", ref("bg"), ref("scale")),
    edge("PS", "DW", "apply", "commit_branch", ref("bg", 2307, 2806, 310), ref("scale", 1504, 131, 310)),
    edge("OD", "KC", "карта + оси", "data_path", ref("cursor", 984)),
    edge("KC", "DA", "apply", "commit_branch", ref("cursor", 4539, 1887)),
    edge("OD", "NF", "карта", "data_path", ref("nan", 348, 1739)),
    edge("NF", "NW", "без отдельного preview", "immediate_mutation", ref("nan", 348, 1739)),
    edge("OD", "DRV", "несколько источников", "derived_dataset_path", ref("main", 14842, 5372, 2287)),
    edge("DRV", "NEW", "новый объект / DVR", "derived_dataset_path", ref("vd2"), ref("merge")),
    edge("OD", "XY", "кривая графика", "presentation_path", ref("norm", 1164, 2282), ref("shift", 3940, 4626)),
    edge("XY", "VIEW", "нет OD write в этих VI", "presentation_mutation", ref("norm"), ref("shift")),
], "V0 recipe: raw_od, raw_background, scale. Baseline / kinetic / nonfinite / legacy Average остаются кандидатами. Saved и layout требуют политики каждой операции.")

graph("web-transfer", "Частичный перенос в Web V0", {
    "L": "TRANCON client contract",
    "A": "V0: ordered delays<br/>явный массив сохранён · реализовано",
    "N": "V0: RAW / background / scale<br/>numeric recipe · реализовано",
    "RUN": "План: frozen ScanPlan<br/>run ID + immutable owner",
    "T": "План: Tango adapter<br/>Move success → Read(point ID)",
    "PT": "План: validated point<br/>OD + RAW + WCM commit",
    "PROC": "План: ProcessingResult<br/>OD + новые оси + row mapping",
    "K": "Kinetic / Average / baseline<br/>свои версии policy",
}, [
    edge("L", "A", "delay contract", "implemented_contract", ref("form"), ref("import")),
    edge("L", "N", "numeric policy", "implemented_contract", ref("raw"), ref("rawbg"), ref("scale")),
    edge("A", "RUN", "следующий этап", "proposed_web_contract", uncertain=True),
    edge("RUN", "T", "план", "proposed_web_contract", uncertain=True),
    edge("T", "PT", "correlated reply", "proposed_web_contract", uncertain=True),
    edge("PT", "PROC", "dataset + source indices", "proposed_web_contract", uncertain=True),
    edge("N", "PROC", "расширение result API", "proposed_web_contract", uncertain=True),
    edge("PROC", "K", "после квалификации", "proposed_web_contract", uncertain=True),
], "Пунктир: предложенный перенос; это не существующий runtime V0. Stop/error и axes policy не наследуются автоматически из legacy.")

graph("average-experiments", "Следующая цепочка: Average experiments", {
    "IN": "Выбранные эксперименты<br/>main frame 28 · call 14842",
    "AX": "Самая длинная delay axis<br/>равная длина → первая · 75 / 134",
    "D": "Каждая delay · loop 193",
    "S": "Каждый source · loop 1058<br/>Search1D exact · 1121",
    "F": "Delay найден? · 1300 / 1148",
    "ROW": "Первая совпавшая OD row<br/>Index 1571 → append 1873",
    "R": "По каждому λ · 2099<br/>remove-dev-pointsSD · 256",
    "NEW": "Новый Experiment / DVR<br/>OD · delays · name −AVERAGED",
    "W": "λ первого selected source<br/>8196 → 462 → 463",
    "K": "#point measuring ← N<br/>не N−1 · 3926",
}, [
    edge("IN", "AX", "Average call 123", "call_path", ref("main", 14842), ref("average", 123), ref("average_helper", 43, 815, 75, 134)),
    edge("AX", "D", "не union / interpolation", "data_path", ref("average_helper", 193)),
    edge("D", "S", "точное значение ps", "nested_loop_path", ref("average_helper", 1058, 502, 1121)),
    edge("S", "F", "Search index", "data_path", ref("average_helper", 1121, 1300, 1148)),
    edge("F", "ROW", "да; нет → source пропущен", "guarded_data_path", ref("average_helper", 1148, 1571, 1873)),
    edge("ROW", "R", "Transpose 2147", "data_path", ref("average_helper", 2147, 2099, 256)),
    edge("R", "NEW", "result → set_data_exp 122", "derived_dataset_path", ref("average_helper", 256), ref("average", 1391, 1332, 122, 120, 786, 8632, 8874, 5588)),
    edge("IN", "W", "физическое соответствие λ не проверено", "axis_boundary", ref("average", 8196, 462, 463), uncertain=True),
    edge("W", "NEW", "wavelength axis", "mutation_path", ref("average", 463)),
    edge("NEW", "K", "derived-result state", "mutation_path", ref("average", 578, 3926)),
], "Duplicate source delays → первая совпавшая строка; duplicate target delays → повтор этого редуцирования. Source RAW не объединяется. NI weighting / range и реальный OpenG Search не квалифицированы native.")

graph("average-remove-deviation", "remove-dev-pointsSD: один проход", {
    "X": "x:[DBL], sigma:DBL",
    "Q": "n=1? · 283 / 304 / 211",
    "ONE": "x[0] · 732<br/>NaN / ±Inf тоже passthrough",
    "C": "Nan_Inf_replaced · 386<br/>Value=10; NaN Search unresolved",
    "SD": "NI mean μ + std s · 285<br/>Weighting input unwired",
    "B": "L=μ−sigma·s; U=μ+sigma·s<br/>L×0.9999 / U×1.0001<br/>zero → −0.0001 / +0.0001",
    "R": "NI Remove Outliers Range · 362<br/>range_type=0: Y",
    "M": "NI Mean · 478 → result",
    "NEG": "x=[−1,−1], sigma=0<br/>L′=−0.9999 > U′=−1.0001",
    "ERR": "Range / Mean errors<br/>outputs unwired",
}, [
    edge("X", "Q", "array size", "direct_wire", ref("remove_dev", 283, 304, 211)),
    edge("Q", "ONE", "true", "case_branch", ref("remove_dev", 211, 732)),
    edge("Q", "C", "false, включая n=0", "case_branch", ref("remove_dev", 211, 386)),
    edge("C", "SD", "cleaned vector", "direct_wire", ref("remove_dev", 386, 285)),
    edge("SD", "B", "μ, s, sigma", "numeric_data_path", ref("remove_dev", 308, 329, 343, 518, 597)),
    edge("B", "R", "Range + исходные index X", "direct_wire", ref("remove_dev", 432, 466, 362)),
    edge("R", "M", "Y Out → Mean input", "direct_wire", ref("remove_dev", 362, 478)),
    edge("B", "NEG", "границы могут инвертироваться", "static_counterexample", ref("remove_dev", 518, 597), uncertain=True),
    edge("R", "ERR", "empty / NaN / inverted range?", "external_runtime_boundary", ref("remove_dev", 362, 478), uncertain=True),
], "Singleton bypass происходит до cleanup. Для [0,0,3], sigma=1.3: обычная range-selection даёт mean=1 при Sample, mean=0 при Population. Это статические кандидаты; NI default и DLL boundary/error behavior требуют проверки.")


def make_mermaid(item):
    lines = [f"flowchart {item['direction']}"]
    for name, label in item["nodes"].items():
        assert '"' not in label and "\n" not in label, label
        lines.append(f'    {name}["{label}"]')
    for e in item["edges"]:
        assert e["from"] in item["nodes"] and e["to"] in item["nodes"]
        op = "-.->" if e["uncertain"] else "-->"
        middle = f'|"{e["label"]}"|' if e["label"] else ""
        lines.append(f"    {e['from']} {op}{middle} {e['to']}")
    return "\n".join(lines) + "\n"


def write_csv(name, rows):
    assert rows, name
    with (HERE / name).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    new_ir = json.loads((HERE / "ReadDet_G.lvkit.json").read_text(encoding="utf-8-sig"))
    old_ir = json.loads(Path(resolved["read"]["export_absolute"]).read_text(encoding="utf-8-sig"))
    assert new_ir["body"] == old_ir["body"], "ReadDet fresh/historical body differs"
    selected = {"43", "8", "1154", "362", "882", "1302", "1364", "1030", "879", "627", "323", "2451", "2313", "1107", "1162"}
    compact = [{"uid": n["uid"], "kind": n["kind"], "name": n.get("name", n.get("scope_kind", "")),
                "inputs": json.dumps(n.get("inputs", []), ensure_ascii=False),
                "outputs": json.dumps(n.get("outputs", []), ensure_ascii=False)}
               for n in walk(new_ir["body"]) if str(n.get("uid")) in selected]
    assert {str(n["uid"]) for n in compact} == selected
    write_csv("ReadDet_G_compact_nodes.csv", compact)
    edge_rows = []
    atlas = ["# TRANCON Client · компактные графы · 2026-10-05", "",
             "Статический разбор lvkit. Native-проводка и аппаратное исполнение не подтверждены.", "",
             "Сплошная стрелка: установленный статический путь, иногда свёрнутый из нескольких проводов/вызовов. Пунктир: указанная граница или проект Web. Тип пути, SHA256 и source-scoped UID сохранены в [graph-edges.csv](graph-edges.csv).", "",
             "Следующая цепочка Average: [endpoint evidence](average-evidence.csv), [typed contract](average-contract.json). Проверка графов: [GRAPH_VALIDATION.json](GRAPH_VALIDATION.json).", ""]
    for item in graphs:
        mmd = make_mermaid(item)
        (HERE / f"{item['key']}.mmd").write_text(mmd, encoding="utf-8")
        atlas.extend([f"## {item['title']}", "", "```mermaid", mmd.rstrip(), "```", "", item["boundary"], ""])
        for idx, e in enumerate(item["edges"], 1):
            for reference in e["refs"] or [{"source": "", "uids": []}]:
                s = resolved.get(reference["source"], {})
                edge_rows.append({"graph": item["key"], "edge_id": f"{item['key']}:{idx}",
                                  "from": e["from"], "to": e["to"], "label": e["label"],
                                  "edge_kind": e["kind"], "dashed": e["uncertain"],
                                  "source_alias": reference["source"], "source_absolute": s.get("source_absolute", ""),
                                  "source_sha256": s.get("source_sha256", ""),
                                  "export_absolute": s.get("export_absolute", ""),
                                  "export_sha256": s.get("export_sha256", ""),
                                  "source_scoped_uids": ";".join(reference["uids"]),
                                  "proof_level": "proposed" if e["kind"] == "proposed_web_contract" else "static_with_documented_qualifications",
                                  "native_verified": False})
    write_csv("graph-edges.csv", edge_rows)
    write_csv("graph-sources.csv", [{"alias": a, **{k: v for k, v in r.items() if k != "uids"},
                                     "checked": "2026-10-05", "native_verified": False}
                                    for a, r in resolved.items()])
    (HERE / "TRANCON_GRAPH_ATLAS_2026-10-05.md").write_text("\n".join(atlas), encoding="utf-8")
    receipt = {"graph_count": len(graphs), "edge_count": sum(len(g["edges"]) for g in graphs),
               "edge_evidence_rows": len(edge_rows), "source_and_export_hashes_verified": len(resolved),
               "all_listed_uids_present": True, "fresh_read_det_body_matches_historical": True,
               "fresh_read_det_json_sha256": digest(HERE / "ReadDet_G.lvkit.json"),
               "builder_sha256": digest(Path(__file__)),
               "converter_root": "C:/dev/TRANCON-analysis/converter/replay-cleaning-2026-10-04/src",
               "capture_command": "lvkit describe <source.vi> --format json --load-mode none --no-auto-vilib",
               "native_blocker_last_observed": "window (disabled)",
               "native_verified": False, "runtime_verified": False,
               "note": "Fresh parser emitted LIvi/VICD/LIfp/LIbd/VITS and unresolved-control-label warnings; health flags do not establish native compilation. Edge presence is not semantic or hardware proof."}
    (HERE / "GRAPH_VALIDATION.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(receipt, ensure_ascii=False))


if __name__ == "__main__":
    main()
