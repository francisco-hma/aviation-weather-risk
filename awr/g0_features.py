"""Phase 7, block M0 (plan v4, 13.2): deliverables E1 (download status) and E2 (feature matrix) of gate G0.

E2 is the recipe the builder does not choose.  Every row is ``arm or candidate x column`` with its source model,
archive field, the ONE transformation that produces it (a function of the frozen code with its line, or an
identifier of a formula of the plan; never free text), its leads or window, and the first and last day, gaps
and verdict read from the DEVELOPMENT files (never the custody) and from the manifests.

A row is ``comprobado = sí`` only when every airport the row needs has its source file on the development
allow-list with the field present; until the IFS/GEFS extractions of the new airports arrive, the rows that
depend on them stay ``no`` with the note ``pendiente de extracción``.  Re-running the generator after
``scripts/phase7_custody.py run`` closes them by itself.

Code references are ``module.function@L<line>``: ``@L`` is the line of the statement that produces the column,
found by looking for a token inside the function (the generator stops if it is not there) so the references
cannot drift silently.  Plan references are ``plan-v4 §<section> <candidate> <column>``.
"""
from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq

from awr import custody as cu
from awr import g0_audit as g0
from awr.config import DATA_DIR
from awr.custody import DevReader

REPO = cu.REPO_ROOT
LEARN_START = pd.Timestamp("2020-10-01")
LEARN_LAST = pd.Timestamp("2024-12-31")
ENS_MODELS = ("ifs", "gefs")
FOG_NEW = tuple(a for a in g0.WIND_AIRPORTS)  # the nine fog airports of the test are these ten minus LEZL
FOG_AIRPORTS = tuple(a for a in FOG_NEW if a != "LEZL")
REFERENCE_AIRPORTS = ("LEMD", "LEMG")  # development ensemble files that exist today (phases 1 and 3)
PENDING = "pendiente de extracción"

E2_COLUMNS = [
    "brazo_o_candidato", "columna", "modelo_fuente", "campo_de_archivo", "transformación",
    "plazos_o_ventana", "desde", "hasta", "huecos", "comprobado", "nota",
]
E1_COLUMNS = ["ruta", "clase", "icao", "modelo", "mes", "esperado", "presente", "sha256_coincide"]


# =========================================================================== code references
_AST_CACHE: dict[Path, ast.Module] = {}


def _module_path(mod: str) -> Path:
    return REPO / (mod.replace(".", "/") + ".py")


def code_ref(mod: str, func: str, token: str | None = None) -> str:
    """``mod.func@L<line>``: ``token`` is searched inside the (possibly nested) function ``func`` of ``mod`` and
    the first line that contains it is returned; without a token, the ``def`` line.  Raises if absent."""
    path = _module_path(mod)
    src = path.read_text().splitlines()
    tree = _AST_CACHE.setdefault(path, ast.parse(path.read_text()))
    nodes = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == func]
    if not nodes:
        raise KeyError(f"{mod}.{func} not found")
    if token is None:
        return f"{mod}.{func}@L{nodes[0].lineno}"
    for node in nodes:
        for ln in range(node.lineno, node.end_lineno + 1):
            if token in src[ln - 1]:
                return f"{mod}.{func}@L{ln}"
    raise KeyError(f"token {token!r} not in {mod}.{func}")


CODE_REF_RE = re.compile(r"^(awr|scripts)\.[A-Za-z0-9_.]+\.[A-Za-z_][A-Za-z0-9_]*@L[0-9]+$")
PLAN_REF_RE = re.compile(r"^plan-v4 §[0-9]+(\.[0-9]+)*( [A-Za-z0-9_.+*/()×-]+){1,3}$")


def check_transformation(t: str) -> bool:
    """True for a code reference whose line is inside the named function, or a plan formula identifier."""
    if CODE_REF_RE.match(t):
        ref, line = t.rsplit("@L", 1)
        mod, func = ref.rsplit(".", 1)
        path = _module_path(mod)
        if not path.is_file():
            return False
        tree = ast.parse(path.read_text())
        return any(n.lineno <= int(line) <= n.end_lineno for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == func)
    return bool(PLAN_REF_RE.match(t))


# =========================================================================== coverage engine
@dataclass
class Cov:
    desde: str = ""
    hasta: str = ""
    huecos: str = ""
    ok: bool = False
    nota: str = ""


def _ranges(days: pd.DatetimeIndex) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    """Maximal runs of consecutive days."""
    if len(days) == 0:
        return []
    d = pd.DatetimeIndex(sorted(days))
    brk = (d[1:] - d[:-1]) > pd.Timedelta(days=1)
    starts = [d[0], *d[1:][brk]]
    ends = [*d[:-1][brk], d[-1]]
    return list(zip(starts, ends))


def describe_gaps(missing_days: pd.DatetimeIndex, top: int = 4) -> str:
    """Text of the gap runs: all of them if few, else the count and the longest ones."""
    r = _ranges(missing_days)
    if not r:
        return "ninguno"
    fmt = lambda a, b: f"{a:%Y-%m-%d}..{b:%Y-%m-%d} ({(b - a).days + 1} d)"
    r = sorted(r, key=lambda x: -(x[1] - x[0]).days)
    shown = "; ".join(fmt(a, b) for a, b in sorted(r[:top]))
    return shown if len(r) <= top else f"{len(r)} rangos, {len(missing_days)} d; mayores: {shown}"


