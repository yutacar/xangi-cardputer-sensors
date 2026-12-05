---
name: cardputer-sensors
description: >-
  M5Stack CardputerZero の内蔵センサー（IMU・地磁気・GPIO）および Grove / Cap へ接続した任意の M5Stack センサーを読み取るスキル。
  既知・登録済みセンサーの取得に加え、未知の新しいセンサーをユーザーと対話しながら I2C/GPIO 探索→レジスタ検証→ドライバ自動生成＆永続化まで自律完走する。
---

# CardputerZero M5Stack センサー運用＆自己オンボーディングスキル

CardputerZero 上の `cpz-sensor` CLI を SSH 経由で呼び出し、センサー値の取得と未知センサーの自動ドライバ登録を行います。

## 接続設定（複数台 CardputerZero・IP 自動追従対応）

母艦ブリッジが `~/.config/xangi-cpz-devices.json`（全端末一覧）と `~/.config/xangi-cpz-sensor.env`（直近で話しかけた端末の最新 IP）を自動更新します。

```bash
# 通常（直近の端末を使用）
source ~/.config/xangi-cpz-sensor.env 2>/dev/null || true

# 複数台から特定端末を選ぶ／全台確認する場合
cat ~/.config/xangi-cpz-devices.json 2>/dev/null || true

# 以降 ssh -o ConnectTimeout=5 -o BatchMode=yes -o StrictHostKeyChecking=accept-new "$CPZ_SSH_TARGET" "..." で実行
```

## モード 1：通常読み取り（登録済み・内蔵センサー）

```bash
# 登録済みドライバ一覧を確認
ssh -o ConnectTimeout=5 -o BatchMode=yes "$CPZ_SSH_TARGET" "cpz-sensor driver list"

# 登録済みドライバ（例: env）や内蔵センサー（imu / mag / gpio / system / all）を読み取り
ssh -o ConnectTimeout=5 -o BatchMode=yes "$CPZ_SSH_TARGET" "cpz-sensor read <target>"
```

## モード 2：未知センサーの対話オンボーディング（5 ステップ）

未登録のセンサーを繋いだと言われた場合、または `driver list` に対象がない場合は以下の手順で進めます。

### Step 1: バス探索（Read-Only）
```bash
ssh -o ConnectTimeout=5 -o BatchMode=yes "$CPZ_SSH_TARGET" "cpz-sensor probe i2c"
```
- `grove_5v_out` / `ext_5v_out` が `0` の場合は、本体の `Settings > ExtPort` で 5V 給電を ON にするよう案内する。
- `unknown_addresses` に新規 I2C アドレスがあれば I2C センサー。
- 外部 I2C 機器が未検出の場合は内蔵 `i2c-1`（RTC・マイク・キーボード）保護のため CLI が自動で `grove_fun=0` へ戻す。非 I2C（黒コネクタ・直接制御タイプ）のセンサー接続時は `grove_fun=1` のまま放置しないこと。
- I2C に新規アドレスがなければ、ユーザーに「コネクタの色（赤=I2C / 黒=アナログ・GPIO / 青=UART）」を確認しつつ、必要なら `cpz-sensor probe gpio --seconds 4` で変化を確認する（CardputerZero の Grove には ADC がないため、黒コネクタのアナログ単体直結は連続値不可であることを即説明して無駄な試行を止める）。

### Step 2: ユーザーへ 1 問だけ確認（HITL）
- センサー名・型番が未確認なら **1 問・2 行以内** で確認する（例：`新規アドレス 0x5c, 0x76 を検出しました。つないだセンサー名（例: Unit ENV）を教えてください。`）。すでにユーザーが伝えていれば省略可。

### Step 3: 安全なレジスタ検証（最大 3 回まで）
```bash
ssh -o ConnectTimeout=5 -o BatchMode=yes "$CPZ_SSH_TARGET" "cpz-sensor probe reg <addr> <reg> <len> [--delay 2.1]"
```
- **絶対禁止（GUARD）**: `protected_addresses`（`0x43` Cap LoRa-1262、`0x4f` 内蔵 M5IOE1 等）には絶対に書き込まない。
- 仕様に基づいてチップ ID や生バイトを確認する（DHT12 等のように更新間隔が約 2 秒必要なチップや、チェックサム・キャリブレーション計算が必要なチップに注意）。
- **試行上限**: 3 回試して読めない場合は深追いせず、実測結果と原因候補を簡潔に報告してユーザーへ相談する。

### Step 4: プラグインドライバ生成＆検証ゲート（SCORE）
Python 3 標準ライブラリのみ（`fcntl`, `os`, `struct`, `time`, `math` 等。`subprocess`/`socket`/`eval` 等の危険機能は自動ブロックされる）で以下の契約を満たすドライバを作成する：

```python
DRIVER_META = {
    "name": "<driver_name>",
    "bus": "i2c",  # "i2c"（既定）/ "uart"（Chain 等）/ "gpio"（自動で grove_fun を切替）
    "description": "<センサー名>",
    "addresses": [0xXX],
}

def read(bus_path: str = "/dev/i2c-1") -> dict:
    # I2C 等から実測して dict を返す（保護アドレス 0x43 / 0x4F は禁止）
    ...
```

作成したファイルを CardputerZero の `/tmp/<name>.py` へ送り、`cpz-sensor driver install` の検証ゲート（静的チェック＋実機実行テスト）を通過させて永続化する：

```bash
ssh -o ConnectTimeout=5 -o BatchMode=yes "$CPZ_SSH_TARGET" "cat <<'EOF' > /tmp/<name>.py
<ドライバコード>
EOF
cpz-sensor driver install <name> /tmp/<name>.py && rm -f /tmp/<name>.py"
```

### Step 5: 完了報告
- `installed: true` を確認したら、取得できた最新の実測値を簡潔に報告する。
- 次回からは対話不要で `cpz-sensor read <name>` で即答できる。

## モード 3：出力・制御系ユニット（LED / リレー / サーボ / ブザー等）

物理出力を伴うユニットも、同じ検証ゲート付きのドライバ（`def write(action, params, bus_path) -> dict`＋`DRIVER_META["actions"]` 必須）または GPIO 出力で安全に制御できます。

```bash
# I2C 出力ドライバの実行（--dry-run で事前検証可）
ssh -o ConnectTimeout=5 -o BatchMode=yes "$CPZ_SSH_TARGET" "cpz-sensor act <name> <action> --params '<json>'"

# 黒コネクタ GPIO 出力（リレー・単色 LED 等、GPIO14 / GPIO15 のみ許可）
ssh -o ConnectTimeout=5 -o BatchMode=yes "$CPZ_SSH_TARGET" "cpz-sensor gpio-out <14|15> <on|off>"
```

- **事前承認ルール（GUARD）**:
  - ユーザーが明示的に「LED を赤にして」「リレーを ON にして」と指示した場合は実行してよい。
  - 新規の出力ドライバを初回実行するとき、または指示が曖昧なときは、実行前に 1 行でユーザーへ承認を取る。
  - 保護アドレス（`0x43`, `0x4F`）および GPIO14/15 以外のピン操作は厳禁（CLI 側でもハードブロックされる）。

## 応答ルール
1. **必ず実測・実行コマンドを通してから答える**（推測値を返さない）。
2. CardputerZero の 320×170 画面でも読みやすいよう、確認質問・実行結果ともに短く簡潔にまとめる。
