"""Tests for registry loading and validation."""

import re

import pytest
import yaml
from pydantic import ValidationError

from lix_core.config import (
    DatasetSpec,
    IndicatorCatalogue,
    catalogue_problems,
    coverage_problems,
    indicator_coverage,
    load_indicators,
    load_registry,
)
from lix_core.paths import get_project_root

BASE = dict(
    title="T",
    theme="geography",
    format="csv",
    description="d",
    licence="OGL-3.0",
    attribution="a",
    cadence="static",
)


def test_real_registry_is_valid():
    registry = load_registry()
    assert "nspl" in registry
    # YAML anchors live under x- keys and are not datasets
    assert not any(slug.startswith("x-") for slug in registry)


def test_every_dataset_has_open_licence_and_attribution():
    # Copernicus-DEM: GLO-30's licence allows any use, commercial included, and
    # redistribution, on condition of its notice and disclaimer (v0.7.0, #128)
    open_licences = ("OGL", "ODbL", "CC-BY", "CC0", "CDLA", "Apache", "OPL", "Copernicus-DEM")
    for slug, spec in load_registry().items():
        assert spec.licence.startswith(open_licences), f"{slug}: {spec.licence}"
        assert spec.attribution.strip(), slug


def test_access_types_are_discriminated():
    spec = DatasetSpec(**BASE, access={"type": "http", "url": "https://x"})
    assert spec.access.url == "https://x"
    with pytest.raises(ValidationError):
        DatasetSpec(**BASE, access={"type": "ftp", "url": "x"})


def test_unknown_fields_rejected():
    # A typo such as "extracts" must fail loudly rather than be ignored
    with pytest.raises(ValidationError):
        DatasetSpec(**BASE, access={"type": "http", "url": "u"}, extracts=["*.csv"])


def test_arcgis_defaults():
    spec = DatasetSpec(**BASE, access={"type": "arcgis_item", "pin": "abc"})
    assert spec.access.mode == "data"
    assert spec.access.out_sr == 27700


def test_coverage_defaults_to_england_and_rejects_unknown_nations():
    spec = DatasetSpec(**BASE, access={"type": "http", "url": "https://x"})
    assert spec.coverage == ["E"]
    with pytest.raises(ValidationError):
        DatasetSpec(**BASE, access={"type": "http", "url": "u"}, coverage=["E", "X"])


def test_every_real_dataset_declares_coverage_explicitly():
    import yaml

    from lix_core.paths import get_project_root

    raw = yaml.safe_load((get_project_root() / "config" / "datasets.yaml").read_text())
    missing = [s for s, e in raw.items() if not s.startswith("x-") and "coverage" not in e]
    assert not missing, missing


def _catalogue(*indicators: dict) -> IndicatorCatalogue:
    base = dict(
        theme="safety", label="l", description="d", unit="score", direction="lower_better",
        sources=["a"], builder="m:f",
    )  # fmt: skip
    return IndicatorCatalogue(
        themes={"safety": {"label": "Safety", "description": "d"}},
        indicators=[{**base, **i} for i in indicators],
    )


def _registry(**coverage: list[str]) -> dict[str, DatasetSpec]:
    return {
        slug: DatasetSpec(**BASE, access={"type": "http", "url": "https://x"}, coverage=cov)
        for slug, cov in coverage.items()
    }


def test_indicator_coverage_is_the_intersection_of_its_sources():
    registry = _registry(a=["E", "W", "S"], b=["W", "E"])
    cat = _catalogue({"id": "x", "sources": ["a", "b"]}, {"id": "y", "coverage": ["W"]})
    assert indicator_coverage(cat.by_id()["x"], registry) == ["E", "W"]
    assert indicator_coverage(cat.by_id()["y"], registry) == ["W"]


def test_catalogue_rejects_coverage_beyond_sources_and_double_scoring_per_nation():
    registry = _registry(a=["E", "W"], b=["N"])
    cat = _catalogue({"id": "x", "coverage": ["E", "S"]})
    assert catalogue_problems(cat, registry) == ["x: coverage ['S'] beyond its sources' ['E', 'W']"]
    # Two scored indicators may share an overlap group when their nations differ
    cat = _catalogue(
        {"id": "x", "overlap_group": "g"}, {"id": "z", "overlap_group": "g", "sources": ["b"]}
    )
    assert catalogue_problems(cat, registry) == []
    cat = _catalogue({"id": "x", "overlap_group": "g"}, {"id": "z", "overlap_group": "g"})
    assert catalogue_problems(cat, registry) == [
        "overlap group g scores ['x', 'z'] in E",
        "overlap group g scores ['x', 'z'] in W",
    ]


def test_coverage_problems_report_thin_themes_per_nation():
    registry = _registry(a=["E", "W"], b=["E"])
    cat = _catalogue({"id": "x", "weight": 1.0}, {"id": "y", "weight": 3.0, "sources": ["b"]})
    assert coverage_problems(cat, registry, ("E",)) == []
    (problem,) = coverage_problems(cat, registry, ("E", "W"))
    assert problem.startswith("safety keeps 25% of its weight in Wales")
    assert "['y']" in problem


