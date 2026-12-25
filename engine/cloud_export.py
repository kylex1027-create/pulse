import base64
import json
import os
import shutil
import subprocess
from datetime import datetime
from typing import Any, Dict, Optional

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from .analytics import build_dashboard_payload
from .database import BASE_DIR, get_setting, set_setting

DOCS_DIR = os.path.join(BASE_DIR, "docs")
DOCS_DATA_DIR = os.path.join(DOCS_DIR, "data")
STATIC_DIR = os.path.join(BASE_DIR, "static")

PBKDF2_ITERATIONS = 120_000


def get_cloud_passcode() -> str:
    env_pw = os.environ.get("PULSE_PASSCODE", "").strip()
    if env_pw:
        return env_pw
    saved = get_setting("cloud_passcode", "")
    if saved and isinstance(saved, str) and len(saved.strip()) >= 4:
        return saved.strip()
    default_pw = "Pulse1027"
    set_setting("cloud_passcode", default_pw)
    return default_pw


def encrypt_payload_aes_gcm(payload: Dict[str, Any], passcode: str) -> Dict[str, Any]:
    raw_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    salt = os.urandom(16)
    iv = os.urandom(12)
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=PBKDF2_ITERATIONS,
    )
    key = kdf.derive(passcode.encode("utf-8"))
    aesgcm = AESGCM(key)
    ct_with_tag = aesgcm.encrypt(iv, raw_bytes, None)
    return {
        "v": 1,
        "alg": "AES-256-GCM",
        "iter": PBKDF2_ITERATIONS,
        "salt": base64.b64encode(salt).decode("ascii"),
        "iv": base64.b64encode(iv).decode("ascii"),
        "ct": base64.b64encode(ct_with_tag).decode("ascii"),
        "exported_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }


def export_static_site(passcode: Optional[str] = None) -> Dict[str, Any]:
    pw = (passcode or get_cloud_passcode()).strip()
    os.makedirs(DOCS_DATA_DIR, exist_ok=True)

    # Touch .nojekyll so GitHub Pages serves everything cleanly
    with open(os.path.join(DOCS_DIR, ".nojekyll"), "w", encoding="utf-8") as fh:
        fh.write("")

    # Copy static assets into docs/ and rewrite absolute /static/ URLs to relative ./
    for fname in ("index.html", "styles.css", "app.js"):
        src = os.path.join(STATIC_DIR, fname)
        dst = os.path.join(DOCS_DIR, fname)
        with open(src, "r", encoding="utf-8") as fh:
            content = fh.read()
        if fname == "index.html":
            content = content.replace('href="/static/styles.css"', 'href="./styles.css"')
            content = content.replace('src="/static/app.js"', 'src="./app.js"')
        with open(dst, "w", encoding="utf-8") as fh:
            fh.write(content)

    # Build sanitized dashboard payload (strip email/config metadata before encrypting)
    payload = build_dashboard_payload()
    if "meta" in payload and "sources" in payload["meta"]:
        for s in payload["meta"]["sources"].values():
            s["config"] = {}
    payload["cloud_snapshot"] = {
        "is_static_cloud": True,
        "exported_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }

    enc_doc = encrypt_payload_aes_gcm(payload, pw)
    enc_path = os.path.join(DOCS_DATA_DIR, "dashboard.enc.json")
    with open(enc_path, "w", encoding="utf-8") as fh:
        json.dump(enc_doc, fh, ensure_ascii=False)

    return {"ok": True, "path": enc_path, "exported_at": enc_doc["exported_at"]}


def publish_to_github_pages(passcode: Optional[str] = None, repo: str = "kylex1027-create/pulse") -> Dict[str, Any]:
    res = export_static_site(passcode=passcode)
    enc_path = res["path"]
    gh_bin = "/Users/kylexu/.gemini/config/plugins/github/skills/github/scripts/gh"
    if not os.path.exists(gh_bin):
        gh_bin = shutil.which("gh") or ""

    if gh_bin:
        try:
            with open(enc_path, "rb") as fh:
                b64_content = base64.b64encode(fh.read()).decode("ascii")
            sha_proc = subprocess.run(
                [gh_bin, "api", f"repos/{repo}/contents/docs/data/dashboard.enc.json", "--jq", ".sha"],
                capture_output=True,
                text=True,
                timeout=15,
            )
            cur_sha = sha_proc.stdout.strip() if sha_proc.returncode == 0 else ""
            cmd = [
                gh_bin, "api", "-X", "PUT",
                f"repos/{repo}/contents/docs/data/dashboard.enc.json",
                "-f", f"message=chore(snapshot): encrypted pulse sync {datetime.now().strftime('%Y-%m-%d %H:%M')}",
                "-f", f"content={b64_content}",
                "-f", "branch=main",
            ]
            if cur_sha:
                cmd.extend(["-f", f"sha={cur_sha}"])
            put_proc = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
            if put_proc.returncode == 0:
                return {**res, "pushed": True, "via": "gh_api"}
        except Exception:
            pass

    git_dir = os.path.join(BASE_DIR, ".git")
    if not os.path.isdir(git_dir):
        return {**res, "pushed": False, "reason": "git_not_initialized"}

    try:
        subprocess.run(["git", "add", "docs/"], cwd=BASE_DIR, check=True, capture_output=True)
        diff = subprocess.run(["git", "status", "--porcelain", "docs/"], cwd=BASE_DIR, capture_output=True, text=True)
        if not diff.stdout.strip():
            return {**res, "pushed": False, "reason": "no_changes"}
        msg = f"chore(snapshot): encrypted pulse sync {datetime.now().strftime('%Y-%m-%d %H:%M')}"
        subprocess.run(["git", "commit", "-m", msg], cwd=BASE_DIR, check=True, capture_output=True)
        push = subprocess.run(["git", "push", "origin", "main"], cwd=BASE_DIR, capture_output=True, text=True, timeout=35)
        return {**res, "pushed": push.returncode == 0}
    except Exception as exc:
        return {**res, "pushed": False, "error": str(exc)}
