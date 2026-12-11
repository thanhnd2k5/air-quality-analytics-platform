"""Guardian step C/D: notification template, env parsing, sending with a fake transport,
simulated fault plan. No DB, no network."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.quality.guardian import ACTION, build_notifications
from src.quality.guardian_send import deliver, email_message, parse_env, select, telegram_text
from src.quality.guardian_sim import SIM_FAULTS, plan_sim_faults
from src.quality.severity import CRITICAL, NOTABLE, WATCH


def _hours():
    t0 = pd.Timestamp("2016-12-20 07:00")
    rows = []
    for i, (sev, p_raw, p_sub) in enumerate([(WATCH, 0.81, 0.99), (NOTABLE, 0.65, 0.99), (CRITICAL, 0.49, 0.99),
                                             (NOTABLE, 0.6, 0.99)]):
        rows.append({"station_key": 3, "station_name": "Dingling", "event_time_local": t0 + pd.Timedelta(hours=i),
                     "alarm_episode_id": "3-causal-9", "detectors": "STUCK", "observed_pm25": 108.0,
                     "virtual_pm25": 350.0, "others_min_pm25": 227.0, "others_max_pm25": 440.0,
                     "severity": sev, "p_raw": p_raw, "p_sub": p_sub})
    rows.append({"station_key": 12, "station_name": "Wanshouxigong", "event_time_local": pd.Timestamp("2016-12-20 15:00"),
                 "alarm_episode_id": "12-causal-4", "detectors": "SPIKE_DROP", "observed_pm25": 3.0,
                 "virtual_pm25": 461.3, "others_min_pm25": 320.0, "others_max_pm25": 628.0,
                 "severity": NOTABLE, "p_raw": 0.584989, "p_sub": 0.978545})
    return pd.DataFrame(rows)


def test_one_notification_per_episode_plus_escalations():
    n = build_notifications(_hours())
    ding = n[n["station_name"] == "Dingling"]
    assert ding["kind"].tolist() == ["new", "escalation", "escalation"]
    assert ding["severity"].tolist() == [WATCH, NOTABLE, CRITICAL]  # the later NOTABLE hour does not re-notify
    assert (ding["episode_hours"] == 4).all()
    assert len(n[n["station_name"] == "Wanshouxigong"]) == 1


def test_message_template_case():
    n = build_notifications(_hours())
    w = n[n["station_name"] == "Wanshouxigong"].iloc[0]
    assert w["message"] == (
        "Wanshouxigong, 15:00 20/12/2016: số đo 3 µg/m³, trạm ảo ước 461 µg/m³ (11 trạm khác: 320–628). "
        "Lý do: Tụt bất thường. Cảnh báo giờ tới: 58,5% với số đo, 97,9% khi dùng số ước lượng. "
        "Mức: Đáng chú ý. Việc nên làm: Kiểm tra máy."
    )
    assert w["action"] == ACTION[NOTABLE]
    esc = n[n["kind"] == "escalation"].iloc[0]
    assert esc["title"].startswith("[Nâng mức lên Đáng chú ý]")
    assert "máy báo lỗi từ 07:00 20/12/2016" in esc["message"]


def test_message_without_model_row():
    h = _hours().iloc[[4]].assign(p_raw=np.nan, p_sub=np.nan, severity=WATCH)
    m = build_notifications(h).iloc[0]["message"]
    assert "không chấm được" in m and "Theo dõi thêm" in m


ENV = {
    "GUARDIAN_SMTP_HOST": "smtp.example.test",
    "GUARDIAN_SMTP_PORT": "465",
    "GUARDIAN_SMTP_USER": "bot@example.test",
    "GUARDIAN_SMTP_PASSWORD": "not-a-real-secret",
    "GUARDIAN_MAIL_TO": "a@example.test, b@example.test",
    "GUARDIAN_TELEGRAM_TOKEN": "123:fake",
    "GUARDIAN_TELEGRAM_CHAT_ID": "-100",
}


def test_parse_env_full_and_empty():
    cfg = parse_env(ENV)
    assert cfg.channels == ["email", "telegram"]
    assert cfg.smtp.port == 465 and cfg.smtp.mail_to == ("a@example.test", "b@example.test")
    assert cfg.smtp.mail_from == "bot@example.test"
    assert "not-a-real-secret" not in repr(cfg)  # secrets stay out of logs
    empty = parse_env({})
    assert empty.channels == [] and "GUARDIAN_SMTP_HOST" in empty.missing["email"]


def test_parse_env_partial_and_bad_port():
    cfg = parse_env({k: v for k, v in ENV.items() if k != "GUARDIAN_SMTP_PASSWORD"})
    assert cfg.channels == ["telegram"]
    assert cfg.missing["email"] == ["GUARDIAN_SMTP_PASSWORD"]
    assert parse_env({**ENV, "GUARDIAN_SMTP_PORT": ""}).smtp.port == 587
    with pytest.raises(ValueError):
        parse_env({**ENV, "GUARDIAN_SMTP_PORT": "abc"})


def test_select_by_level_and_window():
    n = build_notifications(_hours())
    assert len(select(n, min_severity=CRITICAL)) == 1
    case = select(n, min_severity=NOTABLE, start="2016-12-20 15:00", end="2016-12-20 15:00")
    assert case["station_name"].tolist() == ["Wanshouxigong"]
    assert len(select(n, min_severity=WATCH, limit=2)) == 2
    with pytest.raises(ValueError):
        select(n, min_severity="x")


def test_deliver_with_fake_transports():
    n = select(build_notifications(_hours()), min_severity=NOTABLE, start="2016-12-20 15:00")
    mails, texts = [], []
    res = deliver(n, parse_env(ENV), email_send=mails.append, telegram_send=texts.append)
    assert [r["channel"] for r in res] == ["email", "telegram"] and all(r["ok"] for r in res)
    assert mails[0]["To"] == "a@example.test, b@example.test"
    assert "Wanshouxigong" in mails[0]["Subject"]
    assert "số đo 3 µg/m³" in texts[0]


def test_deliver_reports_failures():
    n = build_notifications(_hours()).head(1)

    def boom(_):
        raise OSError("down")

    res = deliver(n, parse_env(ENV), email_send=boom, telegram_send=boom)
    assert [r["ok"] for r in res] == [False, False]
    assert "down" in res[0]["error"]


def test_simulation_messages_are_labelled():
    rec = build_notifications(_hours(), scenario="simulation").iloc[0].to_dict()
    assert telegram_text(rec).startswith("[Mô phỏng: lỗi được tiêm có chủ đích]")
    assert email_message(rec, parse_env(ENV).smtp)["Subject"].startswith("[Mô phỏng")


def test_plan_sim_faults_deterministic_and_distinct():
    times = pd.date_range("2016-12-01", "2016-12-31 23:00", freq="h")
    names = [f"S{i}" for i in range(11)] + ["Wanshouxigong"]
    pm = np.full((len(times), 12), 200.0)
    a = plan_sim_faults(times, list(range(1, 13)), names, pm)
    b = plan_sim_faults(times, list(range(1, 13)), names, pm)
    pd.testing.assert_frame_equal(a, b)
    assert a["station_name"].nunique() == len(SIM_FAULTS)
    assert "Wanshouxigong" not in set(a["station_name"])
    assert a["fault_type"].tolist() == [f[0] for f in SIM_FAULTS]
    assert (a["end"] <= pd.Timestamp("2016-12-21 23:00")).all()
    assert (a["start"] >= pd.Timestamp("2016-12-18 06:00")).all()
