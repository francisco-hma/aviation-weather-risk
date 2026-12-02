# Phase 4.1 protocol: European proxy verification of the frozen icing models with IAGOS (frozen before any cross)

**The truth is a supercooled-saturation proxy, not icing, and it is partly circular with a forecast built from
GEFS temperature and humidity.** This page freezes the protocol of the phase-4 IAGOS addendum (tag `v0.4.1`)
after the blind inventory (T0) and the sensor readings (T2), and **before any forecast was scored against a
real IAGOS label** (the version-1 dry run did cross the real label eligibility with forecasts, under random
labels: section 7, E4). The opening will be **the first formal scoring against real labels of the reserved
period, not a strictly blind opening** (section 7). Machine-readable twin:
[`results/phase4/iagos/frozen_iagos_protocol.json`](../results/phase4/iagos/frozen_iagos_protocol.json)
(version 3: settings, decisions and the SHA-256 pins of code, inputs, models and environment; versions 1 and 2
are kept as `frozen_iagos_protocol_v1.json` / `_v2.json` and referenced by hash). Results: [`icing_europe.md`](icing_europe.md). The
plan (`phase4-iagos-plan.md`, decisions D1-D3, the seven G1 changes, the learning curve of its section 6.4)
lives outside the repo; this page restates what the code does. Section 7 is the exposure register of the
reserved period; section 8 gives the reasons of the re-freezes.

## 1. Truth (unchanged from the plan)

- Sample valid: validity flag 0 for `RHL_P1`, `air_temp_AC` and `air_press_AC`. Saturated: `RHL_P1 >= 0.95`;
  dry: `RHL_P1 < 0.80`; window -20 < T < 0 degC.
- Unit: 50 hPa layer `(p - 50, p]` of an ascent (before `index_ascent`) or descent (from `index_descent`),
  p = 850 ... 450 hPa (the last includes 400.0). Rules, first match decides: (1) < 5 valid samples -> out;
  (2) >= 3 saturated samples in the window -> **yes**; (3) 1-2 saturated in the window, or a saturated sample
  outside it -> out; (4) all valid samples dry and median T < 0 degC -> **no**; (5) the rest -> out.
- Events: **SAT** (primary: 2 vs 4), SAT_dura (2 vs 4 with -20 < median T < 0), SAT_todo (2 vs every layer with
  >= 5 valid samples and median T < 0 that is not yes).

## 2. Decisions taken at T0 and T2 (before any cross)

| decision | evidence | effect |
|---|---|---|
| Tolerance **+-1 h** | T0: with +-1 h the minimum sample is met (257 SAT yes, 4 652 no, 150 valid times with a yes, 96 weeks, 158 / 1 002 profiles with yes / no; `inventory.csv`, before GEFS losses) | +-2 h is a sensitivity only |
| Refit by **single partition** (descriptive) | T0: 178 fit-eligible SAT yes before the first origin 2024-03-01, below the 200 of the plan | train 2022-04..2024-04, validation 2024-05..08, test 2024-09..12 (issue times), no verdict |
| Thresholds 0.95 / 0.80 are a **design decision** | T2: no uncertainty of the IAGOS capacitive hygrometer was found for these warm sensor temperatures. Neis et al. (2015, *Tellus B* 67, 28320) give 5 % RH over liquid water for sensor temperatures from -40 to 0 degC (cruise air, sensor about 35 K above ambient); Helten et al. (1998, *JGR* 103, 25643; abstract only) give +-4 % RH for the older MOZAIC sensor in the middle troposphere. The two thresholds are not derived from an instrument uncertainty | first line of the limitations; variants 0.90 and 1.00 published next to the primary |
| Layers stay **50 hPa** | T2: response time tau = exp(30 - 0.1033 T_sensor) s (Neis et al. 2015, eq. 2), **fitted for 233-273 K only**. At the stagnation temperature (`air_stag_temp_P1`, the sensor-temperature proxy) of valid samples with -20 < T < 0 degC, inside the fitted range: 5th percentile -1.8 degC -> 7.2 s, 1st percentile -5.4 degC -> 10.4 s. The median (7.0 degC -> 2.9 s) lies above 273 K and is an **extrapolation, not used as evidence**. Time to cross a 50 hPa layer (geometry only): median 80 s, 5th percentile 40 s, 1st percentile 28 s. Helten et al. (1998): better than 10 s in the lower and middle troposphere | the in-range time constants are well below the crossing time of almost every layer, so 50 hPa is kept; the behaviour at sensor temperatures above 0 degC is unknown (limitation) |
| Behaviour in cloud: **unknown** | T2: Neis et al. (2015) excluded air warmer than -40 degC "to minimise the perturbation of measurements by potentially sampled liquid water droplets"; no evaluation inside supercooled liquid cloud was found | limitation: the yes layers are exactly the regime nobody evaluated |
| ERA5 names | E3: a test request (2022-04) with the four pressure-level variables and `surface_pressure` returned `expver` 0001 | requests split to <= 6 000 fields (the CDS refused about 13 000); any value other than 0001, or a missing `expver`, is rejected |
| Files per download | `inventory_files.csv` (file metadata only): download x year x arrival airport and the 594 flights present in both downloads (one file kept per flight: highest file version, then latest modification) | describes the France / Iberia composition |

