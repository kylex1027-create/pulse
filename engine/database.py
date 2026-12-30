import json
import os
import sqlite3
from datetime import datetime
from typing import Any, Dict, List, Optional

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "pulse.db")


def get_conn() -> sqlite3.Connection:
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db() -> None:
    conn = get_conn()
    with conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS data_sources (
                source TEXT PRIMARY KEY,
                enabled INTEGER DEFAULT 0,
                status TEXT DEFAULT 'not_connected',
                last_sync TEXT,
                last_error TEXT,
                config_json TEXT DEFAULT '{}',
                stats_json TEXT DEFAULT '{}'
            );

            CREATE TABLE IF NOT EXISTS daily_health (
                date TEXT PRIMARY KEY,
                rhr REAL,
                sleep_hr REAL,
                hrv_ms REAL,
                wrist_temp_c REAL,
                resp_rate REAL,
                spo2_pct REAL,
                sleep_score INTEGER,
                sleep_total_min INTEGER,
                sleep_deep_min INTEGER,
                sleep_core_min INTEGER,
                sleep_rem_min INTEGER,
                sleep_awake_min INTEGER,
                sleep_start TEXT,
                sleep_end TEXT,
                sleep_efficiency REAL,
                wake_up_latency_min INTEGER,
                steps INTEGER,
                today_steps INTEGER,
                active_kcal INTEGER,
                exercise_min INTEGER,
                body_battery INTEGER,
                vo2max_aw REAL,
                vo2max_garmin REAL,
                lthr_bpm INTEGER,
                lt_pace_sec INTEGER,
                readiness_score INTEGER,
                recovery_hours INTEGER,
                strain_pct INTEGER,
                recovery_pct INTEGER,
                sources_json TEXT DEFAULT '[]',
                is_demo INTEGER DEFAULT 0,
                updated_at TEXT
            );

            CREATE TABLE IF NOT EXISTS activities (
                id TEXT PRIMARY KEY,
                source TEXT NOT NULL,
                external_id TEXT,
                start_time TEXT NOT NULL,
                date TEXT NOT NULL,
                name TEXT NOT NULL,
                sport_type TEXT NOT NULL,
                category TEXT NOT NULL,
                duration_sec INTEGER NOT NULL,
                moving_sec INTEGER,
                distance_m REAL DEFAULT 0,
                elevation_gain_m REAL DEFAULT 0,
                avg_hr REAL,
                max_hr REAL,
                avg_pace_sec REAL,
                avg_cadence REAL,
                avg_power REAL,
                calories INTEGER,
                trimp REAL,
                aerobic_te REAL,
                anaerobic_te REAL,
                ef REAL,
                vdot_est REAL,
                raw_json TEXT DEFAULT '{}',
                is_demo INTEGER DEFAULT 0
            );

            CREATE INDEX IF NOT EXISTS idx_activities_date ON activities(date DESC, start_time DESC);
            CREATE INDEX IF NOT EXISTS idx_activities_cat ON activities(category, date DESC);

            CREATE TABLE IF NOT EXISTS personal_bests (
                distance_key TEXT PRIMARY KEY,
                label TEXT NOT NULL,
                distance_m REAL NOT NULL,
                time_sec INTEGER NOT NULL,
                achieved_date TEXT,
                activity_name TEXT,
                source TEXT DEFAULT 'manual'
            );

            CREATE TABLE IF NOT EXISTS planned_workouts (
                id TEXT PRIMARY KEY,
                date TEXT NOT NULL,
                title TEXT NOT NULL,
                sport_type TEXT,
                category TEXT,
                duration_sec INTEGER,
                distance_m REAL,
                steps_count INTEGER DEFAULT 0,
                steps_summary TEXT DEFAULT '',
                steps_json TEXT DEFAULT '[]',
                description TEXT DEFAULT '',
                source TEXT DEFAULT 'garmin_calendar',
                updated_at TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_planned_date ON planned_workouts(date ASC);

            CREATE TABLE IF NOT EXISTS injury_profiles (
                part_key TEXT PRIMARY KEY,
                part_name TEXT NOT NULL,
                severity TEXT DEFAULT 'amber',
                status_tag TEXT DEFAULT '观察保护中',
                exam_date TEXT DEFAULT '',
                exam_type TEXT DEFAULT '膝关节常规 MRI',
                findings_summary TEXT DEFAULT '',
                diagnosis_text TEXT DEFAULT '',
                guardrail_advice TEXT DEFAULT '',
                updated_at TEXT
            );

            CREATE TABLE IF NOT EXISTS injury_logs (
                date TEXT PRIMARY KEY,
                left_pain INTEGER DEFAULT 0,
                right_pain INTEGER DEFAULT 0,
                swelling TEXT DEFAULT '无',
                stiffness TEXT DEFAULT '无',
                rehab_done INTEGER DEFAULT 0,
                note TEXT DEFAULT '',
                updated_at TEXT
            );

            CREATE TABLE IF NOT EXISTS tech_focus_notes (
                id TEXT PRIMARY KEY,
                sport_key TEXT NOT NULL,
                sport_label TEXT NOT NULL,
                title TEXT NOT NULL,
                mantra_html TEXT NOT NULL,
                sections_json TEXT DEFAULT '[]',
                sort_order INTEGER DEFAULT 0,
                updated_at TEXT
            );

            CREATE TABLE IF NOT EXISTS body_composition (
                date TEXT PRIMARY KEY,
                measured_at TEXT DEFAULT '',
                weight_kg REAL NOT NULL,
                body_score INTEGER,
                bmi REAL,
                body_fat_pct REAL,
                skeletal_muscle_kg REAL,
                visceral_fat REAL,
                bmr_kcal INTEGER,
                water_pct REAL,
                protein_pct REAL,
                bone_mass_kg REAL,
                lean_mass_kg REAL,
                smi REAL,
                whr REAL,
                body_age INTEGER,
                seg_json TEXT DEFAULT '{}',
                note TEXT DEFAULT '',
                source TEXT DEFAULT 'huawei_scale',
                updated_at TEXT
            );
            """
        )

        # Ensure sleep_stress and steps_json columns exist
        cols_info = [r["name"] for r in conn.execute("PRAGMA table_info(daily_health)").fetchall()]
        if "sleep_stress" not in cols_info:
            conn.execute("ALTER TABLE daily_health ADD COLUMN sleep_stress REAL")
        pw_cols = [r["name"] for r in conn.execute("PRAGMA table_info(planned_workouts)").fetchall()]
        if "steps_json" not in pw_cols:
            conn.execute("ALTER TABLE planned_workouts ADD COLUMN steps_json TEXT DEFAULT '[]'")

        # Ensure default data_sources rows exist
        for src in ("icloud", "garmin", "strava", "feishu"):
            conn.execute(
                """
                INSERT OR IGNORE INTO data_sources (source, enabled, status, config_json, stats_json)
                VALUES (?, 0, 'not_connected', '{}', '{}')
                """,
                (src,),
            )

        now_s = datetime.now().isoformat(timespec="seconds")

        # Ensure default swimming technical focus note exists
        swim_focus_sections = [
            {
                "key": "pre_swim",
                "badge": "原始心得",
                "title": "一、下水前 · 自由泳技术要点（4 条）",
                "subtitle": "每次下水前默念一遍，按 入水 → 抱水 → 推水 → 转肩 → 左手专项 的顺序找水感。",
                "items": [
                    {"head": "1. 入水·前伸", "body": "右手<strong>快速、平稳</strong>入水，入水后<strong>充分前伸</strong>。"},
                    {"head": "2. 抱水·推水", "body": "两侧抱水时<strong>拇指划过泳裤</strong>，快速推水、<strong>不留空隙</strong>。"},
                    {"head": "3. 转肩·滑行", "body": "注意<strong>转肩</strong>，身体保持<strong>斜向滑行</strong>。"},
                    {"head": "4. 左手专项", "body": "左手<strong>发力抱水</strong>，<strong>加大抱水角度</strong>、指尖朝下，要有<strong>真实的爆水体感</strong>。"},
                ],
            },
            {
                "key": "progression",
                "badge": "进阶路径",
                "title": "🧩 二、进阶训练 · 夹板与打腿（4 条）",
                "subtitle": "按夹板位置分三阶循序渐进；进阶难点不抢进度，以 50 米为一组逐步适应。",
                "items": [
                    {"head": "1. 一阶 · 夹大腿 → 呼吸与头位", "body": "夹板夹于大腿已能从容完成时，重点转入<strong>呼吸与头部位置</strong>练习；<strong>换气时头的位置决定后续抱水、推水的整体效率</strong>。"},
                    {"head": "2. 二阶 · 转体与拉长游", "body": "换气稳定后，专注<strong>手臂动作与转体的配合</strong>，目标是<strong>拉长单次划水距离</strong>、体会身体走水的实际距离。"},
                    {"head": "3. 三阶 · 夹脚踝（进阶难点）", "body": "前两阶稳固后再将板改<strong>夹脚踝</strong>——既能<strong>纠正腿部下沉</strong>，又能<strong>强化核心控制</strong>。初练时下半身易左右摆动，<strong>50 米 50 米慢慢来</strong>，建立上下肢配合节奏。"},
                    {"head": "4. 打腿量积累", "body": "每次下水<strong>额外补 200 米打腿</strong>；长期积累对打腿效率提升明显——实测 <strong>50 米打腿次数由 130 次降至 120 次</strong>。"},
                ],
            },
            {
                "key": "assistant_tips",
                "badge": "助手补充 · 非口述",
                "is_extra": True,
                "title": "🧠 四、助手补充建议（4 条 · 与原始心得区分）",
                "subtitle": "",
                "items": [
                    {"head": "1. 头位标准", "body": "换气时<strong>头顶略朝前、下巴微收贴肩</strong>，眼睛看<strong>侧后方水面</strong>，别抬头看前上方——一抬头就<strong>抬髋、腿下沉</strong>，抱水角度随之变钝（「头位决定后续一切」的机制）。"},
                    {"head": "2. 换气节奏", "body": "固定<strong>三划一换、两侧都换</strong>；<strong>弱侧单独加练</strong>，否则弱侧转体幅度会越练越小，拉长游时容易偏一侧。"},
                    {"head": "3. 夹脚踝乱摆", "body": "多数<strong>不是没夹紧</strong>，而是<strong>划手不对称或转体过度</strong>。先<strong>降划频、加长滑行</strong>；再加「<strong>夹板单臂</strong>」专门练两侧对称，比死夹更有效。"},
                    {"head": "4. 打腿 200", "body": "拆成 <strong>100 轻松 + 100 快</strong>，比匀速 200 更出效果；有脚蹼可再加一组。"},
                ],
            },
            {
                "key": "raw_quote",
                "badge": "母本原文",
                "is_extra": True,
                "title": "💬 五、你的原始口述（母本 raw / raw_added 原文）",
                "raw_text": "右手快速平稳入水，充分前伸。两侧抱水拇指划过泳裤，快速推水不留空间，注意肩膀转肩，身体斜向滑行。左手发力抱水，加大抱水角度，指尖朝下，要有真实的爆水体感。",
            },
        ]
        conn.execute(
            """
            INSERT OR IGNORE INTO tech_focus_notes
            (id, sport_key, sport_label, title, mantra_html, sections_json, sort_order, updated_at)
            VALUES (?, 'swimming', '🏊 游泳', '自由泳水感与夹板打腿进阶', ?, ?, 1, ?)
            """,
            (
                "swim-freestyle-v1",
                "🏊 <strong>下水前默念：</strong>右手快稳入水·充分前伸 ｜ 拇指划过泳裤抱水·快速推水不留空隙 ｜ 转肩·身体斜向滑行 ｜ 左手发力抱水·加大角度·指尖朝下·要真实爆水体感 ｜ 🧩 <strong>进阶：</strong>夹大腿稳→呼吸头位→转体拉长游→夹脚踝稳核心 ｜ <strong>每次多打 200m 腿</strong>",
                json.dumps(swim_focus_sections, ensure_ascii=False),
                now_s,
            ),
        )
        for row_vals in (
            (
                "left_knee",
                "左膝关节",
                "amber",
                "观察保护中",
                "",
                "常规 MRI",
                "等待录入影像学表现...",
                "可在看板「打卡 / 更新核磁」中填入核磁诊断摘要。",
                "跑一休一保持高步频，骑行保持高踏频，结合无冲击有氧维持体能。",
                now_s,
            ),
            (
                "right_knee",
                "右膝关节",
                "amber",
                "观察保护中",
                "",
                "常规 MRI",
                "等待录入影像学表现...",
                "可在看板「打卡 / 更新核磁」中填入核磁诊断摘要。",
                "跑一休一保持高步频，骑行保持高踏频，结合无冲击有氧维持体能。",
                now_s,
            ),
        ):
            conn.execute(
                """
                INSERT OR IGNORE INTO injury_profiles
                (part_key, part_name, severity, status_tag, exam_date, exam_type, findings_summary, diagnosis_text, guardrail_advice, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                row_vals,
            )
    conn.close()


def get_setting(key: str, default: Any = None) -> Any:
    conn = get_conn()
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    conn.close()
    if not row:
        return default
    try:
        return json.loads(row["value"])
    except Exception:
        return row["value"]


def set_setting(key: str, value: Any) -> None:
    conn = get_conn()
    now = datetime.now().isoformat(timespec="seconds")
    with conn:
        conn.execute(
            """
            INSERT INTO settings (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
            """,
            (key, json.dumps(value, ensure_ascii=False), now),
        )
    conn.close()


def get_source_info(source: str) -> Dict[str, Any]:
    conn = get_conn()
    row = conn.execute("SELECT * FROM data_sources WHERE source = ?", (source,)).fetchone()
    conn.close()
    if not row:
        return {"source": source, "enabled": 0, "status": "not_connected", "config": {}, "stats": {}}
    d = dict(row)
    d["config"] = json.loads(d.pop("config_json") or "{}")
    d["stats"] = json.loads(d.pop("stats_json") or "{}")
    return d


def get_all_sources(redact_secrets: bool = True) -> Dict[str, Dict[str, Any]]:
    conn = get_conn()
    rows = conn.execute("SELECT * FROM data_sources").fetchall()
    conn.close()
    out: Dict[str, Dict[str, Any]] = {}
    secret_keys = {"password", "client_secret", "access_token", "refresh_token", "app_password", "app_secret"}
    for r in rows:
        d = dict(r)
        cfg = json.loads(d.pop("config_json") or "{}")
        if redact_secrets:
            redacted = {}
            for k, v in cfg.items():
                if k in secret_keys and v:
                    redacted[k] = "••••••••"
                    redacted[f"has_{k}"] = True
                else:
                    redacted[k] = v
            cfg = redacted
        d["config"] = cfg
        d["stats"] = json.loads(d.pop("stats_json") or "{}")
        out[d["source"]] = d
    return out


def update_source_info(
    source: str,
    *,
    enabled: Optional[int] = None,
    status: Optional[str] = None,
    last_sync: Optional[str] = None,
    last_error: Optional[str] = None,
    config_patch: Optional[Dict[str, Any]] = None,
    stats_patch: Optional[Dict[str, Any]] = None,
) -> None:
    cur = get_source_info(source)
    cfg = cur.get("config", {})
    if config_patch:
        for k, v in config_patch.items():
            if v == "••••••••":
                continue
            cfg[k] = v
    stats = cur.get("stats", {})
    if stats_patch:
        stats.update(stats_patch)

    conn = get_conn()
    with conn:
        conn.execute(
            """
            UPDATE data_sources
            SET enabled = ?,
                status = ?,
                last_sync = ?,
                last_error = ?,
                config_json = ?,
                stats_json = ?
            WHERE source = ?
            """,
            (
                cur["enabled"] if enabled is None else enabled,
                cur["status"] if status is None else status,
                cur.get("last_sync") if last_sync is None else last_sync,
                cur.get("last_error") if last_error is None else last_error,
                json.dumps(cfg, ensure_ascii=False),
                json.dumps(stats, ensure_ascii=False),
                source,
            ),
        )
    conn.close()


def upsert_daily_health(record: Dict[str, Any], merge_non_null: bool = True) -> None:
    date_str = record["date"]
    conn = get_conn()
    existing = conn.execute("SELECT * FROM daily_health WHERE date = ?", (date_str,)).fetchone()
    now = datetime.now().isoformat(timespec="seconds")

    cols = [
        "rhr", "sleep_hr", "hrv_ms", "wrist_temp_c", "sleep_stress", "resp_rate", "spo2_pct",
        "sleep_score", "sleep_total_min", "sleep_deep_min", "sleep_core_min",
        "sleep_rem_min", "sleep_awake_min", "sleep_start", "sleep_end",
        "sleep_efficiency", "wake_up_latency_min", "steps", "today_steps",
        "active_kcal", "exercise_min", "body_battery", "vo2max_aw", "vo2max_garmin",
        "lthr_bpm", "lt_pace_sec", "readiness_score", "recovery_hours",
        "strain_pct", "recovery_pct", "is_demo"
    ]

    if existing and merge_non_null:
        ex = dict(existing)
        incoming_demo = int(record.get("is_demo", 0))
        ex_demo = int(ex.get("is_demo", 0))
        merged: Dict[str, Any] = {"date": date_str}
        for c in cols:
            if c == "is_demo":
                merged[c] = 1 if (ex_demo == 1 and incoming_demo == 1) else 0
                continue
            val = record.get(c)
            if ex_demo == 1 and incoming_demo == 0:
                # Never retain synthetic demo values when real data arrives for this date
                merged[c] = val
            else:
                merged[c] = val if val is not None else ex.get(c)

        ex_sources = set(json.loads(ex.get("sources_json") or "[]"))
        if ex_demo == 1 and incoming_demo == 0:
            ex_sources.discard("demo")
        new_sources = set(record.get("sources", []))
        merged["sources_json"] = json.dumps(sorted(ex_sources | new_sources), ensure_ascii=False)
    else:
        merged = {"date": date_str}
        for c in cols:
            merged[c] = record.get(c, 0 if c == "is_demo" else None)
        merged["sources_json"] = json.dumps(sorted(set(record.get("sources", []))), ensure_ascii=False)

    merged["updated_at"] = now
    all_keys = ["date"] + cols + ["sources_json", "updated_at"]
    placeholders = ", ".join(["?"] * len(all_keys))
    updates = ", ".join([f"{k} = excluded.{k}" for k in all_keys if k != "date"])

    with conn:
        conn.execute(
            f"""
            INSERT INTO daily_health ({', '.join(all_keys)})
            VALUES ({placeholders})
            ON CONFLICT(date) DO UPDATE SET {updates}
            """,
            [merged[k] for k in all_keys],
        )
    conn.close()


def upsert_activity(act: Dict[str, Any]) -> bool:
    """
    Upsert activity with cross-source deduplication (if another real source already logged
    an activity within +/- 6 minutes of the same category & similar duration, merge fields).
    """
    conn = get_conn()
    incoming_demo = int(act.get("is_demo", 0))

    # If real data arrives, purge demo activities once handled by caller, or check overlap
    if incoming_demo == 0 and act.get("start_time"):
        same_day = conn.execute(
            "SELECT * FROM activities WHERE date = ? AND is_demo = 0",
            (act["date"],),
        ).fetchall()
        for row in same_day:
            if row["id"] == act["id"]:
                break
            if row["category"] == act["category"]:
                try:
                    t1 = datetime.fromisoformat(row["start_time"].replace("Z", "+00:00")).replace(tzinfo=None)
                    t2 = datetime.fromisoformat(act["start_time"].replace("Z", "+00:00")).replace(tzinfo=None)
                    if abs((t1 - t2).total_seconds()) <= 420:
                        # Merge missing metrics into existing row rather than duplicating
                        merged_source = row["source"]
                        if act["source"] not in merged_source:
                            merged_source = f"{merged_source}+{act['source']}"
                        with conn:
                            conn.execute(
                                """
                                UPDATE activities
                                SET source = ?,
                                    moving_sec = CASE WHEN COALESCE(moving_sec, 0) > 0 THEN moving_sec ELSE ? END,
                                    avg_hr = COALESCE(avg_hr, ?),
                                    max_hr = COALESCE(max_hr, ?),
                                    elevation_gain_m = CASE WHEN elevation_gain_m > 0 THEN elevation_gain_m ELSE ? END,
                                    avg_cadence = COALESCE(avg_cadence, ?),
                                    avg_power = CASE WHEN COALESCE(?, 0) > COALESCE(avg_power, 0) THEN ? ELSE COALESCE(avg_power, ?) END,
                                    aerobic_te = COALESCE(aerobic_te, ?),
                                    anaerobic_te = COALESCE(anaerobic_te, ?),
                                    ef = COALESCE(?, ef),
                                    vdot_est = COALESCE(?, vdot_est),
                                    trimp = CASE WHEN COALESCE(?, 0) > COALESCE(trimp, 0) THEN ? ELSE COALESCE(trimp, ?) END
                                WHERE id = ?
                                """,
                                (
                                    merged_source,
                                    act.get("moving_sec"),
                                    act.get("avg_hr"),
                                    act.get("max_hr"),
                                    act.get("elevation_gain_m", 0),
                                    act.get("avg_cadence"),
                                    act.get("avg_power"),
                                    act.get("avg_power"),
                                    act.get("avg_power"),
                                    act.get("aerobic_te"),
                                    act.get("anaerobic_te"),
                                    act.get("ef"),
                                    act.get("vdot_est"),
                                    act.get("trimp"),
                                    act.get("trimp"),
                                    act.get("trimp"),
                                    row["id"],
                                ),
                            )
                        conn.close()
                        return False
                except Exception:
                    pass

    cols = [
        "id", "source", "external_id", "start_time", "date", "name",
        "sport_type", "category", "duration_sec", "moving_sec", "distance_m",
        "elevation_gain_m", "avg_hr", "max_hr", "avg_pace_sec", "avg_cadence",
        "avg_power", "calories", "trimp", "aerobic_te", "anaerobic_te",
        "ef", "vdot_est", "raw_json", "is_demo"
    ]
    vals = []
    for c in cols:
        if c == "raw_json":
            raw = act.get("raw_json", "{}")
            vals.append(raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False))
        elif c == "is_demo":
            vals.append(incoming_demo)
        elif c in ("distance_m", "elevation_gain_m"):
            vals.append(float(act.get(c) or 0.0))
        else:
            vals.append(act.get(c))

    placeholders = ", ".join(["?"] * len(cols))
    updates = ", ".join([f"{c} = excluded.{c}" for c in cols if c != "id"])
    with conn:
        conn.execute(
            f"""
            INSERT INTO activities ({', '.join(cols)})
            VALUES ({placeholders})
            ON CONFLICT(id) DO UPDATE SET {updates}
            """,
            vals,
        )
    conn.close()
    return True


def clear_demo_data_if_real_present() -> None:
    conn = get_conn()
    real_health = conn.execute("SELECT COUNT(*) AS c FROM daily_health WHERE is_demo = 0").fetchone()["c"]
    real_act = conn.execute("SELECT COUNT(*) AS c FROM activities WHERE is_demo = 0").fetchone()["c"]
    with conn:
        if real_health >= 3:
            conn.execute("DELETE FROM daily_health WHERE is_demo = 1")
        if real_act >= 3:
            conn.execute("DELETE FROM activities WHERE is_demo = 1")
    conn.close()
