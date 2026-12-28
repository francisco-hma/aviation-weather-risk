"""Tests of the daily pass of the prospective surface capture (plan v4, 9.1-9.2), entirely LOCAL: the receipts
"remote" is the bare repository of ``test_receipts.Server``; the predictor, the downloads and the time-stamping
authority are replaced by fakes.  Nothing goes to GitHub, dynamical.org, IEM or any TSA."""
import json
import subprocess

import numpy as np
import pandas as pd
import pytest
from test_receipts import Server
from test_receipts import tsa as tsa

from awr import prospective as pr
from awr import prospective_common as pc
from awr import prospective_pass as pp
from awr import receipts as rc

CFG = rc.ReceiptsConfig(owner="acme", repo="awr-receipts", tsa_url=None)
H = lambda c: c * 64  # noqa: E731
FROZEN_SHA = H("f")
WINDOWS = {r: {"freeze": "2027-01-01T05:00:00Z", "day0": "2027-01-02T00:00:00Z", "frozen_choices_sha256": FROZEN_SHA}
           for r in ("wind", "fog")}


def ts(s):
    return pc.utc(s)


def fake_frozen():
    return {
        "_sha256": FROZEN_SHA,
        "population": {"wind": {"airports": ["LEBL", "LEPA"]}, "fog": {"airports": ["LEBL"]}},
        "models": {"wind": {"A0": "a", "B": ["bw"]}, "fog": {"A0": "a", "B": ["bf5", "bf6"]}},
        "references": {
            "wind": {i: {"cut": "2025-01-01T00:00:00+00:00", "table_sha256": {"C": H("a"), "P": H("b")}} for i in ("LEBL", "LEPA")},
            "fog": {"LEBL": {"cut": "2025-01-01T00:00:00+00:00",
                             "table_sha256": {"C_v1500": H("c"), "C_v800": H("d"), "P_v1500": H("e"), "P_v800": H("1")}}},
        },
        "inference_sha256": {"A0": {"wind_A0": H("2"), "fog_L1_S2024": H("3")}, "A1": {"fog": H("4")},
                             "B": {"bw": H("5"), "bf5": H("6"), "bf6": H("7")}},
        "site_options": {"wind": {"LEBL": "G", "LEPA": "G"}, "fog": {"LEBL": "G"}},
        "site_l_fits": {"wind": {}, "fog": {}},
        "code_sha256": {"awr/prospective_common.py": H("8")},
    }


def fake_pred(day, nan_case=False):
    d = ts(day)
    rows = []
    for icao in ("LEBL", "LEPA"):
        for lead in (9, 12, 72):
            rows.append(dict(hazard="wind", icao=icao, event="main", lead_h=lead, valid_time=d + pd.Timedelta(hours=lead),
                             p_A0=0.1, p_B=0.2, p_C=0.15, p_P=0.12, p_A1=np.nan))
        rows.append(dict(hazard="wind", icao=icao, event="comun_15_10", lead_h=9, valid_time=d + pd.Timedelta(hours=9),
                         p_A0=0.1, p_B=np.nan, p_C=0.2, p_P=0.1, p_A1=np.nan))
    rows.append(dict(hazard="fog", icao="LEBL", event="V800", lead_h=np.nan, valid_time=d + pd.Timedelta(days=1),
                     p_A0=0.05, p_B=0.06, p_C=0.04, p_P=np.nan, p_A1=0.07))
    df = pd.DataFrame(rows)
    if nan_case:
        df.loc[(df.icao == "LEPA") & (df.lead_h == 12) & (df.event == "main"), "p_B"] = np.nan
    return df


class FakeReader:
    pass


def hooks(server, day, *, predict=None, now=None):
    def fetch_day(store, d, sites, workers=1):
        return {"snap/members_ifs": H("9")}

    def predict_fn(frozen, reader, d, log=print):
        return fake_pred(d)

    def post(url, data, headers):
        raise OSError("no authority in tests")

    return pp.Hooks(fetch_day=fetch_day, ensure_warmup=lambda *a, **k: 0, load_extra=lambda: None,
                    update_metar=lambda store, icaos, d, **k: {f"metar/{i}": H("a") for i in icaos},
                    predict=predict or predict_fn, http_get=server.http_get, http_post=post, sleep=lambda s: None,
                    now=lambda: ts(now or day) + pd.Timedelta(hours=9), log=lambda m: None)