## 3. Cases, times, groups

One forecast per layer: the 00 UTC GEFS run, valid 06 / 12 / 18 UTC -> lead 30 / 36 / 42 h; valid 00 UTC ->
24 h on even and 48 h on odd day of year. Layer time within +-1 h of the valid time; issue = run + 6 h;
nominal case pressure (825 ... 425 hPa); nearest GEFS cell; levels below the control's surface pressure
dropped; ln p interpolation; a case needs all 31 members. Indivisible groups: same flight, same UTC day or
same run (chained). Bootstrap blocks: ISO week of each group's earliest issue. Embargo of 3 days on issue,
valid +- tolerance and observation; groups touching a boundary are purged.

## 4. Systems, measures and wording

Main table (same rows): **C_EU** (walk-forward IAGOS climatology by band x airport group x month, labels
observed before the issue; *retrospective*), **H** (ensemble-mean RH over water), **W** (member fraction with
-20 < T < 0 degC and RHw >= 95 %), **P** (ensemble-mean FIP-like potential), **L1**, **L2** (phase-4 models of
`v0.4.0`, refit exactly and checked: |dp| <= 1e-9 on the 3 979 US test reports, AUC 0.806841 / 0.821312;
`reproduction.json`). `logit_C` of the frozen models: the PIREP walk-forward climatology with region "EU",
i.e. its band level. Primary: AUC of SAT, L2 - C_EU and L2 - P; controls L2 - H and L2 - W in SAT and SAT_dura.
95 % block-bootstrap intervals (2 000 resamples), Benjamini-Hochberg (q = 0.05) on the secondary
differences. Wording: interval above 0 "advantage demonstrated over X", across 0 "advantage not demonstrated
over X", below 0 "worse than X"; headline by the rule of the plan's section 3; a verdict only if the minimum
sample holds on the rows of that table (>= 20 valid times with a yes, >= 30 occupied weeks, >= 100 yes and
>= 100 no from >= 50 profiles, each class in >= 30 profiles and >= 20 weeks). The check runs on **every**
table (main, events, ICIP, strata, sensitivities, refit): a row set below the minimum is labelled
"descriptive (minimum sample not met)" and gets no verdict word; the refit is descriptive in any case.

Secondary and sensitivities as declared: L1 with the four differences, SAT_todo, L2 - N (`ICIP`, p <= 800 hPa),
E0 - D, strata (airport group, band, phase, box, season, year, lead), thresholds 0.90 / 1.00, windows
-25..0, -15..-2 and -20..-5 degC, `air_temp_P1`, yes with 1 / 5 / 3 consecutive samples, +-2 h, start
2023-01-01, `logit_C` fixed at its training mean, nearest cell vs 3 x 3 maximum; the ERA5 analysis
reference A (own table, no verdict, read from a pinned snapshot `era5_snapshot.json` that states its status
complete / partial / n/d and its coverage of the case layers); the refit (phase-4 ladder and grids, `logit_C` = logit C_EU, network
embedding = airport group; *retrospective*, descriptive); the learning curve (25/50/75/100 % of the training
groups, nested, seeds 20261201-20261210, "not flattened" if the 75 -> 100 % gain of the network exceeds 0.005
or its interval excludes 0; development data only; C_EU of the training and validation rows recomputed from the
labelled layers of the subsampled training rows only, never from a validation layer). Canaries: truth shuffled within the C_EU stratum;
forecast of another day at the same airport group and layer.

## 5. Physical separation and the gate

- **Development flights**: the whole, unfiltered time vector of the flight's file ends before 2024-08-29 (the
  test boundary 2024-09-01 minus the 3-day embargo); flights without a usable time, or whose name date is more
  than 2 days from their first sample, are reserved. `--build` reads position, time and pressure only and
  hashes no file. `--custody-reserved` moves **every L2 file of the 727 reserved flights** (833 files) out of
  `iagos_raw` into `$AWR_DATA_DIR/iagos_reserved_custody` (folder 0700, files 000) and writes their SHA-256,
  computed there, to `reserved_manifest.json`. `--build-dev-truth` reads the humidity and temperature of the
  3 689 development flights (each file read once, hashed, deserialized from those bytes) into
  `truth_dev.parquet`. `awr.icing_iagos.read_l2(truth=True)` refuses, before opening the file, without an
  access object for that path; the object has no public constructor and is granted for the reserved files only
  by `reserve`, after the reservation. Training and validation rows come from development flights only.
