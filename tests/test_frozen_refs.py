"""Phase 7, block M2 (plan v4, 5.1): C and P frozen per cut with complete labels, the as-of states and the
complete-pair walk-forward persistence of phase 1.  Synthetic data only."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from awr import custody as cu
from awr import fog as F
from awr import frozen_refs as fr
from awr import verify as V

EVENTS = ["ea", "eb"]


def _obs(start="2015-01-01", end="2025-01-01", seed=0, p=0.3, nan=0.05) -> pd.DataFrame:
    """3-hourly UTC record with two 0/1 events and a few missing labels."""
    t = pd.date_range(pd.Timestamp(start, tz="UTC"), pd.Timestamp(end, tz="UTC"), freq="3h", inclusive="left")
    rng = np.random.default_rng(seed)
    df = pd.DataFrame({"valid_time": t})
    for i, e in enumerate(EVENTS):
        v = (rng.random(len(t)) < p + 0.1 * i).astype(float)
        v[rng.random(len(t)) < nan] = np.nan
        df[e] = v
    return df


def _perturb(df: pd.DataFrame, mask, seed=99) -> pd.DataFrame:
    out = df.copy()
    rng = np.random.default_rng(seed)
    for e in EVENTS:
        out.loc[mask, e] = (rng.random(int(np.sum(mask))) < 0.5).astype(float)
    return out


def _tables(obs, cut):
    ev = obs[EVENTS]
    return (fr.wind_climatology_table(obs["valid_time"], ev, cut),
            fr.wind_persistence_table(obs["valid_time"], ev, cut))


# --------------------------------------------------------------------------- wind: year end
def test_wind_year_end_pass_of_31_december_belongs_to_the_next_cut():
    obs = _obs(nan=0.0)
    obs[EVENTS] = 1.0  # every label present: the counts are calendar arithmetic
    cut = pd.Timestamp("2022-01-01", tz="UTC")
    P = fr.wind_persistence_table(obs["valid_time"], obs[EVENTS], cut)
    n = P[(P["event"] == "ea") & (P["month"] == 12) & (P["state"] == fr.UNCOND)].set_index("lead_h")["n"]
    dec = 5 * 31  # December days of 2017-2021
    assert n[9] == dec and n[21] == dec  # 31-12 at 09 and 21 UTC: still in 2021
    assert n[24] == dec - 1  # 31-12 + 24 h = 1 January 2022 00 UTC: ends at the cut, out
    assert n[66] == dec - 2  # 30-12 and 31-12 land in January
    assert n[72] == dec - 3  # 29-12 + 72 h = the cut itself
    # The 31-12-2021 + 24 h label is in the 2023 table (state and label inside 2018-2022), not in 2022's.
    hit = obs["valid_time"] == pd.Timestamp("2022-01-01", tz="UTC")
    changed = obs.copy()
    changed.loc[hit, EVENTS] = 0.0
    a22, b22 = (fr.wind_persistence_table(o["valid_time"], o[EVENTS], cut) for o in (obs, changed))
    assert fr.table_sha256(a22) == fr.table_sha256(b22)
    c23 = pd.Timestamp("2023-01-01", tz="UTC")
    a23, b23 = (fr.wind_persistence_table(o["valid_time"], o[EVENTS], c23) for o in (obs, changed))
    assert fr.table_sha256(a23) != fr.table_sha256(b23)


def test_wind_year_end_january_labels_do_not_move_any_forecast_of_that_year():
    """Fin de año: changing the January-N labels changes no persistence forecast issued in year N (the
    states are the as-of states, held fixed); the phase-1 function does change, which is the bug."""
    obs = _obs()
    cut = pd.Timestamp("2022-01-01", tz="UTC")
    jan = (obs["valid_time"] >= cut) & (obs["valid_time"] < pd.Timestamp("2022-02-01", tz="UTC"))
    changed = _perturb(obs, jan)
    days = pd.date_range("2022-01-01", "2022-12-31", freq="D", tz="UTC")
    init = np.repeat(days, len(fr.WIND_LEADS))
    lead = np.tile(fr.WIND_LEADS, len(days))
    state = np.random.default_rng(5).integers(0, 2, len(init)).astype(float)
    for e in EVENTS:
        p = [fr.wind_persistence_forecast(fr.wind_persistence_table(o["valid_time"], o[EVENTS], cut), e,
                                          init, lead, state) for o in (obs, changed)]
        assert np.array_equal(p[0], p[1], equal_nan=True)
    # Secondary walk-forward (phase 1 with complete pairs): the 06 UTC states read from the same record are
    # kept, every other January label changes.
    keep_states = jan & (obs["valid_time"].dt.hour != fr.PERSIST_ANCHOR_H)
    changed = _perturb(obs, keep_states)
    new = [fr.walk_forward_persistence_complete(o["valid_time"], o[EVENTS], init, lead) for o in (obs, changed)]
    pd.testing.assert_frame_equal(new[0], new[1])
    old = [V.walk_forward_persistence(o["valid_time"], o[EVENTS], init, lead) for o in (obs, changed)]
    moved = ~np.isclose(old[0].to_numpy(), old[1].to_numpy(), equal_nan=True)
    assert moved.any()  # the test bites: the frozen phase-1 function lets January labels in
    assert set(pd.DatetimeIndex(init[moved.any(axis=1)]).month) == {12}


def test_walk_forward_complete_differs_from_phase1_only_in_december_cells():
    obs = _obs()
    days = pd.date_range("2021-01-01", "2023-12-31", freq="D", tz="UTC")
    init = np.repeat(days, len(fr.WIND_LEADS))
    lead = np.tile(fr.WIND_LEADS, len(days))
    old = V.walk_forward_persistence(obs["valid_time"], obs[EVENTS], init, lead).to_numpy()
    new = fr.walk_forward_persistence_complete(obs["valid_time"], obs[EVENTS], init, lead).to_numpy()
    dec = pd.DatetimeIndex(init).month == 12
    assert np.array_equal(old[~dec], new[~dec], equal_nan=True)
    assert not np.array_equal(old[dec], new[dec], equal_nan=True)
    short = dec & (lead <= 21)  # leads that never leave the year: unchanged too
    assert np.array_equal(old[short], new[short], equal_nan=True)


def test_phase1_persistence_never_consumed_a_label_after_the_issue():
    """What the erratum states: the year crossing put labels of year N in year N's table, but every case
    that used them was issued after them (December cell, December runs)."""
    obs = _obs()
    for x in ("2022-01-02", "2022-01-04", "2022-06-15", "2022-12-20"):
        t = pd.Timestamp(x, tz="UTC")
        changed = _perturb(obs, obs["valid_time"] >= t)
        days = pd.date_range(pd.Timestamp("2021-12-01", tz="UTC"), t - pd.Timedelta(days=1), freq="D")  # D + 07:40 < t
        init = np.repeat(days, len(fr.WIND_LEADS))
        lead = np.tile(fr.WIND_LEADS, len(days))
        a, b = (V.walk_forward_persistence(o["valid_time"], o[EVENTS], init, lead) for o in (obs, changed))
        pd.testing.assert_frame_equal(a, b)


def test_walk_forward_climatology_complete_reproduces_phase1():
    """The phase-1 wind climatology already used only labels before the issue year: rebuilt from the
    frozen tables it is identical (no year crossing in C)."""
    obs = _obs()
    years = range(2020, 2025)
    old = V.walk_forward_climatology(obs["valid_time"], obs[EVENTS], years)
    new = fr.walk_forward_climatology_complete(obs["valid_time"], obs[EVENTS], years)
    pd.testing.assert_frame_equal(old.sort_index(), new[old.columns].sort_index(), check_dtype=False)


# --------------------------------------------------------------------------- wind: invariance
@pytest.mark.parametrize("cut", [*cu.CUTS[:3], pd.Timestamp("2022-07-15 06:00", tz="UTC")])
def test_wind_tables_invariant_to_labels_after_the_cut(cut):
    obs = _obs()
    late = fr.wind_label_avail(obs["valid_time"]) > cut
    a, b = _tables(obs, cut), _tables(_perturb(obs, late), cut)
    for x, y in zip(a, b, strict=True):
        assert fr.table_sha256(x) == fr.table_sha256(y)
    early = ~late & (obs["valid_time"] >= fr.wind_window(cut)[0])
    c = _tables(_perturb(obs, early), cut)
    assert fr.table_sha256(a[1]) != fr.table_sha256(c[1])  # the hash sees the labels it should


def _reports(start="2016-01-01", end="2023-01-01", seed=1) -> pd.DataFrame:
    t = pd.date_range(pd.Timestamp(start, tz="UTC"), pd.Timestamp(end, tz="UTC"), freq="30min", inclusive="left")
    rng = np.random.default_rng(seed)
    return pd.DataFrame({"valid": t, "x": rng.gamma(2.0, 5.0, len(t))})


def _events_fn(rep: pd.DataFrame, times) -> pd.DataFrame:
    """Toy observed_series: 0/1 exceedances of the maximum of x over (t - 3 h, t] (>= 2 reports)."""
    times = pd.DatetimeIndex(times)
    out = pd.DataFrame({"valid_time": times})
    if not len(rep):
        out["ea"] = out["eb"] = np.nan
        return out
    w = rep.assign(wend=rep["valid"].dt.ceil("3h")).groupby("wend")["x"].agg(["max", "size"]).reindex(times)
    ok = w["size"].fillna(0).to_numpy() >= 2
    out["ea"] = np.where(ok, (w["max"] > 20).astype(float), np.nan)
    out["eb"] = np.where(ok, (w["max"] > 28).astype(float), np.nan)
    return out


def test_wind_forecast_bit_identical_when_reports_after_the_state_cut_change():
    rep = _reports()
    cut = pd.Timestamp("2022-01-01", tz="UTC")
    days = pd.date_range("2022-03-01", "2022-03-20", freq="D", tz="UTC")

    def forecast(r, day):
        reader = fr.FrameReader(r)
        tab = fr.build_wind_tables(reader, "XXXX", cut, _events_fn, EVENTS)
        st = fr.wind_state_asof(reader, "XXXX", [day], _events_fn, EVENTS)
        return np.concatenate([fr.wind_persistence_forecast(tab["P"], e, [day] * 3, [9, 33, 72],
                                                            np.repeat(st[f"state_{e}"].to_numpy(), 3))
                               for e in EVENTS]), st

    for day in days[::6]:
        base, st = forecast(rep, day)
        assert st["obs_time_max"].iloc[0] <= day + pd.Timedelta(hours=6, minutes=10)
        assert st["avail_assumed"].iloc[0] <= day + pd.Timedelta(hours=cu.WIND_AVAIL_H)
        after = rep["valid"] > day + pd.Timedelta(hours=6, minutes=10)
        changed = rep.copy()
        changed.loc[after, "x"] = np.random.default_rng(3).gamma(2.0, 9.0, int(after.sum()))
        again, _ = forecast(changed, day)
        assert np.array_equal(base, again, equal_nan=True)
    # The state does read the reports of its window (the test is not vacuous).
    reader = fr.FrameReader(rep)
    st0 = fr.wind_state_asof(reader, "XXXX", days, _events_fn, EVENTS)
    win = (rep["valid"].dt.hour >= 3) & (rep["valid"].dt.hour <= 6)
    st1 = fr.wind_state_asof(fr.FrameReader(rep.assign(x=np.where(win, 0.0, rep["x"]))), "XXXX", days,
                             _events_fn, EVENTS)
    assert not st0["state_ea"].equals(st1["state_ea"])


# --------------------------------------------------------------------------- fog
def _nights(start="2010-01-01", end="2024-12-31", seed=2) -> tuple[pd.DataFrame, pd.Series]:
    idx = pd.date_range(start, end, freq="D", name="night")
    rng = np.random.default_rng(seed)
    n = pd.DataFrame(index=idx)
    n["ok"] = rng.random(len(idx)) > 0.05
    n["v800"] = (rng.random(len(idx)) < 0.2).astype(float)
    state = pd.Series((rng.random(len(idx)) < 0.25).astype(float), index=idx)
    state[rng.random(len(idx)) < 0.03] = np.nan
    return n, state


@pytest.mark.parametrize("cut", cu.CUTS)
def test_fog_tables_invariant_to_nights_after_the_cut(cut):
    nights, state = _nights()
    late = fr.fog_label_avail(nights.index) > cut
    changed = nights.copy()
    changed.loc[late, "v800"] = 1.0 - changed.loc[late, "v800"]
    for k in (1, 2):
        a = (fr.fog_climatology_table(nights, "v800", cut), fr.fog_persistence_table(nights, state, "v800", k, cut))
        b = (fr.fog_climatology_table(changed, "v800", cut), fr.fog_persistence_table(changed, state, "v800", k, cut))
        for x, y in zip(a, b, strict=True):
            assert fr.table_sha256(x) == fr.table_sha256(y)


def test_fog_year_end_pair_into_january_is_out_of_the_cut():
    nights, state = _nights()
    nights["ok"], nights["v800"] = True, 1.0
    state[:] = 1.0
    cut = pd.Timestamp("2022-01-01", tz="UTC")
    p1 = fr.fog_persistence_table(nights, state, "v800", 1, cut).set_index(["month", "state"])["n"]
    jan_nights = int(((nights.index.month == 1) & (nights.index >= "2012-01-01") & (nights.index < "2022-01-01")).sum())
    assert p1[(1, 1)] == jan_nights  # 31-12-2021 -> 01-01-2022 not counted
    p1_next = fr.fog_persistence_table(nights, state, "v800", 1, pd.Timestamp("2023-01-01", tz="UTC"))
    assert p1_next.set_index(["month", "state"])["n"][(1, 1)] == jan_nights + 31


def test_fog_frozen_at_season_start_reproduces_phase3_references():
    """At the season start the frozen fog tables give exactly phase 3's walk-forward C and P."""
    nights, state = _nights()
    cut = pd.Timestamp("2021-07-01", tz="UTC")
    runs = pd.date_range("2021-07-01", "2022-06-28", freq="D")
    clim = fr.fog_climatology_table(nights, "v800", cut)
    for k in (1, 2):
        tn = runs + pd.Timedelta(days=k)
        assert np.allclose(fr.fog_climatology_forecast(clim, tn), F.walk_forward_climatology(nights, "v800", tn),
                           equal_nan=True, rtol=0, atol=1e-15)
        pers = fr.fog_persistence_table(nights, state, "v800", k, cut)
        ours = fr.fog_persistence_forecast(clim, pers, runs, k, state.reindex(runs).to_numpy())
        theirs = F.walk_forward_persistence(nights, state, "v800", runs, k)
        assert np.allclose(ours, theirs, equal_nan=True, rtol=0, atol=1e-15)


