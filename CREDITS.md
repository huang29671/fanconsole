# 致谢

本项目由 huang 编写并维护，运行于飞牛 fnOS 平台。以下上游项目/平台为本项目提供了必要的基础，致谢保留、不得删除或模糊化。

## 平台与工具链

| 项目 | 链接 | 本项目依赖的部分 |
|---|---|---|
| 飞牛 fnOS（fnOS） | https://www.fnnas.com/ | 应用中心、fpk 应用模型（manifest / cmd 生命周期钩子 / `TRIM_PKGVAR`、`TRIM_APPDEST` 环境变量）、桌面 iframe 入口 |
| `fnpack`（fnOS 官方打包工具） | 随 fnOS 系统提供（`/usr/local/bin/fnpack`） | fpk 打包与 checksum 重算 |
| `appcenter-cli`（fnOS 应用中心 CLI） | 随 fnOS 系统提供 | `install-local` / `uninstall` 等本地应用管理 |
| Debian 12 | https://www.debian.org/ | 系统基座、`python3` 运行时 |

## 硬件与内核

- 板卡：音诺恒 **YNH-990**（瑞芯微 RK3399 商显控制板）。
- 内核：`6.18.18.c1202-trim`（随系统镜像提供）。PWM 通道由 U-Boot 启动期加载 `/boot/overlay-user/pwm1-fan.dtbo` 后出现；本内核未开启 `CONFIG_OF_OVERLAY`，故运行期无法加载 overlay。
- 背光接口（PH2.0 6P）提供 `+12V / GND / BL-PWM`，本项目从该接口取电与 PWM 信号驱动 12V 风扇。

## 第三方代码

本项目**不包含**任何第三方源码。运行期仅使用 Python 3 标准库（`http.server`、`json`、`os`、`threading` 等），前端 `app/www/index.html` 为手写原生 HTML/CSS/JS，无外部 CDN 依赖。

## 参考与经验来源

- 飞牛 fnOS 第三方应用开发文档（应用包结构、manifest 字段口径、cmd 钩子约定）。
- RK3399 PWM 与设备树 overlay 相关内核文档。

如上述归属有遗漏或表述不当，请开 Issue 指出，会立即更正。