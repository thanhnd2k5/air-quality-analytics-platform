"""Khuyến nghị (scripts/build_recommendations.py): schema, 3-5 items per page, and every
number in an action or reason read from the item's own source file."""

from __future__ import annotations

import csv
import importlib.util
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "build_recommendations.py"
PAGES = {"chinh-sach", "nguoi-gac", "may-do-hong", "doi-trang-thai", "bao-truoc"}
FIELDS = {"audience", "action", "reason", "source", "strength"}


def _load():
    spec = importlib.util.spec_from_file_location("build_recommendations", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


br = _load()


@pytest.fixture(scope="module")
def data():
    try:
        return br.build()
    except FileNotFoundError as exc:  # artifacts not generated in this checkout
        pytest.skip(str(exc))


# Names that contain digits but are not numbers, and the fixed "95%" of every interval.
NOT_NUMBERS = re.compile(r"KTC 95%|PM2\.5|PM10|\bF1\b|\bH\d+\b|[OS]O?₂|O₃")
# Vietnamese numbers: "1.818", "0,46", "103,0", "20".
VN_NUMBER = re.compile(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:,\d+)?")
SOURCE_NUMBER = re.compile(r"\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


def text_numbers(text: str) -> list[tuple[str, int]]:
    """Each number as (plain decimal string without sign, decimals shown)."""
    out = []
    for tok in VN_NUMBER.findall(NOT_NUMBERS.sub(" ", text)):
        plain = tok.replace(".", "").replace(",", ".")
        decimals = len(plain.split(".")[1]) if "." in plain else 0
        out.append((plain, decimals))
    return out


def source_values(path: Path) -> list[float]:
    raw = path.read_text(encoding="utf-8")
    vals = [float(x) for x in SOURCE_NUMBER.findall(raw)]
    if path.suffix == ".csv":
        with path.open(encoding="utf-8", newline="") as fh:
            vals.append(float(sum(1 for _ in csv.DictReader(fh))))  # row count
    return vals


def derivable(plain: str, decimals: int, values: list[float]) -> bool:
    """Shown as-is or as a percentage (×100), rounded to the decimals the text shows."""
    for v in values:
        for x in (abs(v), abs(100 * v)):
            if f"{x:.{decimals}f}" == plain:
                return True
    return False


def test_vietnamese_formatting():
    assert br.vn(1818, 0) == "1.818"
    assert br.vn(0.4583, 2) == "0,46"
    assert br.vn(-7.397) == "−7,4"
    assert br.vn(0.017, 3, True) == "+0,017"
    assert br.vn(-0.0004, 2, True) == "+0,00"  # no "−0,00"
    assert br.pct(0.5137, 0) == "51%"
    assert br.ci(-0.0609, 0.00107, 1, 100) == "KTC 95%: −6,1 … +0,1"


def test_text_numbers_parser():
    assert text_numbers("201 trong 1.818 giờ") == [("201", 0), ("1818", 0)]
    assert text_numbers("PM2.5 giảm 32,1% (KTC 95%: −8,0 … −6,9)") == [("32.1", 1), ("8.0", 1), ("6.9", 1)]
    assert text_numbers("macro-F1 +0,058") == [("0.058", 3)]


def test_schema(data):
    assert set(data["pages"]) == PAGES
    assert set(data["strengths"]) == set(br.STRENGTHS)
    for key, page in data["pages"].items():
        assert page["title"], key
        assert 3 <= len(page["items"]) <= 5, key
        for it in page["items"]:
            assert set(it) == FIELDS, (key, it)
            for field in FIELDS:
                assert isinstance(it[field], str) and it[field].strip(), (key, field)
                assert "\n" not in it[field], (key, field)
            assert it["strength"] in br.STRENGTHS
            assert it["source"].startswith("artifacts/")
            assert (ROOT / it["source"]).is_file(), it["source"]
            assert "." not in it["action"].rstrip()[-1:], "action is an imperative line, no full stop"


def test_vietnamese_decimal_commas(data):
    for page in data["pages"].values():
        for it in page["items"]:
            text = NOT_NUMBERS.sub(" ", it["action"] + " " + it["reason"])
            assert not re.search(r"\d\.\d{1,2}(?!\d)", text), it["reason"]  # "0.46" is English


def test_every_number_comes_from_its_source(data):
    for key, page in data["pages"].items():
        for it in page["items"]:
            values = source_values(ROOT / it["source"])
            for field in ("action", "reason"):
                for plain, decimals in text_numbers(it[field]):
                    assert derivable(plain, decimals, values), f"{key}: {plain} in {field!r} not in {it['source']}"


def test_weak_evidence_is_marked(data):
    """A reason that says the evidence is not enough must not claim certainty."""
    for page in data["pages"].values():
        for it in page["items"]:
            if "chưa đủ bằng chứng" in it["reason"] or "giới hạn trên" in it["reason"]:
                assert it["strength"] == br.HINT, it["reason"]


def test_results_the_user_asked_for(data):
    guard = " ".join(i["action"] for i in data["pages"]["nguoi-gac"]["items"])
    assert "Đừng bật bộ dò đa chất" in guard
    day = data["pages"]["bao-truoc"]["items"]
    staleness = [i for i in day if "trạm gác còn mới" in i["action"]]
    assert len(staleness) == 1 and staleness[0]["strength"] == br.HINT


def test_written_file_matches_build(data):
    out = br.OUT
    if not out.is_file():
        pytest.skip("artifacts/recommendations/recommendations.json not built")
    on_disk = json.loads(out.read_text(encoding="utf-8"))
    assert on_disk["pages"] == data["pages"], "rerun scripts/build_recommendations.py"
