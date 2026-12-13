# 变更记录

版本口径与 `manifest` 的 `version` 严格一致；包内 `engine.py` 的自报版本从安装后的真实 `manifest` 读取（2.0.5 起），不再依赖硬编码常量。

## 2.0.5

- 修复：引擎 `/api/sysinfo` 自报版本仍为 `2.0.3`。
  - 根因：`read_version()` 只查 `APP_ROOT/manifest`，而运行态 `APP_ROOT` 是 `/var/apps/fanconsole/target`（或 `/usr/local/apps/@appcenter/fanconsole`），真实 manifest 位于其上一级 `/var/apps/fanconsole/manifest`；查不到即回退硬编码常量。
  - 处置：新增 `_manifest_candidates()`，按以下顺序去重查找真实 manifest：`FANCONSOLE_MANIFEST` → `APP_ROOT/manifest` → `os.path.dirname(APP_ROOT)/manifest` → `/var/apps/fanconsole/manifest` → `/usr/local/apps/@appcenter/fanconsole/manifest` → `os.path.dirname(os.path.dirname(APP_ROOT))/manifest`；兜底常量同步为 `2.0.5` 并注明"仅兜底"。
  - 同步版本注释：`app/www/index.html`、`cmd/main`、`cmd/uninstall_init`。
- 验收：`/api/sysinfo` 返回 `version=2.0.5`；数据库 `app` 表 `fanconsole | 2.0.5 | running`；`pwm.ready=true`、`overlay.dtbo_exists=true`、`overlay.fnenv_has_overlay=true`、`overlay.boot_cfg_ok=true`、`overlay.need_reboot=false`。

## 2.0.4

- 修复：桌面图标二次破图。`app/ui/config` 的 `icon` 从 `ui/images/icon_{0}.png` 改回 `images/icon_{0}.png`（fnOS 以 `ui/` 为图标根做 `{0}` 替换，多带一级目录即 404）。
- 验收：`/app/fanconsole/ui/images/icon_64.png` 返回 200。

## 2.0.3

- 修复：三项运行期缺陷（PWM 就绪判定、overlay 探活、手动/自动模式切换后的 duty 回落）。
- 新增：`/api/overlay/repair` 幂等修复与 `/api/system/reboot` 触发。

## 2.0.2

- 修复：桌面图标缺失。
- 补齐 9 个 cmd 生命周期钩子，`fnpack build` 不再因缺 `uninstall_callback` 失败。

## 2.0.0

- 首个自包含版本：内置温控引擎 + Web 控制台 + PWM overlay 自愈，脱离外部脚本即可在新系统上直接控风扇。