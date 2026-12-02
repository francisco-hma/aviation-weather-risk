"""Phase 7 panel, task T9: the registry of mandatory labels (plan 4.3) and where their wording comes from.

Two jobs:

1. **Where the words come from.**  A label that already has a fixed wording in the repository is *imported*
   from there, never retyped: the Python constants (``icing.SPAIN_SENTENCE``, ``turbulence.SPAIN_SENTENCE``) and the sentences of the two READMEs and of ``docs/airports_results.md`` (found
   with a regular expression on the text with the markdown markers removed).  ``i18n.*.json`` holds only a
   reference ``@import:<name>`` for them and :mod:`awr.panel.i18n` resolves it.  If a source sentence changes,
   the panel follows it; if it disappears, the build fails (``ImportedTextError``) instead of printing a
   different wording.
2. **Which labels each screen and risk must carry.**  :func:`required` answers "what must appear on this screen
   for this risk (and airport)"; the site test (T10) opens the generated site and checks every one of them, in
   both languages.

The labels marked ``kind="D"`` are wordings proposed by the plan (design decisions): Francisco confirms them at
gate G5 (:func:`design_wordings`).
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
LANGS = ("en", "es")
SCREENS = ("summary", "airport", "enroute", "route", "history", "scoreboard", "verification")
RISKS = ("wind", "fog", "icing", "turbulence", "contrails")
SURFACE_RISKS = ("wind", "fog")
ROUTE_RISKS = ("icing", "turbulence", "contrails")
IMPORT_PREFIX = "@import:"


class ImportedTextError(RuntimeError):
    """A sentence that the panel imports from the repository is not where it was (the wording changed)."""


# --------------------------------------------------------------------------------------- sources
def _normalised(path: Path) -> str:
    """The text of a markdown file as one line: no quote marks, no comments, no emphasis, single spaces."""
    text = path.read_text(encoding="utf-8")
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"(?m)^>\s?", "", text)
    text = text.replace("*", "")
    return re.sub(r"\s+", " ", text)


def _from_file(rel: str | tuple[str, ...], pattern: str) -> Callable[[], str]:
    """A loader of the first match of ``pattern`` in the normalised text of the file ``rel`` (from the repo).

    ``rel`` may be several files (the README and the phase history ``docs/phases*.md``, where the phase blocks live):
    they are searched one after the other, in the order given."""
    rels = (rel,) if isinstance(rel, str) else tuple(rel)

    def load() -> str:
        found = [REPO / r for r in rels if (REPO / r).is_file()]
        if not found:
            raise ImportedTextError(f"{' / '.join(rels)}: the file this label is imported from does not exist")
        for path in found:
            m = re.search(pattern, _normalised(path))
            if m is not None:
                return m.group(0)
        raise ImportedTextError(f"{' / '.join(rels)}: the sentence /{pattern}/ is no longer there")

    return load


def _from_constant(module: str, name: str) -> Callable[[], str]:
    def load() -> str:
        import importlib

        value = getattr(importlib.import_module(module), name)
        if not isinstance(value, str) or not value:
            raise ImportedTextError(f"{module}.{name} is not a text")
        return value

    return load


@dataclass(frozen=True)
class Imported:
    """A wording with a source in the repository, per language (``None``: no source, the JSON translates it)."""

    name: str
    en: Callable[[], str] | None
    es: Callable[[], str] | None
    origin: str

    def text(self, lang: str) -> str | None:
        loader = {"en": self.en, "es": self.es}[lang]
        return None if loader is None else loader()


_R, _RES, _AR = ("README.md", "docs/phases.md"), ("README.es.md", "docs/phases.es.md"), "docs/airports_results.md"  # README, then its phase history
IMPORTS: dict[str, Imported] = {i.name: i for i in (
    Imported("footer",
             _from_file(_R, r"Research and educational project\. Not an aeronautical .*? not for navigation\."),
             _from_file(_RES, r"Proyecto de investigación y divulgación\. No es .*? no para navegación\."),
             "README.md / README.es.md, disclaimer under the title"),
    Imported("icing_us", _from_constant("awr.icing", "SPAIN_SENTENCE"), None, "awr.icing.SPAIN_SENTENCE"),
    Imported("turb_us", _from_constant("awr.turbulence", "SPAIN_SENTENCE"), None, "awr.turbulence.SPAIN_SENTENCE"),
    Imported("us_only", _from_file(_R, r"Verification is US-only\."),
             _from_file(_RES, r"La verificación es solo de EE\. UU\."), "README, phases 4 and 5"),
    Imported("modelled_exposure", _from_file(_R, r"Modelled exposure, not observed contrails"),
             _from_file(_RES, r"(?<=\()exposición modelada, no estelas observadas(?=\))"), "README, phase 6 step 3"),
    Imported("previous_no_skill", _from_file(_R, r"the previous model has no skill here"),
             _from_file(_RES, r"el modelo anterior no tiene habilidad aquí"), "README airports block (E-3)"),
    Imported("improvement_not_demonstrated", _from_file(_R, r"improvement not demonstrated at this airport"),
             _from_file(_RES, r"mejora no demostrada en este aeropuerto"), "README airports block (E-3)"),
    Imported("fog_reportable", _from_file(_R, r"only \d+ of \d+ airports are reportable"),
             _from_file(_RES, r"solo hay \d+ de \d+ aeropuertos reportables"), "README airports block"),
    Imported("aip_backwards", _from_file(_R, r"2026 AIP applied backwards"),
             _from_file(_RES, r"AIP de 2026 aplicado hacia atrás"), "README airports block"),
    Imported("next_night", _from_file(_R, r"next night \(00-12 UTC\)"),
             _from_file(_RES, r"noche siguiente \(00-12 UTC\)"), "README, phase 3"),
    Imported("approx_lvp", _from_file(_R, r"Approximate LVP: it is the METAR, not the tower's decision"),
             _from_file(_RES, r"LVP aproximado: es el METAR, no la decisión de la torre"), "README, phase 3"),
    Imported("lemg_no_skill", _from_file(_R, r"Málaga has no skill\."),
             _from_file(_RES, r"Málaga no tiene habilidad\."), "README, phase 3"),
    Imported("lezl_descriptive", _from_file(_AR, r"LEZL in fog is descriptive"), None,
             "docs/airports_results.md, limitation 10 (English only)"),
    Imported("twelve_of_14", _from_file(_AR, r"12 of the first 14"), None,
             "docs/airports_results.md, limitation 4 (E-2; English only)"),
)}


VERIFICATION_PREFIX = "verification."


def is_import(name: str) -> bool:
    """A known import: one of :data:`IMPORTS` or a title block of ``awr.panel.verification.TITLES``."""
    if name.startswith(VERIFICATION_PREFIX):
        return name[len(VERIFICATION_PREFIX):] in _verification_titles()
    return name in IMPORTS


@cache
def _verification_titles() -> dict[str, dict[str, str]]:
    from awr.panel import verification  # lazy: it brings pandas

    return verification.TITLES


def verification_ids() -> tuple[str, ...]:
    """Ids of the blocks of the Verification tab that have a title (``verification.<id>`` in the dictionaries)."""
    return tuple(_verification_titles())


def imported_text(name: str, lang: str) -> str | None:
    """The wording of an import in ``lang`` (``None`` if it has no source in that language)."""
    if lang not in LANGS:
        raise KeyError(lang)
    if name.startswith(VERIFICATION_PREFIX):  # the titles of T8 are written once, in awr.panel.verification
        return _verification_titles()[name[len(VERIFICATION_PREFIX):]][lang]
    return _cached_import(name, lang)


@cache
def _cached_import(name: str, lang: str) -> str | None:
    return IMPORTS[name].text(lang)


# --------------------------------------------------------------------------------------- the labels
@dataclass(frozen=True)
class Label:
    """``id`` is the short name used by the registry; ``key`` is the i18n key; ``imported`` names its source."""

    id: str
    key: str
    imported: str | None = None
    # "repo": imported from the repo; "copied": copied from a module the panel must not import (origin noted in the
    # registry); "D": wording proposed by the plan, to confirm at G5
    kind: str = "repo"

    @property
    def is_design(self) -> bool:
        return self.kind == "D"


def _l(id_: str, imported: str | None = None, kind: str | None = None) -> Label:
    return Label(id_, f"label.{id_}", imported, kind or ("repo" if imported else "D"))


LABELS: dict[str, Label] = {x.id: x for x in (
    _l("footer", "footer"),
    # Copied (not imported: the contract C0 forbids importing awr.a0_surface or awr.frozen_refs).  Origin:
    # ``WIND_LABEL`` in awr/a0_surface.py: "procedimiento congelado con adaptación causal de 90 días" (plan v4,
    # 8.4).  The English is its translation.  tests/test_panel_i18n.py compares the Spanish text with the source
    # file by reading it as text, not by importing it.
    _l("wind_a0", kind="copied"),
    _l("aip_backwards", "aip_backwards"),
    _l("lead_range_wind", kind="D"),  # first scored lead +9 h (surface)
    _l("previous_no_skill", "previous_no_skill"),
    _l("improvement_not_demonstrated", "improvement_not_demonstrated"),
    _l("post_hoc", kind="D"),
    _l("next_night", "next_night"),
    _l("approx_lvp", "approx_lvp"),
    _l("fog_reportable", "fog_reportable"),
    _l("lemg_no_skill", "lemg_no_skill"),
    _l("lezl_descriptive", "lezl_descriptive"),
    _l("experimental_spain", kind="D"),  # the visible badge of icing and turbulence (decision of 2 Dec 2026)
    _l("icing_us", "icing_us"),
    _l("icing_fraction", kind="D"),
    _l("icing_fl050", kind="D"),
    _l("turb_us", "turb_us"),
    _l("turb_fraction", kind="D"),
    _l("turb_fl450", kind="D"),
    _l("us_only", "us_only"),
    _l("modelled_exposure", "modelled_exposure"),
    _l("issr_station", kind="D"),
    _l("outside_lead", kind="D"),
    _l("provisional", kind="D"),
    _l("provisional_box", kind="D"),
    _l("twelve_of_14", "twelve_of_14"),
    _l("great_circle", kind="D"),
    _l("map_attribution", kind="D"),
    _l("runway_sketch", kind="D"),
    _l("presentation_thresholds", kind="D"),
    _l("descriptive_not_test", kind="D"),
)}

# Mandatory labels per screen and risk (plan 4.3).  "*" = every risk of the screen.  A label that is specific to
# some airports is in AIRPORT_LABELS and is required where that airport appears.
_ICING = ("experimental_spain", "icing_us", "us_only", "icing_fraction", "icing_fl050", "outside_lead")
_TURB = ("experimental_spain", "turb_us", "us_only", "turb_fraction", "turb_fl450", "outside_lead")
_CONTRAILS = ("modelled_exposure", "issr_station", "outside_lead")
_WIND_SURFACE = ("wind_a0", "aip_backwards", "lead_range_wind")
_FOG_SURFACE = ("next_night", "fog_reportable")

REQUIRED: dict[str, dict[str, tuple[str, ...]]] = {
    "summary": {"*": ("footer", "map_attribution", "presentation_thresholds", "twelve_of_14"),
                "wind": ("wind_a0", "lead_range_wind"), "fog": _FOG_SURFACE,
                "icing": ("experimental_spain", "icing_us", "icing_fraction"),
                "turbulence": ("experimental_spain", "turb_us", "turb_fraction"),
                "contrails": ("modelled_exposure",)},
    "airport": {"*": ("footer", "map_attribution", "runway_sketch"),
                "wind": _WIND_SURFACE, "fog": ("next_night",)},  # B is the default now; "only 2 of 9 airports are reportable" is a note of the test: Summary and Verification
    "enroute": {"*": ("footer", "map_attribution"), "icing": _ICING, "turbulence": _TURB,
                "contrails": _CONTRAILS},
    "route": {"*": ("footer", "map_attribution", "great_circle"), "icing": _ICING, "turbulence": _TURB,
              "contrails": _CONTRAILS},
    "history": {"*": ("footer", "provisional"), "wind": ("wind_a0", "aip_backwards"), "fog": _FOG_SURFACE},
    "scoreboard": {"*": ("footer", "provisional", "provisional_box"), "wind": ("wind_a0",), "fog": _FOG_SURFACE},
    # The Verification tab shows only the numbers of the final model; the mandatory labels are in its folded «Notes».  The history (E-3, the contrasts, the protocol)
    # is in README and docs/ (docs/airports_results.md, docs/panel.md), not on the panel: post_hoc, previous_no_skill and improvement_not_demonstrated stay defined here.
    "verification": {"*": ("footer", "twelve_of_14", "descriptive_not_test", "provisional_box"),
                     "wind": _WIND_SURFACE,
                     "fog": (*_FOG_SURFACE, "approx_lvp", "lemg_no_skill", "lezl_descriptive"),
                     "icing": _ICING, "turbulence": _TURB, "contrails": _CONTRAILS},
}
# Defined but required on no screen: the history of E-3 (superseded on 2 Dec 2026).  The panel shows only the numbers of the final model; these texts are in README and
# docs/ (docs/airports_results.md, docs/panel.md) and in the repository, and the history and scoreboard screens may still name them where they apply.
DOCS_ONLY = ("post_hoc", "previous_no_skill", "improvement_not_demonstrated")
# Which screens each risk appears on (the scoreboard and the history only have the surface risks).
SCREEN_RISKS: dict[str, tuple[str, ...]] = {
    "summary": RISKS, "airport": SURFACE_RISKS, "enroute": ROUTE_RISKS, "route": ROUTE_RISKS,
    "history": SURFACE_RISKS, "scoreboard": SURFACE_RISKS, "verification": RISKS,
}
# (risk, airport) -> labels that the screen must carry where the airport appears (the fog caveats).  E-3 (GCLP and GCXO wind) is
# superseded by the latest-model default: its labels are on the Verification screen only, marked as superseded.
AIRPORT_LABELS: dict[tuple[str, str], tuple[str, ...]] = {
    ("fog", "LEMG"): ("lemg_no_skill",),
    ("fog", "LEZL"): ("lezl_descriptive",),
}
AIRPORT_SCREENS = ("summary", "airport", "history", "scoreboard")  # where per-airport labels are required


# The note on the frozen procedure A0 only goes with A0: where another model is on the airport screen (the model of phase 2,
# the new B, climatology) its own note is shown instead.  ``required(..., model=...)`` knows it; without ``model`` all apply.
A0_ONLY = ("wind_a0",)


def required(screen: str, risk: str | None = None, airport: str | None = None, model: str | None = None) -> tuple[str, ...]:
    """Ids of the labels that ``screen`` must show for ``risk`` (``None``: the screen's common ones only).

    With ``airport``, the labels specific to that airport are added; without it, those of every airport of the
    risk that the screen can show (so a page that holds all airports must carry all of them).  With ``model`` (the class of the
    model on the airport screen: ``a0``, ``phase2``, ``b`` or ``clim``) the notes that go only with A0 are left out when it is not A0.
    """
    if screen not in REQUIRED:
        raise KeyError(f"unknown screen {screen!r}")
    table = REQUIRED[screen]
    ids = list(table.get("*", ()))
    if risk is not None:
        if risk not in SCREEN_RISKS[screen]:
            raise KeyError(f"{risk!r} does not appear on the {screen!r} screen")
        ids += table.get(risk, ())
        if screen in AIRPORT_SCREENS or screen == "verification":
            for (r, ap), extra in AIRPORT_LABELS.items():
                if r == risk and (airport is None or airport == ap):
                    ids += extra
    if screen == "airport" and model not in (None, "a0"):
        ids = [i for i in ids if i not in A0_ONLY]
    return tuple(dict.fromkeys(ids))


def required_keys(screen: str, risk: str | None = None, airport: str | None = None, model: str | None = None) -> tuple[str, ...]:
    """The i18n keys of :func:`required`."""
    return tuple(LABELS[i].key for i in required(screen, risk, airport, model))


def all_required_ids() -> tuple[str, ...]:
    """Every label id that some screen requires."""
    out: list[str] = []
    for screen in SCREENS:
        out += required(screen)
        for risk in SCREEN_RISKS[screen]:
            out += required(screen, risk)
    return tuple(dict.fromkeys(out))


def design_wordings() -> tuple[Label, ...]:
    """The labels whose wording is proposed by the plan (kind "D"): Francisco confirms them at G5."""
    return tuple(x for x in LABELS.values() if x.is_design)


# --------------------------------------------------------------------------------------- seals
# ``field1`` of ``cells.json`` -> id of the short seal (plan 4.1).  The strings are those of ``panel_cells`` (the
# test compares both sets), never retyped.
def _field1_map() -> dict[str, str]:
    from awr.panel_cells import FIELD1

    ids = ("demonstrated", "demonstrated", "demonstrated", "not_demonstrated", "worse", "nr", "sensitivity",
           "procedure_verified")
    if len(ids) != len(FIELD1):
        raise ImportedTextError("panel_cells.FIELD1 changed: the seal table of labels.py must follow it")
    return dict(zip(FIELD1, ids))


@cache
def field1_seals() -> dict[str, str]:
    return _field1_map()


def seal_id(field1: str) -> str:
    """Short seal id (``demonstrated``, ``not_demonstrated``, ``nr``, ``worse``, ``sensitivity``) of a ``field1``."""
    try:
        return field1_seals()[field1]
    except KeyError:
        raise KeyError(f"field1 {field1!r} is not one of the values of panel_cells.FIELD1") from None


_VARIANTS = ("demonstrated_closed", "demonstrated_prospective", "confirmed", "not_demonstrated", "worse", "nr",
             "sensitivity", "procedure_verified")


def variant_id(field1: str) -> str:
    """Id of the long variant of a ``field1`` (the hover text: which kind of «demostrada» it is), e.g. for the key
    ``seal.variant.<id>``.  Same order as ``panel_cells.FIELD1``."""
    from awr.panel_cells import FIELD1

    if len(_VARIANTS) != len(FIELD1):
        raise ImportedTextError("panel_cells.FIELD1 changed: the variant table of labels.py must follow it")
    try:
        return _VARIANTS[FIELD1.index(field1)]
    except ValueError:
        raise KeyError(f"field1 {field1!r} is not one of the values of panel_cells.FIELD1") from None
