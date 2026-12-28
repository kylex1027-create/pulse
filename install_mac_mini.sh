#!/bin/zsh
set -e

echo "========================================================"
echo "  PULSE · Mac mini 7x24 自动同步 & GitHub Pages 推送安装器"
echo "========================================================"

TARGET_DIR="$HOME/pulse-dashboard"
REPO_HTTPS="https://github.com/kylex1027-create/pulse.git"
REPO_SSH="ssh://git@ssh.github.com:443/kylex1027-create/pulse.git"
SOURCE_HOST="${PULSE_SOURCE_HOST:-http://192.168.3.227:8765}"
MIGRATION_TOKEN="${1:-}"

if [ ! -d "$TARGET_DIR/.git" ]; then
  echo "-> 正在克隆 PULSE 代码仓库到 $TARGET_DIR ..."
  git clone "$REPO_HTTPS" "$TARGET_DIR"
else
  echo "-> 正在拉取最新代码 ..."
  git -C "$TARGET_DIR" pull --ff-only || true
fi

cd "$TARGET_DIR"
git config user.name "PULSE Bot"
git config user.email "pulse-bot@local"

echo "-> 正在配置 Python 运行环境 ..."
python3 -m venv .venv
./.venv/bin/pip install --upgrade pip -q
./.venv/bin/pip install garminconnect garth requests cryptography -q

if [ -n "$MIGRATION_TOKEN" ]; then
  echo "-> 正在从 MacBook Pro ($SOURCE_HOST) 迁移数据库、Garmin/Strava 会话与 GitHub 自动推送密钥 ..."
  if curl --noproxy '*' -fsSL "$SOURCE_HOST/api/migration-bundle?token=$MIGRATION_TOKEN" -o migration_bundle.tar.gz; then
    tar -xzf migration_bundle.tar.gz -C "$TARGET_DIR"
    rm -f migration_bundle.tar.gz
    if [ -f "$TARGET_DIR/.deploy_key/id_ed25519_pulse_deploy" ]; then
      mkdir -p "$HOME/.ssh"
      chmod 700 "$HOME/.ssh"
      mv "$TARGET_DIR/.deploy_key/id_ed25519_pulse_deploy" "$HOME/.ssh/id_ed25519_pulse_deploy"
      chmod 600 "$HOME/.ssh/id_ed25519_pulse_deploy"
      rm -rf "$TARGET_DIR/.deploy_key"
      git remote set-url origin "$REPO_SSH"
      echo "✅ GitHub SSH Deploy Key (443 端口) 已安装！"
    fi
    echo "✅ 数据库、Garmin/Strava 会话、核磁档案、体脂秤数据与课表已完整迁移！"
  else
    echo "❌ 无法连接源主机 $SOURCE_HOST，请确认两台 Mac 在同一个 Wi-Fi 且 MacBook Pro 未休眠。"
    exit 1
  fi
fi

mkdir -p "$HOME/Library/LaunchAgents" "$TARGET_DIR/data"

cat > "$HOME/Library/LaunchAgents/com.pulse.dashboard.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.pulse.dashboard</string>
    <key>ProgramArguments</key>
    <array>
        <string>$TARGET_DIR/.venv/bin/python</string>
        <string>$TARGET_DIR/server.py</string>
    </array>
    <key>WorkingDirectory</key>
    <string>$TARGET_DIR</string>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PULSE_PORT</key>
        <string>8765</string>
        <key>PYTHONUNBUFFERED</key>
        <string>1</string>
    </dict>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
    <key>StandardOutPath</key>
    <string>$TARGET_DIR/data/pulse-server.log</string>
    <key>StandardErrorPath</key>
    <string>$TARGET_DIR/data/pulse-server.err.log</string>
</dict>
</plist>
EOF

launchctl bootout gui/$(id -u)/com.pulse.dashboard 2>/dev/null || true
launchctl bootstrap gui/$(id -u) "$HOME/Library/LaunchAgents/com.pulse.dashboard.plist"
launchctl kickstart -k gui/$(id -u)/com.pulse.dashboard

echo "-> 正在测试 Mac mini 自动推送到 GitHub Pages ..."
./.venv/bin/python -c 'from engine.cloud_export import publish_to_github_pages; r = publish_to_github_pages(); print("PUBLISH_TEST:", r); assert r.get("pushed"), "GitHub push failed"'

LAN_IP=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || echo "localhost")
echo ""
echo "========================================================"
echo "🎉 Mac mini 7x24 自动同步服务部署完成！"
echo "1. 全球任意设备访问: https://kylex1027-create.github.io/pulse/"
echo "2. Mac mini 本机访问: http://localhost:8765/"
echo "3. 家里局域网访问:   http://$LAN_IP:8765/"
echo "========================================================"
