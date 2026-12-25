#!/bin/zsh
set -e

echo "========================================================"
echo "  PULSE · Mac mini 常驻全功能服务 + 公网 HTTPS 隧道安装器"
echo "========================================================"

TARGET_DIR="$HOME/pulse-dashboard"
REPO_URL="https://github.com/kylex1027-create/pulse.git"
SOURCE_HOST="${PULSE_SOURCE_HOST:-http://192.168.3.227:8765}"
MIGRATION_TOKEN="${1:-}"

if [ ! -d "$TARGET_DIR/.git" ]; then
  echo "-> 正在克隆 PULSE 代码仓库到 $TARGET_DIR ..."
  git clone "$REPO_URL" "$TARGET_DIR"
else
  echo "-> 正在拉取最新代码 ..."
  git -C "$TARGET_DIR" pull --ff-only || true
fi

cd "$TARGET_DIR"

echo "-> 正在配置 Python 运行环境 ..."
python3 -m venv .venv
./.venv/bin/pip install --upgrade pip -q
./.venv/bin/pip install garminconnect garth requests cryptography -q

if [ -n "$MIGRATION_TOKEN" ]; then
  echo "-> 正在从局域网源主机 ($SOURCE_HOST) 同步您的 Garmin/Strava 会话与历史数据库 ..."
  if curl -fsSL "$SOURCE_HOST/api/migration-bundle?token=$MIGRATION_TOKEN" -o migration_bundle.tar.gz; then
    tar -xzf migration_bundle.tar.gz -C "$TARGET_DIR"
    rm -f migration_bundle.tar.gz
    echo "✅ 数据库、Garmin/Strava 免登录会话、核磁档案与周课表已完整迁移至 Mac mini！"
  else
    echo "⚠️ 未能直连源主机 $SOURCE_HOST（可能源电脑已休眠或不在同一 Wi-Fi），将初始化新库，稍后在网页登录一次 Garmin/Strava 即可。"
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

echo "✅ Mac mini 本地 7x24 常驻服务已启动：http://localhost:8765/"

# Download standalone cloudflared binary for Apple Silicon / Intel Mac if not present
mkdir -p "$TARGET_DIR/bin"
CF_BIN="$TARGET_DIR/bin/cloudflared"
if [ ! -x "$CF_BIN" ]; then
  echo "-> 正在配置 Cloudflare 免费公网 HTTPS 隧道客户端 ..."
  ARCH=$(uname -m)
  if [ "$ARCH" = "arm64" ]; then
    CF_TGZ="https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-darwin-arm64.tgz"
  else
    CF_TGZ="https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-darwin-amd64.tgz"
  fi
  if curl -fsSL "$CF_TGZ" -o /tmp/cloudflared.tgz; then
    tar -xzf /tmp/cloudflared.tgz -C "$TARGET_DIR/bin"
    chmod +x "$CF_BIN"
    rm -f /tmp/cloudflared.tgz
  fi
fi

if [ -x "$CF_BIN" ]; then
  cat > "$HOME/Library/LaunchAgents/com.pulse.tunnel.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.pulse.tunnel</string>
    <key>ProgramArguments</key>
    <array>
        <string>$CF_BIN</string>
        <string>tunnel</string>
        <string>--url</string>
        <string>http://127.0.0.1:8765</string>
        <string>--no-autoupdate</string>
    </array>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
    <key>StandardOutPath</key>
    <string>$TARGET_DIR/data/tunnel.log</string>
    <key>StandardErrorPath</key>
    <string>$TARGET_DIR/data/tunnel.log</string>
</dict>
</plist>
EOF
  launchctl bootout gui/$(id -u)/com.pulse.tunnel 2>/dev/null || true
  launchctl bootstrap gui/$(id -u) "$HOME/Library/LaunchAgents/com.pulse.tunnel.plist"
  launchctl kickstart -k gui/$(id -u)/com.pulse.tunnel
  echo "-> 正在等待生成外网公网 HTTPS 隧道域名 (约 5 秒) ..."
  sleep 6
  TUNNEL_URL=$(grep -oE "https://[a-zA-Z0-9-]+\.trycloudflare\.com" "$TARGET_DIR/data/tunnel.log" | tail -n 1 || true)
  if [ -n "$TUNNEL_URL" ]; then
    echo "========================================================"
    echo "🌐 您的 Mac mini 外网全功能实时访问网址："
    echo "   $TUNNEL_URL"
    echo "========================================================"
  fi
fi

LAN_IP=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || echo "localhost")
echo ""
echo "🎉 部署全部完成！"
echo "1. Mac mini 本机 Chrome 地址: http://localhost:8765/"
echo "2. 家里局域网手机/电脑地址:   http://$LAN_IP:8765/"
echo "3. 全球任意设备加密云端备份: https://kylex1027-create.github.io/pulse/"
