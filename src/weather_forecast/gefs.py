"""NOAA GEFSv12 reforecast on AWS: byte-range planning and point extraction.

Layout (checked 2026-12-10, anonymous HTTPS):
    https://noaa-gefs-retrospective.s3.amazonaws.com/GEFSv12/reforecast/
        <yyyy>/<yyyymmdd>00/c00/Days:1-10/<var>_<yyyymmdd>00_c00.grib2[.idx]

One 00 UTC run per day; each file holds one variable on a global 0.25° grid,
leads 3..240 h every 3 h (no lead 0). The .idx gives byte offsets per message,
so single messages can be fetched with HTTP Range, but a message is always the
whole globe.

Times: a run issued at 00 UTC is 08:00 Beijing time (UTC+8). Every point row
carries issue_time_local, valid_time_local and lead_h. ``usable_at`` keeps only
runs that would have been available at an origin t (issue + latency ≤ t).

Limitation: this is a reforecast with a model newer than what ran in
2013–2016, so its skill is likely better than a real-time replay.
"""

from __future__ import annotations

import re
import shutil
import urllib.request
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd

BUCKET_URL = "https://noaa-gefs-retrospective.s3.amazonaws.com"
PREFIX = "GEFSv12/reforecast"
MEMBER = "c00"
USER_AGENT = "aq-course-client/1.0"
LOCAL_UTC_OFFSET_H = 8
# Assumed delay between the nominal 00 UTC cycle and data being usable.
AVAILABILITY_LAG_H = 6
MAX_LEAD_H = 72
LEAD_STEP_H = 3


@dataclass(frozen=True)
class GefsVariable:
    name: str  # output column
    file_var: str  # file name prefix
    level: str  # idx level text
    grib_short: str  # idx short name


VARIABLES: tuple[GefsVariable, ...] = (
    GefsVariable("t2m_k", "tmp_2m", "2 m above ground", "TMP"),
    GefsVariable("q2m_kg_kg", "spfh_2m", "2 m above ground", "SPFH"),
    GefsVariable("u10_m_s", "ugrd_hgt", "10 m above ground", "UGRD"),
    GefsVariable("v10_m_s", "vgrd_hgt", "10 m above ground", "VGRD"),
    GefsVariable("apcp_kg_m2", "apcp_sfc", "surface", "APCP"),
    GefsVariable("psfc_pa", "pres_sfc", "surface", "PRES"),
    GefsVariable("hpbl_m", "pbl_hgt", "surface", "HPBL"),
)
VARIABLE_BY_NAME = {v.name: v for v in VARIABLES}

_LEAD_RE = re.compile(r"^(?:(\d+)-)?(\d+) hour (?:acc )?fcst$")


def run_tag(issue: date) -> str:
    return f"{issue:%Y%m%d}00"


def file_url(var: GefsVariable, issue: date, member: str = MEMBER) -> str:
    tag = run_tag(issue)
    return f"{BUCKET_URL}/{PREFIX}/{issue:%Y}/{tag}/{member}/Days:1-10/{var.file_var}_{tag}_{member}.grib2"


def parse_idx(text: str, total_size: int | None = None) -> pd.DataFrame:
    """One row per GRIB message: byte range, short name, level, lead window."""
    rows = []
    for line in text.strip().splitlines():
        parts = line.split(":")
        if len(parts) < 6:
            raise ValueError(f"unexpected idx line: {line!r}")
        match = _LEAD_RE.match(parts[5])
        if not match:
            raise ValueError(f"unexpected lead text: {parts[5]!r}")
        start_h = int(match.group(1)) if match.group(1) is not None else None
        rows.append(
            {
                "msg": int(parts[0]),
                "offset": int(parts[1]),
                "run": parts[2].removeprefix("d="),
                "short": parts[3],
                "level": parts[4],
                "lead_h": int(match.group(2)),
                "acc_start_h": start_h,
            }
        )
    idx = pd.DataFrame(rows).sort_values("offset").reset_index(drop=True)
    nxt = idx["offset"].shift(-1)
    if total_size is not None:
        nxt.iloc[-1] = total_size
    idx["end"] = nxt - 1  # inclusive; NaN for the last message if size unknown
    idx["nbytes"] = idx["end"] - idx["offset"] + 1
    return idx


def select_messages(idx: pd.DataFrame, var: GefsVariable, max_lead_h: int = MAX_LEAD_H, step_h: int = LEAD_STEP_H) -> pd.DataFrame:
    keep = (
        idx["short"].eq(var.grib_short)
        & idx["level"].eq(var.level)
        & idx["lead_h"].le(max_lead_h)
        & idx["lead_h"].mod(step_h).eq(0)
    )
    return idx[keep].reset_index(drop=True)


def merge_ranges(messages: pd.DataFrame) -> list[tuple[int, int]]:
    """Contiguous messages become one HTTP Range request."""
    ranges: list[tuple[int, int]] = []
    for start, end in zip(messages["offset"].astype(int), messages["end"]):
        if pd.isna(end):
            raise ValueError("last message has no known end: pass total_size to parse_idx")
        end = int(end)
        if ranges and start == ranges[-1][1] + 1:
            ranges[-1] = (ranges[-1][0], end)
        else:
            ranges.append((start, end))
    return ranges