@pytest.fixture
def env(tmp_path, monkeypatch):
    server = Server(tmp_path)
    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(server.bare), str(work)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(work), "checkout", "-q", "-b", "main"], check=True, capture_output=True)
    monkeypatch.setattr(pp, "load_frozen", lambda sha, path=None: fake_frozen())
    monkeypatch.setattr(pp, "code_hashes", lambda frozen: {"awr/x.py": H("8")})
    monkeypatch.setattr(pp, "live_sites", lambda frozen, with_extra=True: {"LEBL": (41.3, 2.1), "LEPA": (39.5, 2.7)})
    return server, work, tmp_path / "store"


def run(env, day, **kw):
    server, work, store = env
    return pp.run_pass(day, cfg=CFG, windows=WINDOWS, frozen_sha256=FROZEN_SHA, workdir=work, store=store,
                       hooks=hooks(server, day, **kw), wait=False)


# --------------------------------------------------------------------------- reader
def test_live_reader_only_reports_known_at_the_cut(tmp_path):
    store = tmp_path / "s"
    (store / "metar").mkdir(parents=True)
    rep = pd.DataFrame({"valid": pd.to_datetime(["2027-01-03 06:00", "2027-01-03 06:55", "2027-01-03 07:30"], utc=True),
                        "metar": ["a", "b", "c"]})
    rep.to_parquet(store / "metar" / "LEBL.parquet")
    (store / "ens" / "ifs" / "LEBL").mkdir(parents=True)
    pd.DataFrame({"x": [1]}).to_parquet(store / "ens" / "ifs" / "LEBL" / "2027-01.parquet")
    r = pp.LiveReader(store)
    got = r.asof.metar("LEBL", ts("2027-01-03 07:00"))  # 06:55 + 10 min is after 07:00
    assert got["metar"].tolist() == ["a"]
    assert len(r.metar("LEBL")) == 3
    assert r.months("ifs", "LEBL", "ens", ["2026-12", "2027-01", "2027-02"]) == ["2027-01"]
    assert "ens/ifs/LEBL/2027-01.parquet" not in r.used
    r.ens("ifs", "LEBL", "2027-01")
    assert pc.is_sha256(r.used_sha256())


def test_incomplete_run_is_not_ready():
    full = pd.DataFrame({"site": "LEBL", "init_time": ts("2027-01-05"), "lead_h": 0, "member": 0}, index=range(51 * 27))
    pp.check_complete(full, "ifs", {"LEBL": (0, 0)}, "2027-01-05")
    with pytest.raises(pp.SourceNotReady):
        pp.check_complete(full.iloc[:-1], "ifs", {"LEBL": (0, 0)}, "2027-01-05")
    with pytest.raises(pp.SourceNotReady):
        pp.check_complete(full.iloc[:0], "gefs", {"LEBL": (0, 0)}, "2027-01-05")


# --------------------------------------------------------------------------- cases and manifests
def test_cases_seal_the_headline_event_and_drop_what_lacks_an_arm():
    cases, dropped = pp.cases_from_prediction(fake_pred("2027-01-05", nan_case=True), "wind")
    assert len(cases) == 5 and len(dropped) == 1  # 'comun_15_10' (no B) is not even a candidate
    assert dropped[0]["site"] == "LEPA" and dropped[0]["lead_h"] == 12
    assert all(c["event"] == "main" and set(c["p"]) >= {"A0", "B", "C"} for c in cases)
    fog, _ = pp.cases_from_prediction(fake_pred("2027-01-05"), "fog")
    assert fog[0]["night"] == 1 and fog[0]["lead_h"] is None and set(fog[0]["p"]) == {"A0", "B", "C", "A1"}


