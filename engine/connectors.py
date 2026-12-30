import concurrent.futures
import csv
import io
import json
import os
import re
import shutil
import socket
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

from .analytics import compute_trimp, estimate_run_vdot, jack_daniels_vdot_from_race
from .database import (
    DATA_DIR,
    clear_demo_data_if_real_present,
    get_conn,
    get_setting,
    get_source_info,
    set_setting,
    update_source_info,
    upsert_activity,
    upsert_daily_health,
)

GARTH_DIR = os.path.join(DATA_DIR, "garth_session")
PENDING_GARMIN_CLIENTS: Dict[str, Any] = {}


def map_sport_category(sport_raw: str) -> str:
    s = (sport_raw or "").lower()
    if any(k in s for k in ("trail", "越野")):
        return "trail"
    if any(k in s for k in ("run", "jog", "跑步", "虚拟跑步", "treadmill", "track")):
        return "running"
    if any(k in s for k in ("strength", "weight", "functional", "core", "hiit", "cross", "力量", "重量", "训练")):
        return "strength"
    if any(k in s for k in ("ride", "cycl", "bike", "virtualride", "骑")):
        return "cycling"
    if any(k in s for k in ("swim", "泳")):
        return "swimming"
    if any(k in s for k in ("walk", "hike", "徒步", "步行")):
        return "walking"
    return "other"


def get_local_lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def _garmin_connectapi(client: Any, path: str) -> Any:
    """Compatible wrapper across garminconnect 0.2.x (client.garth.connectapi) and 0.3+ (client.connectapi)."""
    if hasattr(client, "connectapi"):
        return client.connectapi(path)
    if hasattr(client, "garth") and hasattr(client.garth, "connectapi"):
        return client.garth.connectapi(path)
    raise AttributeError("Garmin client exposes neither connectapi nor garth.connectapi")