class Coverage:
    """Reads development files through :class:`DevReader` (and manifests) and answers coverage queries.

    ``airports_ens`` limits which airports the ensemble queries consider; the default is every airport that has
    at least one ensemble file on the allow-list."""

    def __init__(self, reader: DevReader | None = None, data_dir: Path = DATA_DIR):
        self.reader = reader or DevReader()
        self.data_dir = Path(data_dir)
        self._days: dict[tuple, pd.DataFrame | None] = {}
        self._metar: dict[str, dict] = {}
        self._allowed = {r for r in self.reader.files}

    # ----- ensemble files (ens, ens_fog)
    def has_ens(self, root: str, model: str, icao: str) -> bool:
        pre = f"{root}/{model}/{icao}/"
        dev = f"phase7/dev/{root}/{model}/{icao}/"
        return any(r.startswith((pre, dev)) for r in self._allowed)

    def ens_days(self, root: str, model: str, icao: str) -> pd.DataFrame | None:
        """Non-null counts per init day and archive field over the learning period (None without files)."""
        key = (root, model, icao)
        if key in self._days:
            return self._days[key]
        if not self.has_ens(root, model, icao):
            self._days[key] = None
            return None
        frames = []
        for mo in pd.period_range("2020-10", "2024-12", freq="M").strftime("%Y-%m"):
            rel_a, rel_b = f"{root}/{model}/{icao}/{mo}.parquet", f"phase7/dev/{root}/{model}/{icao}/{mo}.parquet"
            if rel_a not in self._allowed and rel_b not in self._allowed:
                continue
            d = self.reader.ens(model, icao, mo, root=root)
            skip = {"site", "init_time", "lead_h", "valid_time", "member", "grid_lat", "grid_lon"}
            cols = [c for c in d.columns if c not in skip]
            day = d["init_time"].dt.tz_convert("UTC").dt.tz_localize(None).dt.floor("D")
            frames.append(d[cols].notna().groupby(day).sum())
        out = pd.concat(frames).groupby(level=0).sum() if frames else None
        self._days[key] = out
        return out

    def ens(self, root: str, model: str, fields: tuple[str, ...], airports: tuple[str, ...]) -> Cov:
        """Coverage of ``fields`` over ``airports`` (those without files are listed as pending)."""
        have = [a for a in airports if self.ens_days(root, model, a) is not None]
        lacking = [a for a in airports if a not in have]
        use = have or [a for a in REFERENCE_AIRPORTS if self.ens_days(root, model, a) is not None]
        if not use:
            return Cov(nota=f"{PENDING}: sin ficheros {root}/{model} en la lista autorizada")
        starts, ends, miss = [], [], []
        ok = bool(have) and not lacking
        for a in use:
            tab = self.ens_days(root, model, a)
            absent = [f for f in fields if f not in tab.columns]
            if absent:
                ok = False
                return Cov(nota=f"campo ausente en {a}: {','.join(absent)}")
            good = (tab[list(fields)] > 0).all(axis=1)
            idx = good[good].index
            if len(idx) == 0:
                ok = False
                return Cov(nota=f"{a}: ningún día con {','.join(fields)}")
            starts.append(idx.min())
            ends.append(idx.max())
            span = pd.date_range(idx.min(), idx.max(), freq="D")
            miss.append(span.difference(idx))
        lo, hi = max(starts), min(ends)
        allmiss = pd.DatetimeIndex(sorted({d for m in miss for d in m if lo <= d <= hi}))
        note = ""
        if lacking:
            note = f"{PENDING}: faltan {len(lacking)} aeropuertos ({','.join(lacking)}); valores de {','.join(use)} (aprendizaje)"
        return Cov(f"{lo:%Y-%m-%d}", f"{hi:%Y-%m-%d}", describe_gaps(allmiss), ok, note)

    # ----- METAR
    def metar_info(self, icao: str) -> dict:
        if icao not in self._metar:
            m = self.reader.metar(icao)
            m = m[(m["valid"] >= LEARN_START.tz_localize("UTC")) & (m["valid"] < LEARN_LAST.tz_localize("UTC") + pd.Timedelta(days=1))]
            m = m.reset_index(drop=True)
            gaps = m["valid"].diff().dt.total_seconds().div(3600)
            long = gaps[gaps > 72]
            self._metar[icao] = {
                "fields": {c: bool(m[c].notna().any()) for c in m.columns},
                "first": m["valid"].min(), "last": m["valid"].max(),
                "gaps72": [(m["valid"].iloc[i - 1], m["valid"].iloc[i]) for i in long.index],
            }
        return self._metar[icao]

    def metar(self, fields: tuple[str, ...], airports: tuple[str, ...]) -> Cov:
        infos = {a: self.metar_info(a) for a in airports}
        bad = [f"{a}:{f}" for a, i in infos.items() for f in fields if not i["fields"].get(f, False)]
        if bad:
            return Cov(nota=f"campo ausente o vacío: {','.join(bad)}")
        lo = max(i["first"] for i in infos.values())
        hi = min(i["last"] for i in infos.values())
        gaps = [f"{a} {len(i['gaps72'])}" for a, i in infos.items() if i["gaps72"]]
        txt = "ninguno > 72 h" if not gaps else "cortes > 72 h (aeropuerto: n): " + ", ".join(gaps)
        return Cov(f"{lo:%Y-%m-%d}", f"{hi:%Y-%m-%d}", txt, True, "")

    # ----- upper air (manifests and schemas only)
    def upper(self, job: str, table: str, fields: tuple[str, ...], until: pd.Timestamp, cadence_note: str = "") -> Cov:
        base = self.data_dir / "upper" / job
        mf = sorted((base / "_manifest").glob("*.json"))
        inits, missing = [], []
        for p in mf:
            if p.stem > f"{until:%Y-%m}":
                continue
            for t, rec in json.loads(p.read_text())["inits"].items():
                ts = pd.Timestamp(t)
                if ts <= until:
                    inits.append(ts)
                    if rec.get("missing"):
                        missing.append(ts)
        if not inits:
            return Cov(nota=f"{PENDING}: sin manifiestos de {job}")
        tabs = sorted((base / table).glob("*.parquet"))
        if not tabs:
            return Cov(nota=f"{PENDING}: sin tabla {job}/{table}")
        names = pq.ParquetFile(tabs[0]).schema_arrow.names
        absent = [f for f in fields if f not in names]
        if absent:
            return Cov(nota=f"campo ausente en {job}/{table}: {','.join(absent)}")
        d = pd.DatetimeIndex(sorted(inits))
        step = pd.Series(d).diff().dt.days.dropna()
        cad = int(step.mode().iloc[0]) if len(step) else 1
        long = [(d[i - 1], d[i]) for i in range(1, len(d)) if (d[i] - d[i - 1]).days > cad]
        txt = f"{len(d)} pasadas (cadencia {cad} d); "
        txt += ("huecos de cadencia: " + "; ".join(f"{a:%Y-%m-%d}..{b:%Y-%m-%d}" for a, b in long[:4])) if long else "sin huecos de cadencia"
        txt += f"; pasadas con miembros-plazos ausentes: {len(missing)}"
        return Cov(f"{d[0]:%Y-%m-%d}", f"{d[-1]:%Y-%m-%d}", txt, True, cadence_note)

    def month_files(self, rel_dir: str, fields: tuple[str, ...], until: str, glob: str = "*.parquet") -> Cov:
        """Monthly parquet files named ``YYYY-MM`` of a folder: first and last month up to ``until`` and the schema."""
        files = [p for p in sorted((self.data_dir / rel_dir).glob(glob)) if p.stem <= until]
        if not files:
            return Cov(nota=f"{PENDING}: sin ficheros en {rel_dir}")
        names = pq.ParquetFile(files[0]).schema_arrow.names
        absent = [f for f in fields if f not in names]
        if absent:
            return Cov(nota=f"campo ausente en {rel_dir}: {','.join(absent)}")
        months = pd.PeriodIndex([p.stem for p in files], freq="M")
        full = pd.period_range(months[0], months[-1], freq="M")
        miss = [str(m) for m in full.difference(months)]
        return Cov(f"{months[0].start_time:%Y-%m-%d}", f"{months[-1].end_time:%Y-%m-%d}",
                   "ninguno" if not miss else "meses ausentes: " + ",".join(miss), True, "")

    def static(self, what: str) -> Cov:
        """Static inputs: the runway JSON, the E3 file, the calendar."""
        if what == "runways":
            ok = g0.RUNWAYS_JSON.is_file()
            return Cov("n/a", "n/a", "ninguno", ok, "awr/data/runways_spain.json (edición AIP 26-NOV-26)" if ok else "falta el JSON")
        if what == "site_descriptors":
            ok = (g0.G0_DIR / "site_descriptors.csv").is_file()
            return Cov("n/a", "n/a", "ninguno", ok, "results/phase7/g0/site_descriptors.csv (E3)" if ok else "falta E3")
        if what == "key":
            return Cov("n/a", "n/a", "ninguno", True, "sale de la clave del caso, no de un fichero")
        raise KeyError(what)


# =========================================================================== the matrix
@dataclass
class Row:
    arm: str
    col: str
    src: str  # modelo_fuente
    field_text: str
    transform: str
    window: str
    query: tuple  # coverage query
    note: str = ""
    extra: dict = field(default_factory=dict)


def _ens_q(root, model, fields, scope):
    return ("ens", root, model, tuple(fields), scope)


