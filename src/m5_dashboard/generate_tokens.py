import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
THRESHOLDS_PATH = ROOT / "config" / "thresholds.yaml"
OUT_DIR = Path(__file__).resolve().parent


def generate() -> None:
    cfg = yaml.safe_load(THRESHOLDS_PATH.read_text(encoding="utf-8"))
    risk_colors = cfg["colors"]

    tokens = {
        "version": cfg.get("version", "v1"),
        "risk_classes": cfg["classes"],
        "risk_colors": risk_colors,
        "thresholds": {
            "livability_min": cfg["livability_min"],
            "min_weighted_completeness": cfg["min_weighted_completeness"],
        },
        "domain_colors": {
            "heat": "#e6550d",
            "flood": "#3182bd",
            "air": "#756bb1",
            "access": "#31a354",
            "green": "#006d2c",
            "context": "#636363",
        },
        "labels": {
            "flood_domain": "pluvial screening proxy (not hydrodynamic)",
            "unknown_class": "unknown / no data",
        },
        "typography": {
            "font_family": "Segoe UI, Inter, system-ui, sans-serif",
            "mono_family": "Consolas, monospace",
        },
        "ui": {
            "bg": "#0f172a",
            "surface": "#1e293b",
            "border": "#334155",
            "text": "#f8fafc",
            "muted": "#94a3b8",
        },
        "pages": ["Map / Overview", "Vector", "Raster"],
    }

    (OUT_DIR / "tokens.json").write_text(
        json.dumps(tokens, indent=2), encoding="utf-8"
    )

    pbi_theme = {
        "name": "GeoRisk-NL M5",
        "dataColors": [
            risk_colors["low"],
            risk_colors["moderate"],
            risk_colors["elevated"],
            risk_colors["high"],
            risk_colors["unknown"],
            tokens["domain_colors"]["flood"],
            tokens["domain_colors"]["heat"],
            tokens["domain_colors"]["air"],
            tokens["domain_colors"]["access"],
            tokens["domain_colors"]["green"],
        ],
        "good": risk_colors["low"],
        "neutral": risk_colors["moderate"],
        "bad": risk_colors["high"],
        "maximum": risk_colors["low"],
        "center": risk_colors["moderate"],
        "minimum": risk_colors["high"],
        "null": risk_colors["unknown"],
        "textClasses": {
            "title": {"fontFace": "Segoe UI", "fontSize": 14, "color": "#1E293B"},
            "header": {"fontFace": "Segoe UI", "fontSize": 12, "color": "#1E293B"},
            "label": {"fontFace": "Segoe UI", "fontSize": 10, "color": "#334155"},
            "callout": {"fontFace": "Segoe UI", "fontSize": 24, "color": "#0F172A"},
        },
    }

    (OUT_DIR / "georisk.theme.json").write_text(
        json.dumps(pbi_theme, indent=2), encoding="utf-8"
    )
    print("Generated src/m5_dashboard/tokens.json and src/m5_dashboard/georisk.theme.json")


if __name__ == "__main__":
    generate()