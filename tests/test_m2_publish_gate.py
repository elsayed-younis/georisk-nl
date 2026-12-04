import sys
from argparse import Namespace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m2_raster"))
from publish_m2 import check_upload_gate  # noqa: E402


def args(**kw):
    base = dict(upload=False, only=None, prod=False, src_root=None, confirm_prod=False)
    base.update(kw)
    return Namespace(**base)


PROD_OK = dict(upload=True, prod=True, src_root="x", confirm_prod=True, only="ndsm")


@pytest.mark.parametrize("kw, mode", [
    ({}, "sample"),
    ({"upload": True}, "sample"),
    ({"prod": True, "src_root": "x"}, "sample"),
    (PROD_OK, "prod"),
])
def test_allowed(kw, mode):
    check_upload_gate(args(**kw), mode)


@pytest.mark.parametrize("kw, mode", [
    ({"upload": True}, "prod"),
    ({"prod": True}, "prod"),
    ({"src_root": "x"}, "sample"),
    ({"confirm_prod": True}, "prod"),
    ({**PROD_OK, "confirm_prod": False}, "prod"),
    (PROD_OK, "sample"),
    ({**PROD_OK, "only": None}, "prod"),
    ({**PROD_OK, "only": "lst_c"}, "prod"),
    ({**PROD_OK, "only": "imperviousness"}, "prod"),
])
def test_refused(kw, mode):
    with pytest.raises(SystemExit):
        check_upload_gate(args(**kw), mode)
