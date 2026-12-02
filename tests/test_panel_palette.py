"""Phase 7 panel T9: palette, contrast (WCAG AA), colour-vision simulation and seal styles."""
import json
import re

import pytest

from awr.panel import labels
from awr.panel import palette as pal

VISIONS = pal.VISION_TYPES  # normal, protanopia, deuteranopia, tritanopia


def _fills(style_seal="demonstrated"):
    return {c: pal.tile_style(c, style_seal)["fill"] for c in pal.CLASSES}


# --------------------------------------------------------------------------------- the tools themselves
def test_contrast_ratio_known_values():
    assert pal.contrast_ratio("#000000", "#ffffff") == pytest.approx(21.0)
    assert pal.contrast_ratio("#ffffff", "#ffffff") == pytest.approx(1.0)
    # WCAG example: #767676 on white is the classic 4.54:1
    assert pal.contrast_ratio("#767676", "#ffffff") == pytest.approx(4.54, abs=0.01)
    assert pal.contrast_ratio("#123456", "#abcdef") == pal.contrast_ratio("#abcdef", "#123456")


def test_delta_e2000_matches_published_data_pairs():
    # Sharma, Wu and Dalal (2005), table 1, pairs 1 and 2
    assert pal.delta_e2000((50, 2.6772, -79.7751), (50, 0, -82.7485)) == pytest.approx(2.0425, abs=1e-4)
    assert pal.delta_e2000((50, 3.1571, -77.2803), (50, 0, -82.7485)) == pytest.approx(2.8615, abs=1e-4)
    assert pal.delta_e2000((50, 10, 10), (50, 10, 10)) == 0.0


def test_lab_of_white_and_black():
    assert pal.to_lab((1, 1, 1))[0] == pytest.approx(100, abs=0.01)
    assert pal.to_lab((0, 0, 0))[0] == pytest.approx(0, abs=0.01)


def test_cvd_matrices_keep_white_and_greys():
    for kind, m in pal.CVD_MATRICES.items():
        for row in m:
            assert sum(row) == pytest.approx(1.0, abs=1e-5), kind  # white stays white
        seen = pal.simulate_cvd("#808080", kind)  # a neutral grey stays neutral
        assert all(abs(c - 128 / 255) < 0.01 for c in seen), kind
    assert pal.simulate_cvd("#d55e00", "normal") == pal.hex_to_rgb("#d55e00")


def test_cvd_collapses_red_green_but_not_blue_yellow():
    # a pure red and a pure green become almost one colour for a deuteranope; a sanity check of the direction
    red, green = "#ff0000", "#00c000"
    assert pal.color_difference(red, green, "deuteranopia") < pal.color_difference(red, green, "normal") * 0.6


def test_hex_and_mix_helpers():
    assert pal.rgb_to_hex(pal.hex_to_rgb("#0b1118")) == "#0b1118"
    assert pal.mix("#ff0000", "#000000", 0.5) == "#800000"
    assert pal.mix("#123456", "#abcdef", 1.0) == "#123456"
    with pytest.raises(ValueError):
        pal.hex_to_rgb("#abc")
    with pytest.raises(ValueError):
        pal.mix("#000000", "#ffffff", 1.5)


# --------------------------------------------------------------------------------- thresholds
@pytest.mark.parametrize("p,cls", [
    (0.0, "green"), (0.0999, "green"), (0.10, "amber"), (0.25, "amber"), (0.3999, "amber"), (0.40, "red"),
    (1.0, "red"), (None, "none"), (float("nan"), "none"),
])
def test_semaphore_thresholds(p, cls):
    assert pal.semaphore_class(p) == cls


@pytest.mark.parametrize("share,cls", [(0.0, "green"), (0.0499, "green"), (0.05, "amber"), (0.2499, "amber"),
                                       (0.25, "red"), (None, "none")])
def test_zone_thresholds(share, cls):
    assert pal.zone_class(share) == cls


def test_thresholds_are_the_ones_francisco_chose():
    assert (pal.GREEN_BELOW, pal.RED_FROM) == (0.10, 0.40)  # P3 = A
    assert (pal.ZONE_GREEN_BELOW, pal.ZONE_RED_FROM) == (0.05, 0.25)  # P8 / plan 3.1


def test_probability_outside_unit_interval_is_refused():
    for bad in (-0.01, 1.01):
        with pytest.raises(ValueError):
            pal.semaphore_class(bad)
        with pytest.raises(ValueError):
            pal.zone_class(bad)


# --------------------------------------------------------------------------------- contrast AA
@pytest.mark.parametrize("fg,bg", pal.TEXT_PAIRS)
def test_text_pairs_reach_aa(fg, bg):
    assert pal.contrast_ratio(pal.TOKENS[fg], pal.TOKENS[bg]) >= 4.5


def test_every_token_is_a_hex_colour():
    for name, value in pal.TOKENS.items():
        assert re.fullmatch(r"#[0-9a-f]{6}", value), name