def test_real_catalogue_covers_every_theme_in_england():
    assert coverage_problems(load_indicators(), load_registry(), ("E",)) == []
    nation_benchmarked = {i.id for i in load_indicators().indicators if i.benchmark == "nation"}
    assert {"crime_violence", "house_price", "income_deprivation"} <= nation_benchmarked
    assert "no2" not in nation_benchmarked


def test_explicit_coverage_may_exceed_a_helper_source():
    registry = _registry(a=["E", "W"], b=["E"])
    cat = _catalogue({"id": "x", "coverage": ["E", "W"], "sources": ["a", "b"]})
    assert catalogue_problems(cat, registry) == []
    assert indicator_coverage(cat.by_id()["x"], registry) == ["E", "W"]


def test_label_catalogues_load_and_the_welsh_draft_is_complete():
    from lix_core.config import catalogue_gaps, load_label_catalogues, load_weights

    catalogues = load_label_catalogues()
    assert "cy" in catalogues and catalogues["cy"]["_meta"]["status"] in ("draft", "reviewed")
    gaps = catalogue_gaps(load_indicators(), load_weights(), catalogues["cy"])
    assert gaps == [], gaps[:5]
    assert catalogue_gaps(load_indicators(), load_weights(), {}) != []


def _texts(field: str, *ids: str) -> list[tuple[str, str, str]]:
    """(language, indicator, text) of a field in English and in every translation."""
    from lix_core.config import load_label_catalogues

    english = load_indicators().by_id()
    out = [("en", i, getattr(english[i], field) or "") for i in ids]
    for lang, labels in load_label_catalogues().items():
        out += [(lang, i, labels["indicators"][i].get(field) or "") for i in ids]
    return out


def test_the_gp_distance_says_where_irelands_practices_come_from():
    """Portlaoise reads 12 km from a GP because OpenStreetMap has none mapped there."""
    for field in ("description", "caveats"):
        for lang, _, text in _texts(field, "gp_distance"):
            assert "OpenStreetMap" in text, (lang, field)
    # ...and why some areas have none
    pharmacy = {"en": "pharmacy", "cy": "fferyllfa", "gd": "cungadair", "ga": "chógaslann"}
    for lang, _, text in _texts("caveats", "gp_distance"):
        assert pharmacy[lang] in text and "3km" in text, lang


def test_a_preset_said_to_weigh_all_themes_alike_names_the_one_it_does_not():
    """ "Every theme counts equally." stood beside eight sliders at 1 and Climate at a half,
    and the assistant read it too (#381)."""
    from lix_core.config import load_label_catalogues, load_weights

    balanced = load_weights().presets["balanced"]
    apart = [t for t, w in balanced.themes.items() if w != balanced.themes["safety"]]
    assert apart == ["climate"]
    assert "equally" in balanced.description and "climate" in balanced.description
    # Stems: Gaelic softens the first letter (Gnàth-shìde, a' ghnàth-shìde)
    stems = {"cy": "hinsawdd", "gd": "nàth-shìde", "ga": "aeráid"}
    for lang, labels in load_label_catalogues().items():
        assert stems[lang] in labels["presets"]["balanced"]["description"], lang


def test_the_hospital_distances_say_who_is_not_seen_there():
    """Barry's unit sees only people who ring 111 first, and ambulances pass Navan (#491). An
    assistant reads the first 300 characters of a caveat, which cut off the 50km cap."""
    ring = {"en": "ring or book", "cy": "ffonio", "gd": "dh'fhònas", "ga": "ghlaonn"}
    for lang, _, text in _texts("description", "hospital_distance"):
        assert ring[lang] in text, lang
    for lang, _, text in _texts("caveats", "hospital_ae_distance"):
        assert ("Uaimh" if lang == "ga" else "Navan") in text, lang
    for lang, i, text in _texts("caveats", "hospital_ae_distance", "hospital_distance"):
        assert len(text) <= 300 and "50km" in text, (lang, i)


def test_no_text_a_reader_sees_holds_a_flags_code():
    """The caveat of secondary schools said "flagged broadcast_lad" on its card (#298)."""
    from lix_core.quality import QUALITY_LEVELS

    ids = [i.id for i in load_indicators().indicators]
    codes = [c for c in QUALITY_LEVELS if "_" in c]
    texts = [t for field in ("label", "description", "caveats") for t in _texts(field, *ids)]
    assert [(lang, i) for lang, i, text in texts if any(c in text for c in codes)] == []


# Ireland's name in each language, and not Northern Ireland's
IRELAND = {
    "en": r"(?<!Northern )(Ireland|Irish)",
    "cy": r"(?<!ogledd )Iwerddon",
    "gd": r"(Èirinn|Èireann)(?! a Tuath)",
    "ga": r"(?<!aisceart )(?<!aiscirt )(Éirinn|Éireann|Éire)",
}


def test_a_translation_speaks_of_ireland_where_the_english_does():
    """The Irish card said "NHS dentist", and three translations gave an Irish area's crime
    as a 36-month average, which is the UK's (#416)."""
    ids = [i.id for i in load_indicators().indicators if "I" in (i.coverage or [])]
    named = {
        (lang, i) for lang, i, text in _texts("description", *ids) if re.search(IRELAND[lang], text)
    }
    missing = {(lang, i) for en, i in named if en == "en" for lang in IRELAND} - named
    assert missing == set()