WIND_SCOPE, FOG_SCOPE = g0.WIND_AIRPORTS, FOG_AIRPORTS
# archive columns behind each feature of awr.fog.ensemble_night_features
IFS_F = {
    "rhmax": ("temperature_2m", "dew_point_temperature_2m"), "rhmax_sd": ("temperature_2m", "dew_point_temperature_2m"),
    "tddmin": ("temperature_2m", "dew_point_temperature_2m"), "tddmin_sd": ("temperature_2m", "dew_point_temperature_2m"),
    "l0": ("temperature_2m", "dew_point_temperature_2m", "wind_u_10m", "wind_v_10m"),
    "rh95": ("temperature_2m", "dew_point_temperature_2m"),
    "wspd": ("wind_u_10m", "wind_v_10m"), "wspd_sd": ("wind_u_10m", "wind_v_10m"),
    "u": ("wind_u_10m",), "v": ("wind_v_10m",),
    "inv850": ("temperature_850hpa", "temperature_2m"),
    "tcc_dusk": ("total_cloud_cover_atmosphere",), "tcc_night": ("total_cloud_cover_atmosphere",),
    "cool": ("temperature_2m",), "xover": ("temperature_2m", "dew_point_temperature_2m"),
}
GEFS_F = {
    "rhmax": ("relative_humidity_2m",), "rhmax_sd": ("relative_humidity_2m",),
    "tddmin": ("temperature_2m", "relative_humidity_2m"), "tddmin_sd": ("temperature_2m", "relative_humidity_2m"),
    "l0": ("relative_humidity_2m", "wind_u_10m", "wind_v_10m"), "rh95": ("relative_humidity_2m",),
    "l0g": ("relative_humidity_2m", "wind_u_10m", "wind_v_10m", "geopotential_height_cloud_ceiling", "pressure_surface",
            "pressure_reduced_to_mean_sea_level", "temperature_2m"),
    "ceil300": ("geopotential_height_cloud_ceiling", "pressure_surface", "pressure_reduced_to_mean_sea_level", "temperature_2m"),
    "wspd": ("wind_u_10m", "wind_v_10m"), "wspd_sd": ("wind_u_10m", "wind_v_10m"),
    "u": ("wind_u_10m",), "v": ("wind_v_10m",),
    "tcc_dusk": ("total_cloud_cover_atmosphere",), "tcc_night": ("total_cloud_cover_atmosphere",),
    "cool": ("temperature_2m",), "xover": ("temperature_2m", "relative_humidity_2m"),
    "lwdef": ("temperature_2m", "downward_long_wave_radiation_flux_surface"),
    "pw": ("precipitable_water_atmosphere",), "mslp": ("pressure_reduced_to_mean_sea_level",),
}
FOG_TOKEN = {  # token (inside awr.fog.ensemble_night_features) of the line that makes each per-member quantity
    "rhmax": 'm = {"rhmax"', "rhmax_sd": 'm = {"rhmax"', "tddmin": 'm = {"rhmax"', "tddmin_sd": 'm = {"rhmax"',
    "l0": 'm["l0"] = np.where', "rh95": 'm["rh95"] =', "wspd": 'm["wspd"] =', "wspd_sd": 'm["wspd"] =',
    "u": 'm["u"], m["v"]', "v": 'm["u"], m["v"]', "inv850": 'm["inv850"] =', "tcc_dusk": 'm["tcc_dusk"] =',
    "tcc_night": 'm["tcc_night"] =', "cool": 'm["cool"] =', "xover": 'm["xover"] =', "ceil300": 'm["ceil300"] =',
    "l0g": 'm["l0g"] =', "lwdef": 'm["lwdef"] =', "pw": 'm["pw"] =', "mslp": 'm["mslp"] =',
}
FOG_WINDOW = "init 00 UTC del día R; noche k=1 (L=24 h) o 2 (L=48 h): W=[L-6,L+12] h, N=[L,L+12] h, D={L-6,L-3} h; plazos cada 3 h"


def fog_ens_row(arm: str, model: str, name: str, scope=FOG_SCOPE, derived_from: str = "") -> Row:
    """Row of a column ``<model>_<name>`` of the phase-3 predictors (awr.fog.ensemble_night_features)."""
    table = IFS_F if model == "ifs" else GEFS_F
    fields = table[name]
    sd = name.endswith("_sd")
    tr = code_ref("awr.fog", "ensemble_night_features", FOG_TOKEN[name])
    note = "se media entre miembros" if not sd else "desviación entre miembros"
    if name in ("l0", "rh95", "l0g", "ceil300"):
        note = "fracción de miembros con la regla"
    if model == "ifs" and name in ("tcc_dusk", "tcc_night"):
        note += "; IFS sin nube total de 2024-04 a 2025-11: no se usa (fog_pipeline.IFS_UNUSED)"
    return Row(arm, f"{model}_{name}", model, f"ens_fog/{model}: " + ";".join(fields), tr, FOG_WINDOW,
               _ens_q("ens_fog", model, fields, scope), note + (f"; {derived_from}" if derived_from else ""))


CAL_COLS = ("doy_sin", "doy_cos", "night_len")
CORE_COLS = ("ifs_rhmax", "gefs_rhmax", "ifs_l0", "gefs_l0", "wspd", "ifs_inv850", "gefs_ceil300", "tcc_dusk")
OBS_COLS = ("obs_v1500", "obs_v550", "obs_logvis12", "obs_tdd", "obs_wspd", "obs_logceil", "obs_hsince_fog")
IFS_I3 = [n for n in IFS_F if n not in ("tcc_dusk", "tcc_night")]  # fog_pipeline.I3: IFS minus the unused cloud cover
GEFS_I3 = list(GEFS_F)
FOG_SITES_17 = ("LEMD", "LEMG", "LEDA", "LEVD", "LEJR", "LEZG", "LEZL", "LEGR", *FOG_AIRPORTS)
FOG_ORIGIN_8 = FOG_SITES_17[:8]
TIPOS = ("cuenca", "costa", "isla_relieve")


def cal_rows(arm: str) -> list[Row]:
    toks = {"doy_sin": '"doy_sin": np.sin(ang)', "doy_cos": '"doy_cos": np.cos(ang)', "night_len": '"night_len": night_length_h'}
    return [
        Row(arm, c, "estático", "fecha de la noche objetivo y latitud (awr.fog.SITE_LAT)",
            code_ref("awr.fog", "calendar_columns", toks[c]), "noche objetivo R+k, k=1 o 2",
            ("static", "key"), "función solo de la fecha y la latitud")
        for c in CAL_COLS
    ]


def core_rows(arm: str, scope=FOG_SCOPE) -> list[Row]:
    rows = []
    for c in CORE_COLS:
        if c == "wspd":
            rows.append(Row(arm, c, "ifs+gefs", "ens_fog/ifs: wind_u_10m;wind_v_10m / ens_fog/gefs: wind_u_10m;wind_v_10m",
                            code_ref("awr.fog_pipeline", "build_case_table", 'cases["wspd"] ='), FOG_WINDOW,
                            _ens_q("ens_fog", "ifs", IFS_F["wspd"], scope), "media de ifs_wspd y gefs_wspd",
                            {"also": _ens_q("ens_fog", "gefs", GEFS_F["wspd"], scope)}))
        elif c == "tcc_dusk":
            rows.append(Row(arm, c, "gefs", "ens_fog/gefs: total_cloud_cover_atmosphere",
                            code_ref("awr.fog_pipeline", "build_case_table", 'cases["tcc_dusk"] ='), FOG_WINDOW,
                            _ens_q("ens_fog", "gefs", GEFS_F["tcc_dusk"], scope), "igual a gefs_tcc_dusk (nube de IFS con hueco)"))
        else:
            m, n = c.split("_", 1)
            rows.append(fog_ens_row(arm, m, n, scope))
    return rows


def obs_rows(arm: str) -> list[Row]:
    toks = {c: f'out["{c}"] =' for c in OBS_COLS}
    toks["obs_v1500"] = 'out["obs_v1500"] ='
    return [
        Row(arm, c, "metar", "metar: valid;metar (texto: visibilidad, temperatura, rocío, viento, techo)",
            code_ref("awr.fog", "obs_state", toks[c]), "informes con hora de observación < 07:00 UTC del día R (corte de la emisión de la mañana)",
            ("metar", ("valid", "metar"), FOG_SCOPE), "lector por emisión (plan 2.3)")
        for c in OBS_COLS
    ]


