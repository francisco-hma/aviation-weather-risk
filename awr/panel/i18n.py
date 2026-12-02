"""Phase 7 panel, task T9: the two dictionaries (English by default, Spanish) and the number formats.

``data/i18n.en.json`` and ``data/i18n.es.json`` are flat ``{"dotted.key": "text with {placeholders}"}`` files with
**the same keys and the same placeholders** (``tests/test_panel_i18n.py`` checks both).  A value of the form
``@import:<name>`` is not a text but a reference to a wording that already exists in the repository (the README,
``docs/airports_results.md`` or a constant of the code); :func:`load` resolves it through
:mod:`awr.panel.labels`, so those sentences are never retyped.

The site generator writes :func:`bundle` (already resolved) into the site; the browser never sees ``@import``.
"""
from __future__ import annotations

import json
import string
from functools import cache
from pathlib import Path

from awr.panel import labels

DATA_DIR = Path(__file__).resolve().parent / "data"
LANGS = labels.LANGS
DEFAULT_LANG = "en"
NBSP = " "


class I18nError(KeyError):
    """A key or a language that does not exist, or a text that cannot be built."""


def path_of(lang: str) -> Path:
    if lang not in LANGS:
        raise I18nError(f"unknown language {lang!r}; known: {LANGS}")
    return DATA_DIR / f"i18n.{lang}.json"


@cache
def _raw(lang: str) -> dict[str, str]:
    data = json.loads(path_of(lang).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
        raise I18nError(f"{path_of(lang).name}: expected a flat object of text values")
    return data


def raw(lang: str) -> dict[str, str]:
    """The dictionary as written in the JSON file (``@import:`` references not resolved)."""
    return dict(_raw(lang))


def import_name(value: str) -> str | None:
    """The import a raw value refers to (``None`` if it is a plain text)."""
    return value[len(labels.IMPORT_PREFIX):] if value.startswith(labels.IMPORT_PREFIX) else None


@cache
def _resolved(lang: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in _raw(lang).items():
        name = import_name(value)
        if name is None:
            out[key] = value
            continue
        if not labels.is_import(name):
            raise I18nError(f"{key}: unknown import {name!r}")
        text = labels.imported_text(name, lang)
        if text is None:
            raise I18nError(f"{key}: the import {name!r} has no source in {lang!r}; write a translation instead")
        out[key] = text
    return out


def load(lang: str) -> dict[str, str]:
    """The full dictionary of ``lang`` with every import resolved."""
    return dict(_resolved(lang))


def keys() -> tuple[str, ...]:
    """The keys (identical in both languages; the test enforces it)."""
    return tuple(sorted(_raw(DEFAULT_LANG)))


def placeholders(text: str) -> frozenset[str]:
    """Names of the ``{placeholders}`` of a text."""
    return frozenset(name for _, name, _, _ in string.Formatter().parse(text) if name)


def t(key: str, lang: str = DEFAULT_LANG, **values: object) -> str:
    """The text of ``key`` in ``lang``, with ``values`` put in its placeholders."""
    try:
        text = _resolved(lang)[key]
    except KeyError:
        if lang not in LANGS:
            raise I18nError(f"unknown language {lang!r}; known: {LANGS}") from None
        raise I18nError(f"unknown key {key!r}") from None
    need = placeholders(text)
    if set(values) != set(need):
        raise I18nError(f"{key}: placeholders {sorted(need)} but got {sorted(values)}")
    return text.format(**values) if need else text


def capfirst(text: str) -> str:
    """First letter in capitals (the imported sentences are quoted as in their source, in lower case)."""
    return text[:1].upper() + text[1:]


def bundle(lang: str) -> str:
    """JSON of the resolved dictionary for the site (deterministic: sorted keys, UTF-8)."""
    return json.dumps(_resolved(lang), ensure_ascii=False, sort_keys=True, indent=1) + "\n"


# --------------------------------------------------------------------------------------- number formats
def _group(digits: str, sep: str) -> str:
    out = []
    while len(digits) > 3:
        out.append(digits[-3:])
        digits = digits[:-3]
    out.append(digits)
    return sep.join(reversed(out))


def fmt_number(x: float, lang: str = DEFAULT_LANG, decimals: int = 1, signed: bool = False) -> str:
    """A number as the language writes it: ``1,234.5`` in English, ``1 234,5`` (non-breaking space) in Spanish."""
    if lang not in LANGS:
        raise I18nError(f"unknown language {lang!r}; known: {LANGS}")
    if x != x or x in (float("inf"), float("-inf")):
        raise ValueError(f"not a finite number: {x!r}")
    text = f"{abs(x):.{decimals}f}"
    whole, _, frac = text.partition(".")
    neg = x < 0 and float(text) != 0.0  # no «-0.0»
    sign = "−" if neg else ("+" if signed else "")
    if lang == "en":
        body = _group(whole, ",") + ("." + frac if frac else "")
    else:
        body = _group(whole, NBSP) + ("," + frac if frac else "")
    return sign + body


def fmt_pct(p: float, lang: str = DEFAULT_LANG, decimals: int = 0) -> str:
    """A probability in [0, 1] as a percentage: ``12 %`` / ``12,5 %`` (non-breaking space before the sign)."""
    return fmt_number(100 * p, lang, decimals) + NBSP + "%"


def fmt_times(x: float, lang: str = DEFAULT_LANG, decimals: int = 1) -> str:
    """The factor of ``p / C`` (« 2.3× »): number only, the ``×`` is in the text key."""
    return fmt_number(x, lang, decimals)
