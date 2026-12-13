# 安装与硬件接线

## 一、硬件准备

| 件 | 说明 |
|---|---|
| 主机 | YNH-990（RK3399）已刷飞牛 fnOS，系统版本 ≥ 1.2.0 |
| 风扇 | 12V PWM 风扇（2/3/4 线均可，需带独立 PWM 调速线） |
| 取电口 | 板载背光接口 PH2.0 6P：`+12V / GND / BL-PWM` |
| 工具 | PH2.0 6P 端子线或杜邦线、万用表（核对接线用） |

### 接线（务必断电）

```
风扇 12V  (红) ── PH2.0 6P 的 +12V
风扇 GND  (黑) ── PH2.0 6P 的 GND
风扇 PWM  (蓝/黄) ── PH2.0 6P 的 BL-PWM   → 对应 pwmchip0/pwm0
风扇 TACH (绿/黄，4 线扇) ── 悬空（本应用不读转速）
```

- 不要从板子 5V 取电驱 12V 风扇；不要反接 12V/GND。
- 风扇功率建议 ≤ 0.3A（板载 12V 走线余量有限），大电流风扇请单独供电、只共地 + 接 PWM 信号。

### 关于 PWM 通道（关键背景）

- 该内核 **未开启 `CONFIG_OF_OVERLAY`**，`configfs` 方式加载 overlay 无效，PWM 节点只能由 **U-Boot 启动期**加载 `/boot/overlay-user/pwm1-fan.dtbo` 后出现。
- 通道参数：`period=40000`（25 kHz）、`polarity=inversed`（占空比越大越快）。
- 判定就绪：`/sys/class/pwm/pwmchip0/pwm0/` 下 `duty_cycle`、`period`、`enable`、`polarity` 四个节点都存在。

## 二、安装应用

### A. 应用中心手动安装

把 `fanconsole_2.0.5_arm.fpk` 拷到设备，应用中心 → 手动安装 → 选择该文件。

### B. 命令行安装

```bash
sudo appcenter-cli install-local /path/to/fanconsole_2.0.5_arm.fpk
```

### C. 源码自行打包后安装（推荐自行改过代码时用）

```bash
git clone https://github.com/huang29671/fanconsole.git
cd fanconsole
sudo bash scripts/package.sh ../out
sudo appcenter-cli install-local ../out/fanconsole_2.0.5_arm.fpk
```

打包需 `fnpack`（随系统提供，arm64 二进制），详见 [README](../README.md#构建)。

## 三、首次安装后的三步

安装器会把应用解到 `/var/apps/fanconsole/`，服务由 `cmd/main start` 拉起（root 身份，端口 8900）。

```bash
# 1) 服务活着、版本对上
curl -s http://127.0.0.1:8900/api/sysinfo | python3 -m json.tool

# 2) PWM 就绪
ls /sys/class/pwm/pwmchip0/pwm0/

# 3) 引导层三项
curl -s http://127.0.0.1:8900/api/status | python3 -m json.tool
```

期望：`pwm.ready=true`、`overlay.dtbo_exists=true`、`overlay.fnenv_has_overlay=true`、`overlay.boot_cfg_ok=true`。

**若 `dtbo_exists=false` 或 `pwm.ready=false`：**

```bash
curl -s -X POST http://127.0.0.1:8900/api/overlay/repair | python3 -m json.tool
# 返回 need_reboot=true 时重启一次（U-Boot 才会加载新 dtbo）
sudo reboot
```

重启后再查一遍三项，全部 true 即完成。

## 四、验收清单

| # | 检查 | 命令 | 期望 |
|---|---|---|---|
| 1 | 服务注册 | `appcenter-cli list \| grep fanconsole` | 版本 2.0.5，状态 running |
| 2 | 自报版本 | `curl -s :8900/api/sysinfo` | `version=2.0.5` |
| 3 | PWM 就绪 | `ls /sys/class/pwm/pwmchip0/pwm0/` | 四个节点齐全 |
| 4 | overlay 三项 | `/api/status` 的 `overlay.*` | 全 true，`need_reboot=false` |
| 5 | 图标 | `curl -sI :8900/../ui/images/icon_64.png` | 200（fnOS 桌面取 `/app/fanconsole/ui/images/icon_64.png`） |
| 6 | 温控生效 | `cat /sys/class/pwm/pwmchip0/pwm0/duty_cycle` | auto 模式下随温度变化 |

## 五、卸载与重装注意

`appcenter-cli uninstall` 会把 `/boot/overlay-user/pwm1-fan.dtbo` 改名为 `pwm1-fan.dtbo.uninstall.<时间戳>`（卸载器行为）。

- 重装后 PWM 节点不会自己回来，必须点一次 **修复引导（repair）** 再重启；
- 或手工恢复：`sudo mv /boot/overlay-user/pwm1-fan.dtbo.uninstall.* /boot/overlay-user/pwm1-fan.dtbo` 后重启。

## 六、数据与日志位置

| 内容 | 路径 |
|---|---|
| 配置 | `/usr/local/apps/@appdata/fanconsole/config.json` |
| 日志 | `/usr/local/apps/@appdata/fanconsole/app.log` |
| PID | `/usr/local/apps/@appdata/fanconsole/engine.pid` |
| 应用本体 | `/var/apps/fanconsole/target/`（engine.py + www） |
| manifest | `/var/apps/fanconsole/manifest` |