def build_rows() -> list[Row]:
    rows: list[Row] = []
    add = rows.extend

    # ------------------------------------------------------------------ wind: references and arms
    mfield = ("valid", "drct", "sknt", "gust", "is_vrb")
    mq = ("metar", mfield, WIND_SCOPE)
    add([
        Row("C_viento", "etiqueta_obs", "metar", "metar: " + ";".join(mfield), "plan-v4 §4.2 agregacion_observacion",
            "ventana (t-3 h, t], >= 4 informes", mq, "etiqueta observada del evento efectivo (E4)"),
        Row("C_viento", "p_C", "metar", "metar: " + ";".join(mfield), "plan-v4 §5.1 C viento",
            "5 años naturales anteriores al corte; mes x hora UTC", mq, "tabla congelada por corte (awr/frozen_refs.py, M2)"),
        Row("P_viento", "estado_06utc", "metar", "metar: " + ";".join(mfield), "plan-v4 §2.3 estado_persistencia_viento",
            "informe más cercano a las 06:00 UTC +- 10 min", mq, "lector por emisión"),
        Row("P_viento", "etiqueta_par", "metar", "metar: " + ";".join(mfield), "plan-v4 §5.1 P viento",
            "pares (estado, etiqueta) con ambos anteriores al corte; mes de la pasada y plazo", mq, ""),
        Row("P_viento", "p_P", "metar", "metar: " + ";".join(mfield), "plan-v4 §5.1 P viento",
            "5 años anteriores al corte; min_n=10", mq, "sin condicionar con menos de 10 pares"),
    ])
    wind_win = "init 00 UTC del día D, plazos 9-72 h cada 3 h; disponible D+07:40"
    for arm, factors in (("A0_viento", True), ("A0_sens_viento", False)):
        for m, spec in (("ifs", ("wind_u_10m", "wind_v_10m", "wind_gust_10m")), ("gefs", ("wind_u_10m", "wind_v_10m", "wind_gust_surface"))):
            for c, f, tok in (("u10", "u10", "speed, direction = uv_to_speed_dir(u, v)"), ("v10", "v10", "speed, direction = uv_to_speed_dir(u, v)"),
                              ("gust", "gust", "g = np.asarray(gust, dtype=float) * MS_TO_KT")):
                rows.append(Row(arm, f"{m}_{c}", m, f"ens/{m}: {c} (archivo {dict(zip(('u10', 'v10', 'gust'), spec))[c]})",
                                code_ref("awr.crosswind", "member_quantities", tok), wind_win,
                                _ens_q("ens", m, (c,), WIND_SCOPE), "m/s a kt dentro de member_quantities"))
        if factors:
            for m in ("ifs", "gefs"):
                for kind in ("speed", "gust"):
                    rows.append(Row(arm, f"factor90_{m}_{kind}", f"metar+{m}", f"metar: sknt;gust; ens/{m}: u10;v10;gust (pares con la media del ensemble)",
                                    code_ref("awr.correction", "walk_forward_factor", "ratio = np.where(sf > 0, so / sf, np.nan)"),
                                    "pares con hora válida en D-90..D-1; recorte [0,5, 2,0]; 1 con < 20 días; bloques de plazo 0-24, 24-48, 48-72 h",
                                    mq, "adaptación causal de 90 días; en el test cruza el corte de 2025 (rótulo de A0)",
                                    {"also": _ens_q("ens", m, ("u10", "v10", "gust"), WIND_SCOPE)}))
        for m in ("ifs", "gefs"):
            rows.append(Row(arm, f"{m}_f", m, f"ens/{m}: u10;v10;gust", code_ref("awr.crosswind", "exceed_fraction", "k = np.nansum(e, axis=axis)"),
                            wind_win, _ens_q("ens", m, ("u10", "v10", "gust"), WIND_SCOPE),
                            "fracción de miembros con el indicador del evento (plan 4.2)"))
        rows.append(Row(arm, "p_pool", "ifs+gefs", "ens/ifs;ens/gefs: u10;v10;gust",
                        code_ref("awr.crosswind", "pooled_probability", "for c, m in zip(counts, ns)"), wind_win,
                        _ens_q("ens", "ifs", ("u10", "v10", "gust"), WIND_SCOPE), "cada miembro pesa igual; necesita los dos modelos",
                        {"also": _ens_q("ens", "gefs", ("u10", "v10", "gust"), WIND_SCOPE)}))

    # ------------------------------------------------------------------ wind: candidates V1-V8
    def wrow(cand, col, src, field_text, ref, window, query, note="", also=None):
        rows.append(Row(cand, col, src, field_text, ref, window, query, note, {"also": also} if also else {}))

    def v1_cols(cand: str, with_dev: bool = True):
        for m in ("ifs", "gefs"):
            wrow(cand, f"{m}_f", m, f"ens/{m}: u10;v10;gust", f"plan-v4 §7.1 {cand} {m}_f", wind_win,
                 _ens_q("ens", m, ("u10", "v10", "gust"), WIND_SCOPE), "fracción de miembros, sin la corrección de 90 días; logit suavizado (frac_logit)")
        for c in ("xw_mean", "xw_sd", "tw_mean", "tw_sd"):
            wrow(cand, c, "ifs+gefs", "ens/ifs;ens/gefs: u10;v10;gust", f"plan-v4 §7.1 {cand} {c}", wind_win,
                 _ens_q("ens", "ifs", ("u10", "v10", "gust"), WIND_SCOPE), "media o desviación entre todos los miembros de XW o TW",
                 _ens_q("ens", "gefs", ("u10", "v10", "gust"), WIND_SCOPE))
        wrow(cand, "lead_h", "estático", "clave del caso", f"plan-v4 §7.1 {cand} lead_h", "plazos 9-72 h cada 3 h", ("static", "key"))
        if with_dev:
            for c in ("dev_ordenada", "dev_pend_ifs_f", "dev_pend_gefs_f"):
                for a in WIND_SCOPE:
                    wrow(cand, f"{c}_{a}", "estático", "identidad del aeropuerto", "plan-v4 §7 codificacion_desviacion DeviationDesign",
                         "constante por aeropuerto", ("static", "key"), "desviación por aeropuerto, sin nivel de referencia")

    # to keep V1..V4 rows distinct, columns are listed per candidate; the common block is V1's
    def v_extra(cand: str, level: int):
        if level >= 2:
            for k in range(8):
                for fr in ("noche", "manana", "tarde"):
                    wrow(cand, f"sec{k}_{fr}", "ifs+gefs", "ens/ifs;ens/gefs: u10;v10", f"plan-v4 §7.1 V2 sec{k}_{fr}",
                         "sector de la dirección media del ensemble (45 grados desde el norte) x franja de la hora válida UTC (noche 21-06, mañana 06-12, tarde 12-21)",
                         _ens_q("ens", "ifs", ("u10", "v10"), WIND_SCOPE), "indicadora", _ens_q("ens", "gefs", ("u10", "v10"), WIND_SCOPE))
        if level >= 3:
            wrow(cand, "ifs_inv850", "ifs", "ens_fog/ifs: temperature_850hpa;temperature_2m", "plan-v4 §7.1 V3 ifs_inv850", "hora válida; media de IFS",
                 _ens_q("ens_fog", "ifs", ("temperature_850hpa", "temperature_2m"), WIND_SCOPE))
            wrow(cand, "gefs_tcc", "gefs", "ens_fog/gefs: total_cloud_cover_atmosphere", "plan-v4 §7.1 V3 gefs_tcc", "hora válida; media de GEFS",
                 _ens_q("ens_fog", "gefs", ("total_cloud_cover_atmosphere",), WIND_SCOPE))
            wrow(cand, "gefs_lw", "gefs", "ens_fog/gefs: downward_long_wave_radiation_flux_surface", "plan-v4 §7.1 V3 gefs_lw",
                 "hora válida; media de GEFS", _ens_q("ens_fog", "gefs", ("downward_long_wave_radiation_flux_surface",), WIND_SCOPE))
        if level >= 4:
            for c in ("obs_spd", "obs_xw", "obs_tw"):
                for suf in ("", "_x"):
                    wrow(cand, c + suf, "metar", "metar: " + ";".join(mfield), f"plan-v4 §7.1 V4 {c}{suf}",
                         "último informe con observación <= 07:00 UTC" + ("; multiplicado por (1 - lead_h/72)" if suf else ""),
                         mq, "lector por emisión")
            wrow(cand, "obs_missing", "metar", "metar: valid", "plan-v4 §7.1 V4 obs_missing", "último informe con observación <= 07:00 UTC", mq, "1 si no hay informe")

    for cand, level in (("V1", 1), ("V2", 2), ("V3", 3), ("V4", 4)):
        v1_cols(cand)
        v_extra(cand, level)
    for cand in ("V5", "V6"):
        v1_cols(cand, with_dev=False)
        v_extra(cand, 4)
        if cand == "V5":
            for a in WIND_SCOPE:
                wrow(cand, f"site_{a}", "estático", "identidad del aeropuerto", "plan-v4 §7.1 V5 site_indicadoras", "constante por aeropuerto", ("static", "key"))
        else:
            wrow(cand, "site_embedding", "estático", "identidad del aeropuerto", "plan-v4 §7.1 V6 site_embedding", "constante por aeropuerto", ("static", "key"))
    for c in ("p_candidato_1", "p_candidato_2"):
        wrow("V8", c, "estático", "salida de los dos candidatos de menor pérdida entre V1 y V6", "plan-v4 §7 combinaciones media_igual", "los mismos casos", ("static", "key"))

    # ------------------------------------------------------------------ fog: references and arms
    fq = ("metar", ("valid", "metar"), FOG_SCOPE)
    add([
        Row("C_niebla", "etiqueta_noche_v800", "metar", "metar: valid;metar (visibilidad en el texto)", code_ref("awr.fog", "night_table", "out[e] = f.groupby(day).any()"),
            "noche 00-12 UTC; >= 10 horas con informe", fq, "evento V800 por noche"),
        Row("C_niebla", "p_C", "metar", "metar: valid;metar", "plan-v4 §5.1 C niebla", "frecuencia por mes sobre noches útiles desde 2012-01-01 y anteriores al corte", fq, "tabla congelada por corte (M2)"),
        Row("P_niebla", "estado_obs", "metar", "metar: valid;metar", code_ref("awr.fog", "obs_state", 'out[f"state_{e}"] ='), "noche R hasta el corte de las 07:00 UTC", fq, "lector por emisión"),
        Row("P_niebla", "p_P", "metar", "metar: valid;metar", "plan-v4 §5.1 P niebla", "pares (d, d+k) con la noche objetivo anterior al corte; C con < 10 pares", fq, ""),
    ])

    def sites_rows(arm, sites, prefix="site_", ref=None):
        rr = []
        for s in sites:
            rr.append(Row(arm, f"{prefix}{s}", "estático", "identidad del aeropuerto",
                          ref or code_ref("awr.fog_models", "__call__", 'X[f"site_{s}"]'), "constante por aeropuerto", ("static", "key"), "indicadora de aeropuerto"))
        return rr

    # A0 = L1 of phase 3 (8 origin airports, reference level LEMD) and the delivered X-I4-hgb
    add(cal_rows("A0_niebla_L1")); add(core_rows("A0_niebla_L1")); add(sites_rows("A0_niebla_L1", FOG_ORIGIN_8[1:]))
    add(cal_rows("A0_sens_niebla_X-I4-hgb")); add(obs_rows("A0_sens_niebla_X-I4-hgb"))
    for m, names in (("ifs", IFS_I3), ("gefs", GEFS_I3)):
        for n in names:
            rows.append(fog_ens_row("A0_sens_niebla_X-I4-hgb", m, n))
    add(sites_rows("A0_sens_niebla_X-I4-hgb", FOG_ORIGIN_8[1:]))
    # candidates N1 (= A1) .. N7
    n1 = lambda cand: (cal_rows(cand), core_rows(cand))
    for cand in ("N1", "N2", "N3", "N4", "N5", "N6"):
        c, k = n1(cand)
        add(c); add(k)
    add(sites_rows("N1", FOG_SITES_17[1:]))
    tipo_ref = "plan-v4 §7.2 N2 tipo_E3"
    for cand in ("N2", "N3", "N4", "N5", "N6"):
        for s in FOG_SITES_17:
            rows.append(Row(cand, f"dev_ordenada_{s}", "estático", "identidad del aeropuerto", "plan-v4 §7 codificacion_desviacion DeviationDesign",
                            "constante por aeropuerto", ("static", "key"), "desviación por aeropuerto, sin nivel de referencia"))
        for t in TIPOS:
            rows.append(Row(cand, f"dev_ordenada_tipo_{t}", "estático", "site_descriptors.csv: tipo", tipo_ref, "constante por tipo", ("static", "site_descriptors"), "desviación por tipo de la ordenada"))
            for c in ("ifs_l0", "gefs_l0"):
                rows.append(Row(cand, f"dev_pend_tipo_{t}_{c}", "estático", "site_descriptors.csv: tipo", tipo_ref, "constante por tipo", ("static", "site_descriptors"), f"desviación por tipo de la pendiente de {c}"))
    for cand in ("N3", "N4", "N5", "N6"):
        rows.append(Row(cand, "onshore", "ifs+gefs", "ens_fog/ifs;ens_fog/gefs: wind_u_10m;wind_v_10m; site_descriptors.csv: rumbo_mar_deg", "plan-v4 §7.2 N3 onshore",
                        FOG_WINDOW, _ens_q("ens_fog", "ifs", ("wind_u_10m", "wind_v_10m"), FOG_SCOPE), "max(0, s cos(d - theta)); 0 en cuenca",
                        {"also": _ens_q("ens_fog", "gefs", ("wind_u_10m", "wind_v_10m"), FOG_SCOPE)}))
        for m in ("ifs", "gefs"):
            rows.append(fog_ens_row(cand, m, "tddmin"))
        rows.append(Row(cand, "onshore_x_tddmin", "ifs+gefs", "ens_fog: wind_u_10m;wind_v_10m;temperature_2m;dew_point_temperature_2m;relative_humidity_2m", "plan-v4 §7.2 N3 onshore_x_tddmin",
                        FOG_WINDOW, _ens_q("ens_fog", "ifs", ("wind_u_10m", "wind_v_10m", "temperature_2m", "dew_point_temperature_2m"), FOG_SCOPE), "onshore por la media de ifs_tddmin y gefs_tddmin",
                        {"also": _ens_q("ens_fog", "gefs", ("wind_u_10m", "wind_v_10m", "temperature_2m", "relative_humidity_2m"), FOG_SCOPE)}))
    for cand in ("N4", "N5", "N6"):
        rows.append(Row(cand, "rain24", "metar", "metar: valid;metar (tiempo presente RA o DZ)", "plan-v4 §7.2 N4 rain24",
                        "informes con observación en [R-1 07:00, R 07:00) UTC; texto cortado en TEMPO, BECMG, NOSIG o RMK", fq, "ausente con < 20 informes"))
        rows.append(Row(cand, "rain24_x_cloud", "metar+gefs", "metar: metar; ens_fog/gefs: total_cloud_cover_atmosphere", "plan-v4 §7.2 N4 rain24_x_cloud",
                        FOG_WINDOW, fq, "producto", {"also": _ens_q("ens_fog", "gefs", ("total_cloud_cover_atmosphere",), FOG_SCOPE)}))
        rows.append(Row(cand, "rain_missing", "metar", "metar: valid", "plan-v4 §7.2 N4 rain_missing", "informes de las 24 h previas", fq, ""))
    rows.append(Row("N6", "site_embedding", "estático", "identidad del aeropuerto", code_ref("awr.fog_models", "__init__", "nn.Embedding(n_sites, 2)"),
                    "constante por aeropuerto", ("static", "key"), "codificación de aeropuerto de FogNet"))
    for t in ("costa", "isla_relieve"):
        rows.append(Row("N6", f"tipo_{t}", "estático", "site_descriptors.csv: tipo", "plan-v4 §7.2 N6 tipo_indicadoras", "constante por aeropuerto", ("static", "site_descriptors")))
    for c in ("p_candidato_1", "p_candidato_2"):
        rows.append(Row("N7", c, "estático", "salida de los dos candidatos de menor pérdida entre N1 y N6", "plan-v4 §7 combinaciones media_igual", "los mismos casos", ("static", "key")))
    # N5 monotonic constraints use the same columns (no new ones)

    # ------------------------------------------------------------------ upper air
    add(_upper_rows())
    return rows