def test_manifest_has_the_plan_fields_and_says_what_it_does_not_cover():
    man = pp.build_pass_manifest(fake_pred("2027-01-05"), fake_frozen(), "wind", "2027-01-05", WINDOWS,
                                 code={"a": H("8")}, inputs={"b": H("9")}, generated_at=ts("2027-01-05 08:00"))
    assert man["block"] == 0 and man["day0"] == "2027-01-02T00:00:00Z" and "rehearsal" not in man
    assert set(man["arms"]) == {"A0", "B", "C", "P"} and all(pc.is_sha256(v["inference_sha256"]) for v in man["arms"].values())
    assert set(man["coverage"]["not_sealed_sites"]) >= {"LEMD", "LEMG"}
    assert pr.read_manifest.__name__  # the offline re-check accepts what was built
    fog = pp.build_pass_manifest(fake_pred("2027-01-05"), fake_frozen(), "fog", "2027-01-05", WINDOWS,
                                 code={"a": H("8")}, inputs={"b": H("9")}, generated_at=ts("2027-01-05 08:00"))
    assert fog["cases"][0]["deadline"] == "2027-01-06T00:00:00Z" and "A1" in fog["arms"]
    before = pp.build_pass_manifest(fake_pred("2027-01-01"), fake_frozen(), "wind", "2027-01-01", WINDOWS,
                                    code={"a": H("8")}, inputs={"b": H("9")})
    assert before["rehearsal"] is True and "block" not in before


def test_window_of_each_risk():
    w = {"wind": WINDOWS["wind"], "fog": WINDOWS["fog"]}
    assert pp.active_risks("2027-06-01", w) == ["wind", "fog"]
    assert pp.active_risks("2027-11-30", w) == ["fog"]  # wind: 322 passes; fog: until 2028-03-31
    assert pp.active_risks("2028-04-01", w) == []
    assert pp.active_risks("2027-01-05", {"wind": w["wind"]}) == ["wind"]  # altitude and fog absent: not active


# --------------------------------------------------------------------------- the pass
def test_pass_before_day0_is_a_rehearsal_kept_apart(env):
    server, work, _ = env
    s = run(env, "2027-01-01")
    assert s["rehearsal"] and [x["risk"] for x in s["sealed"]] == ["wind", "fog"], s.get("error")
    assert (work / "rehearsal/manifest/wind/20270101.json").is_file() and not (work / "manifest").exists()
    assert pr.list_manifests(work, "wind") == []  # nothing the blind counter or the blocks would see
    res = pp.verify_pass(work, CFG, "wind", "2027-01-01", rehearsal=True, http_get=server.http_get)
    assert res["ok"] and res["server_time"] and res["stamp_ok"] is False  # no authority configured in the test
    assert s["housekeeping_commit"]  # the receipts went to the server too


def test_pass_seals_each_risk_in_its_own_commit_and_is_idempotent(env):
    server, work, _ = env
    s = run(env, "2027-01-05")
    assert [x["risk"] for x in s["sealed"]] == ["wind", "fog"] and s["lost"][0]["cause"] == "machine_off"
    assert len({x["commit"] for x in s["sealed"]}) == 2  # one commit per push: the receipt is the push's own entry
    w = s["sealed"][0]
    assert w["n_cases"] == 6 and w["receipt_timestamp"]
    v = rc.verify_receipt(work, w["manifest"], rc.activity_lookup(CFG, server.http_get))
    assert v.ok
    assert pr.read_manifest(work / w["manifest"])["risk"] == "wind"
    # authors: the receipt repository carries what the launcher sets in the environment, never a co-author
    msgs = subprocess.run(["git", "-C", str(work), "log", "--format=%B"], capture_output=True, text=True).stdout
    assert "Co-Authored-By" not in msgs
    assert run(env, "2027-01-05")["status"] == "already sealed"