def http_get(url: str, byte_range: tuple[int, int] | None = None, timeout: int = 120) -> bytes:
    headers = {"User-Agent": USER_AGENT}
    if byte_range is not None:
        headers["Range"] = f"bytes={byte_range[0]}-{byte_range[1]}"
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as resp:  # noqa: S310 — fixed https host
        return resp.read()


def list_sizes(issue: date, member: str = MEMBER) -> dict[str, int]:
    """File name → bytes for one run directory (S3 ListObjectsV2 over HTTPS)."""
    tag = run_tag(issue)
    prefix = f"{PREFIX}/{issue:%Y}/{tag}/{member}/Days:1-10/"
    xml = http_get(f"{BUCKET_URL}/?list-type=2&prefix={urllib.request.quote(prefix)}").decode("utf-8")
    keys = re.findall(r"<Key>([^<]+)</Key>", xml)
    sizes = re.findall(r"<Size>(\d+)</Size>", xml)
    return {k.rsplit("/", 1)[-1]: int(s) for k, s in zip(keys, sizes)}


def run_plan(issue: date, variables: Iterable[GefsVariable] = VARIABLES, max_lead_h: int = MAX_LEAD_H, step_h: int = LEAD_STEP_H) -> pd.DataFrame:
    """Per variable: URL, ranges and bytes needed for one run."""
    sizes = list_sizes(issue)
    rows = []
    for var in variables:
        url = file_url(var, issue)
        fname = url.rsplit("/", 1)[-1]
        idx = parse_idx(http_get(url + ".idx").decode("utf-8"), total_size=sizes.get(fname))
        msgs = select_messages(idx, var, max_lead_h, step_h)
        rows.append(
            {
                "variable": var.name,
                "url": url,
                "file_bytes": sizes.get(fname),
                "n_messages": len(msgs),
                "bytes": int(msgs["nbytes"].sum()),
                "ranges": merge_ranges(msgs),
            }
        )
    return pd.DataFrame(rows)


def n_runs(first_origin: str, last_origin: str, max_lead_h: int = MAX_LEAD_H) -> int:
    """Daily runs needed so every origin in the window has runs up to max_lead_h old."""
    lo = (pd.Timestamp(first_origin) - pd.Timedelta(hours=max_lead_h)).normalize()
    hi = pd.Timestamp(last_origin).normalize()
    return int((hi - lo).days) + 1


def download_ranges(url: str, ranges: list[tuple[int, int]], dest: Path) -> int:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    total = 0
    with tmp.open("wb") as fh:
        for byte_range in ranges:
            data = http_get(url, byte_range)
            if len(data) != byte_range[1] - byte_range[0] + 1:
                raise IOError(f"short read for {url} {byte_range}: {len(data)} bytes")
            fh.write(data)
            total += len(data)
    shutil.move(str(tmp), dest)
    return total


def nearest_grid(lat: float, lon: float, step: float = 0.25) -> tuple[float, float]:
    return round(lat / step) * step, (round(lon / step) * step) % 360.0


def extract_points(grib_path: Path, var: GefsVariable, stations: pd.DataFrame) -> pd.DataFrame:
    """Nearest 0.25° grid value for each station and lead. Needs xarray + cfgrib."""
    import xarray as xr  # local import: optional dependency

    ds = xr.open_dataset(grib_path, engine="cfgrib", backend_kwargs={"indexpath": ""})
    data_var = next(iter(ds.data_vars))
    field = ds[data_var]
    issue_utc = pd.Timestamp(ds["time"].values)
    steps = pd.to_timedelta(np.atleast_1d(ds["step"].values))
    frames = []
    for st in stations.itertuples(index=False):
        glat, glon = nearest_grid(float(st.latitude), float(st.longitude))
        values = np.atleast_1d(field.sel(latitude=glat, longitude=glon).values).astype(float)
        frames.append(
            pd.DataFrame(
                {
                    "station_name": st.station_name,
                    "variable": var.name,
                    "issue_time_utc": issue_utc,
                    "lead_h": (steps / pd.Timedelta(hours=1)).astype(int),
                    "value": values,
                    "grid_lat": glat,
                    "grid_lon": glon,
                }
            )
        )
    ds.close()
    return add_local_times(pd.concat(frames, ignore_index=True))


def add_local_times(points: pd.DataFrame, availability_lag_h: int = AVAILABILITY_LAG_H) -> pd.DataFrame:
    out = points.copy()
    issue = pd.to_datetime(out["issue_time_utc"])
    out["issue_time_local"] = issue + pd.Timedelta(hours=LOCAL_UTC_OFFSET_H)
    out["valid_time_local"] = out["issue_time_local"] + pd.to_timedelta(out["lead_h"], unit="h")
    out["available_time_local"] = out["issue_time_local"] + pd.Timedelta(hours=availability_lag_h)
    return out


def usable_at(points: pd.DataFrame, origin_local, *, latest_only: bool = True) -> pd.DataFrame:
    """Rows a forecast made at ``origin_local`` may read: available ≤ origin, valid > origin."""
    origin = pd.Timestamp(origin_local)
    keep = points[(pd.to_datetime(points["available_time_local"]) <= origin) & (pd.to_datetime(points["valid_time_local"]) > origin)]
    if latest_only and not keep.empty:
        keep = keep[keep["issue_time_local"].eq(keep["issue_time_local"].max())]
    return keep.reset_index(drop=True)