# ============================================================================
# 1. GARMIN CONNECT CONNECTOR (garminconnect + garth + Web MFA + Auto-Region)
# ============================================================================
class GarminConnector:
    @staticmethod
    def _sso_step1(email: str, password: str, is_cn: bool) -> Tuple[str, Any, Dict[str, Any], str]:
        """
        Perform Step 1 of Garth SSO without blocking on stdin MFA prompt.
        Returns (status, garmin_client, signin_params, detail_title)
        where status is 'success' | 'needs_mfa' | 'failed'.
        """
        from garminconnect import Garmin
        import garth.sso as gsso

        client = Garmin(email=email, password=password, is_cn=is_cn)
        g_http = client.garth

        sso_base = f"https://sso.{g_http.domain}/sso"
        sso_embed = f"{sso_base}/embed"
        sso_embed_params = {
            "id": "gauth-widget",
            "embedWidget": "true",
            "gauthHost": sso_base,
        }
        signin_params = {
            **sso_embed_params,
            "gauthHost": sso_embed,
            "service": sso_embed,
            "source": sso_embed,
            "redirectAfterAccountLoginUrl": sso_embed,
            "redirectAfterAccountCreationUrl": sso_embed,
        }

        g_http.get("sso", "/sso/embed", params=sso_embed_params)
        g_http.get("sso", "/sso/signin", params=signin_params, referrer=True)
        csrf_token = gsso.get_csrf_token(g_http.last_resp.text)

        g_http.post(
            "sso",
            "/sso/signin",
            params=signin_params,
            referrer=True,
            data={
                "username": email,
                "password": password,
                "embed": "true",
                "_csrf": csrf_token,
            },
        )
        html_text = g_http.last_resp.text
        try:
            title = gsso.get_title(html_text)
        except Exception:
            title = "Unknown"

        if "MFA" in title:
            return "needs_mfa", client, signin_params, title

        if title == "Success":
            GarminConnector._finalize_ticket(client, html_text, is_cn)
            return "success", client, signin_params, title

        return "failed", client, signin_params, title

    @staticmethod
    def _finalize_ticket(client: Any, html_text: str, is_cn: bool) -> None:
        import garth.sso as gsso

        m = re.search(r'embed\?ticket=([^"]+)"', html_text)
        if not m:
            raise RuntimeError("未能从 Garmin SSO 响应中提取登录凭证 Ticket")
        ticket = m.group(1)
        g_http = client.garth
        g_http.oauth1_token = gsso.get_oauth1_token(ticket, g_http)
        g_http.oauth2_token = gsso.exchange(g_http.oauth1_token, g_http)

        if os.path.exists(GARTH_DIR):
            shutil.rmtree(GARTH_DIR, ignore_errors=True)
        os.makedirs(GARTH_DIR, exist_ok=True)
        g_http.dump(GARTH_DIR)
        with open(os.path.join(GARTH_DIR, "region.json"), "w", encoding="utf-8") as fh:
            json.dump({"is_cn": is_cn}, fh)

        # Hydrate Garmin profile fields (display_name, full_name, unit_system)
        client.login(tokenstore=GARTH_DIR)

    @staticmethod
    def connect_and_sync(
        email: Optional[str] = None,
        password: Optional[str] = None,
        is_cn: Optional[bool] = None,
        mfa_code: Optional[str] = None,
        days: int = 30,
        force_login: bool = False,
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Any]:
        try:
            from garminconnect import Garmin
            import garth.sso as gsso
        except ImportError:
            return {"ok": False, "error": "garminconnect Python 依赖未就绪"}

        src_info = get_source_info("garmin")
        cfg = src_info.get("config", {})
        email = (email or cfg.get("email") or "").strip()
        raw_pass = password if (password and password != "••••••••") else cfg.get("password", "")
        if is_cn is None:
            is_cn = bool(cfg.get("is_cn", True))

        os.makedirs(GARTH_DIR, exist_ok=True)
        client = None
        matched_region_note = ""

        try:
            # 1) Resume 2FA MFA flow if user submitted verification code
            if mfa_code and "pending" in PENDING_GARMIN_CLIENTS:
                pending_client, signin_params, pending_is_cn, pending_email, pending_pw = PENDING_GARMIN_CLIENTS.pop("pending")
                gsso.handle_mfa(pending_client.garth, signin_params, lambda: mfa_code.strip())
                html_text = pending_client.garth.last_resp.text
                title = gsso.get_title(html_text)
                if title != "Success":
                    return {"ok": False, "needs_mfa": True, "error": f"验证码校验未通过 ({title})，请重新尝试登录获取新验证码。"}
                is_cn = pending_is_cn
                email = pending_email
                raw_pass = pending_pw
                GarminConnector._finalize_ticket(pending_client, html_text, is_cn)
                client = pending_client

            else:
                # 2) Reuse cached garth session only on background sync (or when no fresh password supplied)
                token_file = os.path.join(GARTH_DIR, "oauth1_token.json")
                region_file = os.path.join(GARTH_DIR, "region.json")
                saved_is_cn = is_cn
                if os.path.exists(region_file):
                    try:
                        with open(region_file, "r", encoding="utf-8") as fh:
                            saved_is_cn = bool(json.load(fh).get("is_cn", is_cn))
                    except Exception:
                        pass

                if os.path.exists(token_file) and (not force_login or not password or password == "••••••••") and saved_is_cn == is_cn:
                    try:
                        tmp = Garmin(email=email or None, password=raw_pass or None, is_cn=is_cn)
                        tmp.login(tokenstore=GARTH_DIR)
                        client = tmp
                    except Exception:
                        client = None

                # 3) Perform fresh SSO login (with automatic China <-> Global fallback!)
                if client is None:
                    if not email or not raw_pass:
                        return {"ok": False, "error": "请填写 Garmin 账号邮箱与登录密码"}

                    if progress_cb:
                        progress_cb(f"正在向 Garmin ({'中国区 garmin.cn' if is_cn else '国际区 garmin.com'}) 验证身份...")

                    status1, cli1, params1, title1 = GarminConnector._sso_step1(email, raw_pass, is_cn)

                    if status1 == "failed":
                        # Automatically test the opposite Garmin server region!
                        alt_cn = not is_cn
                        if progress_cb:
                            progress_cb(f"当前区域未匹配，正在自动尝试 {'佳明中国区 garmin.cn' if alt_cn else '国际区 garmin.com'}...")
                        try:
                            status2, cli2, params2, title2 = GarminConnector._sso_step1(email, raw_pass, alt_cn)
                            if status2 in ("success", "needs_mfa"):
                                status1, cli1, params1, title1 = status2, cli2, params2, title2
                                is_cn = alt_cn
                                matched_region_note = f"（已自动识别并切换至{'佳明中国区 garmin.cn' if is_cn else '国际区 garmin.com'}）"
                        except Exception:
                            pass

                    if status1 == "needs_mfa":
                        PENDING_GARMIN_CLIENTS["pending"] = (cli1, params1, is_cn, email, raw_pass)
                        update_source_info(
                            "garmin",
                            status="needs_mfa",
                            config_patch={"email": email, "password": raw_pass, "is_cn": is_cn},
                        )
                        return {
                            "ok": False,
                            "needs_mfa": True,
                            "is_cn": is_cn,
                            "message": f"Garmin 触发了两步验证{matched_region_note}，请输入邮箱或短信收到的 6 位验证码，再点一次登录按钮。",
                        }

                    if status1 != "success":
                        return {
                            "ok": False,
                            "error": f"账号或密码验证未通过（已同时尝试中国区与国际区，响应状态: {title1}）。请确认密码无误，或稍后再试。",
                        }

                    client = cli1

            # 4) Pull health & workout data
            update_source_info(
                "garmin",
                enabled=1,
                status="syncing",
                last_error="",
                config_patch={"email": email, "password": raw_pass, "is_cn": is_cn},
            )

            synced_days, synced_acts = GarminConnector._pull_all(client, days=days, progress_cb=progress_cb)
            clear_demo_data_if_real_present()
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
            set_setting("last_data_cutoff", now_str)
            set_setting("last_sync_clock", datetime.now().strftime("%H:%M"))
            update_source_info(
                "garmin",
                enabled=1,
                status="connected",
                last_sync=now_str,
                last_error="",
                stats_patch={"days_synced": synced_days, "activities_synced": synced_acts},
            )
            return {
                "ok": True,
                "is_cn": is_cn,
                "region_note": matched_region_note,
                "days_synced": synced_days,
                "activities_synced": synced_acts,
            }

        except Exception as exc:
            err_msg = str(exc)
            if "429" in err_msg or "Too Many Requests" in err_msg:
                err_msg = "Garmin 服务器触发了短时频率保护 (HTTP 429)，请等待约 3~5 分钟后再点击一次登录。"
            update_source_info("garmin", status="error", last_error=err_msg[:300])
            return {"ok": False, "error": f"Garmin 同步失败: {err_msg}"}

    @staticmethod
    def _fetch_single_day(client: Any, d_str: str, offset: int) -> Optional[Dict[str, Any]]:
        rec: Dict[str, Any] = {"date": d_str, "sources": ["garmin"], "is_demo": 0}
        got_any = False

        # 1. Daily summary
        try:
            summary = client.get_user_summary(d_str) or {}
            if summary.get("restingHeartRate"):
                rec["rhr"] = float(summary["restingHeartRate"])
                got_any = True
            if summary.get("totalSteps") is not None:
                steps_val = int(summary["totalSteps"])
                if offset == 0:
                    rec["today_steps"] = steps_val
                else:
                    rec["steps"] = steps_val
                got_any = True
            if summary.get("activeKilocalories") is not None:
                rec["active_kcal"] = int(summary["activeKilocalories"])
            active_sec = (summary.get("highlyActiveSeconds") or 0) + (summary.get("activeSeconds") or 0)
            if active_sec > 0:
                rec["exercise_min"] = int(round(active_sec / 60.0))
            bb = summary.get("bodyBatteryMostRecentValue") or summary.get("bodyBatteryHighestValue")
            if bb:
                rec["body_battery"] = int(bb)
        except Exception:
            pass

        # 2. Sleep data
        try:
            slp = client.get_sleep_data(d_str) or {}
            dto = slp.get("dailySleepDTO") or {}
            total_sec = dto.get("sleepTimeSeconds")
            if total_sec and total_sec > 0:
                got_any = True
                rec["sleep_total_min"] = int(round(total_sec / 60.0))
                rec["sleep_deep_min"] = int(round((dto.get("deepSleepSeconds") or 0) / 60.0))
                rec["sleep_core_min"] = int(round((dto.get("lightSleepSeconds") or 0) / 60.0))
                rec["sleep_rem_min"] = int(round((dto.get("remSleepSeconds") or 0) / 60.0))
                rec["sleep_awake_min"] = int(round((dto.get("awakeSleepSeconds") or 0) / 60.0))
                in_bed = total_sec + (dto.get("awakeSleepSeconds") or 0)
                if in_bed > 0:
                    rec["sleep_efficiency"] = round(total_sec / in_bed * 100.0, 1)
                if dto.get("sleepStartTimestampLocal"):
                    rec["sleep_start"] = datetime.utcfromtimestamp(
                        dto["sleepStartTimestampLocal"] / 1000.0
                    ).strftime("%H:%M")
                if dto.get("sleepEndTimestampLocal"):
                    rec["sleep_end"] = datetime.utcfromtimestamp(
                        dto["sleepEndTimestampLocal"] / 1000.0
                    ).strftime("%H:%M")
                scores = dto.get("sleepScores") or {}
                overall = (scores.get("overall") or {}).get("value")
                if overall:
                    rec["sleep_score"] = int(overall)
                if dto.get("averageSpO2Value"):
                    rec["spo2_pct"] = float(dto["averageSpO2Value"])
                if dto.get("averageRespirationValue"):
                    rec["resp_rate"] = float(dto["averageRespirationValue"])
                if dto.get("avgSleepStress") is not None:
                    rec["sleep_stress"] = round(float(dto["avgSleepStress"]), 1)
                if dto.get("avgSkinTempDeviationC") is not None:
                    rec["wrist_temp_c"] = round(36.5 + float(dto["avgSkinTempDeviationC"]), 2)
                if dto.get("avgHeartRate") or slp.get("restingHeartRate"):
                    rec["sleep_hr"] = float(dto.get("avgHeartRate") or slp.get("restingHeartRate"))
        except Exception:
            pass

        # 3. HRV data (recent 35 days is enough for 30d trend + 14d baseline)
        if offset <= 35:
            try:
                hrv_data = client.get_hrv_data(d_str) or {}
                hrv_sum = hrv_data.get("hrvSummary") or {}
                if hrv_sum.get("lastNightAvg"):
                    rec["hrv_ms"] = float(hrv_sum["lastNightAvg"])
                    got_any = True
            except Exception:
                pass

        # 4. Training readiness & VO2max (recent 28 days for readiness trend)
        if offset <= 28:
            try:
                tr_list = client.get_training_readiness(d_str)
                if isinstance(tr_list, list) and tr_list:
                    # For today (offset == 0), use most recent readiness entry; for historical days, prefer morning wake-up baseline
                    if offset == 0:
                        tr0 = tr_list[0]
                    else:
                        tr0 = next(
                            (x for x in tr_list if x.get("inputContext") == "AFTER_WAKEUP_RESET" and x.get("score") is not None),
                            tr_list[0],
                        )
                    if tr0.get("score") is not None:
                        rec["readiness_score"] = int(tr0["score"])
                    if tr0.get("recoveryTime") is not None:
                        # Garmin training readiness recoveryTime is always reported in minutes
                        rt_min = float(tr0["recoveryTime"])
                        rec["recovery_hours"] = max(0, int(round(rt_min / 60.0)))
                elif isinstance(tr_list, dict) and tr_list.get("score") is not None:
                    rec["readiness_score"] = int(tr_list["score"])
            except Exception:
                pass

        if offset == 0:
            try:
                mm = client.get_max_metrics(d_str)
                if isinstance(mm, list) and mm:
                    generic = mm[0].get("generic") or {}
                    if generic.get("vo2MaxPreciseValue") or generic.get("vo2MaxValue"):
                        rec["vo2max_garmin"] = float(
                            generic.get("vo2MaxPreciseValue") or generic.get("vo2MaxValue")
                        )
            except Exception:
                pass

        return rec if got_any else None

    @staticmethod
    def _pull_all(
        client: Any,
        days: int = 30,
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> Tuple[int, int]:
        profile = get_setting("athlete_profile", {}) or {}
        max_hr = float(profile.get("max_hr", 190))
        rhr_default = float(profile.get("resting_hr", 52))
        # Remove any legacy static overrides so metrics always reflect live Garmin + Strava state
        for stale_key in ("effective_vdot_override", "fitness_index_override", "current_ef_override"):
            profile.pop(stale_key, None)

        try:
            full_name = client.get_full_name()
            if full_name and profile.get("name") in (None, "", "方科"):
                profile["name"] = full_name
        except Exception:
            pass

        # Pull Garmin mostRecentVO2Max (Running + Cycling) via training status, with max_metrics fallback
        try:
            today_iso = datetime.now().strftime("%Y-%m-%d")
            ts = client.get_training_status(today_iso) or {}
            mr_vo2 = ts.get("mostRecentVO2Max") if isinstance(ts, dict) else None
            if isinstance(mr_vo2, dict):
                gen = mr_vo2.get("generic") or {}
                if gen.get("vo2MaxPreciseValue") or gen.get("vo2MaxValue"):
                    profile["vo2max_garmin"] = round(float(gen.get("vo2MaxPreciseValue") or gen.get("vo2MaxValue")), 1)
                    if gen.get("calendarDate"):
                        profile["vo2max_date"] = str(gen["calendarDate"])[:10]
                cyc = mr_vo2.get("cycling") or {}
                if cyc.get("vo2MaxPreciseValue") or cyc.get("vo2MaxValue"):
                    profile["vo2max_cycling"] = round(float(cyc.get("vo2MaxPreciseValue") or cyc.get("vo2MaxValue")), 1)
                    if cyc.get("calendarDate"):
                        profile["vo2max_cycling_date"] = str(cyc["calendarDate"])[:10]
        except Exception:
            pass

        try:
            for d_off in (0, 1, 2, 3, 5, 7, 10, 14):
                chk_iso = (datetime.now() - timedelta(days=d_off)).strftime("%Y-%m-%d")
                mm = client.get_max_metrics(chk_iso)
                if isinstance(mm, list) and mm:
                    generic = mm[0].get("generic") or {}
                    v_garmin = generic.get("vo2MaxPreciseValue") or generic.get("vo2MaxValue")
                    cyc = mm[0].get("cycling") or {}
                    v_cyc = cyc.get("vo2MaxPreciseValue") or cyc.get("vo2MaxValue")
                    if v_cyc and not profile.get("vo2max_cycling"):
                        profile["vo2max_cycling"] = round(float(v_cyc), 1)
                    if v_garmin:
                        profile["vo2max_garmin"] = round(float(v_garmin), 1)
                        break
        except Exception:
            pass

        # Pull Garmin Official Firstbeat Live Race Predictions (5K / 10K / Half / Full)
        try:
            rp = client.get_race_predictions()
            if isinstance(rp, list) and rp:
                rp = rp[0]
            if isinstance(rp, dict) and rp.get("time5K"):
                profile["garmin_race_predictions"] = {
                    "5k": int(round(float(rp["time5K"]))),
                    "10k": int(round(float(rp["time10K"]))) if rp.get("time10K") else None,
                    "hm": int(round(float(rp["timeHalfMarathon"]))) if rp.get("timeHalfMarathon") else None,
                    "fm": int(round(float(rp["timeMarathon"]))) if rp.get("timeMarathon") else None,
                    "date": str(rp.get("calendarDate") or datetime.now().strftime("%Y-%m-%d"))[:10],
                }
        except Exception:
            pass

        try:
            lthr_list = _garmin_connectapi(client, "/biometric-service/biometric/latestLactateThreshold")
            if isinstance(lthr_list, list):
                for item in lthr_list:
                    hr_val = item.get("hearRate") or item.get("heartRate")
                    if hr_val:
                        profile["lthr_bpm"] = int(round(float(hr_val)))
                    spd = item.get("speed")
                    if spd and float(spd) > 0:
                        # Garmin biometric speed is in decameters/s (10 m/s) when < 1.5, else m/s
                        mps = float(spd) * 10.0 if float(spd) < 1.5 else float(spd)
                        profile["lt_pace_sec"] = int(round(1000.0 / mps))
                    if item.get("heartRateCycling"):
                        profile["cycling_lthr"] = int(round(float(item["heartRateCycling"])))
        except Exception:
            pass

        try:
            ftp_obj = _garmin_connectapi(client, "/biometric-service/biometric/latestFunctionalThresholdPower/CYCLING")
            if isinstance(ftp_obj, dict) and ftp_obj.get("functionalThresholdPower"):
                profile["cycling_ftp"] = int(round(float(ftp_obj["functionalThresholdPower"])))
        except Exception:
            pass

        set_setting("athlete_profile", profile)

        # Sync real Garmin Running Personal Records (typeId 3=5K, 4=10K, 5=HM, 6=FM)
        try:
            prs = client.get_personal_record() or []
            type_map = {
                3: ("5k", "5K", 5000.0),
                4: ("10k", "10K", 10000.0),
                5: ("hm", "半马", 21097.5),
                6: ("fm", "全马", 42195.0),
            }
            conn = get_conn()
            with conn:
                conn.execute("DELETE FROM personal_bests")
                for pr in prs:
                    tid = pr.get("typeId")
                    val = pr.get("value")
                    if tid in type_map and val and float(val) > 0:
                        dkey, lbl, dm = type_map[tid]
                        dt_str = (pr.get("activityStartDateTimeLocalFormatted") or "")[:7]
                        conn.execute(
                            """
                            INSERT OR REPLACE INTO personal_bests
                            (distance_key, label, distance_m, time_sec, achieved_date, activity_name, source)
                            VALUES (?, ?, ?, ?, ?, ?, 'garmin')
                            """,
                            (dkey, lbl, dm, int(round(float(val))), dt_str, pr.get("activityName") or ""),
                        )
            conn.close()
        except Exception:
            pass

        # Sync Garmin Training Calendar scheduled workouts (current month + next month)
        try:
            now_dt = datetime.now()
            months_to_fetch = [(now_dt.year, now_dt.month)]
            nxt_y, nxt_m = (now_dt.year + 1, 1) if now_dt.month == 12 else (now_dt.year, now_dt.month + 1)
            months_to_fetch.append((nxt_y, nxt_m))
            min_cal_date = (now_dt.date() - timedelta(days=14)).strftime("%Y-%m-%d")
            max_cal_date = (now_dt.date() + timedelta(days=28)).strftime("%Y-%m-%d")

            cal_workouts = []
            for cy, cm in months_to_fetch:
                try:
                    cal = _garmin_connectapi(client, f"/calendar-service/year/{cy}/month/{cm - 1}") or {}
                    for it in (cal.get("calendarItems") or []):
                        if it.get("itemType") == "workout" and it.get("date"):
                            if min_cal_date <= it["date"] <= max_cal_date:
                                cal_workouts.append(it)
                except Exception:
                    pass

            conn = get_conn()
            now_iso = datetime.now().isoformat(timespec="seconds")
            with conn:
                conn.execute(
                    "DELETE FROM planned_workouts WHERE source = 'garmin_calendar' AND date >= ? AND date <= ?",
                    (min_cal_date, max_cal_date),
                )
                for it in cal_workouts:
                    wid = it.get("workoutId")
                    cid = str(it.get("id") or f"{it['date']}-{wid}")
                    dur_sec = it.get("duration")
                    dist_m = it.get("distance")
                    desc = it.get("description") or ""
                    steps_count = 0
                    steps_summary = ""
                    parsed_steps: List[Dict[str, Any]] = []

                    def _fmt_step(st: Dict[str, Any]) -> Dict[str, Any]:
                        phase_map = {
                            "warmup": "热身",
                            "interval": "主课间歇",
                            "rest": "休息",
                            "recovery": "恢复",
                            "cooldown": "冷身",
                            "repeat": "循环组",
                            "other": "训练段",
                        }
                        st_key = ((st.get("stepType") or {}).get("stepTypeKey") or "other").lower()
                        if st.get("type") == "RepeatGroupDTO" or st.get("numberOfIterations"):
                            iters = int(st.get("numberOfIterations") or 1)
                            children = [_fmt_step(ch) for ch in (st.get("workoutSteps") or [])]
                            return {
                                "kind": "repeat",
                                "phase": f"重复 {iters} 组",
                                "phase_key": "repeat",
                                "iterations": iters,
                                "children": children,
                            }

                        cond_key = ((st.get("endCondition") or {}).get("conditionTypeKey") or "").lower()
                        val = st.get("endConditionValue")
                        dur_label = "按圈键结束"
                        sec_est = 0
                        if cond_key == "time" and val:
                            sec_est = int(round(float(val)))
                            if sec_est >= 3600:
                                h, rem = divmod(sec_est // 60, 60)
                                dur_label = f"{h}h {rem:02d}m"
                            elif sec_est >= 60:
                                m, s = divmod(sec_est, 60)
                                dur_label = f"{m} 分钟" if s == 0 else f"{m}分{s}秒"
                            else:
                                dur_label = f"{sec_est} 秒"
                        elif cond_key == "distance" and val:
                            dm = float(val)
                            dur_label = f"{dm / 1000:.2f} km" if dm >= 1000 else f"{int(round(dm))} m"

                        t_key = ((st.get("targetType") or {}).get("workoutTargetTypeKey") or "no.target").lower()
                        t1, t2 = st.get("targetValueOne"), st.get("targetValueTwo")
                        znum = st.get("zoneNumber")
                        target_label = ""
                        target_mid = 0.0
                        if "power" in t_key and (t1 is not None or t2 is not None):
                            v1, v2 = int(round(float(t1 or 0))), int(round(float(t2 or 0)))
                            target_label = f"{v1} – {v2} W"
                            target_mid = 0.5 * (v1 + v2)
                        elif "heart.rate" in t_key and (t1 is not None or t2 is not None):
                            v1, v2 = int(round(float(t1 or 0))), int(round(float(t2 or 0)))
                            target_label = f"{v1} – {v2} bpm"
                            target_mid = 0.5 * (v1 + v2)
                        elif "pace" in t_key and t1 and t2:
                            # m/s to min:sec/km
                            p1 = int(round(1000.0 / max(0.5, float(t2))))
                            p2 = int(round(1000.0 / max(0.5, float(t1))))
                            target_label = f"{p1//60}:{p1%60:02d} – {p2//60}:{p2%60:02d} /km"
                            target_mid = float(t2) * 50.0
                        elif "cadence" in t_key and (t1 or t2):
                            target_label = f"踏频 {int(round(float(t1 or 0)))}–{int(round(float(t2 or 0)))} rpm"
                        elif znum:
                            target_label = f"Zone {znum}"

                        return {
                            "kind": "step",
                            "phase": phase_map.get(st_key, "训练段"),
                            "phase_key": st_key,
                            "duration_label": dur_label,
                            "duration_sec": sec_est,
                            "target_label": target_label,
                            "target_mid": round(target_mid, 1),
                            "description": (st.get("description") or "").strip(),
                        }

                    if wid:
                        try:
                            wd = _garmin_connectapi(client, f"/workout-service/workout/{wid}") or {}
                            if wd.get("estimatedDurationInSecs"):
                                dur_sec = int(round(float(wd["estimatedDurationInSecs"])))
                            if wd.get("estimatedDistanceInMeters"):
                                dist_m = float(wd["estimatedDistanceInMeters"])
                            if wd.get("description"):
                                desc = str(wd["description"])
                            segs = wd.get("workoutSegments") or []
                            if segs:
                                steps = segs[0].get("workoutSteps") or []
                                steps_count = len(steps)
                                parsed_steps = [_fmt_step(st) for st in steps]
                                parts = []
                                for ps in parsed_steps[:4]:
                                    if ps["kind"] == "repeat":
                                        parts.append(ps["phase"])
                                    else:
                                        t_part = f" ({ps['target_label']})" if ps["target_label"] else ""
                                        parts.append(f"{ps['duration_label']}{t_part}")
                                if parts:
                                    steps_summary = " → ".join(parts) + (" ..." if steps_count > 4 else "")
                        except Exception:
                            pass

                    sp_key = it.get("sportTypeKey") or "other"
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO planned_workouts
                        (id, date, title, sport_type, category, duration_sec, distance_m, steps_count, steps_summary, steps_json, description, source, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'garmin_calendar', ?)
                        """,
                        (
                            f"gcal-{cid}",
                            it["date"],
                            it.get("title") or "训练课表",
                            sp_key,
                            map_sport_category(sp_key),
                            int(dur_sec) if dur_sec else None,
                            float(dist_m) if dist_m else None,
                            steps_count,
                            steps_summary,
                            json.dumps(parsed_steps, ensure_ascii=False),
                            desc,
                            now_iso,
                        ),
                    )
            conn.close()
        except Exception:
            pass

        today = datetime.now().date()
        offsets = list(range(days - 1, -1, -1))
        fetched_records: List[Dict[str, Any]] = []

        # Concurrent daily fetch (4 workers keeps speed fast & avoids Garmin 429)
        done_count = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            fut_map = {
                pool.submit(
                    GarminConnector._fetch_single_day,
                    client,
                    (today - timedelta(days=off)).strftime("%Y-%m-%d"),
                    off,
                ): off
                for off in offsets
            }
            for fut in concurrent.futures.as_completed(fut_map):
                done_count += 1
                if progress_cb and (done_count % 10 == 0 or done_count == len(offsets)):
                    progress_cb(f"正在同步 Garmin 日常体征与睡眠 ({done_count}/{len(offsets)} 天)...")
                try:
                    res = fut.result()
                    if res:
                        fetched_records.append(res)
                except Exception:
                    pass

        fetched_records.sort(key=lambda r: r["date"])
        if fetched_records:
            # Stamp latest Garmin VO2max & Lactate Threshold onto today's health row as well
            latest_rec = fetched_records[-1]
            if profile.get("vo2max_garmin") and not latest_rec.get("vo2max_garmin"):
                latest_rec["vo2max_garmin"] = float(profile["vo2max_garmin"])
            if profile.get("lthr_bpm"):
                latest_rec["lthr_bpm"] = int(profile["lthr_bpm"])
            if profile.get("lt_pace_sec"):
                latest_rec["lt_pace_sec"] = int(profile["lt_pace_sec"])
            if latest_rec.get("rhr"):
                profile["resting_hr"] = int(round(float(latest_rec["rhr"])))
                set_setting("athlete_profile", profile)
        for rec in fetched_records:
            upsert_daily_health(rec)

        # Pull up to 160 recent activities for 90-day PMC curve & history
        synced_acts = 0
        if progress_cb:
            progress_cb("正在拉取 Garmin 历史运动与训练负荷记录...")
        try:
            acts = client.get_activities(0, 160) or []
            rhr_live = float(profile.get("resting_hr", rhr_default))
            ftp_live = float(profile.get("cycling_ftp") or profile.get("strava_ftp") or 0)
            for a in acts:
                act_id = str(a.get("activityId"))
                start_local = a.get("startTimeLocal") or ""
                if not start_local:
                    continue
                d_str = start_local[:10]
                t_iso = start_local.replace(" ", "T")
                type_key = ((a.get("activityType") or {}).get("typeKey")) or "other"
                act_name = a.get("activityName") or type_key
                cat = map_sport_category(type_key)
                dur_sec = int(round(float(a.get("duration") or 0)))
                mov_sec = int(round(float(a.get("movingDuration") or dur_sec)))
                dist_m = float(a.get("distance") or 0.0)
                avg_hr = float(a["averageHR"]) if a.get("averageHR") else None
                max_hr_a = float(a["maxHR"]) if a.get("maxHR") else None
                pace_sec = (mov_sec / (dist_m / 1000.0)) if (dist_m > 100 and cat in ("running", "trail")) else None
                speed_m_min = (dist_m / (mov_sec / 60.0)) if (dist_m > 100 and mov_sec > 0) else 0
                ef = round(speed_m_min / avg_hr, 3) if (speed_m_min > 0 and avg_hr and avg_hr > 80) else None
                avg_pwr = float(a.get("normPower") or a.get("avgPower")) if (a.get("normPower") or a.get("avgPower")) else None
                trimp_val = compute_trimp(dur_sec, avg_hr, rhr_live, max_hr, cat, avg_power=avg_pwr, cycling_ftp=ftp_live)
                is_tm = any(k in f"{type_key} {act_name}".lower() for k in ("treadmill", "virtual", "indoor", "跑步机", "室内"))
                vdot_est = (
                    estimate_run_vdot(dist_m, mov_sec, avg_hr, rhr_live, max_hr, is_treadmill=is_tm)
                    if cat in ("running", "trail")
                    else None
                )

                upsert_activity(
                    {
                        "id": f"garmin-{act_id}",
                        "source": "garmin",
                        "external_id": act_id,
                        "start_time": t_iso,
                        "date": d_str,
                        "name": act_name,
                        "sport_type": type_key,
                        "category": cat,
                        "duration_sec": dur_sec,
                        "moving_sec": mov_sec,
                        "distance_m": dist_m,
                        "elevation_gain_m": float(a.get("elevationGain") or 0.0),
                        "avg_hr": avg_hr,
                        "max_hr": max_hr_a,
                        "avg_pace_sec": round(pace_sec, 1) if pace_sec else None,
                        "avg_cadence": float(a["averageRunningCadenceInStepsPerMinute"])
                        if a.get("averageRunningCadenceInStepsPerMinute")
                        else None,
                        "avg_power": round(avg_pwr, 1) if avg_pwr else None,
                        "calories": int(a["calories"]) if a.get("calories") else None,
                        "trimp": trimp_val,
                        "aerobic_te": float(a["aerobicTrainingEffect"])
                        if a.get("aerobicTrainingEffect")
                        else None,
                        "anaerobic_te": float(a["anaerobicTrainingEffect"])
                        if a.get("anaerobicTrainingEffect")
                        else None,
                        "ef": ef,
                        "vdot_est": vdot_est,
                        "is_demo": 0,
                    }
                )
                synced_acts += 1
        except Exception:
            pass

        return len(fetched_records), synced_acts


# ============================================================================
# 2. STRAVA OAUTH2, API v3 & EXPORT ARCHIVE CONNECTOR
# ============================================================================
class StravaConnector:
    AUTH_URL = "https://www.strava.com/oauth/authorize"
    TOKEN_URL = "https://www.strava.com/oauth/token"
    API_BASE = "https://www.strava.com/api/v3"

    @staticmethod
    def validate_oauth_inputs(client_id: str, client_secret: str) -> Tuple[bool, str, str]:
        cid = (client_id or "").strip()
        csec = (client_secret or "").strip()
        saved_cfg = get_source_info("strava").get("config", {})
        if (not csec or csec == "••••••••") and saved_cfg.get("client_id") == cid and saved_cfg.get("client_secret"):
            csec = saved_cfg["client_secret"]

        if not cid:
            return False, "", "请填写 Strava API 的纯数字 Client ID"
        if "@" in cid or not cid.isdigit():
            return (
                False,
                "",
                "您填入的是邮箱或非数字内容。Strava 官方不支持直接用账号密码登录，请先打开 strava.com/settings/api 创建个人 API 应用，复制其中的纯数字「Client ID」（例如 142857）与 40 位「Client Secret」。",
            )
        if not csec or len(csec) < 16:
            return (
                False,
                "",
                "请填写 strava.com/settings/api 页面生成的 40 位「Client Secret」（不是 Strava 登录密码）。",
            )
        return True, csec, ""

    @staticmethod
    def build_authorize_url(client_id: str, client_secret: str, redirect_uri: str) -> str:
        update_source_info(
            "strava",
            config_patch={"client_id": client_id.strip(), "client_secret": client_secret.strip()},
        )
        params = urllib.parse.urlencode(
            {
                "client_id": client_id.strip(),
                "response_type": "code",
                "redirect_uri": redirect_uri,
                "approval_prompt": "auto",
                "scope": "read,activity:read_all,profile:read_all",
            }
        )
        return f"{StravaConnector.AUTH_URL}?{params}"

    @staticmethod
    def exchange_code(code: str) -> Dict[str, Any]:
        info = get_source_info("strava")
        cfg = info.get("config", {})
        client_id = cfg.get("client_id")
        client_secret = cfg.get("client_secret")
        if not client_id or not client_secret:
            return {"ok": False, "error": "Strava Client ID 或 Client Secret 未配置"}

        payload = urllib.parse.urlencode(
            {
                "client_id": client_id,
                "client_secret": client_secret,
                "code": code,
                "grant_type": "authorization_code",
            }
        ).encode("utf-8")

        req = urllib.request.Request(StravaConnector.TOKEN_URL, data=payload, method="POST")
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        athlete = data.get("athlete") or {}
        athlete_name = f"{athlete.get('firstname') or ''} {athlete.get('lastname') or ''}".strip()
        update_source_info(
            "strava",
            enabled=1,
            status="connected",
            last_error="",
            config_patch={
                "access_token": data["access_token"],
                "refresh_token": data["refresh_token"],
                "expires_at": data["expires_at"],
                "athlete_id": athlete.get("id"),
                "athlete_name": athlete_name,
            },
        )
        return StravaConnector.sync()

    @staticmethod
    def _get_valid_token() -> str:
        info = get_source_info("strava")
        cfg = info.get("config", {})
        access_token = cfg.get("access_token")
        refresh_token = cfg.get("refresh_token")
        expires_at = int(cfg.get("expires_at") or 0)

        if access_token and (not refresh_token or time.time() < expires_at - 120):
            return access_token

        if not refresh_token or not cfg.get("client_id") or not cfg.get("client_secret"):
            raise RuntimeError("Strava 尚未完成 OAuth 授权或缺少有效 Access Token")

        payload = {
            "client_id": cfg["client_id"],
            "client_secret": cfg["client_secret"],
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        }
        import requests
        resp = requests.post(StravaConnector.TOKEN_URL, data=payload, timeout=20)
        resp.raise_for_status()
        data = resp.json()

        update_source_info(
            "strava",
            config_patch={
                "access_token": data["access_token"],
                "refresh_token": data.get("refresh_token", refresh_token),
                "expires_at": data["expires_at"],
            },
        )
        return data["access_token"]

    @staticmethod
    def sync(manual_access_token: Optional[str] = None, pages: int = 3) -> Dict[str, Any]:
        import requests
        from requests.adapters import HTTPAdapter
        from urllib3.util.retry import Retry

        try:
            if manual_access_token and manual_access_token != "••••••••":
                update_source_info(
                    "strava",
                    enabled=1,
                    config_patch={"access_token": manual_access_token.strip()},
                )
            token = StravaConnector._get_valid_token()
            sess = requests.Session()
            retry_cfg = Retry(
                total=3,
                backoff_factor=0.6,
                status_forcelist=(429, 500, 502, 503, 504),
                allowed_methods=("GET", "POST"),
            )
            sess.mount("https://", HTTPAdapter(max_retries=retry_cfg))
            sess.headers.update({"Authorization": f"Bearer {token}", "User-Agent": "PULSE-Dashboard/2.0"})

            profile = get_setting("athlete_profile", {}) or {}
            # Pull live Strava athlete FTP & weight if present
            try:
                ath_resp = sess.get(f"{StravaConnector.API_BASE}/athlete", timeout=15)
                if ath_resp.ok:
                    ath = ath_resp.json() or {}
                    if ath.get("ftp"):
                        profile["strava_ftp"] = int(round(float(ath["ftp"])))
                        if not profile.get("cycling_ftp"):
                            profile["cycling_ftp"] = profile["strava_ftp"]
                    if ath.get("weight"):
                        profile["strava_weight_kg"] = round(float(ath["weight"]), 1)
                    set_setting("athlete_profile", profile)
            except Exception:
                pass

            max_hr = float(profile.get("max_hr", 190))
            rhr = float(profile.get("resting_hr", 52))
            ftp_live = float(profile.get("cycling_ftp") or profile.get("strava_ftp") or 0)

            synced = 0
            per_page = 60
            for page in range(1, pages + 1):
                url = f"{StravaConnector.API_BASE}/athlete/activities?per_page={per_page}&page={page}"
                items = None
                last_err = None
                for _attempt in range(3):
                    try:
                        r = sess.get(url, timeout=25)
                        if r.status_code == 401:
                            err = "Access Token 无效或缺少 activity:read_all 权限（请重新完成 Strava OAuth 授权）。"
                            update_source_info("strava", status="error", last_error=err[:300])
                            return {"ok": False, "error": f"Strava 同步失败: {err}"}
                        r.raise_for_status()
                        items = r.json()
                        break
                    except Exception as e_page:
                        last_err = e_page
                        time.sleep(0.7)
                if items is None:
                    if synced > 0:
                        break
                    raise RuntimeError(f"Strava API 请求中断: {last_err}")
                if not items:
                    break
                for a in items:
                    sid = str(a["id"])
                    start_local = (a.get("start_date_local") or a.get("start_date") or "").replace("Z", "")
                    if not start_local:
                        continue
                    d_str = start_local[:10]
                    sport_type = a.get("sport_type") or a.get("type") or "Run"
                    act_name = a.get("name") or sport_type
                    cat = map_sport_category(sport_type)
                    dur_sec = int(a.get("elapsed_time") or a.get("moving_time") or 0)
                    mov_sec = int(a.get("moving_time") or dur_sec)
                    dist_m = float(a.get("distance") or 0.0)
                    avg_hr = float(a["average_heartrate"]) if a.get("average_heartrate") else None
                    max_hr_a = float(a["max_heartrate"]) if a.get("max_heartrate") else None
                    pace_sec = (mov_sec / (dist_m / 1000.0)) if (dist_m > 100 and cat in ("running", "trail")) else None
                    speed_m_min = (dist_m / (mov_sec / 60.0)) if (dist_m > 100 and mov_sec > 0) else 0
                    ef = round(speed_m_min / avg_hr, 3) if (speed_m_min > 0 and avg_hr and avg_hr > 80) else None
                    avg_pwr = (
                        float(a.get("weighted_average_watts") or a.get("average_watts"))
                        if (a.get("weighted_average_watts") or a.get("average_watts"))
                        else None
                    )
                    base_trimp = compute_trimp(mov_sec, avg_hr, rhr, max_hr, cat, avg_power=avg_pwr, cycling_ftp=ftp_live)
                    trimp_val = max(float(a["suffer_score"]), base_trimp) if a.get("suffer_score") else base_trimp
                    is_tm = bool(a.get("trainer")) or any(
                        k in f"{sport_type} {act_name}".lower() for k in ("treadmill", "virtual", "indoor", "跑步机", "室内")
                    )
                    vdot_est = (
                        estimate_run_vdot(dist_m, mov_sec, avg_hr, rhr, max_hr, is_treadmill=is_tm)
                        if cat in ("running", "trail")
                        else None
                    )
                    cad = (
                        float(a["average_cadence"]) * (2 if cat in ("running", "trail") and a["average_cadence"] < 110 else 1)
                        if a.get("average_cadence")
                        else None
                    )

                    upsert_activity(
                        {
                            "id": f"strava-{sid}",
                            "source": "strava",
                            "external_id": sid,
                            "start_time": start_local,
                            "date": d_str,
                            "name": act_name,
                            "sport_type": sport_type,
                            "category": cat,
                            "duration_sec": dur_sec,
                            "moving_sec": mov_sec,
                            "distance_m": dist_m,
                            "elevation_gain_m": float(a.get("total_elevation_gain") or 0.0),
                            "avg_hr": avg_hr,
                            "max_hr": max_hr_a,
                            "avg_pace_sec": round(pace_sec, 1) if pace_sec else None,
                            "avg_cadence": cad,
                            "avg_power": round(avg_pwr, 1) if avg_pwr else None,
                            "calories": int(round(float(a.get("kilojoules") or 0) * 0.239)) if a.get("kilojoules") else None,
                            "trimp": trimp_val,
                            "ef": ef,
                            "vdot_est": vdot_est,
                            "is_demo": 0,
                        }
                    )
                    synced += 1

            clear_demo_data_if_real_present()
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
            set_setting("last_data_cutoff", now_str)
            set_setting("last_sync_clock", datetime.now().strftime("%H:%M"))
            update_source_info(
                "strava",
                enabled=1,
                status="connected",
                last_sync=now_str,
                last_error="",
                stats_patch={"activities_synced": synced},
            )
            return {"ok": True, "activities_synced": synced}
        except urllib.error.HTTPError as he:
            body_txt = ""
            try:
                body_txt = he.read().decode("utf-8")[:180]
            except Exception:
                pass
            if he.code == 401:
                err = "Access Token 无效或缺少 activity:read_all 权限（若使用官网默认 Token，请使用上方 Client ID + Secret 点击一键 OAuth 授权以授予运动读取权限）。"
            else:
                err = f"HTTP {he.code} {body_txt}"
            update_source_info("strava", status="error", last_error=err[:300])
            return {"ok": False, "error": f"Strava 同步失败: {err}"}
        except Exception as exc:
            err = str(exc)
            update_source_info("strava", status="error", last_error=err[:300])
            return {"ok": False, "error": f"Strava 同步失败: {err}"}

    @staticmethod
    def import_strava_archive(raw_bytes: bytes, filename: str = "export.zip") -> Dict[str, Any]:
        """
        Import Strava data export (.zip containing activities.csv, or standalone activities.csv).
        Supports both English and Simplified Chinese Strava CSV column headers.
        """
        try:
            csv_text = None
            if filename.lower().endswith(".zip") or raw_bytes[:2] == b"PK":
                with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                    csv_names = [n for n in zf.namelist() if n.lower().endswith("activities.csv")]
                    if not csv_names:
                        return {"ok": False, "error": "Strava 压缩包内未找到 activities.csv"}
                    csv_text = zf.read(csv_names[0]).decode("utf-8-sig", errors="replace")
            else:
                csv_text = raw_bytes.decode("utf-8-sig", errors="replace")

            reader = csv.DictReader(io.StringIO(csv_text))
            profile = get_setting("athlete_profile", {}) or {}
            max_hr = float(profile.get("max_hr", 190))
            rhr = float(profile.get("resting_hr", 52))

            def pick(row: Dict[str, Any], *keys: str) -> str:
                for k in keys:
                    if row.get(k) not in (None, ""):
                        return str(row[k]).strip()
                return ""

            def parse_date(s: str) -> Optional[str]:
                for fmt in ("%b %d, %Y, %I:%M:%S %p", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y年%m月%d日 %H:%M:%S"):
                    try:
                        return datetime.strptime(s, fmt).strftime("%Y-%m-%dT%H:%M:%S")
                    except Exception:
                        pass
                m = re.search(r"(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})", s)
                if m:
                    return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}T08:00:00"
                return None

            imported = 0
            for idx, row in enumerate(reader):
                aid = pick(row, "Activity ID", "活动 ID", "id") or str(idx + 1)
                raw_dt = pick(row, "Activity Date", "活动日期", "date")
                iso_dt = parse_date(raw_dt) if raw_dt else None
                if not iso_dt:
                    continue
                d_str = iso_dt[:10]
                name = pick(row, "Activity Name", "活动名称", "name") or "Strava 训练"
                stype = pick(row, "Activity Type", "活动类型", "type") or "Run"
                cat = map_sport_category(stype)
                dur_s = int(float(pick(row, "Elapsed Time", "经过时间", "Moving Time") or 0))
                mov_s = int(float(pick(row, "Moving Time", "移动时间") or dur_s))
                dist_raw = float((pick(row, "Distance", "距离") or "0").replace(",", ""))
                # Strava CSV Distance column is usually km if < 300 for long runs, or meters in raw columns
                dist_m = dist_raw * 1000.0 if 0 < dist_raw < 250 else dist_raw
                elev_m = float((pick(row, "Elevation Gain", "海拔爬升") or "0").replace(",", ""))
                avg_hr_s = pick(row, "Average Heart Rate", "平均心率")
                avg_hr = float(avg_hr_s) if avg_hr_s else None
                max_hr_s = pick(row, "Max Heart Rate", "最大心率")
                max_hr_a = float(max_hr_s) if max_hr_s else None
                rel_eff = pick(row, "Relative Effort", "相对努力")
                trimp_val = float(rel_eff) if rel_eff else compute_trimp(mov_s, avg_hr, rhr, max_hr, cat)
                pace_sec = (mov_s / (dist_m / 1000.0)) if (dist_m > 100 and cat in ("running", "trail")) else None

                upsert_activity(
                    {
                        "id": f"strava-{aid}",
                        "source": "strava",
                        "external_id": aid,
                        "start_time": iso_dt,
                        "date": d_str,
                        "name": name,
                        "sport_type": stype,
                        "category": cat,
                        "duration_sec": dur_s,
                        "moving_sec": mov_s,
                        "distance_m": dist_m,
                        "elevation_gain_m": elev_m,
                        "avg_hr": avg_hr,
                        "max_hr": max_hr_a,
                        "avg_pace_sec": round(pace_sec, 1) if pace_sec else None,
                        "trimp": trimp_val,
                        "is_demo": 0,
                    }
                )
                imported += 1

            clear_demo_data_if_real_present()
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
            update_source_info(
                "strava",
                enabled=1,
                status="connected",
                last_sync=now_str,
                last_error="",
                stats_patch={"activities_synced": imported},
            )
            return {"ok": True, "activities_synced": imported}
        except Exception as exc:
            return {"ok": False, "error": f"Strava 导出文件解析失败: {exc}"}


# ============================================================================
# 3. iCLOUD / APPLE HEALTH CONNECTOR (iCloud Drive + Webhook + export.xml/.zip)
# ============================================================================
class ICloudHealthConnector:
    DEFAULT_ICLOUD_ROOT = os.path.expanduser("~/Library/Mobile Documents/com~apple~CloudDocs")
    CANDIDATE_SUBDIRS = [
        "HealthAutoExport",
        "Health Auto Export",
        "PULSE",
        "AppleHealth",
        "Shortcuts/Health",
    ]

    @staticmethod
    def check_icloud_drive_access(custom_path: Optional[str] = None) -> Dict[str, Any]:
        target = os.path.expanduser(custom_path) if custom_path else ICloudHealthConnector.DEFAULT_ICLOUD_ROOT
        try:
            entries = os.listdir(target)
            found_dirs = []
            for sub in ICloudHealthConnector.CANDIDATE_SUBDIRS:
                p = os.path.join(target, sub)
                if os.path.isdir(p):
                    found_dirs.append(p)
            return {
                "accessible": True,
                "root": target,
                "entry_count": len(entries),
                "health_dirs": found_dirs,
            }
        except PermissionError:
            return {
                "accessible": False,
                "reason": "permission_denied",
                "root": target,
                "message": "macOS 尚未授予读取 iCloud Drive 的磁盘权限（请在 系统设置 → 隐私与安全性 → 完全磁盘访问权限 中开启）。",
            }
        except FileNotFoundError:
            return {
                "accessible": False,
                "reason": "not_found",
                "root": target,
                "message": "未检测到本地 iCloud Drive 目录（或受 macOS 隐私沙盒保护），您可直接使用下方 iPhone Webhook 或拖拽上传健康导出包。",
            }
        except Exception as exc:
            return {"accessible": False, "reason": "error", "root": target, "message": str(exc)}

    @staticmethod
    def scan_and_sync_icloud_folder(custom_path: Optional[str] = None) -> Dict[str, Any]:
        info = get_source_info("icloud")
        cfg = info.get("config", {})
        folder = custom_path or cfg.get("icloud_folder")
        access = ICloudHealthConnector.check_icloud_drive_access(folder)
        if not access["accessible"]:
            update_source_info("icloud", status="needs_permission", last_error=access["message"])
            return {"ok": False, "needs_permission": True, "error": access["message"]}

        search_dirs = [os.path.expanduser(folder)] if folder else (
            access["health_dirs"] or [access["root"]]
        )
        imported_days = 0
        imported_acts = 0
        scanned_files = 0

        for d in search_dirs:
            if not os.path.isdir(d):
                continue
            for root_dir, _, files in os.walk(d):
                rel_depth = root_dir[len(d):].count(os.sep)
                if not folder and d == access["root"] and rel_depth > 2:
                    continue
                for fn in files:
                    low = fn.lower()
                    full_p = os.path.join(root_dir, fn)
                    if low.endswith(".json") and any(
                        k in low for k in ("health", "pulse", "sleep", "workout", "autoexport", "metrics")
                    ):
                        scanned_files += 1
                        try:
                            with open(full_p, "r", encoding="utf-8") as fh:
                                payload = json.load(fh)
                            res = ICloudHealthConnector.ingest_json_payload(payload)
                            imported_days += res.get("days_updated", 0)
                            imported_acts += res.get("activities_updated", 0)
                        except Exception:
                            pass
                    elif low in ("export.xml", "导出.xml", "export.zip", "导出.zip"):
                        scanned_files += 1
                        res = ICloudHealthConnector.import_apple_health_file(full_p)
                        imported_days += res.get("days_updated", 0)
                        imported_acts += res.get("activities_updated", 0)

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        update_source_info(
            "icloud",
            enabled=1,
            status="connected" if scanned_files > 0 else "watching",
            last_sync=now_str,
            last_error="" if scanned_files > 0 else "已连接 iCloud 云盘，暂未发现 Health Auto Export / export.xml 健康文件",
            config_patch={"icloud_folder": folder or access["root"]},
            stats_patch={
                "scanned_files": scanned_files,
                "days_synced": imported_days,
                "activities_synced": imported_acts,
            },
        )
        return {
            "ok": True,
            "scanned_files": scanned_files,
            "days_updated": imported_days,
            "activities_updated": imported_acts,
        }

    @staticmethod
    def ingest_json_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
        by_date: Dict[str, Dict[str, Any]] = {}
        acts_added = 0

        def day_bucket(d_str: str) -> Dict[str, Any]:
            d_key = d_str[:10]
            if d_key not in by_date:
                by_date[d_key] = {"date": d_key, "sources": ["icloud"], "is_demo": 0}
            return by_date[d_key]

        if "date" in payload and any(k in payload for k in ("rhr", "hrv_ms", "steps", "sleep_total_min", "vo2max_aw")):
            b = day_bucket(str(payload["date"]))
            for k in (
                "rhr", "sleep_hr", "hrv_ms", "wrist_temp_c", "resp_rate", "spo2_pct",
                "sleep_score", "sleep_total_min", "sleep_deep_min", "sleep_core_min",
                "sleep_rem_min", "sleep_awake_min", "sleep_start", "sleep_end",
                "steps", "today_steps", "active_kcal", "exercise_min", "vo2max_aw"
            ):
                if payload.get(k) is not None:
                    b[k] = payload[k]

        data_node = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        metrics = data_node.get("metrics") or []
        metric_map = {
            "resting_heart_rate": "rhr",
            "heart_rate_variability": "hrv_ms",
            "sleeping_wrist_temperature": "wrist_temp_c",
            "apple_sleeping_wrist_temperature": "wrist_temp_c",
            "respiratory_rate": "resp_rate",
            "blood_oxygen_saturation": "spo2_pct",
            "oxygen_saturation": "spo2_pct",
            "step_count": "steps",
            "active_energy": "active_kcal",
            "apple_exercise_time": "exercise_min",
            "vo2_max": "vo2max_aw",
        }
        for m in metrics:
            m_name = (m.get("name") or "").lower()
            pts = m.get("data") or []
            if m_name == "sleep_analysis":
                for pt in pts:
                    d_str = (pt.get("date") or pt.get("sleepEnd") or "")[:10]
                    if not d_str:
                        continue
                    b = day_bucket(d_str)
                    asleep = float(pt.get("asleep") or pt.get("totalSleep") or 0)
                    mult = 60.0 if asleep < 24 else 1.0
                    if asleep > 0:
                        b["sleep_total_min"] = int(round(asleep * mult))
                        b["sleep_deep_min"] = int(round(float(pt.get("deep") or 0) * mult))
                        b["sleep_core_min"] = int(round(float(pt.get("core") or 0) * mult))
                        b["sleep_rem_min"] = int(round(float(pt.get("rem") or 0) * mult))
                        b["sleep_awake_min"] = int(round(float(pt.get("awake") or 0) * mult))
                continue

            target_col = metric_map.get(m_name)
            if not target_col:
                continue
            grouped: Dict[str, List[float]] = {}
            for pt in pts:
                d_str = (pt.get("date") or "")[:10]
                qty = pt.get("qty") if pt.get("qty") is not None else pt.get("Avg")
                if d_str and qty is not None:
                    val = float(qty)
                    if target_col == "spo2_pct" and val <= 1.0:
                        val *= 100.0
                    grouped.setdefault(d_str, []).append(val)
            for d_str, vals in grouped.items():
                b = day_bucket(d_str)
                if target_col in ("steps", "active_kcal", "exercise_min"):
                    tot = int(round(sum(vals)))
                    if target_col == "steps" and d_str == datetime.now().strftime("%Y-%m-%d"):
                        b["today_steps"] = tot
                    else:
                        b[target_col] = tot
                else:
                    b[target_col] = round(sum(vals) / len(vals), 2)

        workouts = data_node.get("workouts") or []
        for idx, w in enumerate(workouts):
            start_s = w.get("start") or w.get("startDate") or ""
            if not start_s:
                continue
            d_str = start_s[:10]
            w_name = w.get("name") or "Apple Watch 训练"
            cat = map_sport_category(w_name)
            dur_sec = int(round(float(w.get("duration") or 0)))
            dist_obj = w.get("distance")
            dist_val = float(dist_obj.get("qty") if isinstance(dist_obj, dict) else (dist_obj or 0))
            dist_unit = (dist_obj.get("units") if isinstance(dist_obj, dict) else "km") or "km"
            dist_m = dist_val * 1000.0 if "km" in dist_unit.lower() else dist_val
            hr_obj = w.get("heartRateData") or w.get("avgHeartRate")
            avg_hr = None
            if isinstance(hr_obj, dict) and hr_obj.get("qty"):
                avg_hr = float(hr_obj["qty"])
            elif isinstance(hr_obj, (int, float)):
                avg_hr = float(hr_obj)

            upsert_activity(
                {
                    "id": f"icloud-w-{d_str}-{idx}-{dur_sec}",
                    "source": "icloud",
                    "external_id": str(w.get("id") or f"{d_str}-{idx}"),
                    "start_time": start_s[:19].replace(" ", "T"),
                    "date": d_str,
                    "name": w_name,
                    "sport_type": w_name,
                    "category": cat,
                    "duration_sec": dur_sec,
                    "moving_sec": dur_sec,
                    "distance_m": dist_m,
                    "avg_hr": avg_hr,
                    "trimp": compute_trimp(dur_sec, avg_hr, category=cat),
                    "is_demo": 0,
                }
            )
            acts_added += 1

        for rec in by_date.values():
            upsert_daily_health(rec)

        if by_date or acts_added:
            clear_demo_data_if_real_present()
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
            set_setting("last_data_cutoff", now_str)
            set_setting("last_sync_clock", datetime.now().strftime("%H:%M"))
            update_source_info(
                "icloud",
                enabled=1,
                status="connected",
                last_sync=now_str,
                last_error="",
                stats_patch={"days_synced": len(by_date), "activities_synced": acts_added},
            )

        return {"ok": True, "days_updated": len(by_date), "activities_updated": acts_added}

    @staticmethod
    def import_apple_health_file(file_path_or_bytes: Any, filename: str = "export.xml", cutoff_days: int = 120) -> Dict[str, Any]:
        cutoff_str = (datetime.now() - timedelta(days=cutoff_days)).strftime("%Y-%m-%d")
        xml_stream = None
        zf = None

        try:
            if isinstance(file_path_or_bytes, (bytes, bytearray)):
                bio = io.BytesIO(file_path_or_bytes)
                if filename.lower().endswith(".zip") or file_path_or_bytes[:2] == b"PK":
                    zf = zipfile.ZipFile(bio)
                else:
                    xml_stream = bio
            else:
                path = os.path.expanduser(str(file_path_or_bytes))
                if zipfile.is_zipfile(path):
                    zf = zipfile.ZipFile(path)
                else:
                    xml_stream = open(path, "rb")

            if zf is not None:
                xml_names = [n for n in zf.namelist() if n.lower().endswith(("export.xml", "导出.xml"))]
                if not xml_names:
                    return {"ok": False, "error": "ZIP 压缩包内未找到 export.xml / 导出.xml"}
                xml_stream = zf.open(xml_names[0])

            daily_acc: Dict[str, Dict[str, Any]] = {}
            acts_count = 0

            def acc_day(d_key: str) -> Dict[str, Any]:
                if d_key not in daily_acc:
                    daily_acc[d_key] = {
                        "rhr": [], "hrv": [], "temp": [], "resp": [], "spo2": [],
                        "vo2": [], "steps": 0.0, "kcal": 0.0, "ex_min": 0.0,
                        "deep": 0.0, "core": 0.0, "rem": 0.0, "awake": 0.0,
                    }
                return daily_acc[d_key]

            for _, elem in ET.iterparse(xml_stream, events=("end",)):
                tag = elem.tag
                if tag == "Record":
                    s_date = (elem.attrib.get("startDate") or "")[:10]
                    if s_date >= cutoff_str:
                        rtype = elem.attrib.get("type") or ""
                        val_s = elem.attrib.get("value")
                        b = acc_day(s_date)
                        try:
                            if rtype == "HKQuantityTypeIdentifierRestingHeartRate" and val_s:
                                b["rhr"].append(float(val_s))
                            elif rtype == "HKQuantityTypeIdentifierHeartRateVariabilitySDNN" and val_s:
                                b["hrv"].append(float(val_s))
                            elif rtype == "HKQuantityTypeIdentifierAppleSleepingWristTemperature" and val_s:
                                b["temp"].append(float(val_s))
                            elif rtype == "HKQuantityTypeIdentifierRespiratoryRate" and val_s:
                                b["resp"].append(float(val_s))
                            elif rtype == "HKQuantityTypeIdentifierOxygenSaturation" and val_s:
                                v = float(val_s)
                                b["spo2"].append(v * 100.0 if v <= 1.0 else v)
                            elif rtype == "HKQuantityTypeIdentifierVO2Max" and val_s:
                                b["vo2"].append(float(val_s))
                            elif rtype == "HKQuantityTypeIdentifierStepCount" and val_s:
                                b["steps"] += float(val_s)
                            elif rtype == "HKQuantityTypeIdentifierActiveEnergyBurned" and val_s:
                                b["kcal"] += float(val_s)
                            elif rtype == "HKQuantityTypeIdentifierAppleExerciseTime" and val_s:
                                b["ex_min"] += float(val_s)
                            elif rtype == "HKCategoryTypeIdentifierSleepAnalysis" and val_s:
                                e_raw = elem.attrib.get("endDate") or ""
                                s_raw = elem.attrib.get("startDate") or ""
                                wake_day = e_raw[:10] or s_date
                                sb = acc_day(wake_day)
                                dt1 = datetime.strptime(s_raw[:19], "%Y-%m-%d %H:%M:%S")
                                dt2 = datetime.strptime(e_raw[:19], "%Y-%m-%d %H:%M:%S")
                                mins = max(0.0, (dt2 - dt1).total_seconds() / 60.0)
                                if "AsleepDeep" in val_s:
                                    sb["deep"] += mins
                                elif "AsleepCore" in val_s or val_s.endswith("Asleep"):
                                    sb["core"] += mins
                                elif "AsleepREM" in val_s:
                                    sb["rem"] += mins
                                elif "Awake" in val_s:
                                    sb["awake"] += mins
                        except Exception:
                            pass
                    elem.clear()

                elif tag == "Workout":
                    s_raw = elem.attrib.get("startDate") or ""
                    s_date = s_raw[:10]
                    if s_date >= cutoff_str:
                        w_type = (elem.attrib.get("workoutActivityType") or "").replace("HKWorkoutActivityType", "")
                        cat = map_sport_category(w_type)
                        dur_min = float(elem.attrib.get("duration") or 0.0)
                        dur_sec = int(round(dur_min * 60.0))
                        dist_val = float(elem.attrib.get("totalDistance") or 0.0)
                        dist_unit = (elem.attrib.get("totalDistanceUnit") or "km").lower()
                        dist_m = dist_val * 1000.0 if "km" in dist_unit else (dist_val * 1609.34 if "mi" in dist_unit else dist_val)
                        kcal = float(elem.attrib.get("totalEnergyBurned") or 0.0)
                        upsert_activity(
                            {
                                "id": f"ah-{s_raw[:19].replace(' ', 'T')}-{w_type}",
                                "source": "icloud",
                                "external_id": s_raw[:19],
                                "start_time": s_raw[:19].replace(" ", "T"),
                                "date": s_date,
                                "name": f"Apple Watch {w_type}",
                                "sport_type": w_type,
                                "category": cat,
                                "duration_sec": dur_sec,
                                "moving_sec": dur_sec,
                                "distance_m": dist_m,
                                "calories": int(round(kcal)) if kcal > 0 else None,
                                "trimp": compute_trimp(dur_sec, None, category=cat),
                                "is_demo": 0,
                            }
                        )
                        acts_count += 1
                    elem.clear()

            today_key = datetime.now().strftime("%Y-%m-%d")
            days_saved = 0
            for d_key, b in sorted(daily_acc.items()):
                rec: Dict[str, Any] = {"date": d_key, "sources": ["icloud"], "is_demo": 0}
                if b["rhr"]:
                    rec["rhr"] = round(sum(b["rhr"]) / len(b["rhr"]), 1)
                if b["hrv"]:
                    rec["hrv_ms"] = round(sum(b["hrv"]) / len(b["hrv"]), 1)
                if b["temp"]:
                    rec["wrist_temp_c"] = round(sum(b["temp"]) / len(b["temp"]), 2)
                if b["resp"]:
                    rec["resp_rate"] = round(sum(b["resp"]) / len(b["resp"]), 2)
                if b["spo2"]:
                    rec["spo2_pct"] = round(sum(b["spo2"]) / len(b["spo2"]), 1)
                if b["vo2"]:
                    rec["vo2max_aw"] = round(b["vo2"][-1], 1)
                if b["steps"] > 0:
                    if d_key == today_key:
                        rec["today_steps"] = int(round(b["steps"]))
                    else:
                        rec["steps"] = int(round(b["steps"]))
                if b["kcal"] > 0:
                    rec["active_kcal"] = int(round(b["kcal"]))
                if b["ex_min"] > 0:
                    rec["exercise_min"] = int(round(b["ex_min"]))
                tot_sleep = b["deep"] + b["core"] + b["rem"]
                if tot_sleep >= 60:
                    rec["sleep_total_min"] = int(round(tot_sleep))
                    rec["sleep_deep_min"] = int(round(b["deep"]))
                    rec["sleep_core_min"] = int(round(b["core"]))
                    rec["sleep_rem_min"] = int(round(b["rem"]))
                    rec["sleep_awake_min"] = int(round(b["awake"]))
                    if tot_sleep + b["awake"] > 0:
                        rec["sleep_efficiency"] = round(tot_sleep / (tot_sleep + b["awake"]) * 100.0, 1)

                if len(rec) > 3:
                    upsert_daily_health(rec)
                    days_saved += 1

            clear_demo_data_if_real_present()
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
            set_setting("last_data_cutoff", now_str)
            set_setting("last_sync_clock", datetime.now().strftime("%H:%M"))
            update_source_info(
                "icloud",
                enabled=1,
                status="connected",
                last_sync=now_str,
                last_error="",
                stats_patch={"days_synced": days_saved, "activities_synced": acts_count},
            )
            return {"ok": True, "days_updated": days_saved, "activities_updated": acts_count}
        except Exception as exc:
            err = str(exc)
            update_source_info("icloud", status="error", last_error=err[:300])
            return {"ok": False, "error": f"Apple Health 文件解析失败: {err}"}
        finally:
            try:
                if xml_stream and hasattr(xml_stream, "close"):
                    xml_stream.close()
                if zf:
                    zf.close()
            except Exception:
                pass


class FeishuReportConnector:
    """
    Pulls & parses Garmin Daily Health Reports (佳明健康日报) and Weekly Training Reports (铁三训练周报)
    pushed by the Feishu Bot (IM interactive cards + fixed rolling Feishu Docx archives).
    """

    TOKEN_URL = "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal"
    MSG_URL = "https://open.feishu.cn/open-apis/im/v1/messages"
    DOC_RAW_URL = "https://open.feishu.cn/open-apis/docx/v1/documents/{doc_id}/raw_content"
    BRIDGE_CFG_PATH = os.path.expanduser("~/feishu-bridge/config.json")

    @staticmethod
    def _load_credentials() -> Dict[str, str]:
        info = get_source_info("feishu")
        cfg = dict(info.get("config") or {})
        if os.path.exists(FeishuReportConnector.BRIDGE_CFG_PATH):
            try:
                with open(FeishuReportConnector.BRIDGE_CFG_PATH, "r", encoding="utf-8") as fh:
                    bcfg = json.load(fh) or {}
                if not cfg.get("app_id") and bcfg.get("appId"):
                    cfg["app_id"] = bcfg["appId"]
                if not cfg.get("app_secret") and bcfg.get("appSecret"):
                    cfg["app_secret"] = bcfg["appSecret"]
                if not cfg.get("chat_id") and bcfg.get("defaultChatId"):
                    cfg["chat_id"] = bcfg["defaultChatId"]
            except Exception:
                pass
        cfg.setdefault("daily_doc_id", "VAIpdbv7ko2uPlxEXK3cyQkonyx")
        cfg.setdefault("weekly_doc_id", "Y56odH0G2om3RexfSMecOc59nbe")
        return cfg

    @staticmethod
    def _flatten_card_elements(card_obj: Dict[str, Any]) -> Tuple[str, Optional[str]]:
        lines: List[str] = []
        doc_url: Optional[str] = None
        for block in card_obj.get("elements") or []:
            if isinstance(block, list):
                seg_txts = []
                for el in block:
                    if not isinstance(el, dict):
                        continue
                    if el.get("tag") == "text":
                        seg_txts.append(el.get("text") or "")
                    elif el.get("tag") == "a":
                        href = el.get("href") or ""
                        if "feishu.cn/docx/" in href:
                            doc_url = href
                        seg_txts.append(el.get("text") or href)
                joined = "".join(seg_txts).strip()
                if joined:
                    lines.append(joined)
        return "\n".join(lines), doc_url

    @staticmethod
    def _parse_daily_report(card_title: str, card_text: str, pushed_at: str, doc_url: str, doc_raw: str) -> Dict[str, Any]:
        # Extract date & weekday from card_title e.g. "健康日报·2026-12-30·周三"
        m_dt = re.search(r"(20\d\d-\d\d-\d\d)", card_title)
        rep_date = m_dt.group(1) if m_dt else pushed_at[:10]
        m_wd = re.search(r"(周[一二三四五六日天])", card_title)
        weekday = m_wd.group(1) if m_wd else ""

        # Verdict line & recovery score
        verdict_level = "green"
        verdict_text = "今日适合运动"
        rec_score: Optional[int] = None
        m_score = re.search(r"恢复评分\s*(\d+)\s*/\s*100", card_text) or re.search(r"恢复评分\s*(\d+)\s*/\s*100", doc_raw[:1500])
        if m_score:
            rec_score = int(m_score.group(1))

        for ln in card_text.splitlines():
            s = ln.strip()
            if any(ic in s for ic in ("🟢", "🟡", "🔴")):
                if "🔴" in s:
                    verdict_level = "red"
                elif "🟡" in s:
                    verdict_level = "amber"
                else:
                    verdict_level = "green"
                # Strip leading emoji and trailing (恢复评分...)
                clean_v = re.sub(r"^[🟢🟡🔴\s]+", "", s)
                clean_v = re.sub(r"（恢复评分.*?）", "", clean_v).strip()
                # Remove "· 暂无课表" noise since PULSE already manages the live schedule
                clean_v = re.sub(r"\s*·\s*暂无课表", "", clean_v).strip()
                if clean_v:
                    verdict_text = clean_v
                break

        # Review bullet ("• 复盘：...")
        review_summary = ""
        m_rev = re.search(r"复盘[：:]\s*([^\n]+)", card_text)
        if m_rev:
            review_summary = m_rev.group(1).strip()

        # Headline ("🧭 ...")
        headline = ""
        m_head = re.search(r"🧭\s*([^\n]+)", card_text)
        if m_head:
            headline = m_head.group(1).strip()

        # Action items ("💡 今天这么做" -> numbered lines)
        actions: List[str] = []
        if "今天这么做" in card_text:
            after_act = card_text.split("今天这么做", 1)[1]
            for ln in after_act.splitlines():
                s = ln.strip()
                if s.startswith(("🧭", "🔍", "🏃", "📌")):
                    break
                m_num = re.match(r"^\d+[\.\、\)]\s*(.+)$", s)
                if m_num:
                    actions.append(m_num.group(1).strip())

        # New findings ("🔍 新发现" -> bullet lines)
        insights: List[str] = []
        if "新发现" in card_text:
            after_ins = card_text.split("新发现", 1)[1]
            for ln in after_ins.splitlines():
                s = ln.strip()
                if s.startswith(("🏃", "📌")):
                    break
                if s.startswith(("•", "-", "·")):
                    clean_i = re.sub(r"^[•\-·\s]+", "", s)
                    clean_i = re.sub(r"^[📊🔍💡🧭\s]+", "", clean_i).strip()
                    if clean_i:
                        insights.append(clean_i)

        # Parse 6-dimension score breakdown from top block of daily_doc if matching date
        score_dims: List[Dict[str, str]] = []
        if doc_raw:
            # Slice first daily entry
            first_entry = doc_raw[:4500]
            dim_names = [
                ("睡眠时长", "睡眠时长"),
                ("睡眠评分", "睡眠评分"),
                ("HRV", "夜间 HRV"),
                ("静息心率", "静息心率"),
                ("Body Battery", "身体电量"),
                ("压力", "全天压力"),
            ]
            tokens = [t.strip() for t in first_entry.splitlines() if t.strip()]
            for raw_k, disp_k in dim_names:
                for idx_t, tok in enumerate(tokens[:-2]):
                    if tok == raw_k and re.match(r"^\d+\s*/\s*\d+$", tokens[idx_t + 1]):
                        score_dims.append(
                            {
                                "name": disp_k,
                                "score": tokens[idx_t + 1].replace(" ", ""),
                                "note": tokens[idx_t + 2],
                            }
                        )
                        break

        # Extract knee rehab minimal prescription line
        rehab_tip = ""
        for a_txt in actions:
            if "康复" in a_txt or "臀桥" in a_txt or "膝" in a_txt:
                rehab_tip = a_txt
                break
        if not rehab_tip:
            m_rh = re.search(r"(膝康复[^\n。]+)", card_text)
            if m_rh:
                rehab_tip = m_rh.group(1).strip()

        return {
            "date": rep_date,
            "weekday": weekday,
            "title": f"佳明健康日报 · {rep_date}" + (f" ({weekday})" if weekday else ""),
            "pushed_at": pushed_at,
            "doc_url": doc_url,
            "recovery_score": rec_score,
            "verdict_text": verdict_text,
            "verdict_level": verdict_level,
            "headline": headline or verdict_text,
            "review_summary": review_summary,
            "score_dims": score_dims,
            "insights": insights[:3],
            "actions": actions[:4],
            "rehab_tip": rehab_tip,
        }

    @staticmethod
    def _parse_weekly_doc_blocks(doc_raw: str, doc_url: str, latest_card_map: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
        if not doc_raw:
            return []
        headers = list(re.finditer(r"训练周报\s*[·|]\s*(20\d\d-W\d+)（([^）]+)）", doc_raw))
        out: List[Dict[str, Any]] = []

        for idx, m in enumerate(headers[:6]):
            week_key = m.group(1)
            date_span = m.group(2)
            start_pos = m.start()
            end_pos = headers[idx + 1].start() if idx + 1 < len(headers) else len(doc_raw)
            block = doc_raw[start_pos:end_pos]
            tokens = [t.strip() for t in block.splitlines() if t.strip()]

            gen_m = re.search(r"生成时间[：:]\s*([0-9\-:\s]+)", block)
            generated_at = gen_m.group(1).strip() if gen_m else ""

            # 1. KPIs (一、本周总览)
            kpi_keys = ["训练时长", "训练负荷", "训练次数", "均睡眠", "均静息心率", "均 HRV"]
            kpis: List[Dict[str, str]] = []
            for kk in kpi_keys:
                for i_t, tk in enumerate(tokens[:-3]):
                    if tk == kk:
                        kpis.append(
                            {
                                "label": kk,
                                "val": tokens[i_t + 1],
                                "prev": tokens[i_t + 2],
                                "delta": tokens[i_t + 3],
                            }
                        )
                        break

            # 2. Sport Structure (二、训练结构)
            structure: List[Dict[str, Any]] = []
            if "二、训练结构" in block:
                sec2 = block.split("二、训练结构", 1)[1].split("三、课表完成率", 1)[0]
                t2 = [x.strip() for x in sec2.splitlines() if x.strip()]
                for sp in ("骑行", "游泳", "跑步", "力量"):
                    for i_t, tk in enumerate(t2[:-5]):
                        if tk == sp and re.match(r"^\d+$", t2[i_t + 1]):
                            pct_m = re.search(r"(\d+)", t2[i_t + 5])
                            structure.append(
                                {
                                    "sport": sp,
                                    "sessions": t2[i_t + 1],
                                    "duration": t2[i_t + 2],
                                    "distance": t2[i_t + 3],
                                    "load": t2[i_t + 4],
                                    "pct": int(pct_m.group(1)) if pct_m else 0,
                                }
                            )
                            break

            # 3. Plan Completion (三、课表完成率)
            completion_summary = ""
            workouts: List[Dict[str, str]] = []
            if "三、课表完成率" in block:
                sec3 = block.split("三、课表完成率", 1)[1].split("四、每日明细", 1)[0]
                t3 = [x.strip() for x in sec3.splitlines() if x.strip()]
                if t3:
                    completion_summary = t3[0]
                for i_t, tk in enumerate(t3):
                    if tk.startswith(("✅", "❌", "⏳", "🔄")) and i_t >= 2:
                        workouts.append(
                            {
                                "plan": t3[i_t - 2],
                                "target": t3[i_t - 1][:110] + ("…" if len(t3[i_t - 1]) > 110 else ""),
                                "status": tk,
                            }
                        )

            # 4. Daily Breakdown (四、每日明细)
            daily_rows: List[Dict[str, str]] = []
            if "四、每日明细" in block:
                sec4 = block.split("四、每日明细", 1)[1].split("五、身体成分", 1)[0]
                t4 = [x.strip() for x in sec4.splitlines() if x.strip()]
                for i_t, tk in enumerate(t4[:-7]):
                    if re.match(r"^周[一二三四五六日]\s*\d\d-\d\d$", tk):
                        daily_rows.append(
                            {
                                "day": tk,
                                "sleep": t4[i_t + 1],
                                "sleep_score": t4[i_t + 2],
                                "hrv": t4[i_t + 3],
                                "rhr": t4[i_t + 4],
                                "bb": t4[i_t + 5],
                                "train": t4[i_t + 6],
                                "load": t4[i_t + 7],
                            }
                        )

            # 5. Risks (七、风险与问题)
            risks: List[str] = []
            if "七、风险与问题" in block:
                sec7 = block.split("七、风险与问题", 1)[1].split("八、下周建议", 1)[0]
                for ln in sec7.splitlines():
                    s = ln.strip()
                    if s and any(ic in s for ic in ("🟡", "🔴", "🟢", "⚠️")):
                        risks.append(s)

            # 6. Next-week Advice & Deep Diagnosis (八、下周建议) + Rehab Schedule
            advice_bullets: List[str] = []
            rehab_days: List[Dict[str, str]] = []
            rehab_title = ""
            if "八、下周建议" in block:
                sec8 = block.split("八、下周建议", 1)[1]
                for ln in sec8.splitlines():
                    s = ln.strip()
                    if re.match(r"^20\d\d-W\d+\s*排布", s):
                        rehab_title = s
                        break
                    if s.startswith(("📊", "🔍", "😴", "✅", "💡", "1️⃣", "2️⃣", "3️⃣")):
                        advice_bullets.append(s)

                if rehab_title:
                    sec_rh = sec8.split(rehab_title, 1)[1].split("动作要领与剂量", 1)[0]
                    trh = [x.strip() for x in sec_rh.splitlines() if x.strip()]
                    for i_t, tk in enumerate(trh[:-3]):
                        if re.match(r"^周[一二三四五六日]\s*\d\d-\d\d$", tk):
                            rehab_days.append(
                                {
                                    "day": tk,
                                    "place": trh[i_t + 1],
                                    "items": trh[i_t + 2],
                                    "note": trh[i_t + 3],
                                }
                            )

            # Merge IM card executive summary if available for this week
            card_info = latest_card_map.get(week_key) or {}
            headline = card_info.get("headline") or ""
            if not headline and advice_bullets:
                headline = re.sub(r"^[📊🔍💡\s]+", "", advice_bullets[0])[:76]
            card_actions = card_info.get("actions") or []

            out.append(
                {
                    "week_key": week_key,
                    "date_span": date_span,
                    "title": f"佳明训练周报 · {week_key}（{date_span}）",
                    "generated_at": generated_at,
                    "doc_url": doc_url,
                    "headline": headline,
                    "kpis": kpis,
                    "structure": structure,
                    "completion_summary": completion_summary,
                    "workouts": workouts,
                    "daily_rows": daily_rows,
                    "risks": risks,
                    "advice_bullets": advice_bullets[:5],
                    "card_actions": card_actions,
                    "rehab_title": rehab_title,
                    "rehab_days": rehab_days,
                }
            )
        return out

    @staticmethod
    def sync(
        app_id: Optional[str] = None,
        app_secret: Optional[str] = None,
        chat_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        import requests

        cfg = FeishuReportConnector._load_credentials()
        if app_id:
            cfg["app_id"] = app_id.strip()
        if app_secret and app_secret != "••••••••":
            cfg["app_secret"] = app_secret.strip()
        if chat_id:
            cfg["chat_id"] = chat_id.strip()

        aid = (cfg.get("app_id") or "").strip()
        asec = (cfg.get("app_secret") or "").strip()
        cid = (cfg.get("chat_id") or "").strip()
        daily_doc_id = cfg.get("daily_doc_id") or "VAIpdbv7ko2uPlxEXK3cyQkonyx"
        weekly_doc_id = cfg.get("weekly_doc_id") or "Y56odH0G2om3RexfSMecOc59nbe"

        if not aid or not asec:
            return {"ok": False, "error": "缺少飞书机器人 App ID 或 App Secret"}

        try:
            sess = requests.Session()
            tr = sess.post(
                FeishuReportConnector.TOKEN_URL,
                json={"app_id": aid, "app_secret": asec},
                timeout=15,
            ).json()
            if tr.get("code") != 0 or not tr.get("tenant_access_token"):
                err = f"飞书鉴权失败: {tr.get('msg')}"
                update_source_info("feishu", status="error", last_error=err[:240])
                return {"ok": False, "error": err}

            headers = {"Authorization": f"Bearer {tr['tenant_access_token']}"}

            # 1) Pull recent IM messages from default P2P chat to locate recent Daily & Weekly cards
            daily_cards_raw: List[Tuple[str, str, str, Optional[str]]] = []
            seen_daily_dates = set()
            weekly_cards_by_key: Dict[str, Dict[str, Any]] = {}
            if cid:
                mr = sess.get(
                    FeishuReportConnector.MSG_URL,
                    headers=headers,
                    params={
                        "container_id_type": "chat",
                        "container_id": cid,
                        "sort_type": "ByCreateTimeDesc",
                        "page_size": 50,
                    },
                    timeout=20,
                ).json()
                for m in ((mr.get("data") or {}).get("items") or []):
                    if m.get("msg_type") != "interactive":
                        continue
                    raw_body = (m.get("body") or {}).get("content") or ""
                    if "健康日报" not in raw_body and "训练周报" not in raw_body:
                        continue
                    try:
                        c_obj = json.loads(raw_body)
                    except Exception:
                        continue
                    c_title = c_obj.get("title") or ""
                    c_txt, c_url = FeishuReportConnector._flatten_card_elements(c_obj)
                    ts_ms = int(m.get("create_time") or 0)
                    pushed_str = (
                        datetime.fromtimestamp(ts_ms / 1000.0).strftime("%Y-%m-%d %H:%M")
                        if ts_ms
                        else datetime.now().strftime("%Y-%m-%d %H:%M")
                    )
                    if "健康日报" in c_title:
                        dm = re.search(r"(20\d\d-\d\d-\d\d)", c_title)
                        d_key = dm.group(1) if dm else pushed_str[:10]
                        if d_key not in seen_daily_dates and len(daily_cards_raw) < 7:
                            seen_daily_dates.add(d_key)
                            daily_cards_raw.append((c_title, c_txt, pushed_str, c_url))
                            if len(daily_cards_raw) == 1 and c_url and "docx/" in c_url:
                                daily_doc_id = c_url.split("docx/")[1].split("?")[0].strip("/")
                    elif "训练周报" in c_title:
                        wm = re.search(r"(20\d\d-W\d+)", c_title)
                        if wm and wm.group(1) not in weekly_cards_by_key:
                            w_lines = [x.strip() for x in c_txt.splitlines() if x.strip()]
                            w_head = re.sub(r"^[💡🧭\s]+", "", w_lines[0]) if w_lines else ""
                            w_acts = [
                                re.sub(r"^[1-9️⃣✅\s\.、]+", "", x).strip()
                                for x in w_lines
                                if x.startswith(("1️⃣", "2️⃣", "3️⃣"))
                            ]
                            weekly_cards_by_key[wm.group(1)] = {
                                "headline": w_head,
                                "actions": w_acts,
                                "pushed_at": pushed_str,
                            }
                            if c_url and "docx/" in c_url:
                                weekly_doc_id = c_url.split("docx/")[1].split("?")[0].strip("/")

            # 2) Fetch Daily & Weekly rolling Docx raw text for full tables & archived weeks
            daily_doc_raw = ""
            try:
                dr = sess.get(
                    FeishuReportConnector.DOC_RAW_URL.format(doc_id=daily_doc_id),
                    headers=headers,
                    timeout=20,
                ).json()
                if dr.get("code") == 0:
                    daily_doc_raw = (dr.get("data") or {}).get("content") or ""
            except Exception:
                pass

            weekly_doc_raw = ""
            try:
                wr = sess.get(
                    FeishuReportConnector.DOC_RAW_URL.format(doc_id=weekly_doc_id),
                    headers=headers,
                    timeout=20,
                ).json()
                if wr.get("code") == 0:
                    weekly_doc_raw = (wr.get("data") or {}).get("content") or ""
            except Exception:
                pass

            daily_doc_url = f"https://feishu.cn/docx/{daily_doc_id}"
            weekly_doc_url = f"https://feishu.cn/docx/{weekly_doc_id}"

            daily_list: List[Dict[str, Any]] = []
            for idx_dc, dc in enumerate(daily_cards_raw):
                # Slice matching date block from daily_doc_raw so each archived day gets its own 6-dim table
                m_dt = re.search(r"(20\d\d-\d\d-\d\d)", dc[0])
                d_iso = m_dt.group(1) if m_dt else ""
                doc_slice = ""
                if daily_doc_raw and d_iso:
                    pos = daily_doc_raw.find(f"健康日报 · {d_iso}")
                    if pos >= 0:
                        doc_slice = daily_doc_raw[pos : pos + 5000]
                elif idx_dc == 0:
                    doc_slice = daily_doc_raw[:5000]
                daily_list.append(
                    FeishuReportConnector._parse_daily_report(
                        dc[0],
                        dc[1],
                        dc[2],
                        dc[3] or daily_doc_url,
                        doc_slice,
                    )
                )
            daily_parsed = daily_list[0] if daily_list else None

            weekly_list = FeishuReportConnector._parse_weekly_doc_blocks(
                weekly_doc_raw, weekly_doc_url, weekly_cards_by_key
            )

            now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
            saved_bundle = {
                "daily": daily_parsed,
                "daily_list": daily_list,
                "weekly_list": weekly_list,
                "synced_at": now_str,
            }
            set_setting("feishu_reports", saved_bundle)
            update_source_info(
                "feishu",
                enabled=1,
                status="connected",
                last_sync=now_str,
                last_error="",
                config_patch={
                    "app_id": aid,
                    "app_secret": asec,
                    "chat_id": cid,
                    "daily_doc_id": daily_doc_id,
                    "weekly_doc_id": weekly_doc_id,
                },
                stats_patch={
                    "daily_date": (daily_parsed or {}).get("date"),
                    "weekly_count": len(weekly_list),
                    "latest_week": weekly_list[0]["week_key"] if weekly_list else None,
                },
            )
            return {
                "ok": True,
                "daily_date": (daily_parsed or {}).get("date"),
                "weekly_count": len(weekly_list),
                "latest_week": weekly_list[0]["week_key"] if weekly_list else None,
            }
        except Exception as exc:
            err = str(exc)
            update_source_info("feishu", status="error", last_error=err[:240])
            return {"ok": False, "error": f"飞书日报/周报同步失败: {err}"}


def sync_all_enabled_sources() -> Dict[str, Any]:
    results: Dict[str, Any] = {}
    for src in ("garmin", "strava", "feishu", "icloud"):
        info = get_source_info(src)
        if not info.get("enabled"):
            continue
        if src == "garmin":
            results["garmin"] = GarminConnector.connect_and_sync(days=14, force_login=False)
        elif src == "strava":
            results["strava"] = StravaConnector.sync()
        elif src == "feishu":
            results["feishu"] = FeishuReportConnector.sync()
        elif src == "icloud":
            results["icloud"] = ICloudHealthConnector.scan_and_sync_icloud_folder()

    set_setting("last_sync_clock", datetime.now().strftime("%H:%M"))
    return results
