#!/usr/bin/env python3
"""Download UCI #394 "PM2.5 Data of Five Chinese Cities" into data/external/uci394/.

Source : https://archive.ics.uci.edu/dataset/394/pm2+5+data+of+five+chinese+cities
DOI    : 10.24432/C52K58 — Liang, X. et al. (2015/2016)
License: Creative Commons Attribution 4.0 International (CC BY 4.0)

The UCI zip holds one RAR archive (FiveCitiePMData.rar) with five city CSVs.
Only the Beijing file is extracted by default. Its PM columns are
PM_Dongsi, PM_Dongsihuan, PM_Nongzhanguan and "PM_US Post" (with a space).
The weather columns of that file (cbwd, Iws, Iprec, ...) are not used here.

Every stage is checked against a fixed byte size and SHA-256 that were read
from the archive on first download. A file that already matches is skipped.
The RAR is opened with 7-Zip, then WinRAR UnRAR, then bsdtar (first found).

Examples:
    python scripts/download_uci_394.py
    python scripts/download_uci_394.py --force
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "data" / "external" / "uci394"
UCI_URL = "https://archive.ics.uci.edu/static/public/394/pm2+5+data+of+five+chinese+cities.zip"
USER_AGENT = "aq-course-client/1.0"

ZIP_NAME = "pm25_five_chinese_cities.zip"
RAR_NAME = "FiveCitiePMData.rar"
BEIJING_CSV = "BeijingPM20100101_20151231.csv"

# Observed on the archive downloaded 2026-12-10 (UCI file dated 2023-05-22).
EXPECTED: dict[str, tuple[int, str]] = {
    ZIP_NAME: (3_390_122, "3d1e830a3950fe8c92bd8d034644f91b6185280fe315ee4bc8814b88ef7c303b"),
    RAR_NAME: (3_389_986, "b1228b1516e0146c562efce5e7fd9d14e42a4a50e9d29baffc0242a00f27a7a3"),
    BEIJING_CSV: (3_173_618, "12bc0dc800e02a2c11b79c29a246c3a55d8b9516145cd870b3c33b48521f2523"),
}
BEIJING_PM_COLUMNS = ("PM_Dongsi", "PM_Dongsihuan", "PM_Nongzhanguan", "PM_US Post")

EXTRACTORS = (
    (Path(r"C:\Program Files\7-Zip\7z.exe"), "7z"),
    (Path(r"C:\Program Files\WinRAR\UnRAR.exe"), "unrar"),
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def file_ok(path: Path) -> bool:
    size, digest = EXPECTED[path.name]
    return path.is_file() and path.stat().st_size == size and sha256(path) == digest


def check(path: Path) -> None:
    size, digest = EXPECTED[path.name]
    got_size = path.stat().st_size
    if got_size != size:
        raise ValueError(f"{path.name}: size {got_size} != expected {size}")
    got = sha256(path)
    if got != digest:
        raise ValueError(f"{path.name}: sha256 {got} != expected {digest}")


def download(target: Path, url: str = UCI_URL, timeout: int = 120) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    tmp = target.with_suffix(target.suffix + ".part")
    with urllib.request.urlopen(request, timeout=timeout) as resp, tmp.open("wb") as fh:  # noqa: S310
        shutil.copyfileobj(resp, fh)
    tmp.replace(target)


def unzip_rar(zip_path: Path, out_dir: Path) -> Path:
    with zipfile.ZipFile(zip_path) as archive:
        names = archive.namelist()
        if names != [RAR_NAME]:
            raise ValueError(f"unexpected zip members: {names}")
        (out_dir / RAR_NAME).write_bytes(archive.read(RAR_NAME))
    return out_dir / RAR_NAME


def _extractor() -> tuple[str, str]:
    for path, kind in EXTRACTORS:
        if path.is_file():
            return str(path), kind
    for name, kind in (("7z", "7z"), ("unrar", "unrar"), ("bsdtar", "bsdtar"), ("tar", "bsdtar")):
        found = shutil.which(name)
        if found:
            return found, kind
    raise FileNotFoundError("Need 7-Zip, UnRAR or bsdtar to open the RAR archive")


def extract_member(rar_path: Path, member: str, out_dir: Path) -> Path:
    exe, kind = _extractor()
    with tempfile.TemporaryDirectory(dir=out_dir) as tmp:
        if kind == "7z":
            cmd = [exe, "e", "-y", f"-o{tmp}", str(rar_path), member]
        elif kind == "unrar":
            cmd = [exe, "e", "-y", "-idq", str(rar_path), member, tmp + "\\"]
        else:
            cmd = [exe, "-xf", str(rar_path), "-C", tmp, member]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)
        found = Path(tmp) / member
        if not found.is_file():
            raise FileNotFoundError(f"{member} not produced by {kind}")
        target = out_dir / member
        shutil.move(str(found), target)
    return target


def beijing_header(csv_path: Path) -> list[str]:
    with csv_path.open(encoding="utf-8") as fh:
        return fh.readline().strip().split(",")


def main() -> int:
    parser = argparse.ArgumentParser(description="Download UCI #394 (Beijing PM2.5 incl. US Post)")
    parser.add_argument("--force", action="store_true", help="Re-download even if files match")
    parser.add_argument("--out-dir", type=Path, default=OUT_DIR)
    args = parser.parse_args()

    out_dir: Path = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    zip_path = out_dir / ZIP_NAME
    rar_path = out_dir / RAR_NAME
    csv_path = out_dir / BEIJING_CSV
    steps: list[dict[str, str]] = []

    if args.force or not file_ok(csv_path):
        if args.force or not file_ok(rar_path):
            if args.force or not file_ok(zip_path):
                download(zip_path)
                steps.append({"file": ZIP_NAME, "status": "downloaded"})
            check(zip_path)
            unzip_rar(zip_path, out_dir)
            steps.append({"file": RAR_NAME, "status": "unzipped"})
        check(rar_path)
        extract_member(rar_path, BEIJING_CSV, out_dir)
        steps.append({"file": BEIJING_CSV, "status": "extracted"})
    check(csv_path)

    header = beijing_header(csv_path)
    missing = [c for c in BEIJING_PM_COLUMNS if c not in header]
    if missing:
        raise ValueError(f"Beijing CSV lacks expected PM columns: {missing}")
    manifest = {
        "source_url": UCI_URL,
        "doi": "10.24432/C52K58",
        "license": "CC BY 4.0",
        "files": {name: {"bytes": size, "sha256": digest} for name, (size, digest) in EXPECTED.items()},
        "beijing_header": header,
        "pm_columns": list(BEIJING_PM_COLUMNS),
        "unused_columns": ["cbwd", "Iws", "Iprec"],
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(json.dumps({"status": "ok" if steps else "skipped", "steps": steps, "beijing_csv": str(csv_path)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
