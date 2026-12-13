# fanconsole · 飞牛 fnOS 风扇温控控制台

面向 **YNH-990 / RK3399** 板卡的飞牛 fnOS（fnOS）第三方应用（fpk），提供一套**自包含**的 PWM 风扇温控方案：内置温控引擎（Python，仅标准库）+ Web 控制台前端 + PWM 设备树 overlay 自愈。**全新系统装完本应用即可控风扇**，不需要手工配 dtbo、不需要额外装 systemd 服务。

- 当前版本：**2.0.5**
- 应用平台：`arm`（arm64 / RK3399）
- 最低系统：fnOS `1.2.0`
- 服务端口：`8900`（UI 与 API 同端口）
- 运行身份：`root`（需要写 `/sys/class/pwm` 与 `/boot`）

## 为什么需要它

RK3399 板卡（如音诺恒 YNH-990 商显板）无风扇、被动散热，长时间满载会顶到降频温度。板子的背光接口（PH2.0 6P）里带 `+12V / GND / BL-PWM`，其中 PWM 由 `pwmchip0/pwm0` 输出，频率 25 kHz（`period=40000ns`），**极性为 `inversed`**——占空比越大，风扇越快。

难点不在温控算法，而在 PWM 通道能不能出来：

- 该内核 **未开启 `CONFIG_OF_OVERLAY`**，configfs 方式加载 overlay 无效；
- PWM 节点只能由 **U-Boot 启动期**通过 `/boot/overlay-user/pwm1-fan.dtbo` + `/boot/fnEnv.txt` 的 `user_overlays=pwm1-fan` 加载；
- 一旦 dtbo 缺失或 `fnEnv.txt` 条目丢失，`/sys/class/pwm/pwmchip0/pwm0` 整组节点就不存在，风扇完全不可控。

本应用把这套链路做成"开箱即用 + 可自愈"：安装时部署 dtbo 与引导条目，运行期持续探活，界面上一键修复，并在需要时提示重启。

## 功能

| 能力 | 说明 |
|---|---|
| 温控引擎 | 单进程 Python，2 秒采样一次，EMA 平滑（`ema_alpha=0.35`）+ 单步限速（`max_step=10`），带启动/停止迟滞 |
| 双模式 | `auto`（按温度曲线自动调速）、`manual`（固定占空比） |
| 曲线可编辑 | 启动/停止温度、最低占空比、温度-占空比折线点、应急温度均可在线改 |
| 引导自愈 | `/api/overlay/repair` 幂等部署 `pwm1-fan.dtbo` 与 `fnEnv.txt` 条目，改动后提示重启 |
| 状态探活 | 温度、占空比、模式、PWM 就绪、overlay 三项检查（dtbo / fnEnv / boot cfg）一次看全 |
| 单端口 UI+API | 前端 iframe 内嵌进 fnOS 桌面，也支持浏览器直连 `http://<NAS_IP>:8900` |
| 空载停转 | 低于 `stop_temp` 直接停转，避免低速啸叫 |

## 硬件与系统要求

| 项 | 要求 |
|---|---|
| 板卡 | RK3399，实测 **音诺恒 YNH-990**（背光 6P 座取 +12V/GND/BL-PWM） |
| PWM 通道 | `pwmchip0/pwm0`，`period=40000`（25 kHz），`polarity=inversed` |
| 系统 | 飞牛 fnOS ≥ 1.2.0（Debian 12 基座，实测内核 `6.18.18.c1202-trim`） |
| 风扇 | 12V 2/3/4 线 PWM 风扇（接 BL-PWM 做调速；4 线扇的测速线应用不读） |
| 权限 | 应用以 root 运行（`config/privilege` → `run-as: root`） |

> 接线务必断电操作；BL-PWM 与风扇 PWM 线对接，风扇 12V/GND 与座子 12V/GND 对应。反接可能打穿 PWM 输出级。

## 安装

### 方式一：应用中心安装 fpk

下载 `fanconsole_<version>_arm.fpk`，在 fnOS 应用中心选择"手动安装"，或在设备上：

```bash
sudo appcenter-cli install-local /path/to/fanconsole_2.0.5_arm.fpk
```

### 方式二：源码在设备侧打包后安装

```bash
# 设备上（需要 fnpack，/usr/local/bin/fnpack）
git clone https://github.com/huang29671/fanconsole.git
cd fanconsole
sudo fnpack build -d .
sudo appcenter-cli install-local ./fanconsole_2.0.5_arm.fpk
```

### 安装后必查三步

```bash
# 1) 服务与版本
curl -s http://127.0.0.1:8900/api/sysinfo | python3 -m json.tool   # 应见 "version": "2.0.5"

# 2) PWM 是否就绪
ls /sys/class/pwm/pwmchip0/pwm0/     # 需有 duty_cycle period enable polarity 四个节点

# 3) 引导层是否到位
curl -s http://127.0.0.1:8900/api/status | python3 -m json.tool    # 看 overlay.* 三项为 true
```