- `--develop-prepare` writes the development frame, a copy of the frozen protocol and `dev_manifest.json` (exactly
  the three development files with their SHA-256, and the hash of the freeze); only those files go to Kaggle.
  `--develop-run` refuses any other name or an unbound freeze, reads each file once, checks its hash,
  deserializes from those bytes and stops if any time reaches the reserved period. `--pin-development` hashes the development outputs (`development_pins.json`).
- `--dry-run` runs the evaluation path on a fully synthetic frame and reads no data file.
- `--final` is exclusive (one stage per call). First, with the standard library only and before the analysis
  code is imported, it checks the code pins and the installed versions (numpy, pandas, scikit-learn, scipy,
  torch, h5py, pyarrow, Python). Then it reads **every artifact it will consume once into memory**, hashes
  those same bytes and compares them with the freeze: the import closure, settings and `IBERIAN_BOX`, every
  pinned input and cache (flights, geometry, layers, GEFS features, C_US, PIREP history, frozen models, US
  design matrix, development truth and its manifest, the custody manifest, inventories, reproduction and
  reconciliation), the phase-4 frozen choices, this page, the development pins and files, the ERA5 snapshot
  (refused if its parquet changed) and **every reserved L2 file against the custody manifest** (bytes only, no
  humidity deserialized); and that the pickled L1 / L2 still give the saved v0.4.0 US test predictions
  (|dp| <= 1e-9). Only then it creates `test_opened.json` with `O_CREAT | O_EXCL`, gets the access object and
  deserializes the reserved humidity from the verified bytes; nothing is reopened. `--era5-snapshot` is refused
  once the reservation exists. Any mismatch stops it with nothing reserved.

## 6. Order of the stages

`--build`, `--inventory-files`, `--features`, `--reproduce`, `--custody-reserved`, `--build-dev-truth` (no
truth x forecast) ->
**`--freeze`** (this page) -> `--develop-prepare` / `--develop-run` (Kaggle) / `--pin-development` (train +
validation of the single partition, development flights only; the transfer is not scored) -> `--dry-run`
(synthetic) -> review -> `--era5-snapshot` -> **`--final`** once: the transfer over 2023-02-01..2024-12-31 and
the refit test 2024-09..12.

## 7. Exposure register of the reserved period (reviews 1 and 2)

Reserved period: everything at or after 2024-08-29 (test 2024-09..12 and its embargo). What was generated
before this register, who could see it, and whether it reached a decision:

| # | what | content | who could see it | reached a decision? |
|---|---|---|---|---|
| E1 | T0 inventory (`--inventory`, version 1), printed and written to `inventory.csv` | label counts only (no forecast): SAT yes / no in the single-partition test window and pooled over the rolling-origin windows, with the minimum-sample checks; plus totals over 2023-02..2024-12 that include the reserved period (section 2, first row) | the building agent (console); the coordinator and the Codex reviewer through the working tree (never committed); the totals also in the G3 message | the +-1 h tolerance used the totals, as the plan prescribes for the blind T0 count; no other choice uses them. The 12 test-window rows were removed from `inventory.csv` without recomputation; the stage that produced them is gone |
| E2 | `cases_tol1_blind.parquet` | the three events of every +-1 h case, all dates (labels, no forecast) | written by the T0 stage; not opened afterwards | none |
| E3 | `truth_samples.parquet` | humidity and temperature of every flight, all dates | read in memory by the version-1 stages (inventory, T2 stagnation-temperature percentiles, assembly) | T2 used only the stagnation temperature of in-window samples (no humidity label); no other decision |
| E4 | version-1 dry run (`dry_run/`, `dry_img/`, `preds_dry_run.parquet`) | frozen forecasts scored against **random** labels (every defined label replaced by Bernoulli 0.05, C_EU rebuilt from the same random labels); the main run on development rows only, but the 12 sensitivities on all dates, so their row counts reflect which reserved layers have a defined label | the building agent saw the main run's summary, manifest and canaries (AUCs about 0.5) and one figure; the sensitivity tables were not opened | none |
| E5 | version-1 assembly in memory | the true labels of all dates were classified, and frozen predictions computed for development rows, inside the process; nothing reserved was written or scored | nobody | none |
| E6 | version-1 development: Kaggle run 1, kept **in the repo working tree** as `results/phase4/iagos/development_run1/` (not in custody), and a development frame written once before the version-1 freeze (deleted) | development rows only (times before 2024-08-29) | the building agent, the coordinator; Kaggle private dataset | the run 1 choices and its learning curve are superseded (section 8) |
| E7 | phase-6 compact tables `$AWR_DATA_DIR/iagos/profiles/` and `cruise/` (built by `scripts/phase6_iagos.py`, step `compact`, from the same raw tree before the custody) | copies of `RHL_P1`, `RHI_P1` and `air_temp_P1` with their flags for **all flights, all dates**: `profiles/` 400-850 hPa inside the union box (the icing domain; from its parquet statistics: 400-850 hPa, 223.4-303.9 K, 2022-01-01 to 2025-01-01), `cruise/` 150-350 hPa (contrails) | the phase-6 agents: the profile table was read for geometry only (`scripts/build_iagos_extraction_inputs.py`, columns flight, time, position, pressure) and rewritten whole when the winds were added; the phase-6 analysis uses the cruise ice-saturation (`rhi`), not `rhl` | none in phase 4.1, whose code never reads these tables (test). Measure taken before G4: the coordinator locked (mode 000) the monthly files 2024-08 to 2024-12 of `profiles/` (hashes in the project notes, `phase4-1-profiles-locked.sha256`); they are unlocked only after the opening. The rest stays with phase 6, recorded here, not opened |

