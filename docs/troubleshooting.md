# 排障

先跑一遍总检：

```bash
curl -s http://127.0.0.1:8900/api/status | python3 -m json.tool
curl -s http://127.0.0.1:8900/api/sysinfo | python3 -m json.tool
tail -n 50 /usr/local/apps/@appdata/fanconsole/app.log
```

## 1. `pwm.ready=false` / `/sys/class/pwm/pwmchip0/pwm0/` 不存在

PWM 节点没出来，风扇必然不可控。按顺序查：

| 检查 | 命令 | 判据 |
|---|---|---|
| dtbo 存在 | `ls -l /boot/overlay-user/` | 有 `pwm1-fan.dtbo`（不是 `.uninstall.<ts>` 或 `.bak.<ts>`） |
| fnEnv 条目 | `grep -n user_overlays /boot/fnEnv.txt` | 值中含 `pwm1-fan` |
| 是否需重启 | `/api/status` → `overlay.need_reboot` | true 就必须重启，内核不支持运行期 overlay |

处置：

```bash
curl -s -X POST http://127.0.0.1:8900/api/overlay/repair | python3 -m json.tool
sudo reboot
```

重启后仍无节点，用接口返回的 `overlay.pwm_missing_nodes` 看缺哪个节点（`duty_cycle`/`period`/`enable`/`polarity`）；四项全缺一般是 dtbo 未被 U-Boot 加载（`fnEnv.txt` 拼写、`overlay-user` 目录名、U-Boot 版本不支持 overlay 等）。

## 2. 卸载重装后风扇不动

**根因**：`appcenter-cli uninstall` 会把 dtbo 改名为 `pwm1-fan.dtbo.uninstall.<时间戳>`（卸载器行为，不是本应用缺陷）。重装只还原应用本体，不还原引导层。

**处置**：点一次界面上的「修复引导」，或：

```bash
sudo mv /boot/overlay-user/pwm1-fan.dtbo.uninstall.* /boot/overlay-user/pwm1-fan.dtbo
sudo reboot
```

验收必须看到 `overlay.dtbo_exists=true`，只看"应用已安装"没有意义。

## 3. fnOS 桌面图标显示破图 / 空白

**根因**：`app/ui/config` 里 `icon` 写成了 `ui/images/icon_{0}.png`。fnOS 以 `ui/` 为图标根替换 `{0}`，多带一级即 404。

**正确写法**：

```json
"icon": "images/icon_{0}.png"
```

验证：

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8900/../ui/images/icon_64.png
# 桌面实际取 /app/fanconsole/ui/images/icon_64.png，应为 200
```

改完需重装应用（`app/ui/config` 在安装时被读取缓存），然后刷新桌面。

## 4. `/api/sysinfo` 版本号是旧版本

**根因**：`read_version()` 只查 `APP_ROOT/manifest`，而运行态 `APP_ROOT` 是 `/var/apps/fanconsole/target`，真实 manifest 在其上一级 `/var/apps/fanconsole/manifest`，查不到就回退 `VERSION` 硬编码常量。

2.0.5 起改为多候选路径（`FANCONSOLE_MANIFEST` → `APP_ROOT/manifest` → 上一级 → `/var/apps/fanconsole/manifest` → `/usr/local/apps/@appcenter/fanconsole/manifest` → 再上一级）。自查：

```bash
grep -n "_manifest_candidates\|^VERSION" /var/apps/fanconsole/target/engine.py
```

若仍是旧行为，说明装的是 2.0.4 及更早的包。

## 5. 服务起不来 / 端口 8900 被占

```bash
sudo tail -n 80 /usr/local/apps/@appdata/fanconsole/app.log
sudo ss -lntp | grep 8900
sudo /var/apps/fanconsole/target/../cmd/main status   # 或直接 bash cmd/main status
```

- `engine missing`：应用本体不全，重装；
- 端口被占：先停旧进程（`cmd/main stop` 会 `pkill -f <APP_DIR>/engine.py`）；
- `nohup python3` 立刻退出：多为 `/usr/local/apps/@appdata/fanconsole` 不可写，检查 owner。

## 6. 自动模式下占空比不跟温度走

| 现象 | 检查 |
|---|---|
| duty 一直不变 | `mode` 是否被切到 `manual`；`/api/config` 看 `mode` |
| 温度高但 duty 上不去 | `max_duty` 是否被调低；曲线末点是否过低 |
| 温度低但不完全停转 | `stop_temp` 是否高于当前温度；`min_duty` 是否被当成了下限（停转优先于 min_duty） |
| 转速频繁跳变 | 减小 `ema_alpha`、减小 `max_step`、加大 `interval` |

## 7. fnpack 打包失败

| 报错 | 原因 | 处置 |
|---|---|---|
| `Required file ... is missing` | 9 个 cmd 钩子缺一 | 补齐 `install_init/install_callback/config_init/config_callback/upgrade_init/upgrade_callback/uninstall_init/uninstall_callback/main` |
| wizard 相关报错 | `wizard/` 里有文件（如 `{"steps":[]}`） | 删成空目录或不建 |
| 打包成功但安装后图标空白 | `icon` 路径多带 `ui/` | 见第 3 节 |
| checksum 与产物不符 | 手工改过 manifest 的 checksum | 让 `fnpack build` 重算，不要手填 |

## 8. 重启后配置丢失 / 回到默认

配置落在 `@appdata/fanconsole/config.json`，卸载应用会连 `@appdata` 一起清。升级（`upgrade_*`）不会。若重启后仍回到默认，检查 `config.json` 是否被写成只读或属主错误：

```bash
ls -l /usr/local/apps/@appdata/fanconsole/config.json
```