def test_no_irish_card_is_headed_nhs():
    ids = [i.id for i in load_indicators().indicators if "I" in (i.coverage or [])]
    assert [x for x in _texts("label", *ids) if re.search(r"\b(NHS|GIG)\b", x[2])] == []


def test_irelands_crime_is_not_called_under_reservation():
    """The CSO lifted the label in 2023, for the years we show."""
    crime = load_registry()["cso_cja11"]
    catalogue = [i.description + (i.caveats or "") for i in load_indicators().indicators]
    for text in (crime.description, crime.attribution, *catalogue):
        assert "under reservation" not in text


def test_every_unit_has_a_code():
    from lix_core.config import UNIT_CODES

    codes = {i.unit_code for i in load_indicators().indicators}
    assert codes <= set(UNIT_CODES.values())
    assert len(set(UNIT_CODES.values())) == len(UNIT_CODES)


def test_substitutes_count_towards_their_targets_at_the_gate():
    registry = _registry(a=["E", "W"], b=["S"])
    cat = _catalogue(
        {"id": "x", "weight": 1.0},
        {"id": "y", "weight": 3.0},
        {"id": "z", "weight": 2.0, "sources": ["b"], "substitute_for": ["y"]},
    )
    assert catalogue_problems(cat, registry) == []
    # S has z (2, capped at y's 3) of the canonical 4 → 50 %, enough; x stays uncovered
    assert coverage_problems(cat, registry, ("E", "S")) == []
    cat = _catalogue(
        {"id": "x", "weight": 1.0},
        {"id": "y", "weight": 3.0},
        {"id": "z", "weight": 1.5, "sources": ["b"], "substitute_for": "y"},
    )
    (problem,) = coverage_problems(cat, registry, ("S",))
    assert problem.startswith("safety keeps 38% of its weight in Scotland")
    assert "['x']" in problem and "'y'" not in problem
    # A declared gap passes
    assert coverage_problems(cat, registry, ("S",), {"S": ["safety"]}) == []


def test_substitute_validation():
    registry = _registry(a=["E", "W"], b=["S"])
    cat = _catalogue({"id": "x"}, {"id": "z", "sources": ["b"], "substitute_for": ["nope"]})
    assert catalogue_problems(cat, registry) == ["z: substitute_for unknown indicator 'nope'"]
    # Both must be scored in the same theme
    cat = _catalogue(
        {"id": "x", "role": "context"}, {"id": "z", "sources": ["b"], "substitute_for": ["x"]}
    )
    assert catalogue_problems(cat, registry) == [
        "z: substitute_for x needs both scored in one theme"
    ]
    # And never cover the same nation
    cat = _catalogue({"id": "x"}, {"id": "z", "substitute_for": ["x"]})
    assert catalogue_problems(cat, registry) == ["z: substitutes for x but both cover ['E', 'W']"]


def test_level_words_are_catalogue_gaps_when_nations_are_given():
    from lix_core.config import catalogue_gaps, load_nations, load_weights

    labels = {"levels": {"E": {"low": {"one": "a", "other": "b"}}}}
    gaps = catalogue_gaps(load_indicators(), load_weights(), labels, load_nations().nations)
    assert "levels.E.low" not in gaps
    assert "levels.E.mid" in gaps and "levels.W.low" in gaps


def test_catalogue_gaps_flag_an_entry_split_by_an_unquoted_comma():
    from lix_core.config import catalogue_gaps, load_indicators, load_weights

    catalogue, weights = load_indicators(), load_weights()
    labels = yaml.safe_load(
        (get_project_root() / "config" / "i18n" / "cy.yaml").read_text(encoding="utf-8")
    )
    assert not [g for g in catalogue_gaps(catalogue, weights, labels) if "unexpected" in g]
    broken = yaml.safe_load(
        "presets:\n  family: {label: Teulu, description: Ysgolion da, diogelwch.}\n"
    )
    labels["presets"]["family"] = broken["presets"]["family"]
    gaps = catalogue_gaps(catalogue, weights, labels)
    assert any(g.startswith("presets.family: unexpected fields") for g in gaps)


def test_a_unit_this_code_does_not_know_still_has_a_code():
    """A newer pack's unit must not break an older reader's catalogue: v0.7.2 raised
    KeyError on "£ a month" and its indicator list answered 500."""
    from lix_core.config import IndicatorSpec, catalogue_problems, load_indicators, load_registry

    spec = load_indicators().by_id()["house_price"].model_copy(update={"unit": "€ a week (net)"})
    assert IndicatorSpec.model_validate(spec.model_dump(exclude={"unit_code"})).unit_code == (
        "a_week_net"
    )
    # The configuration still has to give every unit a code of its own
    catalogue = load_indicators()
    catalogue.indicators[0] = catalogue.indicators[0].model_copy(update={"unit": "furlongs"})
    assert any("furlongs" in p for p in catalogue_problems(catalogue, load_registry()))
