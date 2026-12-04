#!/usr/bin/env bash
# CardputerZero と母艦 xangi へ自己拡張型 cpz-sensor CLI およびスキルを配備するスクリプト
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
CPZ_TARGET="${CPZ_TARGET:-}"
HOST_TARGET="${HOST_TARGET:-}"

if [[ -z "$CPZ_TARGET" ]]; then
  echo "Usage: CPZ_TARGET=pi@<cardputer-ip> [HOST_TARGET=<user>@<xangi-host>] $0" >&2
  exit 1
fi

echo "==> [1/2] CardputerZero ($CPZ_TARGET) へ cpz-sensor を配置..."
scp "$ROOT_DIR/src/cpz_sensor.py" "$CPZ_TARGET:/tmp/cpz_sensor.py"
ssh -t "$CPZ_TARGET" "sudo install -m 0755 /tmp/cpz_sensor.py /usr/local/bin/cpz-sensor && rm -f /tmp/cpz_sensor.py && cpz-sensor probe i2c"

if [[ -n "$HOST_TARGET" ]]; then
  echo "==> [2/2] 母艦 xangi ($HOST_TARGET) へ cardputer-sensors スキルを配置..."
  ssh "$HOST_TARGET" "mkdir -p ~/ai-assistant-workspace/skills/cardputer-sensors ~/.config"
  scp "$ROOT_DIR/skill/SKILL.md" "$HOST_TARGET:~/ai-assistant-workspace/skills/cardputer-sensors/SKILL.md"
  ssh "$HOST_TARGET" "printf 'CPZ_SSH_TARGET=%s\n' '$CPZ_TARGET' > ~/.config/xangi-cpz-sensor.env && chmod 600 ~/.config/xangi-cpz-sensor.env"
  echo "==> 母艦から CardputerZero への SSH 鍵疎通を確認..."
  if ssh "$HOST_TARGET" "ssh -o ConnectTimeout=5 -o BatchMode=yes '$CPZ_TARGET' 'cpz-sensor probe i2c'" 2>/dev/null; then
    echo "==> OK! 母艦 xangi からパスワードなしで probe i2c が実行できました。"
  else
    echo "==> 注意: 母艦 ($HOST_TARGET) から $CPZ_TARGET への鍵認証 SSH が未設定です。"
  fi
fi

echo "==> 完了!"