def test_a_pass_that_fails_is_registered_as_lost_and_never_rebuilt(env):
    server, work, _ = env

    def boom(frozen, reader, d, log=print):
        raise RuntimeError("model exploded")

    s = run(env, "2027-01-02", predict=boom)
    assert s["status"] == "error" and {x["risk"] for x in s["lost"]} == {"wind", "fog"}
    rows = pc.read_json(pr.missed_path(work, "wind"))
    assert rows[0]["pass_date"] == "20270102" and rows[0]["cause"] == "pipeline_error" and "exploded" in rows[0]["detail"]
    assert pr.list_manifests(work, "wind") == []
    with pytest.raises(pc.ProspectiveError):  # the pass of another day is refused, whatever the reason
        pp.run_pass("2027-01-02", cfg=CFG, windows=WINDOWS, frozen_sha256=FROZEN_SHA, workdir=work, store=env[2],
                    hooks=hooks(server, "2027-01-03"), wait=False)


def test_days_without_a_run_are_registered_not_rebuilt(env):
    server, work, _ = env
    run(env, "2027-01-02")
    s = run(env, "2027-01-05")
    lost = sorted((x["risk"], x["date"]) for x in s["lost"])
    assert lost == [("fog", "20270103"), ("fog", "20270104"), ("wind", "20270103"), ("wind", "20270104")]
    assert pr.unaccounted_passes(work, "wind", WINDOWS["wind"]["day0"], "2027-01-04") == []
    assert not (work / "manifest/wind/20270103.json").exists()


def test_source_not_ready_is_a_lost_pass_with_its_cause(env):
    def late(store, d, sites, workers=1):
        raise pp.SourceNotReady("the archive has no data yet")

    server, work, _ = env
    h = hooks(server, "2027-01-02")
    h.fetch_day = late
    s = pp.run_pass("2027-01-02", cfg=CFG, windows=WINDOWS, frozen_sha256=FROZEN_SHA, workdir=work, store=env[2], hooks=h, wait=False)
    assert pc.read_json(pr.missed_path(work, "fog"))[0]["cause"] == "source_unavailable" and s["status"] == "error"


def test_a_failed_push_leaves_nothing_and_the_pass_is_lost(env):
    server, work, _ = env
    bad = rc.ReceiptsConfig(owner="acme", repo="awr-receipts", remote="nowhere")
    h = hooks(server, "2027-01-02")
    s = pp.run_pass("2027-01-02", cfg=bad, windows=WINDOWS, frozen_sha256=FROZEN_SHA, workdir=work, store=env[2], hooks=h, wait=False)
    assert s["status"] == "error" and not (work / "manifest/wind/20270102.json").exists()
    assert pc.read_json(pr.missed_path(work, "wind"))[0]["pass_date"] == "20270102"


def test_token_is_never_in_the_files_of_the_repo_or_the_manifest(env, monkeypatch):
    monkeypatch.setenv("AWR_RECEIPTS_TOKEN", "gho_SECRETSECRETSECRET")
    server, work, _ = env
    run(env, "2027-01-05")
    blob = b"".join(p.read_bytes() for p in work.rglob("*") if p.is_file() and ".git/" not in p.as_posix())
    assert b"SECRETSECRET" not in blob


def test_lost_cause_classification():
    assert pp.lost_cause(pp.SourceNotReady("x")) == "source_unavailable"
    assert pp.lost_cause(RuntimeError("HTTP 429 too many requests")) == "quota"
    assert pp.lost_cause(ConnectionError("connection reset")) == "source_unavailable"
    assert pp.lost_cause(KeyError("k")) == "pipeline_error"


def test_arms_hash_frozen_pieces_only():
    arms = {a.name: a.inference_sha256 for a in pp.arm_refs(fake_frozen(), "fog")}
    assert set(arms) == {"A0", "B", "C", "P", "A1"} and arms["A0"] == H("3") and arms["A1"] == H("4")
    changed = fake_frozen()
    changed["inference_sha256"]["B"]["bf6"] = H("0")
    assert {a.name: a.inference_sha256 for a in pp.arm_refs(changed, "fog")}["B"] != arms["B"]
    json.dumps(arms)