@pytest.mark.parametrize("cls", pal.CLASSES)
@pytest.mark.parametrize("seal", pal.SEAL_IDS)
def test_text_on_every_tile_reaches_aa(cls, seal):
    s = pal.tile_style(cls, seal)
    assert pal.contrast_ratio(s["text"], s["fill"]) >= 4.5
    assert pal.contrast_ratio(s["border_color"], s["fill"]) >= 3.0  # the dashes read against the fill


def test_tiles_and_marks_reach_3_to_1_against_the_panel():
    # WCAG 1.4.11: what carries meaning without text is at least 3:1
    for cls in pal.CLASSES:
        assert pal.contrast_ratio(pal.SEMAPHORE[cls]["fill"], pal.TOKENS["panel"]) >= 3.0, cls
        assert pal.contrast_ratio(pal.SEMAPHORE[cls]["fill"], pal.TOKENS["bg"]) >= 3.0, cls
    for arm, color in pal.ARM_COLORS.items():
        assert pal.contrast_ratio(color, pal.TOKENS["panel"]) >= 3.0, arm
    assert pal.contrast_ratio(pal.TOKENS["border-strong"], pal.TOKENS["panel"]) >= 3.0


# --------------------------------------------------------------------------------- colour-vision simulation
@pytest.mark.parametrize("kind", VISIONS)
def test_traffic_light_stays_distinguishable(kind):
    d, pair = pal.min_pairwise_difference({c: pal.SEMAPHORE[c]["fill"] for c in pal.CLASSES}, kind)
    assert d >= pal.MIN_DELTA_E_SEMAPHORE, (kind, pair, d)


@pytest.mark.parametrize("kind", VISIONS)
def test_dimmed_nr_tiles_stay_distinguishable(kind):
    d, pair = pal.min_pairwise_difference(_fills("nr"), kind)
    assert d >= 8.0, (kind, pair, d)


def test_green_amber_red_never_collapse_even_without_the_shape():
    # the three classes of the traffic light, by themselves, in the worst vision type
    worst = min(pal.min_pairwise_difference({c: pal.SEMAPHORE[c]["fill"] for c in ("green", "amber", "red")}, k)[0]
                for k in VISIONS)
    assert worst >= pal.MIN_DELTA_E_SEMAPHORE


def test_traffic_light_also_has_a_distinct_shape():
    shapes = [pal.SEMAPHORE[c]["shape"] for c in pal.CLASSES]
    assert sorted(shapes) == sorted({"circle", "triangle", "square", "dash"})
    assert len(set(shapes)) == len(pal.CLASSES)


def test_fills_are_distinct_for_every_vision_type_in_the_dimmed_and_full_styles():
    for kind in VISIONS:
        for seal in ("demonstrated", "not_demonstrated", "nr"):
            d, pair = pal.min_pairwise_difference(_fills(seal), kind)
            assert d >= 8.0, (kind, seal, pair, d)


def test_arm_colours_are_distinguishable():
    for kind in VISIONS:
        d, pair = pal.min_pairwise_difference(pal.ARM_COLORS, kind)
        assert d >= pal.MIN_DELTA_E_ARMS, (kind, pair, d)
    assert set(pal.ARM_COLORS) == set(pal.ARM_DASH) == {"A0", "B", "C"}
    assert pal.ARM_DASH["B"] == "dashed"  # the candidate is a dashed line (plan 3.2)


# --------------------------------------------------------------------------------- risk layers (cividis)
def test_layer_stops_are_cividis_samples():
    import matplotlib

    cmap = matplotlib.colormaps["cividis"]
    ts = [0.15 + 0.85 * i / (len(pal.LAYER_STOPS) - 1) for i in range(len(pal.LAYER_STOPS))]
    for t, stop in zip(ts, pal.LAYER_STOPS):
        want = [round(c * 255) for c in cmap(t)[:3]]
        got = [round(c * 255) for c in pal.hex_to_rgb(stop)]
        assert all(abs(a - b) <= 1 for a, b in zip(want, got)), (t, stop)


@pytest.mark.parametrize("kind", VISIONS)
def test_layer_scale_is_ordered_and_steps_are_visible(kind):
    lab = [pal.to_lab(pal.simulate_cvd(c, kind)) for c in pal.LAYER_STOPS]
    lightness = [x[0] for x in lab]
    assert all(b > a for a, b in zip(lightness, lightness[1:])), (kind, lightness)  # monotone: higher = lighter
    steps = [pal.delta_e2000(lab[i], lab[i + 1]) for i in range(len(lab) - 1)]
    assert min(steps) >= pal.LAYER_MIN_STEP_DELTA_E, (kind, steps)


def test_layer_scale_reads_against_the_dark_theme():
    assert pal.contrast_ratio(pal.LAYER_STOPS[0], pal.TOKENS["bg"]) >= 1.5  # the lowest step is still seen
    assert pal.contrast_ratio(pal.LAYER_STOPS[-1], pal.TOKENS["bg"]) >= 10.0


