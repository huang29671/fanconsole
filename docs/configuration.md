# 配置与 API

## 一、配置项

配置文件：`/usr/local/apps/@appdata/fanconsole/config.json`（首次启动自动生成并归一化）。

| 键 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `mode` | string | `auto` | `auto` 按曲线调速；`manual` 固定占空比 |
| `manual_duty` | int | 40 | 手动模式占空比 0–100 |
| `start_temp` | float | 49.0 | 起转温度（℃） |
| `stop_temp` | float | 45.0 | 停转温度（℃），必须小于 `start_temp`，否则服务端自动纠正为 `start_temp - 2` |
| `min_duty` | int | 22 | 最低占空比（起转后不低于此值，避免堵转啸叫） |
| `max_duty` | int | 100 | 最高占空比 |
| `curve` | array | 见下 | `[温度℃, 占空比%]` 折线点，按温度升序 |
| `emergency_temp` | float | 78.0 | 应急温度，达到直接拉满 |
| `ema_alpha` | float | 0.35 | 温度 EMA 平滑系数（越大越灵敏、越小越稳） |
| `interval` | float | 2.0 | 采样周期（秒） |
| `max_step` | int | 10 | 单周期占空比最大变化量（%/周期），抑制风扇转速突变噪音 |

默认曲线：

```json
"curve": [[49,22],[52,34],[56,48],[60,62],[64,78],[68,90],[74,100]]
```

曲线语义：低于 `stop_temp` 停转；`start_temp` 处取 `min_duty`；中间按折线线性插值；超出最后一点后取 `max_duty`；达到 `emergency_temp` 立即 `max_duty`。

## 二、HTTP API

UI 与 API 同端口 `8900`，均为 JSON。前端请求带 `seq` 递增序号用于丢弃乱序响应。

### GET /api/status

```json
{
  "temp": 50.2,
  "duty": 31,
  "mode": "auto",
  "pwm": { "ready": true, "path": "/sys/class/pwm/pwmchip0/pwm0" },
  "overlay": {
    "dtbo_exists": true,
    "fnenv_has_overlay": true,
    "boot_cfg_ok": true,
    "pwm_channel_present": true,
    "pwm_missing_nodes": [],
    "need_reboot": false
  }
}
```

### GET /api/sysinfo

版本、系统信息与上述摘要。`version` 从**安装后的真实 manifest** 读取（`read_version()` 多候选路径），不是硬编码常量。

### GET / POST /api/config

`GET` 返回完整配置；`POST` 提交任意字段子集，服务端做类型转换与边界归一：

- `start_temp`/`stop_temp` 转 float，`stop_temp >= start_temp` 时压到 `start_temp - 2`；
- `min_duty`/`max_duty` 钳制到 0–100，且 `max_duty >= min_duty`。

```bash
curl -s -X POST http://127.0.0.1:8900/api/config \
  -H 'Content-Type: application/json' \
  -d '{"start_temp":50,"stop_temp":46,"min_duty":25}'
```

### POST /api/mode

```bash
curl -s -X POST http://127.0.0.1:8900/api/mode -d '{"mode":"manual","seq":1}'
```

### POST /api/duty

```bash
curl -s -X POST http://127.0.0.1:8900/api/duty -d '{"duty":60,"seq":2}'
```

仅在 `manual` 模式生效；`auto` 模式下由曲线接管。

### POST /api/overlay/repair

幂等部署：

1. 若 `app/overlay/pwm1-fan.dtbo` 与 `/boot/overlay-user/pwm1-fan.dtbo` 内容不一致 → 备份旧文件为 `.bak.<时间戳>` 后覆盖（`0644`）；
2. 确保 `/boot/fnEnv.txt` 含 `user_overlays=` 条目且包含 `pwm1-fan`；
3. 返回 `dtbo_changed` / `fnenv_changed` / `changed` / `need_reboot`。

**只要发生改动，`need_reboot` 即为 true**——内核不支持运行期 overlay，必须重启由 U-Boot 加载。

### POST /api/system/reboot

触发重启（repair 后使用）。调用前请确认无其他任务在跑。

## 三、手工调优建议

| 目标 | 调整 |
|---|---|
| 更安静 | 提高 `start_temp`（如 52）、降低 `min_duty`（如 18）、增大 `max_step` 抑制突变 |
| 更凉 | 降低 `start_temp`、抬高曲线中段占空比、`ema_alpha` 调小（更平滑但响应慢） |
| 减少转速抖动 | `ema_alpha` 0.2–0.3，`max_step` 8–12，`interval` 2–3 |
| 停转频繁启停 | 拉大迟滞：`start_temp - stop_temp ≥ 5` |

实测参考（YNH-990 无风扇被动贴片散热，室温约 25℃）：空载停转；满载 auto 稳态 56–58℃，占空比 29%–34%。

## 四、直接读写 sysfs（调试）

```bash
# 手动拉满（绕过应用，用于验证风扇与接线）
echo 40000 | sudo tee /sys/class/pwm/pwmchip0/pwm0/period
echo inversed | sudo tee /sys/class/pwm/pwmchip0/pwm0/polarity
echo 40000 | sudo tee /sys/class/pwm/pwmchip0/pwm0/duty_cycle
echo 1 | sudo tee /sys/class/pwm/pwmchip0/pwm0/enable

# 停转
echo 0 | sudo tee /sys/class/pwm/pwmchip0/pwm0/duty_cycle
```

调试完把 `mode` 交回 `auto`，否则应用的自动调节会覆盖手工值。