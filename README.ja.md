# xangi-cardputer-sensors

[English](./README.md) | **日本語** | [中文](./README.zh.md)

**M5Stack CardputerZero** 向けの **自己拡張型 M5Stack センサー＆アクチュエータ CLI（`cpz-sensor`）** と **母艦 `xangi` 用オンボーディングスキル** です。

未知の M5Stack ユニット（I2C / UART・Chain / GPIO）を繋いで `xangi` に「新しいセンサーを繋いだ」と話すだけで、`xangi` 自身がバス探索 → ユーザー確認 → Python ドライバ自動生成 → 安全＆実機検証ゲート → 永続登録まで自律完走し、その場でセンサー読み取りや LED 等の制御ができるようになります。

> 関連リポジトリ:
> - CardputerZero 実機チャットアプリ: [`xangi-cardputer-zero`](https://github.com/yutacar/xangi-cardputer-zero)
> - 母艦 xangi 公式プラグイン: [`xangi-cardputer-zero-plugin`](https://github.com/yutacar/xangi-cardputer-zero-plugin)

## 主な機能

1. **依存ゼロ・常駐不要の単機能 CLI（`src/cpz_sensor.py`）**
   - Python 3 標準ライブラリのみで動作。チャットアプリ本体に一切触れず安定稼働。
   - 内蔵 6 軸 IMU（`bmi270`）・地磁気（`bmm150`）・本体状態（`m5ioe1`）・Grove/Cap GPIO（`GPIO14`/`GPIO15`）を標準サポート。
   - `DRIVER_META["bus"]`（`"i2c"` / `"uart"` / `"gpio"`）に応じて `grove_fun` を自動切替。
2. **動的プラグインドライバ（`~/.config/cpz-sensors/drivers/*.py`）**
   - `cpz-sensor driver install` 時に AST 静的検査＋実機テストゲートを実行。
   - 危険な import/呼び出し（`subprocess`・`socket`・`eval` 等）と保護 I2C アドレス（`0x43` Cap LoRa-1262、`0x4F` M5IOE1）へのアクセスをコード側でハードブロック。
3. **安全な出力・アクチュエータ制御**
   - `cpz-sensor act <driver> <action> --params '<json>' [--dry-run]`: `DRIVER_META["actions"]` の許可リスト内のみ実行。
   - `cpz-sensor gpio-out <14|15> <on|off>`: Grove/Cap の `GPIO14`/`GPIO15` のみ出力を許可し、本体ピンを保護。
4. **対話型 `xangi` オンボーディングスキル（`skill/SKILL.md`）**
   - 実機検証済み：**Unit ENV**（I2C: DHT12 + BMP280 の温湿度・気圧）、**Unit ANGLE**（GPIO Hi/Lo 取得＋ADC 制約案内）、**M5Stack Chain Mono**（UART 8×8 LED マトリクスのスマイル点灯＆読み戻し検証）。

## 導入手順

### 1. CardputerZero と母艦 `xangi` へ一括配備

```bash
CPZ_TARGET=pi@<cardputer-ip> HOST_TARGET=<user>@<xangi-host> ./scripts/deploy.sh
```

### 2. 母艦 → CardputerZero の鍵認証 SSH 設定（初回のみ）

母艦で 1 回だけ実行します：
```bash
[ -f ~/.ssh/id_ed25519 ] || ssh-keygen -t ed25519 -N "" -f ~/.ssh/id_ed25519
ssh-copy-id pi@<cardputer-ip>
```

### 3. CardputerZero から `xangi` に話しかける

- 「新しいセンサーを繋いだから、読めるようにして今の値を教えて」
- 「新しい Chain を繋いだので確認して、スマイルを表示して」
- 「今の室温・湿度・気圧と本体の傾きを教えて」

## 複数台（2 台目以降）の追加＆IP 自動追従

[`xangi-cardputer-zero`](https://github.com/yutacar/xangi-cardputer-zero) と [`xangi-cardputer-zero-plugin`](https://github.com/yutacar/xangi-cardputer-zero-plugin) を組み合わせると、DHCP で IP が変わっても複数台の CardputerZero を自動で識別・追従できます。

1. **（任意）2 台目の端末名を設定**: 2 台目の `xangi-cardputer-zero/.env` に任意の ID を指定（省略時は `/etc/machine-id` から固定の `cpz-<8hex>` を自動発行）
   ```bash
   CPZ_DEVICE_ID=cpz-living
   CPZ_SSH_USER=pi
   ```
2. **2 台目へ `cpz-sensor` を配備＆母艦から SSH 鍵を 1 回登録**:
   ```bash
   CPZ_TARGET=pi@<2台目のIP> ./scripts/deploy.sh
   # 母艦 xangi で 2 台目に対して 1 回だけ実行:
   ssh-copy-id pi@<2台目のIP>
   ```
3. **2 台目から `xangi` へ 1 回話しかける**: 母艦ブリッジが自動で `~/.config/xangi-cpz-devices.json`（全端末の最新 IP 一覧）と `~/.config/xangi-cpz-sensor.env`（直近端末）を更新します。
4. **端末を指定して操作**: 「`cpz-living` の温度を教えて」「全台のセンサーを比較して」のように複数台とやり取りできます。

## テスト

```bash
python3 -m unittest discover -s tests -v
```

## ライセンス

[MIT License](./LICENSE)
