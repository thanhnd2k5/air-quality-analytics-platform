#!/usr/bin/env python3
"""Download BMEMC 2013-2017 extension & HYSPLIT/MEIC table from Vu et al. (2019).

Source repository (published alongside Vu et al., ACP 2019, DOI: 10.5194/acp-19-11303-2019):
  https://github.com/tuanvvu/Air_Quality_Trend_Analysis

Idempotent: skips files already present with expected minimum size.
Saves to data/raw/bmemc/ (gitignored under data/raw/).
"""

from __future__ import annotations

import shutil
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "data" / "raw" / "bmemc"

BASE_URL = "https://raw.githubusercontent.com/tuanvvu/Air_Quality_Trend_Analysis/master/Data"
FILES: dict[str, int] = {
    "Beijing_air_quality_2013_2017.xlsx": 20_000_000,
    "data_PM2.5_2013_2017.csv": 6_000_000,
}


def ensure_bmemc_files(out_dir: Path = OUT_DIR, *, scratch_dir: Path | None = None) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}
    for fname, min_bytes in FILES.items():
        dest = out_dir / fname
        if dest.is_file() and dest.stat().st_size >= min_bytes:
            print(f"  skip (exists): {dest} ({dest.stat().st_size:,} bytes)")
            paths[fname] = dest
            continue
        if scratch_dir is not None and (scratch_dir / fname).is_file() and (scratch_dir / fname).stat().st_size >= min_bytes:
            shutil.copy2(scratch_dir / fname, dest)
            print(f"  copied from scratch: {dest} ({dest.stat().st_size:,} bytes)")
            paths[fname] = dest
            continue
        url = f"{BASE_URL}/{fname}"
        print(f"  downloading {url} -> {dest} ...")
        tmp = dest.with_suffix(dest.suffix + ".part")
        urllib.request.urlretrieve(url, tmp)
        if tmp.stat().st_size < min_bytes:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"Downloaded {fname} smaller than expected ({min_bytes} bytes)")
        tmp.replace(dest)
        print(f"  ok: {dest} ({dest.stat().st_size:,} bytes)")
        paths[fname] = dest
    return paths


def main() -> int:
    ensure_bmemc_files()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