def test_fog_phase3_persistence_already_uses_complete_nights():
    """Phase 3's walk-forward P/C (cut at the issue) do not move when nights complete after it change."""
    nights, state = _nights()
    runs = pd.date_range("2022-02-01", "2022-02-10", freq="D")
    avail = F.available_until(runs, "morning")
    base = F.walk_forward_persistence(nights, state, "v800", runs, 1, avail=avail)
    for r, a in zip(runs, avail, strict=True):
        changed = nights.copy()
        changed.loc[changed.index >= a, "v800"] = 1.0 - changed.loc[changed.index >= a, "v800"]
        i = runs.get_loc(r)
        again = F.walk_forward_persistence(changed, state, "v800", runs[i:i + 1], 1, avail=avail[i:i + 1])
        assert np.array_equal(base[i:i + 1], again, equal_nan=True)


def test_fog_state_uses_reports_strictly_before_0700():
    day = pd.Timestamp("2022-03-10", tz="UTC")
    t = day + pd.to_timedelta([60, 180, 300, 419, 420, 430], unit="min")
    rep = pd.DataFrame({"valid": t, "v800": [False, False, False, False, True, True]})
    ident = lambda df: df  # noqa: E731
    st = fr.fog_state_asof(fr.FrameReader(rep), "XXXX", [day], ["v800"], ident)
    assert st["state_v800"].iloc[0] == 0.0  # the 07:00 report is not read
    assert st["obs_time_max"].iloc[0] == day + pd.Timedelta(minutes=419)
    assert st["avail_assumed"].iloc[0] <= day + pd.Timedelta(hours=cu.FOG_AVAIL_H)
    rep.loc[3, "v800"] = True  # 06:59
    st = fr.fog_state_asof(fr.FrameReader(rep), "XXXX", [day], ["v800"], ident)
    assert st["state_v800"].iloc[0] == 1.0
    empty = fr.fog_state_asof(fr.FrameReader(rep), "XXXX", [day + pd.Timedelta(days=1)], ["v800"], ident)
    assert np.isnan(empty["state_v800"].iloc[0]) and pd.isna(empty["obs_time_max"].iloc[0])