# --------------------------------------------------------------------------- upper air rows
ICE_UNTIL = pd.Timestamp("2024-12-31")
CONTRAIL_UNTIL = pd.Timestamp("2022-12-31")
ICE_WIN = "pasadas 00 UTC cada 13 días de 2023-01 a 2024-12; plazos 24, 30, 36, 42, 48 h; nivel del informe (p_hpa)"
CAT_WIN = ICE_WIN
CON_WIN = "emisiones cada 3 días de 2020-10 a 2022; plazos 24 y 36 h; niveles 300, 250, 200 hPa"
NOT_EXTRACTED = "pendiente de dense-N (extracción densa dense-1..3, salida upper/wind_low; lote b del piloto, E6)"


def _upper_rows() -> list[Row]:
    R = []

    def r(arm, col, src, field_text, tr, win, q, note="", **extra):
        R.append(Row(arm, col, src, field_text, tr, win, q, note, extra))

    ice_q = ("upper", "icing_cat", "icing_points", ICE_UNTIL)
    cat_q = ("upper", "icing_cat", "cat_points", ICE_UNTIL)
    con_q = ("upper", "contrails", "contrail_box", CONTRAIL_UNTIL)

    def q(base, fields):
        return (*base[:3], tuple(fields), base[3])

    pirep_q = ("month_files", "pirep", ("valid", "lat", "lon", "fl_ft", "ice_int", "turb_int"), "2024-12")
    # ---------- icing arms
    l1_ice = [
        ("ens_pot_mean", ("t", "rh", "q"), "member_indices"), ("ens_pot_sd", ("t", "rh", "q"), "member_indices"),
        ("ens_f_sp1", ("t", "rh", "q"), "member_indices"), ("ens_f_sp2", ("t", "rh", "q"), "member_indices"),
        ("ens_icip_mean0", ("icip",), "member_indices"), ("icip_missing", ("icip",), "model_frame"),
    ]
    tok_ice = {"ens_pot_mean": 'out[f"ens_{k}_mean"] =', "ens_pot_sd": 'out[f"ens_{k}_sd"] =', "ens_f_sp1": 'out["ens_f_sp1"] =',
               "ens_f_sp2": 'out["ens_f_sp2"] ='}
    for arm in ("A0_hielo_L2", "A0p_hielo_L2", "A1_hielo_L1", "I1", "I2", "I3"):
        for col, fields, fn in l1_ice:
            if fn == "model_frame":
                tr = code_ref("awr.icing", "model_frame", 'out["icip_missing"] =' if col == "icip_missing" else 'out["ens_icip_mean0"] =')
            else:
                tr = code_ref("awr.icing", "summarise", tok_ice[col]) if col in tok_ice else code_ref("awr.icing", "model_frame", 'out["ens_icip_mean0"] =')
            r(arm, col, "gefs", "upper/icing_cat/icing_points: " + ";".join(fields), tr, ICE_WIN, q(ice_q, fields), "A0 se ajustó con estas columnas (L1_COLS)" if arm.startswith("A0") else "")
        r(arm, "logit_C", "estático", "pirep: valid;lat;lon;fl_ft;ice_int", code_ref("awr.icing", "model_frame", 'out["logit_C"] ='), "PIREP anteriores a cada pasada; estratos (banda, región, mes, franja)",
          pirep_q, "A0p lee la tabla congelada en la fecha de congelación" if arm == "A0p_hielo_L2" else "climatología walk-forward con los PIREP anteriores")
        r(arm, "p_hpa", "estático", "pirep: fl_ft (presión ISA del nivel de vuelo)", code_ref("awr.icing", "colocate_month", 'p = rep["p_hpa"].to_numpy(float)'), ICE_WIN, pirep_q, "")
        r(arm, "lead_h", "estático", "clave del caso", code_ref("awr.icing", "colocate_month", 'rep["lead_h"].astype("int64")'), "plazos 24-48 h", ("static", "key"))
    # I1 additions
    for c, tok in (("p_miembro_mean", "plan-v4 §7.3 I1 p_miembro_mean"), ("p_miembro_sd", "plan-v4 §7.3 I1 p_miembro_sd"),
                   ("f_3x3_umbral", "plan-v4 §7.3 I1 f_3x3_umbral")):
        for cand in ("I1", "I2", "I3"):
            r(cand, c, "gefs", "upper/icing_cat/icing_points: t;rh;q;icip", tok, ICE_WIN + "; celda del informe y las 8 vecinas (radius=1)", q(ice_q, ("t", "rh", "q", "icip")),
              "la logística del control aplicada a cada miembro" if "miembro" in c else "")
    for reg in ("West", "Mountain", "Central-N", "Central-S", "East-N", "East-S"):
        for c in ("ordenada", "pendientes"):
            r("I2", f"dev_{c}_{reg}", "estático", "pirep: lat;lon (región de awr.icing.REGIONS)", "plan-v4 §7.3 I2 dev_region", "constante por región", pirep_q, "coeficientes comunes + desviación regional")
    for c, f in (("elevacion_celda", "orografía del modelo"), ("altura_sobre_terreno", "orografía del modelo y fl_ft"),
                 ("flujo_ladera_850", "u,v a 850 hPa y orografía"), ("flujo_ladera_700", "u,v a 700 hPa y orografía")):
        r("I3", c, "gefs", f, f"plan-v4 §7.3 I3 {c}", ICE_WIN, ("pending", NOT_EXTRACTED), "por miembro" if "flujo" in c else "")
    # I4: per member T, humidity, potential, ICIP at the report level and the two adjacent ones
    for lvl, lab in (("nivel", "en el nivel del informe"), ("sup", "nivel contiguo superior"), ("inf", "nivel contiguo inferior")):
        for v, fields in (("t", ("t",)), ("humedad", ("rh", "q")), ("potencial", ("t", "rh", "q")), ("icip", ("icip",))):
            r("I4", f"{v}_{lvl}", "gefs", "upper/icing_cat/icing_points: " + ";".join(fields), f"plan-v4 §7.3 I4 {v}_{lvl}", ICE_WIN, q(ice_q, fields),
              f"por miembro, {lab}")
    r("I4", "logit_C", "estático", "pirep", code_ref("awr.icing", "model_frame", 'out["logit_C"] ='), ICE_WIN, pirep_q, "")
    for c in ("p_A1", "p_I1_o_I4_1", "p_I1_o_I4_2"):
        r("I6", c, "estático", "salida de A1 y de los dos de menor pérdida entre I1 e I4", "plan-v4 §7 combinaciones media_igual", "las mismas pasadas", ("static", "key"))
    r("C_hielo", "etiqueta_pirep", "estático", "pirep: valid;lat;lon;fl_ft;ice_int", code_ref("awr.icing", "add_event_labels", None), "informes en +-2 h de la hora válida", pirep_q, "")
    r("C_hielo", "p_C", "estático", "pirep: valid;lat;lon;fl_ft;ice_int", code_ref("awr.icing", "walk_forward_climatology", None), "PIREP anteriores a la pasada; reducción jerárquica", pirep_q, "")
    # ---------- turbulence
    g_idx = ("vws", "ti1", "ti2", "inv_ri", "brown", "dutton", "wdef", "gradt")
    cat_fields = ("u", "v", "t", "gh", "dudx", "dudy", "dvdx", "dvdy", "dtdx", "dtdy")
    for arm in ("A0_turb_L1", "A0p_turb_L1", "A1_turb_L1"):
        for col, tok in (("ens_lnG_mean", 'out["ens_lnG_mean"] ='), ("ens_lnG_sd", 'out["ens_lnG_sd"] ='), ("ens_f_G", 'out["ens_f_G"] =')):
            r(arm, col, "gefs", "upper/icing_cat/cat_points: " + ";".join(cat_fields), code_ref("awr.turbulence", "add_model_columns", tok), CAT_WIN, q(cat_q, cat_fields), "")
        r(arm, "logit_C", "estático", "pirep: valid;lat;lon;fl_ft;turb_int", code_ref("awr.turbulence", "add_model_columns", 'out["logit_C"] ='), "PIREP anteriores a cada pasada", pirep_q,
          "A0p lee la tabla congelada" if arm == "A0p_turb_L1" else "")
        r(arm, "p_hpa", "estático", "pirep: fl_ft", code_ref("awr.turbulence", "colocate_init", None), CAT_WIN, pirep_q, "")
        r(arm, "lead_h", "estático", "clave del caso", "plan-v4 §7.3 A0_turb lead_h", "plazos 24-48 h", ("static", "key"))
    tok_g = {"vws": '"vws": vws', "ti1": '"ti1": ti1', "ti2": '"ti2": ti2', "inv_ri": '"inv_ri":', "brown": '"brown":', "dutton": '"dutton":', "wdef": '"wdef":', "gradt": '"gradt":'}
    for i in g_idx:
        for st in ("mean", "sd"):
            r("U1", f"{i}_{st}", "gefs", "upper/icing_cat/cat_points: " + ";".join(cat_fields), code_ref("awr.turbulence", "member_cat_indices", tok_g[i]), CAT_WIN, q(cat_q, cat_fields),
              f"{'media' if st == 'mean' else 'desviación'} entre miembros del índice {i}")
    for c in ("logit_C", "p_hpa", "lead_h"):
        r("U1", c, "estático", "pirep / clave del caso", code_ref("awr.turbulence", "add_model_columns", 'out["logit_C"] =') if c == "logit_C" else "plan-v4 §7.3 U1 " + c, CAT_WIN, pirep_q if c != "lead_h" else ("static", "key"))
    for col in ("ens_lnG_mean", "ens_lnG_sd", "ens_f_G"):
        for st in ("nb_mean", "nb_max"):
            r("U2", f"{col}_{st}", "gefs", "upper/icing_cat/cat_points: " + ";".join(cat_fields), f"plan-v4 §7.3 U2 {col}_{st}", CAT_WIN + "; celda del informe y las 8 vecinas", q(cat_q, cat_fields), "control con la misma vecindad solo como diagnóstico")
    for c in ("logit_C", "p_hpa", "lead_h"):
        r("U2", c, "estático", "pirep / clave del caso", "plan-v4 §7.3 U2 " + c, CAT_WIN, pirep_q if c != "lead_h" else ("static", "key"))
    for c, f in (("u850", "viento a 850 hPa"), ("v850", "viento a 850 hPa"), ("u700", "viento a 700 hPa"), ("v700", "viento a 700 hPa"), ("pendiente", "orografía"), ("rugosidad", "orografía")):
        r("U3", c, "gefs", f, f"plan-v4 §7.3 U3 {c}", CAT_WIN, ("pending", NOT_EXTRACTED), "por miembro" if c[0] in "uv" else "")
    r("C_turb", "etiqueta_pirep", "estático", "pirep: valid;lat;lon;fl_ft;turb_int", code_ref("awr.turbulence", "add_event_labels", None), "informes en +-2 h de la hora válida", pirep_q, "")
    r("C_turb", "p_C", "estático", "pirep: valid;lat;lon;fl_ft;turb_int", code_ref("awr.turbulence", "walk_forward_climatology", None), "PIREP anteriores a la pasada", pirep_q, "")
    # ---------- contrails
    base_cols = [
        ("rhi_mean", "rhi_mean", 'cols["rhi_mean"] ='), ("rhi_sd", "rhi_sd", 'cols["rhi_sd"] ='), ("rhi_q10", "rhi_q10", "for qv, arr in zip(RHI_QUANTILES"),
        ("rhi_q25", "rhi_q25", "for qv, arr in zip(RHI_QUANTILES"), ("rhi_q50", "rhi_q50", "for qv, arr in zip(RHI_QUANTILES"), ("rhi_q75", "rhi_q75", "for qv, arr in zip(RHI_QUANTILES"),
        ("rhi_q90", "rhi_q90", "for qv, arr in zip(RHI_QUANTILES"), ("logit_f100", "f_rhi_ge100", None), ("t_mean", "t_mean", 'cols["t_mean"] ='),
    ]
    for arm in ("A0_estelas_L1", "E1", "E2"):
        for col, fld, tok in base_cols:
            tr = code_ref("awr.contrails", "model_frame", 'base["logit_f100"] =') if col == "logit_f100" else code_ref("awr.contrails", "light_summary", tok)
            r(arm, col, "gefs", f"upper/contrails/contrail_box: {fld}", tr, CON_WIN, q(con_q, (fld,)), "caja ibérica; sin member" if col == "rhi_mean" else "")
        for col, tok in (("lev250", 'base["lev250"] ='), ("lev200", 'base["lev200"] ='), ("lead36", 'base["lead36"] =')):
            r(arm, col, "estático", "contrail_box: level_hpa;lead_h", code_ref("awr.contrails", "model_frame", tok), CON_WIN, q(con_q, ("level_hpa", "lead_h")), "")
        for col, tok in (("doy_sin", 'base["doy_sin"], base["doy_cos"] ='), ("doy_cos", 'base["doy_sin"], base["doy_cos"] =')):
            r(arm, col, "estático", "contrail_box: valid_time", code_ref("awr.contrails", "model_frame", tok), CON_WIN, q(con_q, ("valid_time",)), "")
    for c, f, tr in (("rhi_med_hielo", ("rhi_q50",), "plan-v4 §7.3 E1 rhi_med_hielo"), ("rhi_q90_hielo", ("rhi_q90",), "plan-v4 §7.3 E1 rhi_q90_hielo"),
                     ("rampa_t60", ("t_mean",), "plan-v4 §7.3 E1 rampa_t60"), ("grad_t_niveles", ("t_mean",), "plan-v4 §7.3 E1 grad_t_niveles")):
        r("E1", c, "gefs", "upper/contrails/contrail_box: " + ";".join(f) + ("; niveles contiguos" if "grad" in c else ""), tr, CON_WIN, q(con_q, f), "de contrail_box")
    r("C_estelas", "etiqueta_sondeo", "estático", "igra: station;time;launch;numlev (soundings) y levels", code_ref("awr.contrails", "sounding_events", None), "sondeos +-3 h de la hora válida; emisiones de 2020-10 a 2022",
      ("month_files_igra",), "ISSR a 300/250/200 hPa")
    r("C_estelas", "p_C", "estático", "igra", code_ref("awr.contrails", "climatology_wf", None), "sondeos anteriores a la emisión", ("month_files_igra",), "")
    r("P_estelas", "p_P", "estático", "igra", code_ref("awr.contrails", "persistence_wf", None), "último sondeo disponible (tolerancia SONDE_LAG_H)", ("month_files_igra",), "")
    return R


