import json
import math
import re
import statistics
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from .database import get_all_sources, get_conn, get_setting


def clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def format_duration_hm(minutes: Optional[float]) -> str:
    if not minutes or minutes <= 0:
        return "--"
    m = int(round(minutes))
    h, rem = divmod(m, 60)
    if h > 0:
        return f"{h}h {rem:02d}m" if rem else f"{h}h 00m"
    return f"{rem}m"


def format_race_time(seconds: float) -> str:
    sec = int(round(seconds))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def format_pace(sec_per_km: Optional[float]) -> str:
    if not sec_per_km or sec_per_km <= 0:
        return "--"
    sec = int(round(sec_per_km))
    m, s = divmod(sec, 60)
    return f"{m}:{s:02d}"


def compute_trimp(
    duration_sec: float,
    avg_hr: Optional[float],
    rhr: float = 52.0,
    max_hr: float = 190.0,
    category: str = "running",
    avg_power: Optional[float] = None,
    cycling_ftp: Optional[float] = None,
) -> float:
    mins = max(0.0, duration_sec / 60.0)
    if mins <= 0:
        return 0.0
    hr_trimp = 0.0
    if avg_hr and avg_hr > rhr + 5 and max_hr > rhr + 20:
        hrr = clamp((avg_hr - rhr) / (max_hr - rhr), 0.05, 1.0)
        hr_trimp = mins * hrr * 0.64 * math.exp(1.92 * hrr)

    pwr_trimp = 0.0
    if category == "cycling" and avg_power and cycling_ftp and cycling_ftp >= 100:
        if_ratio = clamp(float(avg_power) / float(cycling_ftp), 0.35, 1.35)
        tss_est = (duration_sec / 3600.0) * (if_ratio ** 2) * 100.0
        pwr_trimp = tss_est * 0.92

    best = max(hr_trimp, pwr_trimp)
    if best > 0:
        return round(best, 1)

    # Fallback intensity multipliers
    mult = {
        "running": 1.15,
        "trail": 1.25,
        "cycling": 0.9,
        "strength": 0.75,
        "swimming": 1.05,
    }.get(category, 0.7)
    return round(mins * mult, 1)


def jack_daniels_vdot_from_race(distance_m: float, time_sec: float) -> float:
    if distance_m <= 0 or time_sec <= 0:
        return 0.0
    t_min = time_sec / 60.0
    v = distance_m / t_min  # meters / min
    vo2 = -4.60 + 0.182258 * v + 0.000104 * (v ** 2)
    pct = 0.8 + 0.1894393 * math.exp(-0.012778 * t_min) + 0.2989558 * math.exp(-0.1932605 * t_min)
    return round(vo2 / pct, 1)


def estimate_run_vdot(
    distance_m: float,
    moving_sec: float,
    avg_hr: Optional[float],
    rhr: float = 50.0,
    max_hr: float = 190.0,
    is_treadmill: bool = False,
) -> Optional[float]:
    """
    Physiologically calibrated submaximal/race VDOT estimator (Jack Daniels O2 cost + Londeree/ACSM %MHR-%VO2max).
    Prevents easy aerobic runs from inflating VDOT while honoring real race clock times as a floor.
    """
    if distance_m < 3500 or moving_sec < 720:
        return None
    eff_dist = distance_m * (0.97 if is_treadmill else 1.0)
    race_floor = jack_daniels_vdot_from_race(eff_dist, moving_sec)
    if not avg_hr or avg_hr < rhr + 22 or max_hr <= rhr + 30:
        return race_floor if 28.0 <= race_floor <= 78.0 else None

    t_min = moving_sec / 60.0
    v = eff_dist / t_min  # m/min
    vo2_cost = -4.60 + 0.182258 * v + 0.000104 * (v ** 2)
    if vo2_cost <= 10.0:
        return None

    pct_mhr = clamp(avg_hr / max_hr, 0.55, 1.0)
    # Londeree & Ames / ACSM %MHR -> %VO2max relation, with mild cardiac drift discount on >90min long runs
    drift_adj = min(0.035, max(0.0, (t_min - 90.0) / 150.0 * 0.035))
    pct_vo2max = clamp(1.28 * pct_mhr - 0.226 - drift_adj, 0.48, 0.98)
    submax_vdot = vo2_cost / pct_vo2max
    est = round(max(race_floor, submax_vdot), 1)
    return est if 28.0 <= est <= 78.0 else None


def jack_daniels_predict_time(vdot: float, distance_m: float) -> float:
    """Solve Jack Daniels equation for race duration (seconds) given VDOT and distance_m."""
    if vdot <= 15 or distance_m <= 0:
        return 0.0
    lo, hi = 3.0, 600.0  # minutes
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        v = distance_m / mid
        vo2 = -4.60 + 0.182258 * v + 0.000104 * (v ** 2)
        pct = 0.8 + 0.1894393 * math.exp(-0.012778 * mid) + 0.2989558 * math.exp(-0.1932605 * mid)
        est_vdot = vo2 / pct
        if est_vdot > vdot:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi) * 60.0


SPORT_KEYS = ("run", "ride", "swim", "strength")