# --------------------------------------------------------------------------- as-of reader on the custody
def test_states_read_through_asof_reader_never_need_the_custody_in_development(tmp_path: Path):
    data = tmp_path / "data"
    rel = "phase7/dev/metar/LEBL.parquet"
    p = data / rel
    p.parent.mkdir(parents=True)
    rep = _reports("2024-11-01", "2025-01-01")
    rep["metar"] = "X"
    rep.to_parquet(p, index=False)
    allow = tmp_path / "allow.json"
    allow.write_text(json.dumps({"files": {rel: {"kind": "metar_dev", "icao": "LEBL", "source": "metar/LEBL.parquet",
                                                 "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}}}))
    reader = cu.AsofReader(None, tmp_path / "manifest.json", allow, data)
    days = pd.date_range("2024-12-20", "2024-12-31", freq="D", tz="UTC")
    st = fr.wind_state_asof(reader, "LEBL", days, _events_fn, EVENTS)
    assert st["state_ea"].notna().all()
    assert (st["avail_assumed"] <= days + pd.Timedelta(hours=cu.WIND_AVAIL_H)).all()
    tab = fr.build_wind_tables(reader, "LEBL", cu.TEST_START, _events_fn, EVENTS)
    assert len(tab["C"]) and len(tab["P"])
    with pytest.raises(cu.CustodyError):  # a test-period state needs the opening order
        fr.wind_state_asof(reader, "LEBL", [pd.Timestamp("2025-01-02", tz="UTC")], _events_fn, EVENTS)


def test_table_hash_is_canonical():
    obs = _obs()
    c, _ = _tables(obs, cu.CUTS[0])
    assert fr.table_sha256(c) == fr.table_sha256(c.sample(frac=1, random_state=0))
    e = fr.frozen_entry({"C": c}, cu.CUTS[0], "LEBL")
    assert e["tables"]["C"]["sha256"] == fr.table_sha256(c) and e["cut"].startswith("2022-01-01")
