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

    ver = datetime.now().strftime("%Y%m%d%H%M%S")
    # Copy static assets into docs/ and rewrite absolute /static/ URLs to relative ./ with cache-busting
    for fname in ("index.html", "styles.css", "app.js"):
        src = os.path.join(STATIC_DIR, fname)
        dst = os.path.join(DOCS_DIR, fname)
        with open(src, "r", encoding="utf-8") as fh:
            content = fh.read()
        if fname == "index.html":
            content = content.replace('href="/static/styles.css"', f'href="./styles.css?v={ver}"')
            content = content.replace('src="/static/app.js"', f'src="./app.js?v={ver}"')
            content = content.replace('/static/ironman-logo.png', f'./ironman-logo.png?v={ver}')
        with open(dst, "w", encoding="utf-8") as fh:
            fh.write(content)

    logo_src = os.path.join(STATIC_DIR, "ironman-logo.png")
    if os.path.exists(logo_src):
        shutil.copy2(logo_src, os.path.join(DOCS_DIR, "ironman-logo.png"))

    # Build sanitized dashboard payload (strip email/config/secret metadata)
    payload = build_dashboard_payload()
    if "meta" in payload and "sources" in payload["meta"]:
        for s in payload["meta"]["sources"].values():
            s["config"] = {}
    exported_at = datetime.now().strftime("%Y-%m-%d %H:%M")
    payload["cloud_snapshot"] = {
        "is_static_cloud": True,
        "exported_at": exported_at,
    }

    plain_path = os.path.join(DOCS_DATA_DIR, "dashboard.json")
    with open(plain_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))

    # Also refresh dashboard.enc.json so any browser tab caching older encrypted-loader JS never sees stale snapshots
    enc_path = os.path.join(DOCS_DATA_DIR, "dashboard.enc.json")
    try:
        enc_doc = encrypt_payload_aes_gcm(payload, pw)
        with open(enc_path, "w", encoding="utf-8") as fh:
            json.dump(enc_doc, fh, ensure_ascii=False, separators=(",", ":"))
    except Exception:
        pass

    return {"ok": True, "path": plain_path, "exported_at": exported_at}


def publish_to_github_pages(passcode: Optional[str] = None, repo: str = "kylex1027-create/pulse") -> Dict[str, Any]:
    git_dir = os.path.join(BASE_DIR, ".git")
    deploy_key = os.path.expanduser("~/.ssh/id_ed25519_pulse_deploy")
    env = os.environ.copy()
    if os.path.exists(deploy_key):
        env["GIT_SSH_COMMAND"] = (
            f"ssh -i {deploy_key} -p 443 -o IdentitiesOnly=yes "
            "-o StrictHostKeyChecking=accept-new -o ConnectTimeout=12"
        )

    # Pull any upstream UI/feature updates (e.g. weekly longevity issues) before regenerating docs/
    if os.path.isdir(git_dir):
        try:
            subprocess.run(
                ["git", "pull", "--rebase", "--autostash", "origin", "main"],
                cwd=BASE_DIR,
                env=env,
                capture_output=True,
                text=True,
                timeout=25,
            )
        except Exception as exc:
            print(f"[PULSE CLOUD] pre-export git pull skipped: {exc}", flush=True)

    res = export_static_site(passcode=passcode)

    if os.path.isdir(git_dir):
        try:
            subprocess.run(["git", "add", "docs/"], cwd=BASE_DIR, env=env, check=True, capture_output=True)
            diff = subprocess.run(
                ["git", "status", "--porcelain", "docs/"],
                cwd=BASE_DIR,
                env=env,
                capture_output=True,
                text=True,
            )
            if diff.stdout.strip():
                msg = f"chore(snapshot): pulse sync {datetime.now().strftime('%Y-%m-%d %H:%M')}"
                subprocess.run(["git", "commit", "-m", msg], cwd=BASE_DIR, env=env, check=True, capture_output=True)
            push = subprocess.run(
                ["git", "push", "origin", "main"],
                cwd=BASE_DIR,
                env=env,
                capture_output=True,
                text=True,
                timeout=35,
            )
            if push.returncode == 0:
                print(f"[PULSE CLOUD] pushed docs/ to origin/main at {res['exported_at']}", flush=True)
                return {**res, "pushed": True, "via": "git_ssh"}
            print(f"[PULSE CLOUD] git push failed ({push.returncode}): {push.stderr.strip()}", flush=True)
        except Exception as exc:
            print(f"[PULSE CLOUD] git push error: {exc}", flush=True)

    # Fallback: gh API (works when invoked inside Antigravity plugin shell)
    plain_path = res["path"]
    gh_bin = "/Users/kylexu/.gemini/config/plugins/github/skills/github/scripts/gh"
    if not os.path.exists(gh_bin):
        gh_bin = shutil.which("gh") or ""
    if gh_bin:
        try:
            with open(plain_path, "rb") as fh:
                b64_content = base64.b64encode(fh.read()).decode("ascii")
            sha_proc = subprocess.run(
                [gh_bin, "api", f"repos/{repo}/contents/docs/data/dashboard.json", "--jq", ".sha"],
                capture_output=True,
                text=True,
                timeout=15,
            )
            cur_sha = sha_proc.stdout.strip() if sha_proc.returncode == 0 else ""
            cmd = [
                gh_bin, "api", "-X", "PUT",
                f"repos/{repo}/contents/docs/data/dashboard.json",
                "-f", f"message=chore(snapshot): pulse sync {datetime.now().strftime('%Y-%m-%d %H:%M')}",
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

    return {**res, "pushed": False}
