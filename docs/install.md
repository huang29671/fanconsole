# 安装、升级与回退

[返回首页](../README.md) · [故障排查](troubleshooting.md)

## 先核对设备

支持已启用 PWM1 的 YNH-990 / RK3399。最低 fnOS 版本由 manifest 声明为 1.2.1102。使用管理员账号，在设备上做只读检查。

~~~sh
uname -m -r
readlink -f /sys/class/pwm/pwmchip0
cat /sys/class/pwm/pwmchip0/npwm
for z in /sys/class/thermal/thermal_zone0 /sys/class/thermal/thermal_zone1; do
    cat "$z/type" "$z/temp"
done
~~~

确认控制器路径包含 `ff420010.pwm`，通道 0 可用，温区为 `cpu-thermal`、`gpu-thermal`。本板按 40000 ns、反相输出工作。确认接线和电气特性，并排除另一温控程序占用同一通道。控制器缺失或映射不同就停止安装。包内保留旧 overlay 资料，安装脚本不会修改 /boot。

## 安装

1. 从 [v2.3.0 发布页](https://github.com/huang29671/fanconsole/releases/tag/v2.3.0) 下载同一版的 FPK 和 `.sha256`。在下载目录执行 `sha256sum -c fanconsole_2.3.0_arm.fpk.sha256`。Windows 可使用 `Get-FileHash .\fanconsole_2.3.0_arm.fpk -Algorithm SHA256` 对照。
2. 在飞牛应用中心手动安装 FPK，确认权限和应用来源。等待启动后核对应用中心版本及运行状态。
3. 从管理员桌面打开风扇控制台。核对双温区、页面版本、PWM 回读及告警。现场确认散热条件允许后可短时切换全速，观察实际风扇，再切回自动并确认设置已生效。
4. 需要远程访问时，沿用原有飞牛登录入口，在手机 App 关闭旧页面重新打开。不要给风扇单独开放公网端口。

## 升级与回退

- 升级前保存当前可用的 FPK、版本、应用数据及 `TRIM_PKGVAR/config.json`，确保备份在应用目录之外。记录原有参数和可用的临时散热方案。旧配置仅迁移受支持的参数，先对照[取值范围](configuration.md)。
- 优先用应用中心升级。如果提示「已安装」，检查登记版本、引擎版本和入口是否都已更新。仅在确有必要、备份可恢复且允许中断时再卸载重装。桌面图标位置可能变化。不要直接覆盖运行中的程序。
- 升级失败时先保障散热。按原版本重新安装并恢复对应版本配置，跳过 PID、锁、Socket 和临时快照。核实单一引擎、应用状态、传感器和真实输出。旧版入口与新版不同，回退后勿对公网转发旧控制端口。
- 正常退出时引擎尝试请求全速。断电、进程被强制终止或驱动故障时无法保证这个动作执行。