# --------------------------------------------------------------------------- evaluation
def _eval_one(cov: Coverage, query: tuple) -> Cov:
    kind = query[0]
    if kind == "ens":
        _, root, model, fields, scope = query
        return cov.ens(root, model, fields, scope)
    if kind == "metar":
        return cov.metar(query[1], query[2])
    if kind == "static":
        return cov.static(query[1])
    if kind == "upper":
        _, job, table, fields, until = query
        return cov.upper(job, table, fields, until)
    if kind == "month_files":
        _, rel, fields, until = query
        return cov.month_files(rel, fields, until)
    if kind == "month_files_igra":
        files = sorted((cov.data_dir / "igra").glob("*_soundings.parquet"))
        if not files:
            return Cov(nota=f"{PENDING}: sin sondeos IGRA")
        names = pq.ParquetFile(files[0]).schema_arrow.names
        t = pq.read_table(files[0], columns=["time"])["time"].to_pandas()
        cut = pd.Timestamp("2023-01-01", tz=t.dt.tz) if t.dt.tz is not None else pd.Timestamp("2023-01-01")
        t = t[t < cut]
        return Cov(f"{t.min():%Y-%m-%d}", f"{t.max():%Y-%m-%d}", "huecos de sondeos por estación: ver docs/contrails.md",
                   all(c in names for c in ("station", "time", "launch")), "estación de referencia 08221; 5 estaciones en total")
    if kind == "pending":
        return Cov(nota=f"{PENDING}: {query[1]}")
    raise KeyError(kind)