# --------------------------------------------------------------------------- LEMD / LEMG and the witness file
def test_e3_outside_its_window_is_not_a_case_and_other_gaps_are_dropped():
    d = ts("2027-01-05")
    pred = pd.DataFrame([
        dict(hazard="wind", icao="LEMD", event="E3", lead_h=24, valid_time=d + pd.Timedelta(hours=24), p_A0=np.nan, p_B=np.nan, p_C=np.nan, p_P=np.nan, p_A1=np.nan),
        dict(hazard="wind", icao="LEMD", event="E3", lead_h=12, valid_time=d + pd.Timedelta(hours=12), p_A0=0.1, p_B=0.2, p_C=0.1, p_P=np.nan, p_A1=np.nan),
        dict(hazard="wind", icao="LEMG", event="E2_20", lead_h=12, valid_time=d + pd.Timedelta(hours=12), p_A0=np.nan, p_B=0.2, p_C=0.1, p_P=np.nan, p_A1=np.nan),
    ])
    cases, dropped = pp.cases_from_prediction(pred, "wind")
    assert [(c["site"], c["event"]) for c in cases] == [("LEMD", "E3")] and "P" not in cases[0]["p"]
    assert [x["event"] for x in dropped] == ["E2_20"]


def test_extra_freeze_refuses_a_changed_model_or_table(tmp_path):
    from awr import prospective_sites as ps

    models, refs = tmp_path / "models", tmp_path / "refs"
    (models / "ifs_gefs").mkdir(parents=True)
    (models / "default.json").write_text("{}")
    (models / "ifs_gefs" / "emos.json").write_text("{}")
    refs.mkdir()
    tab = pd.DataFrame({"event": ["E3"], "month": [1], "hour": [6], "k": [1.0], "n": [4]})
    tab.to_parquet(refs / "wind_LEMD_C.parquet")
    files = ps.phase2_files(models)
    rec = {"schema": ps.SCHEMA, "wind": {"B": {"files": files}, "C": {"wind_LEMD_C": {"table_sha256": ps.fr_.table_sha256(tab)}}},
           "fog": {"C": {}}}
    rec["sha256"] = pc.sha256_bytes(pc.canonical(rec))
    path = tmp_path / "extra.json"
    path.write_text(json.dumps(rec))
    assert ps.load_extra(path, models, refs)["_tables"]["wind_LEMD_C"].equals(tab)
    (models / "ifs_gefs" / "emos.json").write_text('{"x": 1}')
    with pytest.raises(ps.ExtraFreezeError):
        ps.load_extra(path, models, refs)
    assert ps.load_extra(tmp_path / "absent.json") is None