Files E2-E4 and the version-1 development folders on the data disk are in custody
(`$AWR_DATA_DIR/phase4_iagos_custody`, folder 0700, files 000, SHA-256 in
`results/phase4/iagos/custody_sha256.txt`), not opened since; `development_run1/` (E6) stays in the repo.
No forecast has been scored against a real label of the reserved period, but the reserved labels were
classified (E3, E5), counted (E1), copied by phase 6 (E7) and their eligibility was crossed with forecasts under
random labels (E4). **It cannot be proven** that this had no influence on a later choice; the later choices are
either fixed by the plan or selected by code on validation rows of development flights, and the AUC does not
depend on the base rate. The opening is therefore **the first formal scoring against real labels, not a
strictly blind opening**.

## 8. Re-freezes and their reasons

Version 1 (frozen 2026-12-01 17:56 UTC) is kept unchanged as `frozen_iagos_protocol_v1.json`; the diff of an
intermediate, never-frozen version (figures inside the hashed script) is in
`postfreeze_diff_3310_to_208d.patch`. Version 2 answers the first Codex review (no-go):

1. Physical separation: humidity read per flight; development flights only before `--final`; the version-1
   stages that read all humidity (`--inventory`, the global truth store) are removed; dry run fully synthetic.
2. Exclusive `--final` with every check before any label and an atomic reservation; pins of the whole import
   closure, settings, environment, inputs, caches, models and development outputs.
3. Reproduction reconciled with `v0.4.0` (byte-identical phase-4 files; the fitted models, the US design matrix
   with the saved predictions and the PIREP label history pinned).
4. Learning curve: C_EU no longer uses validation layers (the version-1 gain of the network is void).
5. ERA5 from a pinned snapshot with declared status and coverage, no verdict; missing `expver` rejected.
6. The minimum sample applies to every table.
7. Wording: the RHL thresholds are a design decision; the 2.9 s time constant is an extrapolation.

Version 3 answers the second Codex review (no-go); version 2 is kept as `frozen_iagos_protocol_v2.json`:

1. The reserved L2 files left the raw tree for a custody folder with its own manifest; reading humidity needs
   an access object that only the reservation grants (a free dict is refused).
2. Development membership from the whole, unfiltered time vector of each flight; ambiguous or undated flights
   are reserved. 32 more flights are reserved, all without profile samples in the domain (one of them departs
   on 2024-08-28 and lands after the cut), so the development flights with profiles are unchanged (the same
   743 092 samples); `--build` no longer hashes the reserved bytes.
3. `--final` deserializes from the bytes it hashed (nothing reopened), validates every reserved L2 against the
   custody manifest before the reservation, checks a static manifest of code and library versions before the
   heavy imports, and pins h5py and pyarrow.
4. ERA5: `expver` checked separately for the pressure levels and the surface; the rows of each request bound to
   it by a hash; `2022-05_north` declared as superseded; coverage always published.
5. Development manifest with exact names, bound to the freeze before anything is deserialized.
6. Wording: thresholds as a design decision (no sigma); stratum figure marks the tables below the minimum.