def _eval_query(cov: Coverage, query: tuple, also: tuple | None = None) -> Cov:
    """Coverage of a query; with ``also`` the row needs a second source too (verdict and period are combined)."""
    c = _eval_one(cov, query)
    if also is None:
        return c
    c2 = _eval_one(cov, also)
    ok = c.ok and c2.ok
    lo = max([x for x in (c.desde, c2.desde) if x and x != "n/a"], default="")
    hi = min([x for x in (c.hasta, c2.hasta) if x and x != "n/a"], default="")
    hue = "; ".join(x for x in (c.huecos, c2.huecos) if x and x != "ninguno") or "ninguno"
    nota = "; ".join(dict.fromkeys(x for x in (c.nota, c2.nota) if x))
    return Cov(lo, hi, hue, ok, nota)


def build_feature_matrix(cov: Coverage | None = None) -> pd.DataFrame:
    """E2: one row per column of every arm and candidate; coverage and verdict from the development files."""
    cov = cov or Coverage()
    out = []
    cache: dict[tuple, Cov] = {}
    for r in build_rows():
        key = (r.query, r.extra.get("also"))
        if key not in cache:
            cache[key] = _eval_query(cov, r.query, r.extra.get("also"))
        c = cache[key]
        note = "; ".join(x for x in (r.note, c.nota) if x)
        out.append({
            "brazo_o_candidato": r.arm, "columna": r.col, "modelo_fuente": r.src, "campo_de_archivo": r.field_text,
            "transformación": r.transform, "plazos_o_ventana": r.window, "desde": c.desde or "n/a", "hasta": c.hasta or "n/a",
            "huecos": c.huecos or "n/a", "comprobado": "sí" if c.ok else "no", "nota": note,
        })
    return pd.DataFrame(out, columns=E2_COLUMNS)


