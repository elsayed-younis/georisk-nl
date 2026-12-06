"""M1: the publish_m1 gate. Nothing reaches the lake unless the run is the right mode, QA is PASS and,
for prod, --confirm-prod is given; a product is never uploaded twice.

Runs offline: temporary folders, fake SAS links and a fake common.lake.
"""
import json
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "m1_vector"))

import publish_m1  # noqa: E402


@pytest.fixture
def lake(tmp_path, monkeypatch):
    """Point publish_m1 at a temporary data folder, fake the SAS links and record lake.publish calls."""
    out, data = tmp_path / "out", tmp_path / "data"
    monkeypatch.setattr(publish_m1, "OUT", out)
    monkeypatch.setattr(publish_m1, "DATA", data)
    monkeypatch.setattr(publish_m1, "LOG", data / "work" / "run_ids.json")
    monkeypatch.setattr(publish_m1, "load_dotenv", lambda *a, **k: None)       # never read the real .env
    monkeypatch.setenv("AZURE_SAS_SILVER", "https://example.blob.core.windows.net/silver?sv=x&sig=test")
    calls = []

    def publish(container, product, files, owner, extra, run_mode):
        calls.append({"container": container, "product": product, "run_mode": run_mode})
        n = len(calls)
        return {"product": product, "run_id": f"run{n}", "prefix": f"{product}/run_id=run{n}/",
                "created_at": "2026-12-06T00:00:00+00:00"}

    fake = types.ModuleType("common.lake")
    fake.publish = publish
    fake.CONTAINERS, fake.get_container, fake.make_run_id = {}, None, None   # names common/__init__ re-exports
    monkeypatch.setitem(sys.modules, "common.lake", fake)
    # `import common.lake as lake` reads the attribute of the package: point it at the fake as well, so the test
    # can never reach the real lake, whether `common` is already imported (other tests) or not
    if "common" in sys.modules:
        monkeypatch.setattr(sys.modules["common"], "lake", fake, raising=False)
    else:
        pkg = types.ModuleType("common")
        pkg.__path__ = []
        pkg.lake = fake
        monkeypatch.setitem(sys.modules, "common", pkg)
    return types.SimpleNamespace(out=out, calls=calls)


def release(out, run_mode, status="PASS"):
    d = out / "services"
    d.mkdir(parents=True, exist_ok=True)
    (d / "services.parquet").write_bytes(b"x")
    (d / "product.json").write_text("{}", encoding="utf-8")
    (d / "qa_report.json").write_text(json.dumps({"run_mode": run_mode, "checks": {"status": status}}), encoding="utf-8")


def run(monkeypatch, mode, *args):
    monkeypatch.setitem(publish_m1.PRODUCTS, "services",
                        ("silver", "vector/services", "services", "services.parquet", mode))
    monkeypatch.setattr(sys, "argv", ["publish_m1.py", "--only", "services", *args])
    publish_m1.main()


def test_prod_upload_needs_confirm_prod(lake, monkeypatch):
    release(lake.out, "prod")
    with pytest.raises(SystemExit, match="confirm-prod"):
        run(monkeypatch, "prod", "--upload")
    assert lake.calls == []


def test_dry_run_uploads_nothing(lake, monkeypatch):
    release(lake.out, "prod")
    run(monkeypatch, "prod")
    assert lake.calls == []


def test_qa_not_pass_is_refused(lake, monkeypatch):
    release(lake.out, "prod", status="FAIL")
    with pytest.raises(SystemExit, match="not PASS"):
        run(monkeypatch, "prod", "--upload", "--confirm-prod")
    assert lake.calls == []


def test_run_mode_mismatch_is_refused(lake, monkeypatch):
    release(lake.out, "sample")              # a sample run must never go to the prod path
    with pytest.raises(SystemExit, match="run_mode"):
        run(monkeypatch, "prod", "--upload", "--confirm-prod")
    assert lake.calls == []


def test_prod_upload_goes_once(lake, monkeypatch, capsys):
    release(lake.out, "prod")
    run(monkeypatch, "prod", "--upload", "--confirm-prod")
    assert lake.calls == [{"container": "silver", "product": "vector/services", "run_mode": "prod"}]
    run(monkeypatch, "prod", "--upload", "--confirm-prod")    # second time: refused, not uploaded again
    assert len(lake.calls) == 1
    assert "ALREADY UPLOADED" in capsys.readouterr().out
