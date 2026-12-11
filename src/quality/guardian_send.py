"""Optional sender for guardian notifications: e-mail (SMTP) and Telegram.

OFF by default. Nothing is sent unless ``scripts/run_guardian.py --send`` is
given; ``--dry-run`` prints the messages instead. Credentials come from
environment variables only (never from files in the repo):

    GUARDIAN_SMTP_HOST, GUARDIAN_SMTP_PORT (default 587; 465 = SSL),
    GUARDIAN_SMTP_USER, GUARDIAN_SMTP_PASSWORD, GUARDIAN_MAIL_TO
        (comma-separated), optional GUARDIAN_MAIL_FROM (default the user)
    GUARDIAN_TELEGRAM_TOKEN, GUARDIAN_TELEGRAM_CHAT_ID

A channel is used only when all of its required variables are set. Message
building and env parsing are pure functions; transports are injected, so unit
tests use a fake transport and never touch the network.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from email.message import EmailMessage
from typing import Callable, Mapping

import pandas as pd

from src.quality.severity import LEVEL_RANK

SMTP_VARS = ("GUARDIAN_SMTP_HOST", "GUARDIAN_SMTP_USER", "GUARDIAN_SMTP_PASSWORD", "GUARDIAN_MAIL_TO")
TELEGRAM_VARS = ("GUARDIAN_TELEGRAM_TOKEN", "GUARDIAN_TELEGRAM_CHAT_ID")
SIM_LABEL = "Mô phỏng: lỗi được tiêm có chủ đích"


@dataclass(frozen=True)
class SmtpConfig:
    host: str
    port: int
    user: str
    password: str = field(repr=False)
    mail_to: tuple[str, ...]
    mail_from: str


@dataclass(frozen=True)
class TelegramConfig:
    token: str = field(repr=False)
    chat_id: str


@dataclass(frozen=True)
class SendConfig:
    smtp: SmtpConfig | None
    telegram: TelegramConfig | None
    missing: dict[str, list[str]]

    @property
    def channels(self) -> list[str]:
        return [name for name, cfg in (("email", self.smtp), ("telegram", self.telegram)) if cfg is not None]


def parse_env(env: Mapping[str, str]) -> SendConfig:
    """Channels configured in ``env``; a channel with any required variable empty is off."""
    get = lambda k: (env.get(k) or "").strip()  # noqa: E731
    missing = {
        "email": [k for k in SMTP_VARS if not get(k)],
        "telegram": [k for k in TELEGRAM_VARS if not get(k)],
    }
    smtp = None
    if not missing["email"]:
        port_raw = get("GUARDIAN_SMTP_PORT") or "587"
        try:
            port = int(port_raw)
        except ValueError as exc:
            raise ValueError(f"GUARDIAN_SMTP_PORT must be an integer, got {port_raw!r}") from exc
        to = tuple(a.strip() for a in get("GUARDIAN_MAIL_TO").split(",") if a.strip())
        smtp = SmtpConfig(host=get("GUARDIAN_SMTP_HOST"), port=port, user=get("GUARDIAN_SMTP_USER"),
                          password=get("GUARDIAN_SMTP_PASSWORD"), mail_to=to,
                          mail_from=get("GUARDIAN_MAIL_FROM") or get("GUARDIAN_SMTP_USER"))
    telegram = None
    if not missing["telegram"]:
        telegram = TelegramConfig(token=get("GUARDIAN_TELEGRAM_TOKEN"), chat_id=get("GUARDIAN_TELEGRAM_CHAT_ID"))
    return SendConfig(smtp=smtp, telegram=telegram, missing=missing)


def select(notes: pd.DataFrame, *, min_severity: str, start: str | None = None, end: str | None = None,
           limit: int | None = None) -> pd.DataFrame:
    """Notifications at or above ``min_severity`` issued in [start, end] (inclusive), oldest first."""
    if min_severity not in LEVEL_RANK:
        raise ValueError(f"unknown level {min_severity!r}")
    sel = notes[notes["severity"].map(LEVEL_RANK) >= LEVEL_RANK[min_severity]].copy()
    issued = pd.to_datetime(sel["issued_at"])
    if start:
        sel = sel[issued >= pd.Timestamp(start)]
        issued = pd.to_datetime(sel["issued_at"])
    if end:
        sel = sel[issued <= pd.Timestamp(end)]
    sel = sel.sort_values(["issued_at", "station_key"])
    return sel.head(limit) if limit else sel


def _sim_prefix(rec: Mapping) -> str:
    return f"[{SIM_LABEL}] " if rec.get("scenario") == "simulation" else ""


def telegram_text(rec: Mapping) -> str:
    return f"{_sim_prefix(rec)}Người gác dữ liệu\n{rec['title']}\n{rec['message']}"


def email_message(rec: Mapping, cfg: SmtpConfig) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = f"{_sim_prefix(rec)}Người gác dữ liệu: {rec['title']}"
    msg["From"] = cfg.mail_from
    msg["To"] = ", ".join(cfg.mail_to)
    msg.set_content(f"{_sim_prefix(rec)}{rec['message']}\n\n— Người gác dữ liệu (tự động, mẫu cố định)\n")
    return msg


# ---------------------------------------------------------------------------
# Real transports (used only with --send)
# ---------------------------------------------------------------------------


def smtp_transport(cfg: SmtpConfig) -> Callable[[EmailMessage], None]:
    import smtplib
    import ssl

    def _send(msg: EmailMessage) -> None:
        ctx = ssl.create_default_context()
        if cfg.port == 465:
            with smtplib.SMTP_SSL(cfg.host, cfg.port, context=ctx, timeout=30) as s:
                s.login(cfg.user, cfg.password)
                s.send_message(msg)
        else:
            with smtplib.SMTP(cfg.host, cfg.port, timeout=30) as s:
                s.starttls(context=ctx)
                s.login(cfg.user, cfg.password)
                s.send_message(msg)

    return _send


def telegram_transport(cfg: TelegramConfig) -> Callable[[str], None]:
    import urllib.parse
    import urllib.request

    url = f"https://api.telegram.org/bot{cfg.token}/sendMessage"

    def _send(text: str) -> None:
        data = urllib.parse.urlencode({"chat_id": cfg.chat_id, "text": text}).encode()
        with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=30) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        if not body.get("ok"):
            raise RuntimeError(f"Telegram refused the message: {body.get('description')}")

    return _send


def deliver(
    notes: pd.DataFrame,
    cfg: SendConfig,
    *,
    email_send: Callable[[EmailMessage], None] | None = None,
    telegram_send: Callable[[str], None] | None = None,
) -> list[dict]:
    """Send each notification on every configured channel; returns one result row per attempt."""
    results = []
    for rec in notes.to_dict("records"):
        if cfg.smtp is not None and email_send is not None:
            try:
                email_send(email_message(rec, cfg.smtp))
                results.append({"id": rec["notification_id"], "channel": "email", "ok": True, "error": ""})
            except Exception as exc:  # report and go on with the next one
                results.append({"id": rec["notification_id"], "channel": "email", "ok": False,
                                "error": f"{type(exc).__name__}: {exc}"})
        if cfg.telegram is not None and telegram_send is not None:
            try:
                telegram_send(telegram_text(rec))
                results.append({"id": rec["notification_id"], "channel": "telegram", "ok": True, "error": ""})
            except Exception as exc:
                results.append({"id": rec["notification_id"], "channel": "telegram", "ok": False,
                                "error": f"{type(exc).__name__}: {exc}"})
    return results


def run_send(*, scenario: str, min_severity: str, start: str | None, end: str | None, limit: int,
             dry_run: bool, log, env: Mapping[str, str] | None = None) -> int:
    import os

    from src.quality.guardian import NOTIFICATIONS_PARQUET
    from src.quality.guardian_sim import SIM_NOTIFICATIONS

    path = NOTIFICATIONS_PARQUET if scenario == "real" else SIM_NOTIFICATIONS
    if not path.is_file():
        log(f"{path.name} missing: run --stage notify / simulate first")
        return 1
    notes = select(pd.read_parquet(path), min_severity=min_severity, start=start, end=end, limit=limit)
    cfg = parse_env(os.environ if env is None else env)
    log(f"{len(notes)} notification(s) selected (>= {min_severity}, {start or '…'} .. {end or '…'}, {scenario})")
    if dry_run:
        log(f"dry run, nothing sent. Channels configured: {', '.join(cfg.channels) or 'none'}")
        for rec in notes.to_dict("records"):
            print("-" * 72)
            print(telegram_text(rec))
        return 0
    if not cfg.channels:
        log("no channel configured; set GUARDIAN_SMTP_* / GUARDIAN_MAIL_TO or GUARDIAN_TELEGRAM_*")
        return 1
    results = deliver(
        notes, cfg,
        email_send=smtp_transport(cfg.smtp) if cfg.smtp else None,
        telegram_send=telegram_transport(cfg.telegram) if cfg.telegram else None,
    )
    for r in results:
        log(f"{r['channel']:8s} {r['id']}: {'ok' if r['ok'] else r['error']}")
    return 0 if all(r["ok"] for r in results) else 1