def test_layer_color_interpolates_and_refuses_out_of_range():
    assert pal.layer_color(0.0) == pal.LAYER_STOPS[0]
    assert pal.layer_color(1.0) == pal.LAYER_STOPS[-1]
    assert pal.layer_color(0.5) == pal.LAYER_STOPS[4]
    mid = pal.layer_color(0.0625)
    assert pal.LAYER_STOPS[0] != mid != pal.LAYER_STOPS[1]
    for bad in (-0.1, 1.1):
        with pytest.raises(ValueError):
            pal.layer_color(bad)
    assert pal.LAYER_NODATA == "transparent"  # cells without data are not painted


def test_the_layers_do_not_use_the_traffic_light_hues():
    # a layer must never be read as a semaphore: every stop is far from the three colours, in normal vision
    for stop in pal.LAYER_STOPS:
        for cls in ("green", "amber", "red"):
            assert pal.color_difference(stop, pal.SEMAPHORE[cls]["fill"]) >= 8.0, (stop, cls)


# --------------------------------------------------------------------------------- seal styles (P7)
def test_not_demonstrated_keeps_its_full_colour_with_a_thin_dashed_border():
    st = pal.SEAL_STYLES["not_demonstrated"]
    assert st["fill_mix"] == 1.0  # not dimmed
    assert st["border_style"] == "dashed" and 1 <= st["border_width_px"] <= 2  # thin
    for cls in pal.CLASSES:
        assert pal.tile_style(cls, "not_demonstrated")["fill"] == pal.SEMAPHORE[cls]["fill"]
        assert pal.tile_style(cls, "not_demonstrated")["fill"] == pal.tile_style(cls, "demonstrated")["fill"]


def test_nr_is_slightly_dimmed_and_keeps_its_seal():
    st = pal.SEAL_STYLES["nr"]
    assert 0.6 <= st["fill_mix"] < 1.0  # "un poco atenuado"
    for cls in ("green", "amber", "red"):
        assert pal.tile_style(cls, "nr")["fill"] != pal.SEMAPHORE[cls]["fill"]
        # dimmed, but not turned into the grey of "no product"
        assert pal.tile_style(cls, "nr")["fill"] != pal.SEMAPHORE["none"]["fill"]
    assert pal.tile_style("none", "nr")["fill"] == pal.SEMAPHORE["none"]["fill"]


def test_demonstrated_and_worse_are_full_colour_and_solid():
    for seal in ("demonstrated", "worse"):
        assert pal.SEAL_STYLES[seal]["fill_mix"] == 1.0
        assert pal.SEAL_STYLES[seal]["border_style"] == "solid"


def test_every_seal_is_visually_different_from_the_others():
    sigs = {(s["border_style"], s["border_width_px"], s["fill_mix"], s["glyph"]) for s in pal.SEAL_STYLES.values()}
    assert len(sigs) == len(pal.SEAL_STYLES)
    assert len({s["glyph"] for s in pal.SEAL_STYLES.values()}) == len(pal.SEAL_STYLES)  # the glyph alone tells them


def test_seal_styles_cover_the_seals_of_the_labels():
    ids = {labels.seal_id(f) for f in labels.field1_seals()}
    assert ids == set(pal.SEAL_STYLES)
    assert set(pal.MODIFIER_STYLES) == {"post_hoc", "provisional"}


def test_tile_style_rejects_unknown_class():
    with pytest.raises(KeyError):
        pal.tile_style("blue", "nr")
    with pytest.raises(KeyError):
        pal.tile_style("red", "unknown")


# --------------------------------------------------------------------------------- what the site writes
def test_css_variables_have_every_token_and_are_deterministic():
    css = pal.css_variables()
    assert css == pal.css_variables()
    for name, value in pal.TOKENS.items():
        assert f"--{name}: {value};" in css
    for cls, v in pal.SEMAPHORE.items():
        assert f"--sem-{cls}: {v['fill']};" in css
        assert f"--sem-{cls}-text:" in css
    for i, c in enumerate(pal.LAYER_STOPS):
        assert f"--layer-{i}: {c};" in css
    assert css.startswith(":root {")


def test_seal_css_has_one_rule_per_tile_and_dashes_for_not_demonstrated():
    css = pal.seal_css()
    assert css.count(".tile.sem-") == len(pal.CLASSES) * len(pal.SEAL_IDS)
    rule = next(r for r in css.splitlines() if r.startswith(".tile.sem-red.seal-not-demonstrated"))
    assert "dashed" in rule and pal.SEMAPHORE["red"]["fill"] in rule
    rule_nr = next(r for r in css.splitlines() if r.startswith(".tile.sem-red.seal-nr"))
    assert pal.SEMAPHORE["red"]["fill"] not in rule_nr


def test_palette_json_is_valid_and_complete():
    data = json.loads(pal.palette_json())
    assert pal.palette_json() == pal.palette_json()
    assert data["thresholds"] == {"green_below": 0.10, "red_from": 0.40, "zone_green_below": 0.05,
                                  "zone_red_from": 0.25}
    assert len(data["tiles"]) == len(pal.CLASSES) * len(pal.SEAL_IDS)
    assert data["layer_stops"] == list(pal.LAYER_STOPS)
    assert data["semaphore"]["green"]["shape"] == "circle"