def multisport_scores(
    acts: List[Dict[str, Any]],
    end_dt: datetime,
    ctl: float,
    vo2max: float,
    ftp_fallback: Optional[float] = None,
    strength_target_28d: int = 8,
    window: int = 42,
    rhr: float = 50.0,
    max_hr: float = 190.0,
    vdot_anchor: Optional[float] = None,
) -> Dict[str, Any]:
    """Score each discipline 0-100 over a rolling window and blend into a multi-sport index."""
    start = (end_dt - timedelta(days=window - 1)).strftime("%Y-%m-%d")
    end = end_dt.strftime("%Y-%m-%d")
    w = [a for a in acts if start <= a["date"] <= end]
    weeks = window / 7.0

    def secs(a: Dict[str, Any]) -> float:
        return float(a.get("moving_sec") or a.get("duration_sec") or 0)

    runs = [a for a in w if a["category"] in ("running", "trail")]
    rides = [a for a in w if a["category"] == "cycling"]
    swims = [a for a in w if a["category"] == "swimming"]
    lifts = [a for a in w if a["category"] == "strength"]
    hours = {
        "run": sum(secs(a) for a in runs) / 3600.0,
        "ride": sum(secs(a) for a in rides) / 3600.0,
        "swim": sum(secs(a) for a in swims) / 3600.0,
        "strength": sum(secs(a) for a in lifts) / 3600.0,
    }

    # Running: capacity from physiological VDOT (recomputed cleanly), volume vs 35 km/week
    run_km = sum((a.get("distance_m") or 0) for a in runs) / 1000.0
    vdots: List[float] = []
    for a in runs:
        dm = float(a.get("distance_m") or 0)
        ms_s = secs(a)
        is_tm = any(
            k in f"{a.get('sport_type') or ''} {a.get('name') or ''}".lower()
            for k in ("treadmill", "virtual", "indoor", "跑步机", "室内")
        )
        v_calc = estimate_run_vdot(dm, ms_s, a.get("avg_hr"), rhr, max_hr, is_treadmill=is_tm)
        if v_calc:
            vdots.append(v_calc)
    if vdot_anchor:
        vdot = round(vdot_anchor, 1)
    elif vdots:
        top_vdots = sorted(vdots, reverse=True)[: max(1, min(4, (len(vdots) + 1) // 2))]
        vdot = round(0.6 * statistics.mean(top_vdots) + 0.4 * statistics.median(vdots), 1)
    else:
        vdot = None
    run_vol = clamp(run_km / (35.0 * weeks) * 100, 0, 100)
    run_score = (0.7 * clamp(vdot / 58.0 * 100, 30, 99) + 0.3 * run_vol) if vdot else 0.35 * run_vol

    # Cycling: capacity from Garmin/Strava FTP (or best 30min+ ride power * 0.95), volume vs 3 h/week
    powers = [float(a["avg_power"]) for a in rides if a.get("avg_power") and secs(a) >= 1800]
    est_ftp = round(max(powers) * 0.95) if powers else 0
    ftp = max(est_ftp, int(ftp_fallback or 0)) if (est_ftp or (ftp_fallback and rides)) else (int(ftp_fallback) if ftp_fallback else None)
    ride_vol = clamp(hours["ride"] / (3.0 * weeks) * 100, 0, 100)
    ride_score = (0.7 * clamp(ftp / 290.0 * 100, 30, 99) + 0.3 * ride_vol) if ftp else 0.35 * ride_vol

    # Swimming: capacity from weighted moving pace + best session pace per 100m, volume vs 5.5 km/week
    swim_m = sum((a.get("distance_m") or 0) for a in swims)
    valid_swims = [a for a in swims if (a.get("distance_m") or 0) >= 400 and secs(a) > 0]
    paces = [secs(a) / ((a.get("distance_m") or 0) / 100.0) for a in valid_swims]
    best_pace = min(paces) if paces else None
    avg_swim_pace = (
        sum(secs(a) for a in valid_swims) / (sum((a.get("distance_m") or 0) for a in valid_swims) / 100.0)
        if valid_swims
        else None
    )
    eff_swim_pace = (0.55 * avg_swim_pace + 0.45 * best_pace) if (avg_swim_pace and best_pace) else best_pace
    swim_vol = clamp(swim_m / (5500.0 * weeks) * 100, 0, 100)
    swim_score = (0.7 * clamp(100 - (eff_swim_pace - 88) * 0.78, 20, 99) + 0.3 * swim_vol) if eff_swim_pace else 0.35 * swim_vol

    # Strength: sessions vs target and time vs 2 h/week
    n_target = max(1.0, strength_target_28d * window / 28.0)
    strength_score = 0.6 * clamp(len(lifts) / n_target * 100, 0, 100) + 0.4 * clamp(hours["strength"] / (2.0 * weeks) * 100, 0, 100)

    scores = {"run": run_score, "ride": ride_score, "swim": swim_score, "strength": strength_score}
    total_h = sum(hours.values())
    weights = {
        k: 0.4 * 0.25 + 0.6 * (hours[k] / total_h if total_h > 0 else 0.25) for k in SPORT_KEYS
    }
    disc = sum(weights[k] * scores[k] for k in SPORT_KEYS)
    engine = clamp(vo2max / 62.0 * 100, 40, 99)
    load = clamp(54 + ctl * 0.59, 30, 97)
    index = int(round(clamp(0.45 * disc + 0.30 * engine + 0.25 * load, 1, 99)))

    pace_str = "--"
    if avg_swim_pace:
        p = int(round(avg_swim_pace))
        pace_str = f"{p // 60}:{p % 60:02d}"
    elif best_pace:
        p = int(round(best_pace))
        pace_str = f"{p // 60}:{p % 60:02d}"
    best_pace_str = f"{int(round(best_pace)) // 60}:{int(round(best_pace)) % 60:02d}" if best_pace else "--"

    return {
        "index": index,
        "scores": {k: round(v, 1) for k, v in scores.items()},
        "hours": {k: round(v, 1) for k, v in hours.items()},
        "total_hours": round(total_h, 1),
        "sessions": len(w),
        "engine": round(engine),
        "load": round(load),
        "meta": {
            "vdot": f"{vdot:.1f}" if vdot else "--",
            "run_km": run_km,
            "ftp": ftp or "--",
            "swim_pace": pace_str,
            "swim_best_pace": best_pace_str,
            "swim_km": swim_m / 1000.0,
            "strength_n": len(lifts),
        },
    }


def build_dashboard_payload() -> Dict[str, Any]:
    conn = get_conn()
    profile = get_setting("athlete_profile", {}) or {}
    athlete_name = profile.get("name", "方科")
    max_hr = float(profile.get("max_hr", 190))
    default_rhr = float(profile.get("resting_hr", 52))
    peak_year = profile.get("peak_year", "2024")
    peak_vdot = float(profile.get("peak_vdot", 50.9))
    peak_fitness_index = int(profile.get("peak_fitness_index", 90))
    peak_ef = float(profile.get("peak_ef", 1.448))
    strength_target_28d = int(profile.get("strength_target_28d", 8))

    health_rows = [
        dict(r)
        for r in conn.execute("SELECT * FROM daily_health ORDER BY date ASC").fetchall()
    ]
    act_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM activities ORDER BY date DESC, start_time DESC"
        ).fetchall()
    ]
    pb_rows = {
        r["distance_key"]: dict(r)
        for r in conn.execute("SELECT * FROM personal_bests").fetchall()
    }
    planned_rows = [
        dict(r)
        for r in conn.execute("SELECT * FROM planned_workouts ORDER BY date ASC").fetchall()
    ]
    injury_prof_rows = {
        r["part_key"]: dict(r)
        for r in conn.execute("SELECT * FROM injury_profiles").fetchall()
    }
    injury_log_rows = [
        dict(r)
        for r in conn.execute("SELECT * FROM injury_logs ORDER BY date DESC LIMIT 30").fetchall()
    ]
    tech_focus_rows = [
        dict(r)
        for r in conn.execute("SELECT * FROM tech_focus_notes ORDER BY sort_order ASC, updated_at DESC").fetchall()
    ]
    body_comp_rows = [
        dict(r)
        for r in conn.execute("SELECT * FROM body_composition ORDER BY date ASC").fetchall()
    ]
    total_act_override = get_setting("total_activities_count", None)
    conn.close()

    sources = get_all_sources(redact_secrets=True)
    any_real_connected = any(s.get("status") == "connected" for s in sources.values())
    has_real_rows = any(int(r.get("is_demo") or 0) == 0 for r in health_rows) or any(
        int(a.get("is_demo") or 0) == 0 for a in act_rows
    )
    data_mode = "live" if (any_real_connected or has_real_rows) else "demo"

    if not health_rows:
        return {"error": "No health data initialized"}

    latest = health_rows[-1]
    latest_date = latest["date"]
    latest_act_date = act_rows[0]["date"] if act_rows else latest_date
    today_str_now = datetime.now().strftime("%Y-%m-%d")
    latest_dt = datetime.strptime(max(latest_date, latest_act_date, today_str_now), "%Y-%m-%d")
    ftp_for_pmc = float(profile.get("cycling_ftp") or profile.get("strava_ftp") or 0)

    # Map daily TRIMP across history (420 days for accurate 90-day CTL/ATL warmup)
    trimp_by_date: Dict[str, float] = {}
    for a in act_rows:
        d = a["date"]
        t_val = compute_trimp(
            a.get("duration_sec") or 0,
            a.get("avg_hr"),
            default_rhr,
            max_hr,
            a.get("category") or "other",
            avg_power=a.get("avg_power"),
            cycling_ftp=ftp_for_pmc,
        )
        if a.get("trimp") is not None:
            t_val = max(float(a["trimp"]), t_val)
        trimp_by_date[d] = trimp_by_date.get(d, 0.0) + float(t_val)

    # Seed initial CTL/ATL before warmup start
    pmc_warmup_days = 420
    start_dt = latest_dt - timedelta(days=pmc_warmup_days - 1)
    ctl = float(profile.get("initial_ctl", 22.0))
    atl = float(profile.get("initial_atl", 20.0))
    pmc_series_all: List[Dict[str, Any]] = []
    for i in range(pmc_warmup_days):
        cur_dt = start_dt + timedelta(days=i)
        d_str = cur_dt.strftime("%Y-%m-%d")
        day_trimp = trimp_by_date.get(d_str, 0.0)
        ctl = ctl + (day_trimp - ctl) / 42.0
        atl = atl + (day_trimp - atl) / 7.0
        tsb = ctl - atl
        pmc_series_all.append(
            {
                "date": d_str,
                "label": cur_dt.strftime("%m/%d"),
                "trimp": round(day_trimp, 1),
                "ctl": round(ctl, 1),
                "atl": round(atl, 1),
                "tsb": round(tsb, 1),
            }
        )

    pmc_90d = pmc_series_all[-90:]
    cur_pmc = pmc_90d[-1]
    yesterday_str = (latest_dt - timedelta(days=1)).strftime("%Y-%m-%d")
    yesterday_trimp = round(trimp_by_date.get(latest_date, trimp_by_date.get(yesterday_str, 0.0)), 0)

    # 14-day baseline window (prior 14 days excluding or up to latest)
    baseline_pool = health_rows[-15:-1] if len(health_rows) > 4 else health_rows

    def calc_baseline(field: str, invert_good: bool = False, tol_sd: float = 1.6, min_band: float = 0.5) -> Dict[str, Any]:
        vals = [float(r[field]) for r in baseline_pool if r.get(field) is not None]
        cur_val = latest.get(field)
        if cur_val is None:
            cur_val = vals[-1] if vals else 0.0
        cur_val = float(cur_val)
        mean_val = statistics.mean(vals) if vals else cur_val
        sd_val = statistics.stdev(vals) if len(vals) >= 3 else min_band
        band = max(sd_val * tol_sd, min_band)
        delta = cur_val - mean_val

        # Position on visual slider [0..100], where normal green band sits at [25..75]
        norm_pos = 50.0 + (delta / band) * 25.0
        dot_pct = round(clamp(norm_pos, 6.0, 94.0), 1)
        if abs(delta) <= band:
            status = "正常区间"
            status_level = "normal"
        elif delta > band:
            status = "偏高" if not invert_good else "偏优"
            status_level = "warn" if not invert_good else "good"
        else:
            status = "偏低"
            status_level = "warn"

        return {
            "current": cur_val,
            "baseline": mean_val,
            "delta": delta,
            "dot_pct": dot_pct,
            "status": status,
            "status_level": status_level,
        }

    rhr_b = calc_baseline("rhr", min_band=2.2)
    hrv_b = calc_baseline("hrv_ms", min_band=4.5)
    shr_b = calc_baseline("sleep_hr", min_band=2.2)
    resp_b = calc_baseline("resp_rate", min_band=0.8)
    spo2_b = calc_baseline("spo2_pct", min_band=1.5)

    has_wrist_temp = any(r.get("wrist_temp_c") is not None for r in health_rows[-7:])
    if has_wrist_temp:
        fourth_b = calc_baseline("wrist_temp_c", min_band=0.35)
        fourth_vital_card = {
            "key": "wrist_temp",
            "title": "睡眠腕温",
            "value": f"{fourth_b['current']:.1f}",
            "unit": "°C",
            "baseline": f"{fourth_b['baseline']:.2f}",
            "delta": f"{fourth_b['delta']:+.2f}",
            "dot_pct": fourth_b["dot_pct"],
            "status": fourth_b["status"],
            "status_level": fourth_b["status_level"],
        }
    else:
        stress_b = calc_baseline("sleep_stress", min_band=3.5)
        fourth_vital_card = {
            "key": "sleep_stress",
            "title": "夜间睡眠压力",
            "value": f"{round(stress_b['current'])}",
            "unit": "/100",
            "baseline": f"{stress_b['baseline']:.1f}",
            "delta": f"{stress_b['delta']:+.1f}",
            "dot_pct": stress_b["dot_pct"],
            "status": stress_b["status"],
            "status_level": stress_b["status_level"],
        }

    # Sleep metrics
    sleep_total = int(latest.get("sleep_total_min") or 410)
    sleep_deep = int(latest.get("sleep_deep_min") or 36)
    sleep_core = int(latest.get("sleep_core_min") or 270)
    sleep_rem = int(latest.get("sleep_rem_min") or 105)
    sleep_awake = int(latest.get("sleep_awake_min") or 8)
    sleep_score = latest.get("sleep_score")
    if sleep_score is None:
        dur_ratio = clamp(sleep_total / 450.0, 0.4, 1.08)
        rem_deep_bonus = clamp((sleep_deep + sleep_rem) / max(1, sleep_total) / 0.34, 0.7, 1.1)
        sleep_score = int(round(clamp(dur_ratio * 84 * rem_deep_bonus, 35, 99)))
    else:
        sleep_score = int(sleep_score)

    last3_scores = [
        int(r["sleep_score"])
        for r in health_rows[-3:]
        if r.get("sleep_score") is not None
    ]
    sleep_3d_avg = int(round(statistics.mean(last3_scores))) if last3_scores else sleep_score

    # Recovery, Energy Bank, Strain, Readiness
    hrv_ratio = hrv_b["current"] / max(15.0, hrv_b["baseline"])
    hrv_status_score = int(round(clamp(75 + (hrv_ratio - 1.0) * 55, 35, 98)))
    hr_stress_score = int(
        round(clamp(82 - max(0.0, (shr_b["current"] - shr_b["baseline"]) * 3.2), 40, 96))
    )
    tsb_score = int(round(clamp(80 + cur_pmc["tsb"] * 1.1, 35, 96)))
    energy_bank = int(
        latest.get("body_battery")
        or round(clamp(0.45 * sleep_score + 0.35 * hrv_status_score + 0.2 * tsb_score - 4, 25, 99))
    )

    recovery_pct = int(
        latest.get("recovery_pct")
        or round(clamp(0.45 * hrv_status_score + 0.35 * sleep_score + 0.20 * hr_stress_score - 6, 20, 99))
    )
    recovery_label = "OPTIMAL" if recovery_pct >= 80 else ("STEADY" if recovery_pct >= 60 else "LOW")

    readiness_score = int(
        latest.get("readiness_score")
        or round(
            0.24 * sleep_score
            + 0.20 * hrv_status_score
            + 0.18 * tsb_score
            + 0.14 * sleep_3d_avg
            + 0.12 * hr_stress_score
            + 0.12 * energy_bank
        )
    )
    recovery_hours = int(
        latest.get("recovery_hours")
        if latest.get("recovery_hours") is not None
        else max(0, round((100 - readiness_score) * 0.6))
    )

    # Yesterday Strain vs Today Live Steps (when latest row is today in progress, yesterday's steps/kcal live in health_rows[-2])
    prev_day_row = health_rows[-2] if (len(health_rows) >= 2 and latest.get("steps") is None) else latest
    yest_steps = int(latest.get("steps") or prev_day_row.get("steps") or prev_day_row.get("today_steps") or 0)
    yest_kcal = int(
        (prev_day_row.get("active_kcal") if latest.get("steps") is None else latest.get("active_kcal"))
        or latest.get("active_kcal")
        or 0
    )
    yest_ex_min = int(
        (prev_day_row.get("exercise_min") if latest.get("steps") is None else latest.get("exercise_min"))
        or round(sum((a.get("duration_sec") or 0) / 60.0 for a in act_rows if a["date"] in (latest_date, yesterday_str)))
    )

    strain_pct = int(
        latest.get("strain_pct")
        or round(clamp(max(yesterday_trimp * 0.92, yest_steps / 220.0), 12, 98))
    )
    today_steps = int(latest.get("today_steps") if latest.get("today_steps") is not None else 0)
    today_strain_pct = int(round(clamp(today_steps / 10000.0 * 100.0, 1, 95)))

    # Suggested strain range based on Energy Bank & Readiness
    if readiness_score >= 80:
        sug_lo, sug_hi = 35, 55
        sug_advice = f"稳区 · 轻松跑 / 核心力量优先 · 今日已走 {today_steps:,} 步"
        ready_badge = "良好 · 可训练"
        ready_state = "高效训练"
        ready_desc = "适合稳态有氧、力量或适度节奏课"
    elif readiness_score >= 65:
        sug_lo, sug_hi = 25, 45
        sug_advice = f"恢复有氧区 · 控制心率 Z2 以内 · 今日已走 {today_steps:,} 步"
        ready_badge = "适中 · 控制强度"
        ready_state = "稳态维持"
        ready_desc = "建议轻松有氧或恢复性拉伸，避免高强度间歇"
    else:
        sug_lo, sug_hi = 10, 25
        sug_advice = f"主动恢复 · 建议休息或散步 · 今日已走 {today_steps:,} 步"
        ready_badge = "偏低 · 需恢复"
        ready_state = "疲劳累积"
        ready_desc = "优先补充睡眠与营养，暂缓高负荷训练"

    # Running VDOT & VO2max (Dual-watch when Apple Watch connected, pure Garmin when no Apple Watch)
    icloud_active = sources.get("icloud", {}).get("status") == "connected" or any(
        r.get("vo2max_aw") is not None and int(r.get("is_demo") or 0) == 0 for r in health_rows
    )
    vo2max_garmin = float(latest.get("vo2max_garmin") or profile.get("vo2max_garmin", 52.6))
    vo2max_cycling = float(profile.get("vo2max_cycling")) if profile.get("vo2max_cycling") else None
    vo2max_aw = float(latest.get("vo2max_aw") or profile.get("vo2max_aw", 57.2))
    primary_vo2max = vo2max_aw if (icloud_active or data_mode == "demo") else vo2max_garmin
    cycling_ftp = profile.get("cycling_ftp") or profile.get("strava_ftp")
    strava_ftp = profile.get("strava_ftp")
    lthr_bpm = int(latest.get("lthr_bpm") or profile.get("lthr_bpm", 168))
    lt_pace_sec = int(latest.get("lt_pace_sec") or profile.get("lt_pace_sec", 263))
    garmin_rp = profile.get("garmin_race_predictions") or {}

    # Live Effective VDOT from recent 42-day Garmin + Strava running activities + Garmin Firstbeat + Lactate Threshold
    rhr_live = float(rhr_b["current"] or default_rhr)
    cutoff_28d = (latest_dt - timedelta(days=27)).strftime("%Y-%m-%d")
    cutoff_42d = (latest_dt - timedelta(days=41)).strftime("%Y-%m-%d")
    cutoff_56d = (latest_dt - timedelta(days=55)).strftime("%Y-%m-%d")
    cutoff_90d = (latest_dt - timedelta(days=89)).strftime("%Y-%m-%d")

    recent_runs = [
        a for a in act_rows
        if a["category"] in ("running", "trail") and a["date"] >= cutoff_42d and (a.get("distance_m") or 0) >= 3500
    ]
    vdot_samples: List[float] = []
    for a in recent_runs:
        dm = float(a.get("distance_m") or 0)
        ms_s = float(a.get("moving_sec") or a.get("duration_sec") or 0)
        is_tm = any(
            k in f"{a.get('sport_type') or ''} {a.get('name') or ''}".lower()
            for k in ("treadmill", "virtual", "indoor", "跑步机", "室内")
        )
        vc = estimate_run_vdot(dm, ms_s, a.get("avg_hr"), rhr_live, max_hr, is_treadmill=is_tm)
        if vc:
            vdot_samples.append(vc)

    submax_vdot = None
    if vdot_samples:
        top_k = sorted(vdot_samples, reverse=True)[: max(1, min(4, (len(vdot_samples) + 1) // 2))]
        submax_vdot = 0.6 * statistics.mean(top_k) + 0.4 * statistics.median(vdot_samples)

    # Garmin Firstbeat 5K implied VDOT & Lactate Threshold (~1h race pace) implied VDOT
    g5k_vdot = (
        jack_daniels_vdot_from_race(5000.0, float(garmin_rp["5k"]))
        if garmin_rp.get("5k")
        else None
    )
    lt_1h_dist = 3600.0 / max(180.0, float(lt_pace_sec)) * 1000.0 if lt_pace_sec else 0.0
    lt_vdot = jack_daniels_vdot_from_race(lt_1h_dist, 3600.0) if lt_1h_dist > 5000 else None

    vdot_parts: List[Tuple[float, float]] = []
    if g5k_vdot:
        vdot_parts.append((g5k_vdot, 0.55))
    if submax_vdot:
        vdot_parts.append((submax_vdot, 0.30 if g5k_vdot else 0.65))
    if lt_vdot:
        vdot_parts.append((lt_vdot, 0.15 if g5k_vdot else 0.35))
    if vdot_parts:
        w_sum = sum(w for _, w in vdot_parts)
        effective_vdot = round(sum(v * w for v, w in vdot_parts) / w_sum, 1)
    else:
        effective_vdot = 47.3

    ef_samples = [float(a["ef"]) for a in recent_runs if a.get("ef")]
    current_ef = round(statistics.mean(ef_samples), 3) if ef_samples else 1.350

    # 28-day strength & hill metrics
    acts_28d = [a for a in act_rows if a["date"] >= cutoff_28d]
    strength_28d = [a for a in acts_28d if a["category"] == "strength"]
    strength_count_28d = len(strength_28d)
    elev_28d_per_run = (
        sum(float(a.get("elevation_gain_m") or 0) for a in acts_28d if a["category"] in ("running", "trail"))
        / max(1, len([a for a in acts_28d if a["category"] in ("running", "trail")]))
    )

    strength_min_28d = int(round(sum((a.get("duration_sec") or 0) for a in strength_28d) / 60.0))

    # ===== Multi-sport Index 运动指数 (跑步 · 骑行 · 游泳 · 力量 + 有氧引擎 + 体能储备) =====
    pmc_by_date = {p["date"]: p for p in pmc_series_all}
    ftp_fallback = cycling_ftp
    cur_ms = multisport_scores(
        act_rows,
        latest_dt,
        cur_pmc["ctl"],
        primary_vo2max,
        ftp_fallback,
        strength_target_28d,
        rhr=rhr_live,
        max_hr=max_hr,
        vdot_anchor=effective_vdot,
    )

    # Rolling peak over the past 365 days (weekly windows)
    peak_ms = dict(cur_ms)
    peak_disc = {k: cur_ms["scores"][k] for k in SPORT_KEYS}
    peak_index_dt = latest_dt
    for wk in range(1, 53):
        end_dt = latest_dt - timedelta(days=7 * wk)
        ctl_at = (pmc_by_date.get(end_dt.strftime("%Y-%m-%d")) or {}).get("ctl")
        if ctl_at is None:
            break
        ms = multisport_scores(
            act_rows,
            end_dt,
            ctl_at,
            primary_vo2max,
            ftp_fallback,
            strength_target_28d,
            rhr=rhr_live,
            max_hr=max_hr,
        )
        if ms["sessions"] == 0:
            continue
        for k in SPORT_KEYS:
            peak_disc[k] = max(peak_disc[k], ms["scores"][k])
        if ms["index"] > peak_ms["index"]:
            peak_ms = ms
            peak_index_dt = end_dt

    fitness_index = int(cur_ms["index"])
    peak_fitness_index = max(fitness_index, int(peak_ms["index"]))
    peak_year = peak_index_dt.strftime("%Y-%m") if peak_index_dt != latest_dt else "当前"
    peak_ratio_pct = int(round(fitness_index / max(1, peak_fitness_index) * 100))

    sport_names = {"run": "跑步", "ride": "骑行", "swim": "游泳", "strength": "力量"}
    gaps = sorted(
        ((sport_names[k], peak_disc[k] - cur_ms["scores"][k], cur_ms["scores"][k]) for k in SPORT_KEYS),
        key=lambda x: (x[1], -x[2]),
        reverse=True,
    )
    bottleneck_name = gaps[0][0] if gaps[0][1] >= 4 else sport_names[min(SPORT_KEYS, key=lambda k: cur_ms["scores"][k])]
    top_sport = sport_names[max(SPORT_KEYS, key=lambda k: cur_ms["hours"][k])]

    if fitness_index >= 85:
        sport_tier = "精英多项"
    elif fitness_index >= 75:
        sport_tier = "资深进阶"
    elif fitness_index >= 60:
        sport_tier = "稳定进阶"
    else:
        sport_tier = "基础建设"

    ms_meta = cur_ms["meta"]
    ride_meta_extra = f" · 骑VO₂ {vo2max_cycling:.0f}" if vo2max_cycling else ""
    radar_axes = [
        {"key": "run", "label": "跑步", "color": "blue",
         "meta": f"VDOT {ms_meta['vdot']} · {ms_meta['run_km']:.0f}km"},
        {"key": "ride", "label": "骑行", "color": "green",
         "meta": f"FTP {ms_meta['ftp']}W{ride_meta_extra} · {cur_ms['hours']['ride']:.1f}h"},
        {"key": "swim", "label": "游泳", "color": "blue",
         "meta": f"均{ms_meta['swim_pace']}/100m · {ms_meta['swim_km']:.1f}km"},
        {"key": "strength", "label": "力量", "color": "orange",
         "meta": f"{ms_meta['strength_n']} 次 · {cur_ms['hours']['strength']:.1f}h"},
    ]
    for ax in radar_axes:
        ax["current"] = int(round(cur_ms["scores"][ax["key"]]))
        ax["peak"] = int(round(peak_disc[ax["key"]]))

    # ===== Real-Time Race Predictions (Garmin Firstbeat × Garmin/Strava Volume & Endurance Calibration) =====
    wk_run_km = round(ms_meta["run_km"] / 6.0, 1)
    cross_h_wk = round((cur_ms["hours"]["ride"] + cur_ms["hours"]["swim"]) / 6.0, 1)
    eff_wk_km = wk_run_km + min(12.0, cross_h_wk * 2.5)
    runs_56d = [
        a for a in act_rows
        if a["category"] in ("running", "trail") and a["date"] >= cutoff_56d
    ]
    longest_run_km = round(max([float(a.get("distance_m") or 0) for a in runs_56d], default=10000.0) / 1000.0, 1)

    # Scan recorded Garmin+Strava activities for best real completions (fallback when Garmin official PR not accepted)
    all_real_runs = [
        a for a in act_rows
        if a["category"] in ("running", "trail") and int(a.get("is_demo") or 0) == 0 and (a.get("moving_sec") or a.get("duration_sec"))
    ]

    def _best_recorded_for_dist(min_m: float, target_m: float, max_m: float) -> Optional[Tuple[int, str]]:
        cands = []
        for a in all_real_runs:
            dm = float(a.get("distance_m") or 0)
            sec = float(a.get("moving_sec") or a.get("duration_sec") or 0)
            if min_m <= dm <= max_m and sec > 0:
                eq_sec = int(round(sec * (target_m / dm)))
                if 150 <= (eq_sec / (target_m / 1000.0)) <= 600:
                    cands.append((eq_sec, (a.get("date") or "")[:7]))
        return min(cands, key=lambda x: x[0]) if cands else None

    # Recent 90d actual full marathon benchmark (if athlete ran a real marathon recently)
    recent_90d_fm = [
        float(a.get("moving_sec") or a.get("duration_sec")) * (42195.0 / float(a["distance_m"]))
        for a in all_real_runs
        if a["date"] >= cutoff_90d and float(a.get("distance_m") or 0) >= 41800
    ]
    recent_fm_anchor = min(recent_90d_fm) if recent_90d_fm else None

    # Freshness / acute fatigue micro-adjustment from TSB (-0.8% tapered fresh to +1.2% heavy fatigue)
    tsb_adj = clamp(-cur_pmc["tsb"] * 0.0005, -0.008, 0.012)

    endurance_mults = {
        "5k": 1.0 + tsb_adj,
        "10k": 1.0 + clamp((42.0 - eff_wk_km) / 42.0, 0.0, 0.65) * 0.036 + tsb_adj,
        "hm": (
            1.0
            + clamp((56.0 - eff_wk_km) / 56.0, 0.0, 0.78) * 0.082
            + clamp((19.0 - longest_run_km) / 19.0, 0.0, 0.55) * 0.030
            + tsb_adj
        ),
        "fm": (
            1.0
            + clamp((76.0 - eff_wk_km) / 76.0, 0.0, 0.82) * 0.155
            + clamp((30.0 - longest_run_km) / 30.0, 0.0, 0.70) * 0.055
            + tsb_adj
        ),
    }

    race_specs = [
        ("5k", "5K", 5000.0, 4850.0, 5500.0, "18:37 (2022-11)"),
        ("10k", "10K", 10000.0, 9800.0, 10800.0, "39:45 (2022-10)"),
        ("hm", "半马", 21097.5, 20800.0, 22500.0, "1:28:31 (2024-03)"),
        ("fm", "全马", 42195.0, 41800.0, 43500.0, "3:07:49 (2024-03)"),
    ]
    race_predictions = []
    for key, label, dist_m, rec_min_m, rec_max_m, fallback_pb in race_specs:
        jd_base_sec = jack_daniels_predict_time(effective_vdot, dist_m)
        model_sec = jd_base_sec * endurance_mults[key]
        g_sec = float(garmin_rp[key]) if garmin_rp.get(key) else None

        if key == "fm" and g_sec and recent_fm_anchor:
            # Blend Garmin Firstbeat aerobic ceiling + Volume/Endurance model + recent 90d real marathon benchmark
            pred_sec = 0.45 * g_sec + 0.30 * model_sec + 0.25 * (recent_fm_anchor * 0.985)
        elif g_sec:
            # Blend Garmin Firstbeat official prediction with live Garmin+Strava volume-calibrated model
            w_g = {"5k": 0.65, "10k": 0.60, "hm": 0.55, "fm": 0.50}[key]
            pred_sec = w_g * g_sec + (1.0 - w_g) * model_sec
        else:
            pred_sec = model_sec

        pace_sec = pred_sec / (dist_m / 1000.0)
        pb_info = pb_rows.get(key)
        if pb_info:
            pb_str = f"{format_race_time(pb_info['time_sec'])} ({pb_info.get('achieved_date') or ''})"
            pb_label = "历史 PB"
        else:
            best_rec = _best_recorded_for_dist(rec_min_m, dist_m, rec_max_m)
            if best_rec:
                pb_str = f"{format_race_time(best_rec[0])} ({best_rec[1]})"
                pb_label = "实测最佳"
            else:
                pb_str = fallback_pb if data_mode == "demo" else "暂无记录"
                pb_label = "历史 PB"

        race_predictions.append(
            {
                "key": key,
                "label": label,
                "distance_m": dist_m,
                "predicted_time": format_race_time(pred_sec),
                "predicted_sec": round(pred_sec),
                "pace": f"{format_pace(pace_sec)}/km",
                "garmin_pred": format_race_time(g_sec) if g_sec else None,
                "pb": pb_str,
                "pb_label": pb_label,
            }
        )
    pred_map = {r["key"]: r for r in race_predictions}
    race_pred_basis = (
        f"融合 Garmin Firstbeat ({garmin_rp.get('date') or latest_date}) · "
        f"VO₂max {vo2max_garmin:.1f} / LTHR {lthr_bpm} ({format_pace(lt_pace_sec)}/km) · "
        f"近6周跑量 {wk_run_km}km/周 + 骑游 {cross_h_wk}h/周耐力校准"
    )

    # 14-day sleep history bars
    sleep_14d = []
    for r in health_rows[-14:]:
        dt = datetime.strptime(r["date"], "%Y-%m-%d")
        hrs = round((r.get("sleep_total_min") or 0) / 60.0, 2)
        sc = int(r.get("sleep_score") or 80)
        if hrs >= 7.15 or sc >= 92:
            tier = "good"
        elif hrs >= 6.1 and sc >= 78:
            tier = "steady"
        else:
            tier = "low"
        sleep_14d.append(
            {
                "date": r["date"],
                "label": dt.strftime("%m-%d"),
                "hours": hrs,
                "minutes": int(r.get("sleep_total_min") or 0),
                "score": sc,
                "deep_min": int(r.get("sleep_deep_min") or 0),
                "core_min": int(r.get("sleep_core_min") or 0),
                "rem_min": int(r.get("sleep_rem_min") or 0),
                "awake_min": int(r.get("sleep_awake_min") or 0),
                "tier": tier,
            }
        )

    # 28-day readiness trend
    readiness_28d = []
    for r in health_rows[-28:]:
        dt = datetime.strptime(r["date"], "%Y-%m-%d")
        sc = int(r.get("readiness_score") or 76)
        rec_h = int(r.get("recovery_hours") if r.get("recovery_hours") is not None else max(4, round((100 - sc) * 0.95)))
        state_txt = "巅峰状态 · 可冲击强度" if sc >= 85 else ("良好 · 可训练" if sc >= 70 else "疲劳 · 建议恢复")
        readiness_28d.append(
            {
                "date": r["date"],
                "label": dt.strftime("%m-%d"),
                "score": sc,
                "recovery_hours": rec_h,
                "state": state_txt,
                "rhr": r.get("rhr"),
                "hrv_ms": r.get("hrv_ms"),
                "sleep_score": r.get("sleep_score"),
            }
        )

    # 30-day vitals trend for Tab 3 (体征与恢复)
    vitals_30d = []
    for r in health_rows[-30:]:
        dt = datetime.strptime(r["date"], "%Y-%m-%d")
        vitals_30d.append(
            {
                "date": r["date"],
                "label": dt.strftime("%m-%d"),
                "rhr": r.get("rhr"),
                "sleep_hr": r.get("sleep_hr"),
                "hrv_ms": r.get("hrv_ms"),
                "wrist_temp_c": r.get("wrist_temp_c"),
                "sleep_stress": r.get("sleep_stress"),
                "resp_rate": r.get("resp_rate"),
                "spo2_pct": r.get("spo2_pct"),
                "body_battery": r.get("body_battery"),
                "recovery_pct": r.get("recovery_pct"),
                "sleep_score": r.get("sleep_score"),
            }
        )

    # Activities list for Tab 4 (运动记录)
    formatted_activities = []
    for a in act_rows[:120]:
        dist_km = round((a.get("distance_m") or 0) / 1000.0, 2)
        dur_min = round((a.get("duration_sec") or 0) / 60.0, 1)
        pace_s = a.get("avg_pace_sec")
        if not pace_s and dist_km > 0.1 and a["category"] in ("running", "trail"):
            pace_s = (a.get("moving_sec") or a.get("duration_sec") or 0) / dist_km
        formatted_activities.append(
            {
                "id": a["id"],
                "source": a["source"],
                "date": a["date"],
                "start_time": a["start_time"],
                "name": a["name"],
                "sport_type": a["sport_type"],
                "category": a["category"],
                "duration_sec": a["duration_sec"],
                "duration_label": format_duration_hm(dur_min),
                "distance_km": dist_km,
                "elevation_m": round(a.get("elevation_gain_m") or 0, 1),
                "avg_hr": round(a["avg_hr"]) if a.get("avg_hr") else None,
                "max_hr": round(a["max_hr"]) if a.get("max_hr") else None,
                "pace_label": f"{format_pace(pace_s)}/km" if pace_s else "--",
                "avg_cadence": round(a["avg_cadence"]) if a.get("avg_cadence") else None,
                "avg_power": round(a["avg_power"]) if a.get("avg_power") else None,
                "calories": a.get("calories"),
                "trimp": round(a.get("trimp") or 0, 1),
                "aerobic_te": a.get("aerobic_te"),
                "ef": a.get("ef"),
                "is_demo": a.get("is_demo", 0),
            }
        )

    total_activities = (
        int(total_act_override)
        if (data_mode == "demo" and total_act_override)
        else len(act_rows)
    )
    last_cutoff = get_setting("last_data_cutoff", None) or datetime.now().strftime("%Y-%m-%d %H:%M")
    last_sync_clock = get_setting("last_sync_clock", None) or datetime.now().strftime("%H:%M")

    contributors = [
        {
            "key": "last_sleep",
            "label": "昨晚睡眠",
            "score": sleep_score,
            "color": "green" if sleep_score >= 80 else "blue",
            "detail": f"{sleep_total // 60}h{sleep_total % 60:02d}m",
        },
        {
            "key": "hrv_status",
            "label": "HRV 状态",
            "score": hrv_status_score,
            "color": "green" if hrv_status_score >= 80 else "blue",
            "detail": f"{hrv_b['current']:.1f} ms (基线 {hrv_b['baseline']:.1f})",
        },
        {
            "key": "acute_load",
            "label": "急性负荷 / TSB",
            "score": tsb_score,
            "color": "green" if tsb_score >= 78 else "blue",
            "detail": f"TSB {cur_pmc['tsb']:+.1f} · 昨TRIMP {int(yesterday_trimp)}",
        },
        {
            "key": "sleep_3d",
            "label": "近3晚睡眠历史",
            "score": sleep_3d_avg,
            "color": "green" if sleep_3d_avg >= 80 else "blue",
            "detail": f"3晚均分 {sleep_3d_avg}",
        },
        {
            "key": "hr_stress",
            "label": "心率压力",
            "score": hr_stress_score,
            "color": "green" if hr_stress_score >= 82 else "blue",
            "detail": f"夜HR {shr_b['current']:.1f} / RHR {rhr_b['current']:.1f}",
        },
        {
            "key": "energy_bank",
            "label": "精力储备",
            "score": energy_bank,
            "color": "green" if energy_bank >= 82 else "blue",
            "detail": f"Energy Bank {energy_bank}%",
        },
    ]

    # Weekly Training Calendar (Mon..Sun around today + upcoming planned workouts)
    today_date = datetime.now().date()
    week_start = today_date - timedelta(days=today_date.weekday())  # Monday
    weekday_cn = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    today_iso_str = today_date.strftime("%Y-%m-%d")

    planned_by_date: Dict[str, List[Dict[str, Any]]] = {}
    # Order garmin_calendar (structured steps) before manual so duplicate titles merge cleanly
    sorted_planned = sorted(
        planned_rows,
        key=lambda r: (r["date"], 0 if r.get("source") == "garmin_calendar" else 1),
    )
    seen_plan_keys: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for pw in sorted_planned:
        dur_min = round((pw.get("duration_sec") or 0) / 60.0) if pw.get("duration_sec") else None
        try:
            steps_parsed = json.loads(pw.get("steps_json") or "[]")
        except Exception:
            steps_parsed = []
        cat_k = pw.get("category") or "other"
        norm_t = re.sub(r"[×\*xX\s\-_（）\(\)]+", "", (pw.get("title") or "").lower())
        dedup_key = (pw["date"], cat_k, norm_t)
        if dedup_key in seen_plan_keys:
            ex_item = seen_plan_keys[dedup_key]
            if not ex_item["description"] and pw.get("description"):
                ex_item["description"] = pw["description"]
            if not ex_item["duration_label"] and dur_min:
                ex_item["duration_label"] = format_duration_hm(dur_min)
            if not ex_item["distance_km"] and pw.get("distance_m"):
                ex_item["distance_km"] = round((pw.get("distance_m") or 0) / 1000.0, 1)
            continue
        item = {
            "id": pw["id"],
            "date": pw["date"],
            "title": pw["title"],
            "category": cat_k,
            "sport_type": pw.get("sport_type") or "",
            "duration_label": format_duration_hm(dur_min) if dur_min else "",
            "distance_km": round((pw.get("distance_m") or 0) / 1000.0, 1) if pw.get("distance_m") else None,
            "steps_count": int(pw.get("steps_count") or 0),
            "steps_summary": pw.get("steps_summary") or "",
            "steps": steps_parsed,
            "description": pw.get("description") or "",
        }
        seen_plan_keys[dedup_key] = item
        planned_by_date.setdefault(pw["date"], []).append(item)

    completed_by_date: Dict[str, List[Dict[str, Any]]] = {}
    for a in formatted_activities:
        completed_by_date.setdefault(a["date"], []).append(
            {
                "name": a["name"],
                "category": a["category"],
                "distance_km": a["distance_km"],
                "duration_label": a["duration_label"],
                "trimp": a["trimp"],
            }
        )

    week_days = []
    for idx in range(7):
        d_obj = week_start + timedelta(days=idx)
        d_iso = d_obj.strftime("%Y-%m-%d")
        week_days.append(
            {
                "date": d_iso,
                "label": d_obj.strftime("%m-%d"),
                "weekday": weekday_cn[idx],
                "is_today": d_iso == today_iso_str,
                "is_past": d_obj < today_date,
                "planned": planned_by_date.get(d_iso, []),
                "completed": completed_by_date.get(d_iso, []),
            }
        )

    upcoming_planned = [
        item
        for d_iso in sorted(planned_by_date.keys())
        if d_iso >= today_iso_str
        for item in planned_by_date[d_iso]
    ][:6]

    # ===== Native Multi-Week Training & Physiology Weekly Analysis (本周实时 + 近 4 周完整周报) =====
    health_by_date = {r["date"]: r for r in health_rows}
    real_acts_all = [a for a in act_rows if int(a.get("is_demo") or 0) == 0]

    def _act_trimp(a: Dict[str, Any]) -> float:
        calc_t = compute_trimp(
            a.get("duration_sec") or 0,
            a.get("avg_hr"),
            default_rhr,
            max_hr,
            a.get("category") or "other",
            avg_power=a.get("avg_power"),
            cycling_ftp=ftp_for_pmc,
        )
        return max(float(a["trimp"]), calc_t) if a.get("trimp") is not None else calc_t

    def _norm_cat(cat: str) -> str:
        if cat in ("running", "trail"):
            return "running"
        if cat in ("cycling", "swimming", "strength"):
            return cat
        return "other"

    def _summarize_one_week(w_mon: Any) -> Dict[str, Any]:
        w_sun = w_mon + timedelta(days=6)
        prev_mon = w_mon - timedelta(days=7)
        prev_sun = w_mon - timedelta(days=1)
        is_cur = w_mon == week_start
        elapsed_days = max(1, min(7, (today_date - w_mon).days + 1)) if is_cur else 7
        iso_y, iso_w, _ = w_mon.isocalendar()
        wk_key = f"{iso_y}-W{iso_w:02d}"
        span_lbl = f"{w_mon.strftime('%m/%d')}–{w_sun.strftime('%m/%d')}"

        mon_s, sun_s = w_mon.strftime("%Y-%m-%d"), w_sun.strftime("%Y-%m-%d")
        pmon_s, psun_s = prev_mon.strftime("%Y-%m-%d"), prev_sun.strftime("%Y-%m-%d")
        prev_same_end_s = (prev_mon + timedelta(days=elapsed_days - 1)).strftime("%Y-%m-%d")

        w_acts = [a for a in real_acts_all if mon_s <= a["date"] <= sun_s]
        prev_full_acts = [a for a in real_acts_all if pmon_s <= a["date"] <= psun_s]
        prev_cmp_acts = (
            [a for a in real_acts_all if pmon_s <= a["date"] <= prev_same_end_s]
            if is_cur and elapsed_days < 7
            else prev_full_acts
        )

        tot_sec = sum(int(a.get("duration_sec") or 0) for a in w_acts)
        tot_trimp = round(sum(_act_trimp(a) for a in w_acts), 0)
        prev_cmp_sec = sum(int(a.get("duration_sec") or 0) for a in prev_cmp_acts)
        prev_cmp_trimp = round(sum(_act_trimp(a) for a in prev_cmp_acts), 0)
        prev_full_trimp = round(sum(_act_trimp(a) for a in prev_full_acts), 0)
        prev_full_sec = sum(int(a.get("duration_sec") or 0) for a in prev_full_acts)

        delta_min = int(round((tot_sec - prev_cmp_sec) / 60.0))
        delta_trimp_pct = (
            int(round((tot_trimp - prev_cmp_trimp) / prev_cmp_trimp * 100.0))
            if prev_cmp_trimp > 15
            else None
        )
        cmp_tag = f"较上周前{elapsed_days}天" if (is_cur and elapsed_days < 7) else "较上周"

        # 4-sport structure
        sp_defs = [
            ("cycling", "骑行", "🚴"),
            ("swimming", "游泳", "🏊"),
            ("running", "跑步", "🏃"),
            ("strength", "力量", "🏋️"),
        ]
        structure = []
        aero_sec = 0
        low_imp_sec = 0
        run_km_wk = 0.0
        strength_n_wk = 0
        for sp_key, sp_cn, sp_ic in sp_defs:
            sub = [a for a in w_acts if _norm_cat(a.get("category") or "") == sp_key]
            s_sec = sum(int(a.get("duration_sec") or 0) for a in sub)
            s_dist_m = sum(float(a.get("distance_m") or 0) for a in sub)
            s_trimp = round(sum(_act_trimp(a) for a in sub), 0)
            if sp_key in ("cycling", "swimming", "running"):
                aero_sec += s_sec
            if sp_key in ("cycling", "swimming"):
                low_imp_sec += s_sec
            if sp_key == "running":
                run_km_wk = round(s_dist_m / 1000.0, 1)
            if sp_key == "strength":
                strength_n_wk = len(sub)

            if sp_key == "swimming" and s_dist_m > 0:
                dist_lbl = f"{int(round(s_dist_m)):,} m"
            elif s_dist_m >= 100:
                dist_lbl = f"{s_dist_m / 1000.0:.1f} km"
            else:
                dist_lbl = "—"

            pct = int(round(s_trimp / tot_trimp * 100)) if tot_trimp > 0 else (
                int(round(s_sec / tot_sec * 100)) if tot_sec > 0 else 0
            )
            structure.append(
                {
                    "key": sp_key,
                    "sport": sp_cn,
                    "icon": sp_ic,
                    "sessions": len(sub),
                    "duration": format_duration_hm(s_sec / 60.0) if s_sec > 0 else "0m",
                    "distance": dist_lbl,
                    "load": int(s_trimp),
                    "pct": pct,
                }
            )
        structure.sort(key=lambda x: (x["load"], x["pct"]), reverse=True)
        wk_low_imp_pct = int(round(low_imp_sec / aero_sec * 100)) if aero_sec > 0 else 100

        # Schedule completion matching
        wk_plans = [
            p
            for idx_d in range(7)
            for p in planned_by_date.get((w_mon + timedelta(days=idx_d)).strftime("%Y-%m-%d"), [])
        ]
        used_act_ids = set()
        plan_items = []
        done_n, missed_n, pending_n = 0, 0, 0
        missed_details = []
        pending_titles = []
        for p in wk_plans:
            p_cat = _norm_cat(p.get("category") or "")
            p_date = p["date"]
            # Exact day match first, then +/- 1 day within same week
            matched = next(
                (
                    a for a in w_acts
                    if a["id"] not in used_act_ids
                    and a["date"] == p_date
                    and _norm_cat(a.get("category") or "") == p_cat
                ),
                None,
            )
            if not matched:
                p_dt_obj = datetime.strptime(p_date, "%Y-%m-%d").date()
                matched = next(
                    (
                        a for a in w_acts
                        if a["id"] not in used_act_ids
                        and abs((datetime.strptime(a["date"], "%Y-%m-%d").date() - p_dt_obj).days) == 1
                        and _norm_cat(a.get("category") or "") == p_cat
                    ),
                    None,
                )
            if matched:
                used_act_ids.add(matched["id"])
                st_code, st_txt = "done", "✅ 完成"
                done_n += 1
            elif p_date >= today_iso_str:
                st_code, st_txt = "pending", "⏳ 待执行"
                pending_n += 1
                pending_titles.append(f"{p_date[5:]} {p['title']}")
            else:
                st_code, st_txt = "missed", "❌ 未做"
                missed_n += 1
                missed_details.append((p_date, p["title"]))
            plan_items.append(
                {
                    "date": p_date[5:],
                    "title": p["title"],
                    "category": p_cat,
                    "meta": " · ".join(
                        x for x in [p.get("duration_label") or "", f"{p['distance_km']}km" if p.get("distance_km") else ""] if x
                    ) or "计划课表",
                    "status_code": st_code,
                    "status": st_txt,
                }
            )

        due_n = done_n + missed_n
        comp_rate = int(round(done_n / due_n * 100)) if due_n > 0 else (100 if done_n > 0 else None)

        # Vitals & Sleep averages for the week
        w_h_rows = [health_by_date[d_s] for d_s in sorted(health_by_date.keys()) if mon_s <= d_s <= sun_s]
        prev_h_rows = [health_by_date[d_s] for d_s in sorted(health_by_date.keys()) if pmon_s <= d_s <= psun_s]

        def _avg_col(rows_l: List[Dict[str, Any]], col: str) -> Optional[float]:
            vals = [float(x[col]) for x in rows_l if x.get(col) is not None]
            return statistics.mean(vals) if vals else None

        slp_mins = [float(x["sleep_total_min"]) for x in w_h_rows if x.get("sleep_total_min")]
        avg_slp_h = round(statistics.mean(slp_mins) / 60.0, 1) if slp_mins else None
        prev_slp_mins = [float(x["sleep_total_min"]) for x in prev_h_rows if x.get("sleep_total_min")]
        prev_slp_h = round(statistics.mean(prev_slp_mins) / 60.0, 1) if prev_slp_mins else None
        avg_slp_sc = int(round(_avg_col(w_h_rows, "sleep_score"))) if _avg_col(w_h_rows, "sleep_score") else None
        avg_hrv = round(_avg_col(w_h_rows, "hrv_ms"), 1) if _avg_col(w_h_rows, "hrv_ms") else None
        prev_hrv = round(_avg_col(prev_h_rows, "hrv_ms"), 1) if _avg_col(prev_h_rows, "hrv_ms") else None
        avg_rhr = round(_avg_col(w_h_rows, "rhr"), 1) if _avg_col(w_h_rows, "rhr") else None
        prev_rhr = round(_avg_col(prev_h_rows, "rhr"), 1) if _avg_col(prev_h_rows, "rhr") else None

        # 7-Day Daily Matrix + detect max single-day load & short-sleep dips
        cat_ic = {"running": "🏃", "trail": "⛰️", "cycling": "🚴", "swimming": "🏊", "strength": "🏋️"}
        daily_rows = []
        max_day_load = 0.0
        max_day_lbl = ""
        low_sleep_days = []
        for idx_d in range(7):
            d_obj = w_mon + timedelta(days=idx_d)
            d_iso = d_obj.strftime("%Y-%m-%d")
            d_lbl = f"{weekday_cn[idx_d]} {d_obj.strftime('%m-%d')}"
            h_rec = health_by_date.get(d_iso) or {}
            d_acts = [a for a in w_acts if a["date"] == d_iso]
            d_load = round(sum(_act_trimp(a) for a in d_acts), 0)
            if d_load > max_day_load:
                max_day_load = d_load
                max_day_lbl = weekday_cn[idx_d]

            s_min = h_rec.get("sleep_total_min")
            s_sc = h_rec.get("sleep_score")
            if s_min:
                sh = round(float(s_min) / 60.0, 1)
                slp_cell = f"{sh}h" + (f" ({int(s_sc)})" if s_sc else "")
                if sh < 5.8:
                    low_sleep_days.append(f"{weekday_cn[idx_d]}({sh}h)")
            else:
                slp_cell = "—"

            if d_acts:
                act_cell = " + ".join(
                    f"{cat_ic.get(a.get('category') or '', '🏅')}{format_duration_hm((a.get('duration_sec') or 0) / 60.0)}"
                    for a in d_acts
                )
            elif d_obj > today_date:
                p_cnt = len(planned_by_date.get(d_iso, []))
                act_cell = f"待练 {p_cnt} 项" if p_cnt else "待定"
            else:
                act_cell = "休息"

            daily_rows.append(
                {
                    "day": d_lbl,
                    "is_today": d_iso == today_iso_str,
                    "sleep": slp_cell,
                    "hrv": f"{round(float(h_rec['hrv_ms']))}" if h_rec.get("hrv_ms") else "—",
                    "rhr": f"{round(float(h_rec['rhr']))}" if h_rec.get("rhr") else "—",
                    "train": act_cell,
                    "load": int(d_load) if d_acts else ("—" if d_obj > today_date else 0),
                }
            )

        # Synthesize 4 intelligent coaching insights & headline
        dur_str = format_duration_hm(tot_sec / 60.0) if tot_sec > 0 else "0m"
        if delta_trimp_pct is not None:
            if delta_trimp_pct > 25:
                load_verdict = f"{cmp_tag} +{delta_trimp_pct}%（增幅偏快，注意控制后续冲击防止过冲）"
                badge_lvl, badge_txt = "amber", f"负荷偏高 +{delta_trimp_pct}%"
            elif delta_trimp_pct < -20:
                load_verdict = f"{cmp_tag} {delta_trimp_pct}%（处于主动减量与恢复窗口）"
                badge_lvl, badge_txt = "blue", "减量恢复周"
            else:
                sign = "+" if delta_trimp_pct > 0 else ""
                load_verdict = f"{cmp_tag} {sign}{delta_trimp_pct}%（稳居 ±20% 安全渐进带）"
                badge_lvl, badge_txt = "green", f"负荷稳态 {sign}{delta_trimp_pct}%"
        else:
            load_verdict = "作为新周期基线平稳推进"
            badge_lvl, badge_txt = "blue", "进行中" if is_cur else "周期复盘"

        conc_note = ""
        if tot_trimp > 100 and max_day_load / tot_trimp >= 0.48 and len(w_acts) >= 3:
            conc_note = f"；其中{max_day_lbl}单日占总负荷 {int(round(max_day_load / tot_trimp * 100))}%，分布略集中"

        ins_1 = (
            f"负荷与容量：{'本周截至目前' if is_cur else '全周'}完成 {len(w_acts)} 次训练（总时长 {dur_str} · 总负荷 TRIMP {int(tot_trimp)}），"
            f"{load_verdict}{conc_note}。"
        )

        active_sps = [s for s in structure if s["sessions"] > 0]
        sp_mix_txt = "、".join(f"{s['sport']} {s['pct']}%" for s in active_sps) if active_sps else "暂无完赛记录"
        str_tip = (
            f"力量已落实 {strength_n_wk} 次，有助于稳定膝髋；"
            if strength_n_wk >= 2
            else (f"力量仅 {strength_n_wk} 次，建议补足核心与臀肌稳定训练；" if not is_cur or elapsed_days >= 5 else "")
        )
        ins_2 = (
            f"专项结构与护膝：负荷分布为 {sp_mix_txt}。骑/游无冲击有氧占比 {wk_low_imp_pct}%（周跑量 {run_km_wk} km），"
            f"{str_tip}{'无冲击占比高，对右膝骨髓水肿恢复非常友好。' if wk_low_imp_pct >= 60 else '跑步冲击占比偏高，注意跑一休一与次日右膝反应。'}"
        )

        if wk_plans:
            comp_str = f"已到期课表完成 {done_n}/{due_n} 节（{comp_rate}%）" if due_n > 0 else f"本周已排 {len(wk_plans)} 节课表"
            miss_reason = ""
            if missed_details:
                m_notes = []
                for md_iso, m_title in missed_details[:2]:
                    mh = health_by_date.get(md_iso) or {}
                    mslp = round(float(mh["sleep_total_min"]) / 60.0, 1) if mh.get("sleep_total_min") else None
                    mrdy = mh.get("readiness_score")
                    if (mslp and mslp < 5.5) or (mrdy and int(mrdy) < 40):
                        m_notes.append(f"{md_iso[5:]}「{m_title}」当日睡眠仅 {mslp or '--'}h，主动跳过属合理疲劳保护")
                    else:
                        m_notes.append(f"{md_iso[5:]}「{m_title}」未打卡")
                miss_reason = "；" + "，".join(m_notes)
            pend_note = f"；剩余待执行 {pending_n} 节（{'、'.join(pending_titles[:3])}{'等' if len(pending_titles) > 3 else ''}）" if pending_n else ""
            ins_3 = f"课表兑现：{comp_str}{miss_reason}{pend_note}。"
        else:
            ins_3 = "课表兑现：该周未录入计划课表，以 Garmin + Strava 实测活动记录为准。"

        slp_gap_txt = (
            f"周均睡眠 {avg_slp_h}h（均分 {avg_slp_sc or '--'}），"
            + ("已达 7h 恢复基准" if avg_slp_h >= 7.0 else f"距 7.0h 理想恢复线尚差 {round(7.0 - avg_slp_h, 1)}h")
            if avg_slp_h
            else "暂无完整睡眠记录"
        )
        dip_txt = f"（短睡低谷日：{'、'.join(low_sleep_days)}）" if low_sleep_days else ""
        hrv_txt = f"，周均 HRV {avg_hrv} ms / RHR {avg_rhr} bpm" if (avg_hrv and avg_rhr) else ""
        next_focus = (
            "接下来大课前夜务必守住 7h+ 睡眠，长距离跑与骑行维持高步频/高踏频护膝。"
            if is_cur and pending_n > 0
            else "建议下阶段优先把周均睡眠拉回 7h+，并在无痛弧度内保持每周 1–2 次核心臀腿力量。"
        )
        ins_4 = f"恢复与行动焦点：{slp_gap_txt}{dip_txt}{hrv_txt}。{next_focus}"

        if is_cur:
            headline = f"本周进行中（第 {elapsed_days}/7 天）：已完成 {len(w_acts)} 练 · {dur_str}（TRIMP {int(tot_trimp)}），无冲击有氧占 {wk_low_imp_pct}%"
        else:
            headline = f"全周完成 {len(w_acts)} 练 · {dur_str}（TRIMP {int(tot_trimp)}），{load_verdict.split('（')[0]}，无冲击有氧占 {wk_low_imp_pct}%"

        kpis = [
            {
                "label": "训练时长",
                "val": dur_str,
                "sub": f"{cmp_tag} {'+' if delta_min >= 0 else ''}{delta_min}m"
                + (f" (上周全周 {format_duration_hm(prev_full_sec / 60.0)})" if is_cur and elapsed_days < 7 else ""),
            },
            {
                "label": "训练负荷 TRIMP",
                "val": f"{int(tot_trimp)}",
                "sub": (f"{cmp_tag} {'+' if (delta_trimp_pct or 0) >= 0 else ''}{delta_trimp_pct}%" if delta_trimp_pct is not None else f"上周 {int(prev_full_trimp)}"),
            },
            {
                "label": "课表执行率",
                "val": f"{comp_rate}%" if comp_rate is not None else f"{len(w_acts)} 练",
                "sub": f"已成 {done_n}/{due_n} · 待练 {pending_n}" if wk_plans else "自由训练周",
            },
            {
                "label": "无冲击有氧占比",
                "val": f"{wk_low_imp_pct}%",
                "sub": f"跑量 {run_km_wk}km · 力量 {strength_n_wk}次",
            },
            {
                "label": "周均睡眠",
                "val": f"{avg_slp_h}h" if avg_slp_h else "—",
                "sub": f"均分 {avg_slp_sc or '--'}" + (f" · 上周 {prev_slp_h}h" if prev_slp_h else ""),
            },
            {
                "label": "周均 HRV / RHR",
                "val": f"{avg_hrv or '--'} ms",
                "sub": f"RHR {avg_rhr or '--'} bpm" + (f" (上周 {prev_hrv or '--'}ms)" if prev_hrv else ""),
            },
        ]

        return {
            "week_key": wk_key,
            "date_span": span_lbl,
            "is_current": is_cur,
            "tab_label": f"本周 {span_lbl}" if is_cur else (f"上周 {span_lbl}" if w_mon == week_start - timedelta(days=7) else f"{wk_key[5:]} ({span_lbl})"),
            "badge_text": badge_txt,
            "badge_level": badge_lvl,
            "headline": headline,
            "kpis": kpis,
            "structure": structure,
            "daily_rows": daily_rows,
            "plan_items": plan_items,
            "insights": [ins_1, ins_2, ins_3, ins_4],
        }

    weekly_reports_list = [_summarize_one_week(week_start - timedelta(days=7 * w_off)) for w_off in range(5)]
    default_wk_idx = 0 if (len([a for a in real_acts_all if a["date"] >= week_start.strftime("%Y-%m-%d")]) >= 2 or today_date.weekday() >= 2) else 1
    weekly_analysis = {
        "default_week_key": weekly_reports_list[default_wk_idx]["week_key"],
        "weeks": weekly_reports_list,
    }

    strength_gap = max(0, strength_target_28d - strength_count_28d)

    # ===== Bilateral Knee & Injury Real-Time Load Guardrail =====
    cutoff_7d = (today_date - timedelta(days=6)).strftime("%Y-%m-%d")
    cutoff_28d_today = (today_date - timedelta(days=27)).strftime("%Y-%m-%d")
    acts_7d = [a for a in act_rows if a["date"] >= cutoff_7d]
    acts_28d_now = [a for a in act_rows if a["date"] >= cutoff_28d_today]

    run_km_7d = round(
        sum((a.get("distance_m") or 0) for a in acts_7d if a["category"] in ("running", "trail")) / 1000.0, 1
    )
    run_km_28d_wk_avg = round(
        sum((a.get("distance_m") or 0) for a in acts_28d_now if a["category"] in ("running", "trail")) / 1000.0 / 4.0, 1
    )
    run_spike_ratio = round(run_km_7d / max(5.0, run_km_28d_wk_avg), 2) if run_km_28d_wk_avg > 0 else 0.0

    run_sec_7d = sum((a.get("duration_sec") or 0) for a in acts_7d if a["category"] in ("running", "trail"))
    low_imp_sec_7d = sum((a.get("duration_sec") or 0) for a in acts_7d if a["category"] in ("cycling", "swimming"))
    tot_aero_7d = run_sec_7d + low_imp_sec_7d
    low_impact_pct = int(round(low_imp_sec_7d / tot_aero_7d * 100)) if tot_aero_7d > 0 else 100

    last_run = next((a for a in act_rows if a["category"] in ("running", "trail")), None)
    days_since_run = (
        (today_date - datetime.strptime(last_run["date"], "%Y-%m-%d").date()).days if last_run else None
    )

    latest_inj_log = injury_log_rows[0] if injury_log_rows else {
        "date": today_iso_str,
        "left_pain": 2,
        "right_pain": 2,
        "swelling": "无",
        "stiffness": "轻微",
        "rehab_done": 0,
        "note": "",
    }
    max_pain = max(int(latest_inj_log.get("left_pain") or 0), int(latest_inj_log.get("right_pain") or 0))
    if max_pain >= 5:
        impact_verdict = "暂停跑步冲击 · 仅游/骑与康复"
        impact_level = "red"
    elif run_spike_ratio > 1.25 or max_pain >= 3:
        impact_verdict = "控制跑量与配速 · 跑一休一护膝"
        impact_level = "amber"
    else:
        impact_verdict = "冲击负荷平稳 · 可按计划轻松跑"
        impact_level = "green"

    # ===== Daily Body Status Analysis + Sleep Analysis (Side-by-Side next to Schedule) =====
    sleep_h_txt = f"{sleep_total // 60}h {sleep_total % 60:02d}m"
    deep_pct = int(round(sleep_deep / max(1, sleep_total) * 100))
    rem_pct = int(round(sleep_rem / max(1, sleep_total) * 100))
    core_pct = max(0, 100 - deep_pct - rem_pct)
    sleep_eff_val = round(float(latest.get("sleep_efficiency") or 98.0), 1)
    sleep_stress_val = latest.get("sleep_stress")

    if sleep_score >= 80 and sleep_total >= 400:
        sleep_tag = f"睡眠优良 · {sleep_score} 分"
        sleep_level = "green"
        sleep_headline = f"昨晚总睡眠 {sleep_h_txt}（{latest.get('sleep_start') or '00:32'} → {latest.get('sleep_end') or '07:30'}），睡眠效率 {sleep_eff_val}%，近 3 晚均分 {sleep_3d_avg}。"
    elif sleep_score >= 68:
        sleep_tag = f"睡眠尚可 · {sleep_score} 分"
        sleep_level = "amber"
        sleep_headline = f"昨晚总睡眠 {sleep_h_txt}（{latest.get('sleep_start') or '--'} → {latest.get('sleep_end') or '--'}），睡眠效率 {sleep_eff_val}%，近 3 晚均分 {sleep_3d_avg}。"
    else:
        sleep_tag = f"睡眠欠佳 · {sleep_score} 分"
        sleep_level = "red"
        sleep_headline = f"昨晚总睡眠仅 {sleep_h_txt}（评分 {sleep_score}），深层生理修复时间偏短，近 3 晚均分 {sleep_3d_avg}。"

    deep_eval = "深睡占比充沛（肌肉与组织修复佳）" if deep_pct >= 17 else ("深睡占比适中" if deep_pct >= 12 else "深睡偏少（身体疲劳消退较慢）")
    rem_eval = "REM 充足（中枢神经恢复良好）" if rem_pct >= 20 else "REM 适中"
    sleep_stage_note = f"深睡 {sleep_deep}m ({deep_pct}%) · 核心浅睡 {sleep_core}m ({core_pct}%) · REM {sleep_rem}m ({rem_pct}%) —— {deep_eval}，{rem_eval}。"
    sleep_autonomic_note = (
        f"睡眠均心率 {round(shr_b['current'])} bpm（基线 {shr_b['baseline']:.1f}），夜间血氧 {spo2_b['current']:.1f}%"
        + (f"，夜间睡眠压力 {round(float(sleep_stress_val))}/100" if sleep_stress_val is not None else "")
        + ("，夜间心率偏高提示睡前仍有残余代谢负荷。" if shr_b["delta"] > 1.8 else "，夜间副交感神经恢复平稳。")
    )

    hrv_diff = hrv_b["current"] - hrv_b["baseline"]
    if hrv_diff >= -1.5 and energy_bank >= 65:
        body_verdict = f"夜间 HRV {hrv_b['current']:.0f} ms 稳居 14 天基线（{hrv_b['baseline']:.0f} ms）区间，静息心率 {round(rhr_b['current'])} bpm；当前实时精力储备 {energy_bank}%、训练准备指数 {readiness_score}，体能储备 CTL {cur_pmc['ctl']:.1f}（TSB {cur_pmc['tsb']:+.1f}），整体恢复充沛。"
    elif hrv_diff >= -5.0:
        body_verdict = f"夜间 HRV {hrv_b['current']:.0f} ms 较 14 天基线（{hrv_b['baseline']:.0f} ms）略偏低，静息心率 {round(rhr_b['current'])} bpm；实时精力储备 {energy_bank}%、训练准备指数 {readiness_score}（预计恢复 {recovery_hours}h），体能 CTL {cur_pmc['ctl']:.1f} / TSB {cur_pmc['tsb']:+.1f}，自主神经处于温和恢复期。"
    else:
        body_verdict = f"夜间 HRV {hrv_b['current']:.0f} ms 明显低于个人基线（{hrv_b['baseline']:.0f} ms），实时精力储备 {energy_bank}%、准备指数 {readiness_score}，交感神经疲劳尚未完全消退。"

    # Load latest structured physical exam profile (2026-12-30+) for dynamic training & recovery guardrails
    try:
        medical_checkup = json.loads(get_setting("medical_checkup") or "{}")
    except Exception:
        medical_checkup = {}
    mc_flags = medical_checkup.get("flags") or {}

    today_plan_list = planned_by_date.get(today_iso_str, [])
    tomorrow_iso_str = (today_date + timedelta(days=1)).strftime("%Y-%m-%d")
    tomorrow_plan_list = planned_by_date.get(tomorrow_iso_str, [])
    today_plan_str = " + ".join(p["title"] for p in today_plan_list) if today_plan_list else "休息 / 主动恢复"
    tmr_hard_note = ""
    if tomorrow_plan_list:
        tmr_titles = " / ".join(p["title"] for p in tomorrow_plan_list)
        tmr_hard_note = f"同时为明日计划「{tmr_titles}」留足恢复窗口。"

    # Check ALL completed workouts today (supports 1, 2, 3+ multi-sport sessions!)
    today_completed_raw = sorted(
        [a for a in act_rows if a["date"] == today_iso_str],
        key=lambda x: x.get("start_time") or "",
    )

    # Build dynamic medical-report-grounded coaching reminder for today
    today_cats = {a.get("category") for a in today_completed_raw} | {p.get("category") for p in today_plan_list}
    med_notes: List[str] = []
    if mc_flags.get("wbc_low") and (sleep_total < 360 or readiness_score < 58 or sum(float(a.get("trimp") or 0) for a in today_completed_raw) >= 150):
        med_notes.append(f"免疫护栏：体检白细胞({mc_flags.get('wbc_val', 3.37)})/中性粒({mc_flags.get('neut_val', 1.73)})偏低，低睡或大负荷后切忌连续硬顶高强度，防上呼吸道感染")
    if "cycling" in today_cats and (mc_flags.get("cervical_calcification") or mc_flags.get("prostate_calcification")):
        med_notes.append("骑行防护：结合项韧带钙化与前列腺钙化灶，每15–20分钟抬头放松颈部并起身摇车减压")
    if "swimming" in today_cats and mc_flags.get("rhinitis_pharyngitis"):
        med_notes.append("泳后养护：合并变应性鼻炎/慢性咽炎，游后建议生理盐水洗鼻减轻氯水刺激")
    if ("running" in today_cats or "trail" in today_cats) and (mc_flags.get("ibil_high") or mc_flags.get("rhinitis_pharyngitis")):
        med_notes.append("冬跑补水：间接胆红素17.0↑提示避免长时间空腹硬跑并保证补水，冷空气下注意护咽")
    if not med_notes and medical_checkup:
        med_notes.append("2026-12-30体检基线已接入：心肺/糖脂代谢优秀，优先跟进甲状腺左叶4a结节(10.3×7.3mm)三甲复查及血常规2–4周复查")
    daily_medical_note = "；".join(med_notes[:2]) + "。" if med_notes else ""

    if today_completed_raw:
        cat_icon_map = {"running": "🏃", "trail": "⛰️", "cycling": "🚴", "swimming": "🏊", "strength": "🏋️", "walking": "🚶"}
        cat_cn_map = {"running": "跑步", "trail": "越野", "cycling": "骑行", "swimming": "游泳", "strength": "力量", "walking": "步行"}
        completed_reviews = []
        tot_trimp_today = 0.0
        tot_dur_sec_today = 0
        has_impact_run = False

        for act in today_completed_raw:
            cat = act.get("category") or "other"
            if cat in ("running", "trail"):
                has_impact_run = True
            icon = cat_icon_map.get(cat, "🏅")
            cat_cn = cat_cn_map.get(cat, "综合")
            dist_m = float(act.get("distance_m") or 0)
            dur_s = int(act.get("duration_sec") or 0)
            tot_dur_sec_today += dur_s
            trimp_v = float(act.get("trimp") or 0)
            tot_trimp_today += trimp_v
            avg_hr = round(float(act["avg_hr"])) if act.get("avg_hr") else None
            max_hr_a = round(float(act["max_hr"])) if act.get("max_hr") else None
            avg_pwr = round(float(act["avg_power"])) if act.get("avg_power") else None
            ae_te = round(float(act["aerobic_te"]), 1) if act.get("aerobic_te") else None
            an_te = round(float(act["anaerobic_te"]), 1) if act.get("anaerobic_te") else None
            dur_txt = format_duration_hm(dur_s / 60.0)
            if cat == "swimming" and dist_m > 0:
                dist_txt = f"{int(round(dist_m)):,} m"
            elif dist_m > 0:
                dist_txt = f"{dist_m / 1000.0:.1f} km"
            else:
                dist_txt = ""

            # Build per-session Garmin + Strava physiological evaluation
            metrics_bits = [x for x in [dist_txt, dur_txt] if x]
            if avg_hr:
                metrics_bits.append(f"心率 {avg_hr}/{max_hr_a or '--'} bpm")
            if avg_pwr:
                metrics_bits.append(f"均功 {avg_pwr}W")
            if ae_te is not None:
                te_txt = f"有氧TE {ae_te}" + (f" / 无氧TE {an_te}" if an_te and an_te >= 0.5 else "")
                metrics_bits.append(te_txt)
            metrics_bits.append(f"TRIMP {trimp_v:.0f}")

            # Smart training quality insight per workout
            if cat == "cycling" and ((an_te and an_te >= 2.0) or (ae_te and ae_te >= 3.8) or (max_hr_a and max_hr_a >= lthr_bpm)):
                verdict_line = f"高强度心肺刺激非常到位（峰值心率 {max_hr_a or '--'} bpm 触及阈值/VO₂max 区间，有氧 TE {ae_te or '--'}），高质量完成主课负荷。"
            elif cat == "swimming" and dist_m >= 3000:
                verdict_line = f"长距离耐力游表现出色（{int(round(dist_m)):,} m · 均心率稳控在 {avg_hr or '--'} bpm），零关节冲击下高效累积有氧容量。"
            elif cat == "swimming":
                verdict_line = f"泳池技术与有氧巡航衔接顺畅（均心率 {avg_hr or '--'} bpm），对下肢与双膝恢复极度友好。"
            elif cat in ("running", "trail") and avg_hr and avg_hr <= 145:
                verdict_line = f"心率控制优秀（均心率 {avg_hr} bpm 稳居有氧区间），有效积累跑量同时控制了右膝冲击压力。"
            elif cat in ("running", "trail"):
                verdict_line = f"跑步强度偏中高（均心率 {avg_hr or '--'} bpm），跑后次日注意观察右膝饱满度与晨僵反应。"
            elif cat == "strength":
                verdict_line = "核心与下肢稳定力量补强到位，有助于分担膝关节冲击并提升爬坡与踩踏经济性。"
            else:
                verdict_line = f"稳定完成 {cat_cn} 课表（TRIMP {trimp_v:.0f}），对整体体能储备形成正向贡献。"

            completed_reviews.append(
                {
                    "icon": icon,
                    "name": act.get("name") or cat_cn,
                    "category": cat,
                    "source": (act.get("source") or "garmin").upper(),
                    "metrics": " · ".join(metrics_bits),
                    "comment": verdict_line,
                }
            )

        n_done = len(completed_reviews)
        tot_dur_txt = format_duration_hm(tot_dur_sec_today / 60.0)
        if tot_trimp_today >= 180:
            intensity_tag = f"已完成 {n_done} 项 · 高负荷日 (TRIMP {tot_trimp_today:.0f})"
            intensity_level = "red"
            load_eval = f"今日累计完成 {n_done} 项训练（总时长 {tot_dur_txt}，总负荷 TRIMP {tot_trimp_today:.0f}），属于高负荷大课日！"
        elif tot_trimp_today >= 90:
            intensity_tag = f"已完成 {n_done} 项 · 充实训练 (TRIMP {tot_trimp_today:.0f})"
            intensity_level = "green"
            load_eval = f"今日完成 {n_done} 项训练（总时长 {tot_dur_txt}，总负荷 TRIMP {tot_trimp_today:.0f}），有氧与体能刺激充实。"
        else:
            intensity_tag = f"已完成 {n_done} 项 · 轻松恢复 (TRIMP {tot_trimp_today:.0f})"
            intensity_level = "green"
            load_eval = f"今日完成 {n_done} 项轻中度训练（总时长 {tot_dur_txt}，TRIMP {tot_trimp_today:.0f}），负荷可控。"

        knee_note = (
            "今日全程为无冲击项目（骑行/游泳），在拉满训练容量的同时完美避开了右膝骨髓水肿冲击；"
            if not has_impact_run
            else "今日包含跑步冲击，睡前可做股四头肌放松并留意次日右膝肿胀感；"
        )
        intensity_advice = f"{load_eval}{knee_note}今晚重点补充足量碳水与优质蛋白并保证 7.5h+ 睡眠。{tmr_hard_note}"

        daily_brief = {
            "mode": "completed_review",
            "card_title": f"已完成训练点评（今日 {n_done} 项 · Garmin + Strava）",
            "intensity_tag": intensity_tag,
            "intensity_level": intensity_level,
            "body_summary": body_verdict,
            "intensity_advice": intensity_advice,
            "completed_reviews": completed_reviews,
            "today_plan_title": today_plan_str,
            "sleep_tag": sleep_tag,
            "sleep_level": sleep_level,
            "sleep_headline": sleep_headline,
            "sleep_stage_note": sleep_stage_note,
            "sleep_autonomic_note": sleep_autonomic_note,
            "medical_note": daily_medical_note,
        }
    else:
        if max_pain >= 5:
            intensity_tag = "停跑护膝 · 仅无冲击恢复"
            intensity_level = "red"
            intensity_advice = f"双膝痛感偏高（{max_pain}/10），建议暂停跑步冲击，将今日「{today_plan_str}」替换为泳池自由泳或超轻松平路高踏频骑行（RPE 2）。"
        elif readiness_score >= 78 and energy_bank >= 68:
            intensity_tag = "状态良好 · 可按计划足量执行"
            intensity_level = "green"
            intensity_advice = f"当前恢复度与体能储备匹配，今日「{today_plan_str}」可按计划正常完成，注意步频 178+ 或踏频 90+ 保护右膝。{tmr_hard_note}"
        elif readiness_score >= 55:
            intensity_tag = "建议中低强度 · 控心率稳态完成"
            intensity_level = "amber"
            intensity_advice = f"结合准备指数 {readiness_score} 与精力储备 {energy_bank}%，今日「{today_plan_str}」建议控制在有氧稳区（Z1–Z2 下限，心率 ≤142 bpm、体感 2–3），切勿盲目提速或加量。{tmr_hard_note}"
        else:
            intensity_tag = "建议降阶减量 · 主动恢复优先"
            intensity_level = "red"
            intensity_advice = f"今日准备指数（{readiness_score}）与精力储备（{energy_bank}%）偏低，建议将今日「{today_plan_str}」缩减 25%–30% 时长或改为纯轻松散步/拉伸恢复。{tmr_hard_note}"

        daily_brief = {
            "mode": "pre_workout_advice",
            "card_title": "今日身体状态分析与训练强度建议",
            "intensity_tag": intensity_tag,
            "intensity_level": intensity_level,
            "body_summary": body_verdict,
            "intensity_advice": intensity_advice,
            "completed_reviews": [],
            "today_plan_title": today_plan_str,
            "sleep_tag": sleep_tag,
            "sleep_level": sleep_level,
            "sleep_headline": sleep_headline,
            "sleep_stage_note": sleep_stage_note,
            "sleep_autonomic_note": sleep_autonomic_note,
            "medical_note": daily_medical_note,
        }

    injury_tracker = {
        "left_knee": injury_prof_rows.get("left_knee", {}),
        "right_knee": injury_prof_rows.get("right_knee", {}),
        "latest_log": latest_inj_log,
        "logs_history": list(reversed(injury_log_rows[:14])),
        "biomechanics": {
            "run_km_7d": run_km_7d,
            "run_km_wk_avg": run_km_28d_wk_avg,
            "run_spike_ratio": run_spike_ratio,
            "low_impact_pct": low_impact_pct,
            "strength_28d": strength_count_28d,
            "days_since_run": days_since_run,
            "verdict": impact_verdict,
            "verdict_level": impact_level,
        },
    }

    tech_focus_list = []
    for tf in tech_focus_rows:
        try:
            secs = json.loads(tf.get("sections_json") or "[]")
        except Exception:
            secs = []
        tech_focus_list.append(
            {
                "id": tf["id"],
                "sport_key": tf["sport_key"],
                "sport_label": tf["sport_label"],
                "title": tf["title"],
                "mantra_html": tf["mantra_html"],
                "sections": secs,
                "updated_at": (tf.get("updated_at") or "")[:10],
            }
        )

    # Body composition & scale trend history
    body_comp_history = []
    for bc in body_comp_rows:
        try:
            seg = json.loads(bc.get("seg_json") or "{}")
        except Exception:
            seg = {}
        body_comp_history.append(
            {
                "date": bc["date"],
                "label": bc["date"][5:],
                "measured_at": bc.get("measured_at") or bc["date"],
                "weight_kg": bc.get("weight_kg"),
                "body_score": bc.get("body_score"),
                "bmi": bc.get("bmi"),
                "body_fat_pct": bc.get("body_fat_pct"),
                "skeletal_muscle_kg": bc.get("skeletal_muscle_kg"),
                "visceral_fat": bc.get("visceral_fat"),
                "bmr_kcal": bc.get("bmr_kcal"),
                "water_pct": bc.get("water_pct"),
                "protein_pct": bc.get("protein_pct"),
                "bone_mass_kg": bc.get("bone_mass_kg"),
                "lean_mass_kg": bc.get("lean_mass_kg"),
                "smi": bc.get("smi"),
                "whr": bc.get("whr"),
                "body_age": bc.get("body_age"),
                "seg": seg,
                "note": bc.get("note") or "",
            }
        )
    latest_bc = body_comp_history[-1] if body_comp_history else None
    prev_bc = body_comp_history[-2] if len(body_comp_history) >= 2 else None
    w_per_kg = (
        round(float(cycling_ftp) / float(latest_bc["weight_kg"]), 2)
        if (latest_bc and latest_bc.get("weight_kg") and cycling_ftp)
        else None
    )
    body_comp_payload = {
        "latest": latest_bc,
        "history": body_comp_history[-30:],
        "w_per_kg": w_per_kg,
        "deltas": {
            "weight_kg": round(latest_bc["weight_kg"] - prev_bc["weight_kg"], 1) if (latest_bc and prev_bc and latest_bc.get("weight_kg") and prev_bc.get("weight_kg")) else None,
            "body_fat_pct": round(latest_bc["body_fat_pct"] - prev_bc["body_fat_pct"], 1) if (latest_bc and prev_bc and latest_bc.get("body_fat_pct") and prev_bc.get("body_fat_pct")) else None,
            "skeletal_muscle_kg": round(latest_bc["skeletal_muscle_kg"] - prev_bc["skeletal_muscle_kg"], 1) if (latest_bc and prev_bc and latest_bc.get("skeletal_muscle_kg") and prev_bc.get("skeletal_muscle_kg")) else None,
            "visceral_fat": round(latest_bc["visceral_fat"] - prev_bc["visceral_fat"], 1) if (latest_bc and prev_bc and latest_bc.get("visceral_fat") and prev_bc.get("visceral_fat")) else None,
        },
    }

    return {
        "meta": {
            "athlete_name": athlete_name,
            "latest_health_date": latest_date,
            "data_cutoff": last_cutoff,
            "total_activities": total_activities,
            "last_sync_clock": last_sync_clock,
            "data_mode": data_mode,
            "sources": sources,
            "profile": profile,
        },
        "overview": {
            "weekly_analysis": weekly_analysis,
            "medical_checkup": medical_checkup,
            "body_composition": body_comp_payload,
            "daily_brief": daily_brief,
            "tech_focus": tech_focus_list,
            "injury_tracker": injury_tracker,
            "training_calendar": {
                "today": today_iso_str,
                "today_weekday": weekday_cn[today_date.weekday()],
                "today_workouts": planned_by_date.get(today_iso_str, []),
                "today_completed": completed_by_date.get(today_iso_str, []),
                "week_days": week_days,
                "upcoming": upcoming_planned,
            },
            "recovery": {
                "pct": recovery_pct,
                "state": recovery_label,
                "sleep_hr": round(shr_b["current"]),
                "hrv_ms": round(hrv_b["current"], 1),
                "delta_sleep_hr": f"{shr_b['delta']:+.1f} bpm",
            },
            "sleep": {
                "score": sleep_score,
                "duration_upper": f"{sleep_total // 60}H {sleep_total % 60:02d}M",
                "duration_Display": f"{sleep_total // 60}h {sleep_total % 60:02d}m",
                "window": f"{latest.get('sleep_start') or '00:32'} - {latest.get('sleep_end') or '07:30'}",
                "window_arrow": f"{latest.get('sleep_start') or '00:32'} → {latest.get('sleep_end') or '07:30'}",
                "efficiency": round(float(latest.get("sleep_efficiency") or 98.2), 1),
                "wake_up_min": int(latest.get("wake_up_latency_min") or 65),
                "deep_min": sleep_deep,
                "core_min": sleep_core,
                "rem_min": sleep_rem,
                "awake_min": sleep_awake,
                "total_min": sleep_total,
                "history_14d": sleep_14d,
            },
            "strain": {
                "pct": strain_pct,
                "steps": yest_steps,
                "active_kcal": yest_kcal,
                "exercise_min": yest_ex_min,
                "today_pct": today_strain_pct,
                "today_steps": today_steps,
            },
            "energy_bank": {
                "pct": energy_bank,
                "rhr": round(rhr_b["current"]),
                "vo2max": primary_vo2max,
                "suggest_lo": sug_lo,
                "suggest_hi": sug_hi,
                "today_pct": today_strain_pct,
                "advice": sug_advice,
            },
            "readiness": {
                "score": readiness_score,
                "source_tag": "Garmin",
                "badge": ready_badge,
                "recovery_hours": recovery_hours,
                "state": ready_state,
                "description": ready_desc,
                "contributors": contributors,
            },
            "running_fitness": {
                "score": fitness_index,
                "engine_tag": "Multi-Sport",
                "badge": f"{sport_tier} · 巅峰 {peak_fitness_index}",
                "short_badge": sport_tier,
                "effective_vdot": effective_vdot,
                "cycling_ftp": cycling_ftp,
                "total_hours_6w": cur_ms["total_hours"],
                "sessions_6w": cur_ms["sessions"],
                "top_sport": top_sport,
                "peak_year": peak_year,
                "peak_vdot": peak_vdot,
                "peak_score": peak_fitness_index,
                "summary": f"近6周主项为{top_sport}（共 {cur_ms['total_hours']}h），当前综合运动指数为巅峰的 {peak_ratio_pct}%，短板在{bottleneck_name}。",
                "ctl": cur_pmc["ctl"],
                "atl": cur_pmc["atl"],
                "tsb": f"{cur_pmc['tsb']:+.1f}",
                "tsb_num": cur_pmc["tsb"],
                "pred_fm": pred_map["fm"]["predicted_time"],
                "pred_10k": pred_map["10k"]["predicted_time"],
            },
            "vitals_radar": {
                "window_nights": min(14, len(baseline_pool)),
                "has_wrist_temp": has_wrist_temp,
                "items": [
                    {
                        "key": "rhr",
                        "title": "静息心率 RHR",
                        "value": f"{round(rhr_b['current'])}",
                        "unit": "bpm",
                        "baseline": f"{round(rhr_b['baseline'])}",
                        "delta": f"{round(rhr_b['delta']):+d}",
                        "dot_pct": rhr_b["dot_pct"],
                        "status": rhr_b["status"],
                        "status_level": rhr_b["status_level"],
                    },
                    {
                        "key": "hrv",
                        "title": "夜间 HRV",
                        "value": f"{hrv_b['current']:.1f}",
                        "unit": "ms",
                        "baseline": f"{hrv_b['baseline']:.1f}",
                        "delta": f"{hrv_b['delta']:+.1f}",
                        "dot_pct": hrv_b["dot_pct"],
                        "status": hrv_b["status"],
                        "status_level": hrv_b["status_level"],
                    },
                    {
                        "key": "sleep_hr",
                        "title": "睡眠均心率",
                        "value": f"{round(shr_b['current'])}",
                        "unit": "bpm",
                        "baseline": f"{shr_b['baseline']:.1f}",
                        "delta": f"{shr_b['delta']:+.1f}",
                        "dot_pct": shr_b["dot_pct"],
                        "status": shr_b["status"],
                        "status_level": shr_b["status_level"],
                    },
                    fourth_vital_card,
                    {
                        "key": "resp_rate",
                        "title": "夜间呼吸率",
                        "value": f"{resp_b['current']:.2f}",
                        "unit": "次/分",
                        "baseline": f"{resp_b['baseline']:.2f}",
                        "delta": f"{resp_b['delta']:+.1f}",
                        "dot_pct": resp_b["dot_pct"],
                        "status": resp_b["status"],
                        "status_level": resp_b["status_level"],
                    },
                    {
                        "key": "spo2",
                        "title": "夜间血氧 SpO2",
                        "value": f"{spo2_b['current']:.1f}",
                        "unit": "%",
                        "baseline": f"{spo2_b['baseline']:.1f}",
                        "delta": f"{spo2_b['delta']:+.1f}",
                        "dot_pct": spo2_b["dot_pct"],
                        "status": spo2_b["status"],
                        "status_level": spo2_b["status_level"],
                    },
                ],
            },
        },
        "athletic": {
            "top_cards": {
                "dual_watch": bool(icloud_active),
                "primary_vo2max": primary_vo2max,
                "vo2max_aw": vo2max_aw,
                "vo2max_garmin": vo2max_garmin,
                "vo2max_cycling": vo2max_cycling,
                "vo2max_percentile": "前 5%" if primary_vo2max >= 53 else "前 15%",
                "lthr_bpm": lthr_bpm,
                "lt_pace": format_pace(lt_pace_sec),
                "cycling_ftp": cycling_ftp,
                "strava_ftp": strava_ftp,
                "strength_28d_count": strength_count_28d,
                "strength_28d_min": strength_min_28d,
                "strength_28d_target": strength_target_28d,
                "strength_28d_gap": strength_gap,
                "elev_avg_m": round(elev_28d_per_run, 1),
            },
            "radar_4d": {
                "ef_current": current_ef,
                "ef_peak": peak_ef,
                "peak_year": peak_year,
                "total_hours_6w": cur_ms["total_hours"],
                "sessions_6w": cur_ms["sessions"],
                "axes": radar_axes,
            },
            "readiness_28d": readiness_28d,
            "pmc_90d": pmc_90d,
            "race_predictions": race_predictions,
            "race_pred_basis": race_pred_basis,
        },
        "vitals_history": vitals_30d,
        "activities": formatted_activities,
    }
