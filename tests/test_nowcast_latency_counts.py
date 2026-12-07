"""The logger counts of the G0 annex, with the definitions of amendment A1.1, on hand-made logs."""
import importlib.util
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from awr import metar_latency as ml
from awr.nowcast import sat_latency as sl


def _script(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).parents[1] / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def at(hhmm, day=7):
    hour, minute = map(int, hhmm.split(":"))
    return datetime(2026, 12, day, hour, minute, tzinfo=UTC)


def report(obs, receipt, icao="LEMD", cor=False, seen="12:00"):
    return {"icao": icao, "obs_time": sl.iso(at(obs)), "report_time": None,
            "receipt_time": None if receipt is None else sl.iso(at(receipt)), "metar_type": "METAR", "cor": cor,
            "first_seen": sl.iso(at(seen))}


def metar_log(root):
    rows = [report("10:00", "10:10"),  # exactly 10 min: on time
            report("10:30", "10:41"), report("11:00", None), report("11:30", "11:34"),
            report("11:30", "11:59"),  # received again later: the same report, on time since the first receipt
            report("11:30", "11:50", cor=True), report("12:00", "12:05", seen="13:00")]  # seen after the cut
    root.mkdir(parents=True)
    (root / "2026-12-07.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    runs = [("11:00", "ok"), ("11:10", "ok"), ("11:20", "failed"), ("11:50", "ok"), ("12:40", "ok")]
    (root / "runs.jsonl").write_text("".join(json.dumps({"at": sl.iso(at(t)), "status": s}) + "\n" for t, s in runs))


def test_metar_counts_over_the_non_cor_reports_seen_by_the_cut(tmp_path):
    root = ml.latency_root(tmp_path)
    metar_log(root)
    assert ml.annex_counts(root, at("12:00")) == {
        "days": 1, "reports": 4, "on_time": 2, "late": 1, "undetermined": 1,
        "captures_run": 3, "captures_scheduled": 7}  # every 10 min from 11:00 to 12:00


def seen(root, slot, product, first_seen=None, miss=None, status="ok"):
    """Times in minutes after the estimated end of the scan."""
    def after(minutes):
        return None if minutes is None else sl.iso(sl.scan_end(slot) + timedelta(minutes=minutes))

    sl.append_row(root, {"slot": sl.iso(slot), "product": product, "status": status, "first_seen": after(first_seen),
                         "prior_miss_at": after(miss), "looked_until": after(miss) if status == "not_seen" else None})


def test_satellite_counts_over_the_slots_due_since_the_logger_started(tmp_path):
    root = sl.latency_root(tmp_path)
    root.mkdir(parents=True)
    sl.append_jsonl(root / "runs.jsonl", {"at": sl.iso(at("12:09")), "status": "ok"})  # first slot still open: 12:00
    slot = [at("12:00") + i * sl.SLOT for i in range(8)]  # 12:00 .. 13:45
    for product in sl.PRODUCTS:
        seen(root, slot[0], product, first_seen=20)  # exactly 20 min: on time
        seen(root, slot[1], product, first_seen=40, miss=1)  # no bracket; there by 40, not known by 20
        seen(root, slot[2], product, first_seen=26, miss=21)  # confirmed later than 20
        seen(root, slot[3], product, miss=45, status="not_seen")  # confirmed not there after 20, before the cut
        seen(root, slot[6], product, first_seen=2)  # due only after the cut below
    seen(root, slot[4], "CLM", first_seen=2)  # the other product never recorded: not yet resolved
    # slot[5] never polled
    miss = {f"{sl.iso(slot[4])}|CTH": sl.iso(sl.scan_end(slot[4]) + timedelta(minutes=5))}
    (root / "state.json").write_text(json.dumps({"misses": miss}))
    cut = sl.scan_end(slot[5]) + timedelta(minutes=20)  # the last due slot is the sixth
    assert sl.annex_counts(root, cut) == {"days": 1, "due": 6, "on_time": 1, "late": 2, "undetermined": 3}


def test_the_command_writes_what_the_annex_requires(tmp_path, capsys):
    metar_log(ml.latency_root(tmp_path))
    root = sl.latency_root(tmp_path)
    root.mkdir(parents=True)
    sl.append_jsonl(root / "runs.jsonl", {"at": sl.iso(at("11:00")), "status": "ok"})
    assert _script("phase8_latency_counts").main(["--data-dir", str(tmp_path), "--cut", "2026-12-07T12:00:00Z"]) == 0
    printed = json.loads(capsys.readouterr().out)
    logs = printed["latency_logs"]
    assert logs["cut_utc"] == "2026-12-07T12:00:00Z" and logs["metar"]["reports"] == 4
    assert logs["satellite"]["due"] == logs["satellite"]["undetermined"] > 0
    refs = _script("phase8_refs")
    annex = tmp_path / "annex.json"
    annex.write_text(json.dumps({"closed_utc": "2026-12-07T12:00:00Z", "LAT_METAR_min": 10, "LAT_SAT_min": 20,
                                 "satellite_branch": "none", **printed,
                                 "slot_grid": {"scan_end_anchor": "2020-10-15T00:12:30Z", "step_min": 30}}))
    refs.lat_metar_from_annex(annex)
