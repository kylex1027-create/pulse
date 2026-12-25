import math
import random
from datetime import datetime, timedelta

from .database import (
    get_conn,
    set_setting,
    upsert_activity,
    upsert_daily_health,
)


def ensure_seed_data() -> None:
    conn = get_conn()
    count = conn.execute("SELECT COUNT(*) AS c FROM daily_health").fetchone()["c"]
    conn.close()
    if count > 0:
        return

    rng = random.Random(20261223)

    # Set default athlete profile calibrated to PULSE reference
    set_setting(
        "athlete_profile",
        {
            "name": "方科",
            "max_hr": 190,
            "resting_hr": 52,
            "lthr_bpm": 164,
            "lt_pace_sec": 283,  # 4:43/km
            "vo2max_aw": 57.2,
            "vo2max_garmin": 52.6,
            "peak_year": "2024",
            "peak_vdot": 50.9,
            "peak_fitness_index": 90,
            "peak_ef": 1.448,
            "strength_target_28d": 8,
            "initial_ctl": 31.0,
            "initial_atl": 29.0,
            "current_ef_override": 1.379,
            "fitness_engine_label": "COROS EvoLab",
            "peak_radar": {
                "aerobic": 96,
                "threshold": 91,
                "endurance": 92,
                "hill_leg": 82,
            },
        },
    )
    set_setting("total_activities_count", 1234)
    set_setting("last_data_cutoff", "2026-12-23 09:29")
    set_setting("last_sync_clock", "09:37")

    # Seed Personal Bests
    conn = get_conn()
    pbs = [
        ("5k", "5K", 5000.0, 18 * 60 + 37, "2022-11", "场地 5000m 计时测试", "strava"),
        ("10k", "10K", 10000.0, 39 * 60 + 45, "2022-10", "城市 10K 精英赛", "strava"),
        ("hm", "半马", 21097.5, 1 * 3600 + 28 * 60 + 31, "2024-03", "春季半程马拉松 PB", "garmin"),
        ("fm", "全马", 42195.0, 3 * 3600 + 7 * 60 + 49, "2024-03", "无锡马拉松 全马 PB", "garmin"),
    ]
    with conn:
        for pb in pbs:
            conn.execute(
                """
                INSERT OR REPLACE INTO personal_bests
                (distance_key, label, distance_m, time_sec, achieved_date, activity_name, source)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                pb,
            )
    conn.close()

    # Anchor date: 2026-12-23 (matching reference latest date, with 150 days of realistic PMC history)
    anchor_dt = datetime(2026, 12, 23)
    start_dt = anchor_dt - timedelta(days=149)

    # Craft realistic 150-day activity history so 90-day PMC curve matches CTL ~37.3, ATL ~36.9, TSB +0.4
    # including a late-November half-marathon / long hard effort spike around 11/28!
    run_titles = [
        ("晨间有氧稳态跑", "running"),
        ("夜跑轻松恢复 Z2", "running"),
        ("节奏跑 4:38 配速课", "running"),
        ("阈值巡航间歇 4x2km", "running"),
        ("周末长距离有氧耐力跑", "running"),
    ]

    act_idx = 1
    for i in range(150):
        cur_dt = start_dt + timedelta(days=i)
        d_str = cur_dt.strftime("%Y-%m-%d")
        dow = cur_dt.weekday()  # 0 Mon .. 6 Sun
        days_before_end = 149 - i

        # Special workouts in recent 35 days to reproduce realistic PMC spike & final CTL 37.3 / ATL 36.9
        trimp_target = 0.0
        cat = "running"
        title = "有氧轻松跑"
        dist_m = 0.0
        dur_sec = 0
        elev_m = 18.0
        avg_hr = 145.0
        src = "garmin+strava"

        if cur_dt == datetime(2026, 11, 28):
            # Big long race / 32km progression spike visible on PMC chart around 11/28
            trimp_target = 460.0
            title = "秋季长距离渐进 LSD 32km"
            cat = "running"
            dist_m = 32200.0
            dur_sec = int(32.2 * 288)
            elev_m = 16.0
            avg_hr = 161.0
        elif cur_dt in (datetime(2026, 12, 3), datetime(2026, 12, 14)):
            # Only 2 strength workouts in last 28 days (matching "28天力量训练 2次 / 目标8次")
            trimp_target = 42.0
            title = "核心与下肢力量训练"
            cat = "strength"
            dist_m = 0.0
            dur_sec = 2700 if cur_dt.day == 3 else 2400
            elev_m = 0.0
            avg_hr = 124.0
            src = "icloud+garmin"
        elif days_before_end == 0:
            # 2026-12-23 / yesterday workout TRIMP 77, 75 min
            trimp_target = 77.0
            title = "稳态有氧跑 + 节奏收尾"
            cat = "running"
            dist_m = 14800.0
            dur_sec = 75 * 60
            elev_m = 13.8
            avg_hr = 149.0
        elif days_before_end == 1:
            trimp_target = 42.0
            title = "晨间有氧轻松跑 9.5km"
            cat = "running"
            dist_m = 9500.0
            dur_sec = 49 * 60
            elev_m = 12.0
            avg_hr = 142.0
        elif days_before_end == 3:
            trimp_target = 48.0
            title = "有氧巡航跑 10.5km"
            cat = "running"
            dist_m = 10500.0
            dur_sec = 52 * 60
            elev_m = 14.0
            avg_hr = 150.0
        elif days_before_end in (2, 4, 5, 6):
            # Taper / brief rest around 12/17 - 12/21 so TSB rebounds cleanly to +0.4
            trimp_target = 0.0 if days_before_end in (4, 5, 6) else 19.0
            if trimp_target > 0:
                title = "恢复慢跑 5.5km"
                dist_m = 5500.0
                dur_sec = 30 * 60
                elev_m = 11.0
                avg_hr = 135.0
        else:
            # Normal weekly training pattern ramping slowly from Sep to Nov
            phase_mult = 0.72 if i < 65 else (1.08 if i < 118 else 0.92)
            if dow in (1, 3):  # Tue, Thu
                trimp_target = round(rng.uniform(44, 62) * phase_mult, 1)
                title, cat = run_titles[i % 3]
                dist_m = round(trimp_target * 175, -1)
                dur_sec = int((dist_m / 1000.0) * rng.uniform(295, 318))
                avg_hr = round(rng.uniform(142, 153))
                elev_m = round(rng.uniform(10, 24), 1)
            elif dow == 5:  # Sat
                if i < 122 and i % 3 == 0:
                    trimp_target = 36.0
                    title = "基础力量与稳定性训练"
                    cat = "strength"
                    dist_m = 0.0
                    dur_sec = 2400
                    avg_hr = 121.0
                    src = "icloud"
                else:
                    trimp_target = round(rng.uniform(35, 50) * phase_mult, 1)
                    title = "周末轻松有氧跑"
                    dist_m = round(trimp_target * 180, -1)
                    dur_sec = int((dist_m / 1000.0) * 312)
                    avg_hr = 141.0
            elif dow == 6:  # Sun LSD
                trimp_target = round(rng.uniform(72, 98) * phase_mult, 1)
                title = "周日长距离耐力跑 LSD"
                dist_m = round(trimp_target * 185, -1)
                dur_sec = int((dist_m / 1000.0) * rng.uniform(292, 308))
                avg_hr = round(rng.uniform(147, 155))
                elev_m = round(rng.uniform(15, 32), 1)

        if trimp_target > 0 and dur_sec > 0:
            pace_sec = (dur_sec / (dist_m / 1000.0)) if dist_m > 0 else None
            speed_m_min = (dist_m / (dur_sec / 60.0)) if dist_m > 0 else 0
            ef_val = round(speed_m_min / avg_hr, 3) if (dist_m > 0 and avg_hr > 0) else None
            vdot_est = 47.3 if cat == "running" and days_before_end <= 42 else None
            upsert_activity(
                {
                    "id": f"demo-act-{act_idx:04d}",
                    "source": src,
                    "external_id": f"demo-{act_idx}",
                    "start_time": f"{d_str}T07:15:00",
                    "date": d_str,
                    "name": title,
                    "sport_type": "Run" if cat == "running" else "WeightTraining",
                    "category": cat,
                    "duration_sec": dur_sec,
                    "moving_sec": dur_sec,
                    "distance_m": dist_m,
                    "elevation_gain_m": elev_m,
                    "avg_hr": avg_hr,
                    "max_hr": avg_hr + 17,
                    "avg_pace_sec": round(pace_sec, 1) if pace_sec else None,
                    "avg_cadence": 178 if cat == "running" else None,
                    "avg_power": 248 if cat == "running" else None,
                    "calories": int(dur_sec / 60.0 * (11.8 if cat == "running" else 6.8)),
                    "trimp": trimp_target,
                    "aerobic_te": round(min(4.8, 2.2 + trimp_target / 48.0), 1),
                    "anaerobic_te": round(0.4 if trimp_target < 70 else 1.6, 1),
                    "ef": ef_val,
                    "vdot_est": vdot_est,
                    "is_demo": 1,
                }
            )
            act_idx += 1

    # 28-day readiness curve matching Image 2 (dip around 11-29 after LSD, recovery, dip on 12-13=74, rise to 83 on 12-23)
    readiness_curve_28 = [
        89, 86, 65, 39, 63, 71, 73, 71, 80, 75, 70, 71, 77, 81,
        81, 82, 75, 74, 80, 88, 92, 94, 92, 87, 83, 77, 79, 83
    ]
    # 14-day sleep minutes matching Image 1 bottom-right bar chart (12-10 to 12-23)
    sleep_mins_14 = [
        445, 425, 365, 395, 390, 415, 405, 442, 412, 340, 385, 408, 418, 410
    ]
    sleep_scores_14 = [
        93, 90, 76, 86, 85, 89, 88, 94, 89, 73, 84, 92, 93, 91
    ]

    # Seed last 35 days of daily_health with exact 14-day baseline averages matching Image 1:
    # Baseline targets across prior 14 nights:
    # RHR ~53.0, HRV ~43.4, Sleep HR ~46.8, Wrist Temp ~36.39, Resp ~12.47, SpO2 ~94.8
    for offset in range(34, -1, -1):
        cur_dt = anchor_dt - timedelta(days=offset)
        d_str = cur_dt.strftime("%Y-%m-%d")

        if offset == 0:
            # Exact 2026-12-23 reference day values
            rec = {
                "date": d_str,
                "rhr": 52.0,
                "sleep_hr": 48.0,
                "hrv_ms": 41.6,
                "wrist_temp_c": 36.60,
                "resp_rate": 12.87,
                "spo2_pct": 93.9,
                "sleep_score": 91,
                "sleep_total_min": 410,  # 6h 50m
                "sleep_deep_min": 36,
                "sleep_core_min": 270,
                "sleep_rem_min": 105,
                "sleep_awake_min": 8,
                "sleep_start": "00:32",
                "sleep_end": "07:30",
                "sleep_efficiency": 98.2,
                "wake_up_latency_min": 65,
                "steps": 15107,
                "today_steps": 403,
                "active_kcal": 958,
                "exercise_min": 75,
                "body_battery": 76,
                "vo2max_aw": 57.2,
                "vo2max_garmin": 52.6,
                "lthr_bpm": 164,
                "lt_pace_sec": 283,
                "readiness_score": 83,
                "recovery_hours": 10,
                "strain_pct": 74,
                "recovery_pct": 74,
                "sources": ["demo"],
                "is_demo": 1,
            }
        else:
            # Oscillate symmetrically in pairs (1&2, 3&4, ..., 13&14) so 14-day mean equals exact baseline!
            sign = 1 if (offset % 2 == 0) else -1
            pair_idx = ((offset - 1) // 2) % 4
            mag = (pair_idx + 0.6) * 0.32
            rdy = readiness_curve_28[27 - offset] if offset < 28 else 80
            rec_hrs = 30 if cur_dt.strftime("%m-%d") == "12-13" else max(6, round((100 - rdy) * 0.85))
            s_min = sleep_mins_14[13 - offset] if offset < 14 else int(405 + sign * 22)
            s_score = sleep_scores_14[13 - offset] if offset < 14 else int(86 + sign * 4)

            rec = {
                "date": d_str,
                "rhr": round(53.0 + sign * mag * 1.4, 1),
                "sleep_hr": round(46.8 + sign * mag * 1.2, 1),
                "hrv_ms": round(43.4 - sign * mag * 2.6, 1),
                "wrist_temp_c": round(36.39 + sign * mag * 0.11, 2),
                "resp_rate": round(12.47 + sign * mag * 0.25, 2),
                "spo2_pct": round(94.8 - sign * mag * 0.5, 1),
                "sleep_score": s_score,
                "sleep_total_min": s_min,
                "sleep_deep_min": int(round(s_min * 0.11)),
                "sleep_core_min": int(round(s_min * 0.63)),
                "sleep_rem_min": int(round(s_min * 0.24)),
                "sleep_awake_min": 10,
                "sleep_start": "00:18",
                "sleep_end": "07:12",
                "sleep_efficiency": 97.4,
                "wake_up_latency_min": 35,
                "steps": int(10500 + sign * 2400),
                "today_steps": int(10500 + sign * 2400),
                "active_kcal": int(680 + sign * 150),
                "exercise_min": int(52 + sign * 18),
                "body_battery": int(max(45, min(95, rdy - 3))),
                "vo2max_aw": 57.2,
                "vo2max_garmin": 52.6,
                "lthr_bpm": 164,
                "lt_pace_sec": 283,
                "readiness_score": rdy,
                "recovery_hours": rec_hrs,
                "strain_pct": int(62 - sign * 12),
                "recovery_pct": int(max(42, min(94, rdy - 4))),
                "sources": ["demo"],
                "is_demo": 1,
            }
        upsert_daily_health(rec, merge_non_null=False)
