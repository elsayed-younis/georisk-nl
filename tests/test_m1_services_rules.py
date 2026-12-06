"""M1: the hospital rules of config/services.yaml (PR #22, M0 decisions of 3 and 5 Dec) and the duplicate removal.

Runs offline: synthetic OSM features, the real config file, osm_utils.apply_exclusions / to_points / dedupe.
"""
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
import yaml
from shapely.geometry import Point, box

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "m1_vector"))

import osm_utils  # noqa: E402


def hospital_rules():
    cfg = yaml.safe_load((ROOT / "config" / "services.yaml").read_text(encoding="utf-8"))
    return cfg["services"]["hospital"]["exclude"], cfg["dedupe"]["same_name_distance_m"]


def features(rows):
    idx = pd.MultiIndex.from_tuples([(r.pop("element"), r.pop("id")) for r in rows], names=["element", "id"])
    geoms = [r.pop("geometry") for r in rows]
    return gpd.GeoDataFrame(pd.DataFrame(rows, index=idx), geometry=geoms, crs=28992)


def test_config_holds_the_m0_hospital_rules():
    rules, _ = hospital_rules()
    names = [n.lower() for n in rules["name_contains"]]
    assert "calamiteitenhospitaal" in names and "stadskliniek" in names and "ggz" in names
    assert {"forensic_psychiatry", "mental"} <= set(rules["speciality"])
    # bare `no` would be read as False by YAML: the value must stay the string "no"
    assert rules["tags"]["emergency"] == ["no"]


def test_exclusions_drop_non_emergency_hospitals_and_keep_wkz():
    rules, _ = hospital_rules()
    g = features([
        dict(element="way", id=1, name="Universitair Medisch Centrum Utrecht", emergency="yes", geometry=box(0, 0, 100, 100)),
        dict(element="node", id=2, name="Wilhelmina Kinderziekenhuis (WKZ)", geometry=Point(500, 500)),
        dict(element="node", id=3, name="Stadskliniek Utrecht", geometry=Point(1000, 0)),
        dict(element="node", id=4, name="Calamiteitenhospitaal", geometry=Point(2000, 0)),
        dict(element="node", id=5, name="GGZ Delfland", geometry=Point(3000, 0)),
        dict(element="node", id=6, name="Prinses Maxima Centrum", emergency="no", geometry=Point(4000, 0)),
        dict(element="node", id=7, name="Van der Hoeven Kliniek",
             **{"healthcare:speciality": "forensic_psychiatry;hospital"}, geometry=Point(5000, 0)),
    ])
    kept, counts = osm_utils.apply_exclusions(g, rules)
    assert sorted(kept["name"]) == ["Universitair Medisch Centrum Utrecht", "Wilhelmina Kinderziekenhuis (WKZ)"]
    assert counts["excluded_by_speciality"] == 1
    assert counts["excluded_by_emergency"] == 1
    assert counts["excluded_by_name"] == 3          # Stadskliniek, Calamiteitenhospitaal, GGZ


def test_dedupe_point_inside_polygon_and_same_name_close():
    _, dist = hospital_rules()
    g = features([
        dict(element="way", id=1, name="Tergooi MC", geometry=box(0, 0, 200, 200)),
        dict(element="node", id=2, name="Tergooi MC", geometry=Point(100, 100)),        # inside its own outline
        dict(element="node", id=3, name="School A", geometry=Point(5000, 0)),
        dict(element="node", id=4, name="School A", geometry=Point(5000 + dist / 2, 0)),  # same name, close
        dict(element="node", id=5, name="School A", geometry=Point(9000, 0)),           # same name, far: kept
    ])
    ids = osm_utils.osm_ids(g)
    points, outlines, dropped = osm_utils.to_points(g, "hospital", ids)
    assert dropped == 0
    deduped, stats = osm_utils.dedupe(points, outlines, dist)
    assert stats == {"dup_point_inside_polygon": 1, "dup_same_name_close": 1}
    assert sorted(deduped["osm_key"]) == ["node/3", "node/5", "way/1"]