若 `overlay.dtbo_exists=false` 或 `pwm.ready=false`：在控制台点 **修复引导（repair）**，然后**重启一次**让 U-Boot 重新加载 dtbo（内核不支持运行期 overlay，重启是必需的）。

## 使用

浏览器打开 `http://<NAS_IP>:8900`，或在 fnOS 桌面点「风扇控制台」图标。

- **自动模式**：按曲线调速。空载低于 `stop_temp` 停转；超过 `start_temp` 起转，按曲线插值到 `max_duty`；到 `emergency_temp` 直接拉满。
- **手动模式**：滑杆直接给占空比，适合压测或静音调试。
- **保存配置**：写回 `@appdata/fanconsole/config.json`，重启后沿用。

### 默认温控曲线

| 温度（℃） | 占空比（%） |
|---|---|
| 49 | 22 |
| 52 | 34 |
| 56 | 48 |
| 60 | 62 |
| 64 | 78 |
| 68 | 90 |
| 74 | 100 |

`start_temp=49`、`stop_temp=45`、`min_duty=22`、`emergency_temp=78`（应急拉满）、`interval=2.0s`、`ema_alpha=0.35`、`max_step=10`。

实测（YNH-990 被动散热，室温约 25℃）：空载停转；满载 auto 稳态 **56–58℃**，占空比约 29%–34%（对应 50℃ 附近）。

## HTTP API

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/status` | 实时状态：温度、duty、mode、`pwm.ready`、`overlay.*` |
| GET | `/api/config` | 当前完整配置（含 curve） |
| POST | `/api/config` | 提交配置（服务端做类型与边界归一，非法值自动纠正） |
| GET | `/api/sysinfo` | 版本、系统、板卡、PWM/overlay 摘要 |
| POST | `/api/mode` | `{"mode": "auto"|"manual", "seq": <n>}` |
| POST | `/api/duty` | `{"duty": 0-100, "seq": <n>}`（手动模式） |
| POST | `/api/overlay/repair` | 幂等部署 dtbo + `fnEnv.txt`，返回是否 `need_reboot` |
| POST | `/api/system/reboot` | 触发重启（repair 后生效所必需） |

前端所有请求带 `seq` 递增序号，用于丢弃乱序响应。

## 构建

本工程是标准 fpk 工程，用飞牛官方 `fnpack` 打包：

```bash
fnpack build -d .        # 产出 fanconsole_<version>_arm.fpk，checksum 会被重算写回 manifest
```

- `fnpack` 为 **arm64 二进制**，请在目标设备（或同架构环境）上构建；GitHub Actions 的 x86_64 runner 只做结构与语法校验（见 `.github/workflows/validate.yml`）。
- 工程内 9 个 cmd 钩子必须齐全（`install_init`/`install_callback`/`config_init`/`config_callback`/`upgrade_init`/`upgrade_callback`/`uninstall_init`/`uninstall_callback`/`main`），缺一个 `fnpack build` 即报 `Required file ... is missing`。
- `wizard/` 若存在必须为空目录（写 `{"steps":[]}` 会让打包失败）。

### 目录结构

```
manifest                 fpk 清单（名称/版本/端口/changelog/checksum）
cmd/                     9 个生命周期钩子；main 为启停入口（start/stop/status）
app/engine.py            温控引擎 + HTTP 服务（单文件，仅标准库）
app/ui/config            桌面入口定义（iframe，icon=images/icon_{0}.png）
app/ui/images/           桌面图标（icon_64.png / icon_256.png）
app/www/                 控制台前端（index.html 自包含）
app/overlay/pwm1-fan.dtbo PWM 通道设备树 overlay 源
config/                  应用级 privilege（run-as: root）与资源声明
docs/                    安装、配置、排障
```

## 已知限制

- **内核不支持运行期 overlay**：任何 dtbo 变更后必须重启，应用只能提示不能代劳。
- `appcenter-cli uninstall` 会把 `/boot/overlay-user/pwm1-fan.dtbo` 改名为 `pwm1-fan.dtbo.uninstall.<时间戳>`。重装后必须点一次 repair 写回，否则 PWM 节点不存在——这是卸载器行为，不是本应用缺陷。
- 只适配 `pwmchip0/pwm0`（YNH-990 背光座对应通道）。换板需改 `engine.py` 的 PWM 路径常量与 dtbo。
- 不读风扇转速（无 TACH 引脚接入）。

## 版本

见 [CHANGELOG.md](CHANGELOG.md)。当前 `2.0.5` 修复"引擎自报版本仍为 2.0.3"（`read_version()` 只查 `APP_ROOT/manifest`，实际 manifest 在其上一级 `/var/apps/fanconsole/manifest`）。

## 致谢

见 [CREDITS.md](CREDITS.md)。

## 许可

[MIT](LICENSE) © huang