# =========================================================================== E1: download status
ENS_MONTHS = {"ifs": pd.period_range("2020-10", "2026-11", freq="M"), "gefs": pd.period_range("2020-10", "2026-11", freq="M")}


def _spain_manifest(data_dir: Path) -> dict[str, str]:
    p = Path(data_dir) / "spain_airports_manifest.json"
    if not p.is_file():
        return {}
    return {r["path"]: r["sha256"] for r in json.loads(p.read_text())["files"]}


def expected_files() -> list[dict]:
    """The files phase 7 expects: METAR of the ten new airports (+ the extended LEZL series), IFS and GEFS
    ensemble months of ``ens/`` and ``ens_fog/`` of the ten (2020-10 to 2026-11) and the saved AIP pages."""
    rows = []
    for a in g0.WIND_AIRPORTS:
        rows.append({"ruta": f"metar/{a}.parquet", "clase": "metar", "icao": a, "modelo": "", "mes": ""})
    rows.append({"ruta": "metar_ext/LEZL.parquet", "clase": "metar", "icao": "LEZL", "modelo": "", "mes": ""})
    for root in ("ens", "ens_fog"):
        for model, months in ENS_MONTHS.items():
            for a in g0.WIND_AIRPORTS:
                for m in months:
                    rows.append({"ruta": f"{root}/{model}/{a}/{m}.parquet", "clase": root, "icao": a, "modelo": model, "mes": str(m)})
    for a in g0.WIND_AIRPORTS:
        rows.append({"ruta": f"phase7/sources/aip/{a}_AD2_en.html", "clase": "pistas", "icao": a, "modelo": "", "mes": ""})
    return rows


def build_download_status(data_dir: Path = DATA_DIR, custody_manifest: Path = cu.MANIFEST_PATH, allowlist: Path = cu.ALLOWLIST_PATH) -> pd.DataFrame:
    """E1.  ``presente``: the file is in place, or it is in the custody manifest (moved whole or split: the
    original is in the custody and the development part on disk).  ``sha256_coincide``: the digest equals the one
    recorded for it: ``spain_airports_manifest.json`` when it exists; for files moved by the custody pass, the
    ``original.sha256`` of the custody manifest (the digest of the file as downloaded); for the saved AIP pages,
    the SHA-256 of ``runways_spain.json``.  No digest on record: ``no`` (nothing to compare with yet)."""
    d = Path(data_dir)
    man = cu._read_json(custody_manifest, {"entries": {}, "exceptions": {}})
    al = cu._read_json(allowlist, {"files": {}})
    spain = _spain_manifest(d)
    rw = json.loads(g0.RUNWAYS_JSON.read_text())
    rows = []
    for e in expected_files():
        rel = e["ruta"]
        entry = man["entries"].get(rel)
        exc = man["exceptions"].get(rel)
        in_place = (d / rel).is_file()
        in_custody = entry is not None and (cu.custody_dir(d) / entry["original"]["path"]).exists()
        present = in_place or in_custody
        expect = spain.get(rel) or (entry["original"]["sha256"] if entry else None) or (exc["sha256"] if exc else None)
        if e["clase"] == "pistas":
            expect = rw["airports"][e["icao"]]["aip_page_sha256"]
        actual = None
        if in_place:
            actual = al["files"].get(rel, {}).get("sha256") or (cu.sha256_file(d / rel) if e["clase"] in ("pistas", "metar") or exc else None)
        elif in_custody:
            actual = entry["original"]["sha256"]  # recorded when it was moved (custody pass hashed the bytes)
        coincide = bool(present and expect and actual and expect == actual)
        rows.append({**e, "esperado": "sí", "presente": "sí" if present else "no", "sha256_coincide": "sí" if coincide else "no"})
    return pd.DataFrame(rows, columns=E1_COLUMNS)