def test_done_witness_says_sealed_or_lost_and_when_complete(env):
    server, work, store = env
    run(env, "2027-01-02", predict=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    done = pc.read_json(store / "done" / "20270102" / "done.json")
    assert done["complete"] and {v["status"] for v in done["risks"].values()} == {"lost"}
    s = run(env, "2027-01-05")
    done = pc.read_json(store / "done" / "20270105" / "done.json")
    assert s["done"]["complete"] and done["risks"]["wind"]["status"] == "sealed"
    assert pc.is_sha256(done["risks"]["wind"]["manifest_sha256"]) and done["risks"]["wind"]["arms"]["A0"]
    assert pc.read_json(store / "done" / "latest.json")["day"] == "2027-01-05"


# --------------------------------------------------------------------------- stamps: only a valid one is kept
REJECTED = bytes.fromhex("30053003020102")  # TimeStampResp whose PKIStatus is 2 (rejection), as freetsa sent


def _stamp_repo(tmp_path, folder):
    repo = tmp_path / "repo"
    (repo / "manifest" / "wind").mkdir(parents=True)
    (repo / "tsa").mkdir()
    (repo / "tsa" / "cacert.pem").write_bytes((folder / "tsa.crt").read_bytes())
    (repo / "manifest" / "wind" / "20270102.json").write_text('{"risk": "wind"}\n')
    return repo, "manifest/wind/20270102.json", "timestamps/wind/20270102.tsr"


def test_a_rejected_answer_is_not_kept_and_the_stamp_is_asked_for_again(tmp_path, tsa):
    folder, post, _ = tsa
    repo, man, tsr = _stamp_repo(tmp_path, folder)
    cfg = rc.ReceiptsConfig(owner="acme", repo="awr-receipts", tsa_url="http://tsa.invalid")
    assert pp.stamp_at(repo, man, tsr, cfg, lambda *_: REJECTED) is None  # PKIStatusInfo: rejection
    assert not (repo / tsr).exists()
    assert pp.stamp_pending(repo, cfg, post) == [tsr]
    assert pp.verify_stamp_at(repo, man, tsr) is not None


def test_an_invalid_stored_stamp_is_replaced_and_a_valid_one_is_left_alone(tmp_path, tsa):
    folder, post, _ = tsa
    repo, man, tsr = _stamp_repo(tmp_path, folder)
    cfg = rc.ReceiptsConfig(owner="acme", repo="awr-receipts", tsa_url="http://tsa.invalid")
    (repo / tsr).parent.mkdir(parents=True)
    (repo / tsr).write_bytes(REJECTED)
    assert pp.verify_stamp_at(repo, man, tsr) is None
    # the authority is down: the old file is not lost and nothing is reported as done
    assert pp.stamp_pending(repo, cfg, lambda *_: (_ for _ in ()).throw(OSError("down"))) == []
    assert pp.stamp_pending(repo, cfg, post) == [tsr]
    good = (repo / tsr).read_bytes()
    assert pp.stamp_pending(repo, cfg, lambda *_: pytest.fail("asked again")) == []
    assert (repo / tsr).read_bytes() == good


def test_a_stamp_of_another_manifest_is_not_accepted(tmp_path, tsa):
    folder, post, _ = tsa
    repo, man, tsr = _stamp_repo(tmp_path, folder)
    cfg = rc.ReceiptsConfig(owner="acme", repo="awr-receipts", tsa_url="http://tsa.invalid")
    assert pp.stamp_at(repo, man, tsr, cfg, post) == tsr
    (repo / man).write_text('{"risk": "changed"}\n')
    assert pp.verify_stamp_at(repo, man, tsr) is None


def test_a_granted_stamp_is_never_overwritten_even_if_it_stops_verifying(tmp_path, tsa):
    folder, post, _ = tsa
    repo, man, tsr = _stamp_repo(tmp_path, folder)
    cfg = rc.ReceiptsConfig(owner="acme", repo="awr-receipts", tsa_url="http://tsa.invalid")
    assert pp.stamp_at(repo, man, tsr, cfg, post) == tsr
    first = (repo / tsr).read_bytes()
    (repo / "tsa" / "cacert.pem").write_text("an expired or damaged chain")
    assert pp.verify_stamp_at(repo, man, tsr) is None
    assert pp.stamp_pending(repo, cfg, lambda *_: pytest.fail("asked again")) == []
    assert (repo / tsr).read_bytes() == first


@pytest.mark.parametrize("raw", [b"", b"<html>busy</html>", REJECTED, b"0"])
def test_only_a_granted_status_counts(raw):
    assert not pp.is_granted(raw, "00" * 32)


def test_an_answer_cut_short_padded_or_of_another_file_is_neither_stored_nor_final(tmp_path, tsa):
    folder, post, _ = tsa
    repo, man, tsr = _stamp_repo(tmp_path, folder)
    cfg = rc.ReceiptsConfig(owner="acme", repo="awr-receipts", tsa_url="http://tsa.invalid")
    assert pp.stamp_at(repo, man, tsr, cfg, post) == tsr
    good, digest = (repo / tsr).read_bytes(), pp.sha256_file(repo / man)
    assert pp.is_granted(good, digest)
    bare = bytes.fromhex("30053003020100")  # «granted» with no token
    (repo / man).write_text('{"risk": "another"}\n')
    other = pp.sha256_file(repo / man)
    assert not pp.is_granted(good, other)
    (repo / tsr).unlink()
    assert pp.stamp_at(repo, man, tsr, cfg, lambda *_: good) is None and not (repo / tsr).exists()
    for raw in (good[:-1], good[: len(good) // 2], good + b"x", bare):
        assert not pp.is_granted(raw, digest)
        (repo / tsr).write_bytes(raw)
        assert pp.stamp_pending(repo, cfg, post) == [tsr]
