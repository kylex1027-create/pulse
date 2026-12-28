#!/usr/bin/env python3
import json
import mimetypes
import os
import socket
import sys
import threading
import time
import traceback
import urllib.parse
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")

from engine.analytics import build_dashboard_payload
from engine.connectors import (
    GarminConnector,
    ICloudHealthConnector,
    StravaConnector,
    get_local_lan_ip,
    sync_all_enabled_sources,
)
from engine.database import get_setting, init_db, set_setting
from engine.seed_demo import ensure_seed_data

PORT = int(os.environ.get("PULSE_PORT", "8765"))

SSE_CLIENTS: List[Any] = []
SSE_LOCK = threading.Lock()


def broadcast_sse(event_type: str, data: Dict[str, Any]) -> None:
    msg = f"event: {event_type}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode("utf-8")
    with SSE_LOCK:
        alive = []
        for wfile in SSE_CLIENTS:
            try:
                wfile.write(msg)
                wfile.flush()
                alive.append(wfile)
            except Exception:
                pass
        SSE_CLIENTS[:] = alive


def trigger_cloud_publish_async() -> None:
    def _worker() -> None:
        try:
            from engine.cloud_export import publish_to_github_pages
            publish_to_github_pages()
        except Exception:
            pass
    threading.Thread(target=_worker, daemon=True).start()


def background_sync_loop() -> None:
    while True:
        interval_min = int(get_setting("auto_sync_minutes", 15) or 15)
        time.sleep(max(60, interval_min * 60))
        try:
            res = sync_all_enabled_sources()
            if res:
                broadcast_sse(
                    "sync_update",
                    {"time": datetime.now().strftime("%H:%M"), "results": res},
                )
                trigger_cloud_publish_async()
        except Exception:
            pass


class QuietThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        exc_type, _, _ = sys.exc_info()
        if exc_type in (ConnectionResetError, BrokenPipeError, TimeoutError):
            return
        super().handle_error(request, client_address)


class DualStackThreadingHTTPServer(QuietThreadingHTTPServer):
    address_family = socket.AF_INET6

    def server_bind(self) -> None:
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


class PulseRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stdout.write(f"[PULSE {datetime.now().strftime('%H:%M:%S')}] {fmt % args}\n")
        sys.stdout.flush()

    def _send_json(self, payload: Any, status: int = 200) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(raw)

    def _read_json_body(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-Filename")
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/api/dashboard":
            payload = build_dashboard_payload()
            lan_ip = get_local_lan_ip()
            payload["integration"] = {
                "lan_ip": lan_ip,
                "port": PORT,
                "webhook_lan_url": f"http://{lan_ip}:{PORT}/api/ingest/apple-health",
                "webhook_local_url": f"http://localhost:{PORT}/api/ingest/apple-health",
                "strava_callback_url": f"http://localhost:{PORT}/api/auth/strava/callback",
                "icloud_check": ICloudHealthConnector.check_icloud_drive_access(),
                "auto_sync_minutes": int(get_setting("auto_sync_minutes", 15) or 15),
            }
            self._send_json(payload)
            return

        if path == "/api/install-mac-mini.sh":
            script_path = os.path.join(BASE_DIR, "install_mac_mini.sh")
            if not os.path.exists(script_path):
                self._send_json({"ok": False, "error": "installer not found"}, 404)
                return
            with open(script_path, "rb") as fh:
                raw_sh = fh.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(raw_sh)))
            self.end_headers()
            self.wfile.write(raw_sh)
            return

        if path == "/api/migration-bundle":
            qs = urllib.parse.parse_qs(parsed.query)
            tok = (qs.get("token") or [""])[0]
            expected = get_setting("migration_token", "")
            if not expected or tok != expected:
                self._send_json({"ok": False, "error": "Unauthorized migration token"}, 403)
                return
            import io
            import tarfile
            from engine.database import DATA_DIR
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz") as tf:
                for root_d, _, files in os.walk(DATA_DIR):
                    for fn in files:
                        if fn.endswith(".log"):
                            continue
                        full_p = os.path.join(root_d, fn)
                        arcname = os.path.relpath(full_p, BASE_DIR)
                        tf.add(full_p, arcname=arcname)
                deploy_key = os.path.expanduser("~/.ssh/id_ed25519_pulse_deploy")
                if os.path.exists(deploy_key):
                    tf.add(deploy_key, arcname=".deploy_key/id_ed25519_pulse_deploy")
            raw_tar = buf.getvalue()
            self.send_response(200)
            self.send_header("Content-Type", "application/gzip")
            self.send_header("Content-Length", str(len(raw_tar)))
            self.end_headers()
            self.wfile.write(raw_tar)
            return

        if path == "/api/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            try:
                self.wfile.write(b"event: connected\ndata: {\"ok\":true}\n\n")
                self.wfile.flush()
                with SSE_LOCK:
                    SSE_CLIENTS.append(self.wfile)
                while True:
                    time.sleep(25)
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
            except Exception:
                with SSE_LOCK:
                    if self.wfile in SSE_CLIENTS:
                        SSE_CLIENTS.remove(self.wfile)
            return

        if path == "/api/auth/strava/callback":
            qs = urllib.parse.parse_qs(parsed.query)
            code = (qs.get("code") or [""])[0]
            if not code:
                self.send_response(302)
                self.send_header("Location", "/?strava=error")
                self.end_headers()
                return
            res = StravaConnector.exchange_code(code)
            broadcast_sse("sync_update", {"source": "strava", "result": res})
            loc = "/?strava=connected" if res.get("ok") else "/?strava=error"
            self.send_response(302)
            self.send_header("Location", loc)
            self.end_headers()
            return

        rel = "index.html" if path in ("/", "/index.html") else path.lstrip("/")
        if rel.startswith("static/"):
            rel = rel[len("static/"):]
        safe_path = os.path.normpath(os.path.join(STATIC_DIR, rel))
        if not safe_path.startswith(STATIC_DIR) or not os.path.isfile(safe_path):
            safe_path = os.path.join(STATIC_DIR, "index.html")

        ctype, _ = mimetypes.guess_type(safe_path)
        with open(safe_path, "rb") as fh:
            content = fh.read()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{ctype or 'text/html'}; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(content)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            if path == "/api/upload/apple-health":
                length = int(self.headers.get("Content-Length") or 0)
                fname = urllib.parse.unquote(self.headers.get("X-Filename") or "export.xml")
                raw_bytes = self.rfile.read(length)
                if fname.lower().endswith(".json"):
                    payload = json.loads(raw_bytes.decode("utf-8"))
                    res = ICloudHealthConnector.ingest_json_payload(payload)
                else:
                    res = ICloudHealthConnector.import_apple_health_file(raw_bytes, filename=fname)
                broadcast_sse("sync_update", {"source": "icloud", "result": res})
                self._send_json(res)
                return

            if path == "/api/upload/strava":
                length = int(self.headers.get("Content-Length") or 0)
                fname = urllib.parse.unquote(self.headers.get("X-Filename") or "activities.csv")
                raw_bytes = self.rfile.read(length)
                res = StravaConnector.import_strava_archive(raw_bytes, filename=fname)
                if res.get("ok"):
                    broadcast_sse("sync_update", {"source": "strava", "result": res})
                self._send_json(res)
                return

            body = self._read_json_body()

            if path == "/api/ingest/apple-health":
                res = ICloudHealthConnector.ingest_json_payload(body)
                broadcast_sse("sync_update", {"source": "icloud_webhook", "result": res})
                self._send_json(res)
                return

            if path == "/api/sync":
                target = body.get("source", "all")
                if target == "garmin":
                    res = {"garmin": GarminConnector.connect_and_sync(days=int(body.get("days", 30)), force_login=False)}
                elif target == "strava":
                    res = {"strava": StravaConnector.sync()}
                elif target == "icloud":
                    res = {"icloud": ICloudHealthConnector.scan_and_sync_icloud_folder()}
                else:
                    res = sync_all_enabled_sources()
                set_setting("last_sync_clock", datetime.now().strftime("%H:%M"))
                broadcast_sse("sync_update", {"source": target, "results": res})
                trigger_cloud_publish_async()
                self._send_json({"ok": True, "results": res, "clock": datetime.now().strftime("%H:%M")})
                return

            if path == "/api/connect/garmin":
                def on_progress(msg: str) -> None:
                    broadcast_sse("garmin_progress", {"message": msg})

                res = GarminConnector.connect_and_sync(
                    email=body.get("email"),
                    password=body.get("password"),
                    is_cn=bool(body.get("is_cn", True)),
                    mfa_code=body.get("mfa_code"),
                    days=int(body.get("days", 35)),
                    force_login=True,
                    progress_cb=on_progress,
                )
                if res.get("ok"):
                    broadcast_sse("sync_update", {"source": "garmin", "result": res})
                self._send_json(res)
                return

            if path == "/api/connect/strava":
                mode = body.get("mode", "oauth")
                if mode == "token":
                    tok = (body.get("access_token") or "").strip()
                    if not tok:
                        self._send_json({"ok": False, "error": "请先粘贴 Strava Access Token"})
                        return
                    res = StravaConnector.sync(manual_access_token=tok)
                    if res.get("ok"):
                        broadcast_sse("sync_update", {"source": "strava", "result": res})
                    self._send_json(res)
                    return

                client_id = (body.get("client_id") or "").strip()
                client_secret = (body.get("client_secret") or "").strip()
                valid, resolved_secret, err_msg = StravaConnector.validate_oauth_inputs(client_id, client_secret)
                if not valid:
                    self._send_json({"ok": False, "error": err_msg})
                    return

                redirect_uri = body.get("redirect_uri") or f"http://localhost:{PORT}/api/auth/strava/callback"
                auth_url = StravaConnector.build_authorize_url(client_id, resolved_secret, redirect_uri)
                self._send_json({"ok": True, "authorize_url": auth_url})
                return

            if path == "/api/connect/icloud":
                if body.get("file_path"):
                    fp = os.path.expanduser(body["file_path"].strip())
                    if not os.path.exists(fp):
                        self._send_json({"ok": False, "error": f"找不到文件: {fp}"}, 400)
                        return
                    if fp.lower().endswith(".json"):
                        with open(fp, "r", encoding="utf-8") as fh:
                            res = ICloudHealthConnector.ingest_json_payload(json.load(fh))
                    else:
                        res = ICloudHealthConnector.import_apple_health_file(fp)
                else:
                    res = ICloudHealthConnector.scan_and_sync_icloud_folder(body.get("icloud_folder"))
                if res.get("ok"):
                    broadcast_sse("sync_update", {"source": "icloud", "result": res})
                self._send_json(res)
                return

            if path == "/api/body-composition":
                from engine.database import get_conn
                now_iso = datetime.now().isoformat(timespec="seconds")
                b_date = (body.get("date") or datetime.now().strftime("%Y-%m-%d")).strip()
                weight = body.get("weight_kg")
                if not weight:
                    self._send_json({"ok": False, "error": "请填写体重 (kg)"}, 400)
                    return
                conn = get_conn()
                with conn:
                    conn.execute(
                        """
                        INSERT INTO body_composition
                        (date, measured_at, weight_kg, body_score, bmi, body_fat_pct, skeletal_muscle_kg, visceral_fat, bmr_kcal, note, source, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'manual_scale', ?)
                        ON CONFLICT(date) DO UPDATE SET
                          weight_kg = excluded.weight_kg,
                          body_score = COALESCE(excluded.body_score, body_score),
                          bmi = COALESCE(excluded.bmi, bmi),
                          body_fat_pct = COALESCE(excluded.body_fat_pct, body_fat_pct),
                          skeletal_muscle_kg = COALESCE(excluded.skeletal_muscle_kg, skeletal_muscle_kg),
                          visceral_fat = COALESCE(excluded.visceral_fat, visceral_fat),
                          bmr_kcal = COALESCE(excluded.bmr_kcal, bmr_kcal),
                          note = CASE WHEN excluded.note != '' THEN excluded.note ELSE note END,
                          updated_at = excluded.updated_at
                        """,
                        (
                            b_date,
                            body.get("measured_at") or datetime.now().strftime("%Y-%m-%d %H:%M"),
                            float(weight),
                            int(body["body_score"]) if body.get("body_score") not in (None, "") else None,
                            float(body["bmi"]) if body.get("bmi") not in (None, "") else None,
                            float(body["body_fat_pct"]) if body.get("body_fat_pct") not in (None, "") else None,
                            float(body["skeletal_muscle_kg"]) if body.get("skeletal_muscle_kg") not in (None, "") else None,
                            float(body["visceral_fat"]) if body.get("visceral_fat") not in (None, "") else None,
                            int(body["bmr_kcal"]) if body.get("bmr_kcal") not in (None, "") else None,
                            (body.get("note") or "").strip(),
                            now_iso,
                        ),
                    )
                conn.close()
                broadcast_sse("sync_update", {"source": "body_composition"})
                trigger_cloud_publish_async()
                self._send_json({"ok": True})
                return

            if path == "/api/tech-focus":
                from engine.database import get_conn
                now_iso = datetime.now().isoformat(timespec="seconds")
                conn = get_conn()
                if body.get("action") == "delete" and body.get("id"):
                    with conn:
                        conn.execute("DELETE FROM tech_focus_notes WHERE id = ?", (body["id"],))
                    conn.close()
                    broadcast_sse("sync_update", {"source": "tech_focus"})
                    self._send_json({"ok": True})
                    return

                sport_key = (body.get("sport_key") or "other").strip()
                label_map = {"swimming": "🏊 游泳", "running": "🏃 跑步", "cycling": "🚴 骑行", "strength": "🏋️ 力量"}
                sport_label = body.get("sport_label") or label_map.get(sport_key, "🎯 专项")
                title = (body.get("title") or "").strip()
                mantra = (body.get("mantra_html") or "").strip()
                raw_points = (body.get("points_text") or "").strip()
                if not title or not (mantra or raw_points):
                    conn.close()
                    self._send_json({"ok": False, "error": "请填写标题与技术要点内容"}, 400)
                    return

                items = []
                for idx, ln in enumerate([x.strip() for x in raw_points.splitlines() if x.strip()]):
                    if "：" in ln:
                        h, b = ln.split("：", 1)
                        items.append({"head": h.strip(), "body": b.strip()})
                    elif ":" in ln:
                        h, b = ln.split(":", 1)
                        items.append({"head": h.strip(), "body": b.strip()})
                    else:
                        items.append({"head": f"要点 {idx + 1}", "body": ln})

                sections = [{"key": "core", "badge": "核心要点", "title": title, "subtitle": "", "items": items}] if items else []
                nid = body.get("id") or f"tf-{sport_key}-{int(time.time())}"
                with conn:
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO tech_focus_notes
                        (id, sport_key, sport_label, title, mantra_html, sections_json, sort_order, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, 10, ?)
                        """,
                        (nid, sport_key, sport_label, title, mantra or title, json.dumps(sections, ensure_ascii=False), now_iso),
                    )
                conn.close()
                broadcast_sse("sync_update", {"source": "tech_focus"})
                trigger_cloud_publish_async()
                self._send_json({"ok": True, "id": nid})
                return

            if path == "/api/injury":
                from engine.database import get_conn
                mode = body.get("mode", "log")
                now_iso = datetime.now().isoformat(timespec="seconds")
                conn = get_conn()
                if mode == "profile":
                    with conn:
                        for pkey, default_name in (("left_knee", "左膝关节"), ("right_knee", "右膝关节")):
                            node = body.get(pkey)
                            if isinstance(node, dict):
                                conn.execute(
                                    """
                                    INSERT INTO injury_profiles
                                    (part_key, part_name, severity, status_tag, exam_date, exam_type, findings_summary, diagnosis_text, guardrail_advice, updated_at)
                                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                    ON CONFLICT(part_key) DO UPDATE SET
                                      severity = excluded.severity,
                                      status_tag = excluded.status_tag,
                                      exam_date = excluded.exam_date,
                                      exam_type = excluded.exam_type,
                                      findings_summary = excluded.findings_summary,
                                      diagnosis_text = excluded.diagnosis_text,
                                      guardrail_advice = excluded.guardrail_advice,
                                      updated_at = excluded.updated_at
                                    """,
                                    (
                                        pkey,
                                        node.get("part_name") or default_name,
                                        node.get("severity") or "amber",
                                        node.get("status_tag") or "观察保护中",
                                        node.get("exam_date") or "",
                                        node.get("exam_type") or "常规 MRI (特需)",
                                        node.get("findings_summary") or "",
                                        node.get("diagnosis_text") or "",
                                        node.get("guardrail_advice") or "",
                                        now_iso,
                                    ),
                                )
                else:
                    log_date = (body.get("date") or datetime.now().strftime("%Y-%m-%d")).strip()
                    with conn:
                        conn.execute(
                            """
                            INSERT INTO injury_logs
                            (date, left_pain, right_pain, swelling, stiffness, rehab_done, note, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(date) DO UPDATE SET
                              left_pain = excluded.left_pain,
                              right_pain = excluded.right_pain,
                              swelling = excluded.swelling,
                              stiffness = excluded.stiffness,
                              rehab_done = excluded.rehab_done,
                              note = excluded.note,
                              updated_at = excluded.updated_at
                            """,
                            (
                                log_date,
                                int(body.get("left_pain") or 0),
                                int(body.get("right_pain") or 0),
                                body.get("swelling") or "无",
                                body.get("stiffness") or "无",
                                1 if body.get("rehab_done") else 0,
                                (body.get("note") or "").strip(),
                                now_iso,
                            ),
                        )
                conn.close()
                broadcast_sse("sync_update", {"source": "injury"})
                trigger_cloud_publish_async()
                self._send_json({"ok": True})
                return

            if path == "/api/planned-workout":
                from engine.database import get_conn
                from engine.connectors import map_sport_category
                action = body.get("action", "save")
                conn = get_conn()
                if action == "delete" and body.get("id"):
                    with conn:
                        conn.execute("DELETE FROM planned_workouts WHERE id = ?", (body["id"],))
                    conn.close()
                    broadcast_sse("sync_update", {"source": "planned_workout"})
                    self._send_json({"ok": True})
                    return

                w_date = (body.get("date") or "").strip()
                title = (body.get("title") or "").strip()
                if not w_date or not title:
                    conn.close()
                    self._send_json({"ok": False, "error": "请填写日期与课表名称"}, 400)
                    return
                cat = map_sport_category(body.get("category") or title)
                dur_min = body.get("duration_min")
                dur_sec = int(float(dur_min) * 60) if dur_min not in (None, "") else None
                dist_km = body.get("distance_km")
                dist_m = float(dist_km) * 1000.0 if dist_km not in (None, "") else None
                desc = (body.get("description") or "").strip()
                wid = body.get("id") or f"manual-{w_date}-{int(time.time())}"
                with conn:
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO planned_workouts
                        (id, date, title, sport_type, category, duration_sec, distance_m, steps_count, steps_summary, steps_json, description, source, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, '[]', ?, 'manual', ?)
                        """,
                        (wid, w_date, title, cat, cat, dur_sec, dist_m, desc, desc, datetime.now().isoformat(timespec="seconds")),
                    )
                conn.close()
                broadcast_sse("sync_update", {"source": "planned_workout"})
                trigger_cloud_publish_async()
                self._send_json({"ok": True, "id": wid})
                return

            if path == "/api/profile":
                cur = get_setting("athlete_profile", {}) or {}
                for k in (
                    "name", "max_hr", "resting_hr", "lthr_bpm", "lt_pace_sec",
                    "vo2max_garmin", "cycling_ftp", "peak_year", "peak_vdot",
                    "peak_fitness_index", "strength_target_28d", "fitness_engine_label"
                ):
                    if k in body and body[k] not in (None, ""):
                        cur[k] = body[k]
                set_setting("athlete_profile", cur)
                if "auto_sync_minutes" in body:
                    set_setting("auto_sync_minutes", int(body["auto_sync_minutes"]))
                broadcast_sse("sync_update", {"source": "profile"})
                self._send_json({"ok": True, "profile": cur})
                return

            self._send_json({"ok": False, "error": f"Unknown endpoint: {path}"}, 404)
        except Exception as exc:
            traceback.print_exc()
            self._send_json({"ok": False, "error": str(exc)}, 500)


def main() -> None:
    init_db()
    ensure_seed_data()
    t = threading.Thread(target=background_sync_loop, daemon=True)
    t.start()
    try:
        server = DualStackThreadingHTTPServer(("::", PORT), PulseRequestHandler)
    except Exception:
        server = QuietThreadingHTTPServer(("0.0.0.0", PORT), PulseRequestHandler)
    print(f"PULSE Live Health & Athletic Dashboard running on http://127.0.0.1:{PORT} and http://localhost:{PORT}")
    server.serve_forever()


if __name__ == "__main__":
    main()
