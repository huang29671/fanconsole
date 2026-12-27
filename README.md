# FanConsole · 飞牛 fnOS 风扇控制台

[![校验](https://github.com/huang29671/fanconsole/actions/workflows/validate.yml/badge.svg)](https://github.com/huang29671/fanconsole/actions/workflows/validate.yml)
[下载安装包](https://github.com/huang29671/fanconsole/releases/latest) · [安装与升级](docs/install.md) · [参数说明](docs/configuration.md) · [排障](docs/troubleshooting.md) · [版本记录](CHANGELOG.md)

为已启用 **PWM1** 的音诺恒 YNH-990 / RK3399 设计。引擎每 2 秒读取 CPU 和 GPU 温度，按较热的一侧调节输出。关闭网页后温控继续运行。

<img src="docs/mobile.png" width="282" alt="风扇控制台手机界面，使用模拟温度和输出数据" align="right">

## 2.3.0 的入口

用管理员账号登录飞牛，在网页桌面或手机 App 中打开「风扇控制台」。新版走飞牛统一网关 `/app/fanconsole/`，复用现有 HTTPS 地址和登录状态。无需给风扇新增端口转发。旧版独立的 8900 入口已停用。

- **自动**　默认 49°C 启动，45°C 停转，平滑调速并限制频繁启停。
- **手动与全速**　手动可选 22% 至 100%。升温时保护逻辑可提高输出。
- **限时停转**　最多 10 分钟，达到 60°C 或进入保护会提前恢复自动。
- **监测**　区分目标与驱动回读，显示双温区趋势和控制曲线。右图为模拟数据。
- **异常处理**　任一温区读数无效或达到 70°C 时请求全速。PWM 写入失败会显示输出未确认并重试。

## 安装前确认

实测环境为 fnOS 1.2.1102、arm64、内核 6.18.18.c1202-trim。应用以 root 运行，需要 `pwmchip0` 映射到 `ff420010.pwm`、通道 0 和与本板匹配的反相 PWM 接线。应用不会代装设备树或重启系统。其他板型和风扇请先独立核实适用性。

**PWM 回读只反映驱动设置。** 这块板没有接入测速反馈，无法测量 RPM 或确认风扇实际旋转。首次运行需在场检查转动、噪声和温度变化。

<br clear="right">

## 从源码验证或构建

~~~sh
python3 -B scripts/validate_repo.py -v
# 在具有 fnpack 的 Linux 构建环境中
bash scripts/package.sh
sha256sum -c fanconsole_2.3.0_arm.fpk.sha256
~~~

验证程序只运行离线测试。打包脚本使用临时目录，验证完成后将 FPK 和校验文件写入项目根目录。也可以用 `python3 -B scripts/validate_repo.py --fpk 文件路径` 比对本版本安装包与源码。重新打包时归档元数据会影响整包哈希，下载版请以对应发布页校验文件为准。

| 路径 | 内容 |
|---|---|
| `app/control.py` | 无硬件依赖的温控计算与参数校验 |
| `app/engine.py` | 传感器、PWM 回读、配置、统一网关与日志 |
| `app/ui/` 和 `app/www/` | 飞牛入口、图标和本地静态页面 |
| `cmd/` 和 `config/` | 应用生命周期和权限 |
| `tests/` 和 `scripts/` | 回归测试、校验、打包 |

## 致谢

见 [CREDITS.md](CREDITS.md)，感谢飞牛 fnOS 及上游工具和平台。

## 许可

[MIT](LICENSE) © huang
