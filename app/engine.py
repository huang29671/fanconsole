#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
fanctl - YNH-990 (RK3399 / fnOS) PWM 风扇温控守护 + Web 控制台

硬件路径:
  PWM 通道: /sys/class/pwm/pwmchip0/pwm0  (ff420010.pwm / PWM1 / GPIO4_C6 / 板座 pin3 BL-PWM)
  频率: 25kHz (period=40000ns)
  实测映射: duty_cycle 越大 -> 转速越高 (0% = 停转, 100% = 全速)
  温度源: /sys/class/thermal/thermal_zone0/temp (cpu-thermal)
"""
import json
import logging
import logging.handlers
import os
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

APP_ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("FANCONSOLE_DATA") or "/usr/local/apps/@appdata/fanconsole"
APP_DIR = DATA_DIR
CONF_PATH = os.path.join(APP_DIR, "config.json")
RUN_DIR = os.path.join(DATA_DIR, "run")
STATE_PATH = os.path.join(RUN_DIR, "state.json")
LOG_PATH = os.path.join(DATA_DIR, "engine.log")
WWW_DIR = os.environ.get("FANCONSOLE_WWW") or os.path.join(APP_ROOT, "www")
BOOT_ROOT = os.environ.get("FANCONSOLE_BOOT") or "/boot"
OVERLAY_NAME = "pwm1-fan"
DTBO_SRC = os.path.join(APP_ROOT, "overlay", OVERLAY_NAME + ".dtbo")
VERSION = "2.0.5"  # 仅兜底：真实版本必须从安装后的 manifest 读取

CHIP = "/sys/class/pwm/pwmchip0"
PWM = os.path.join(CHIP, "pwm0")
PERIOD = 40000
PORT = int(os.environ.get("FANCONSOLE_PORT") or 8900)

DEFAULT_CONF = {
    "mode": "auto",
    "manual_duty": 50,
    "start_temp": 49.0,
    "stop_temp": 45.0,
    "min_duty": 22,
    "max_duty": 100,
    "curve": [[49, 22], [52, 34], [56, 48], [60, 62], [64, 78], [68, 90], [74, 100]],
    "emergency_temp": 78.0,
    "min_run_time": 45,
    "min_off_time": 25,
    "ema_alpha": 0.35,
    "interval": 2.0,
    "max_step": 10,
    "log_interval": 60,
    "temp_paths": ["/sys/class/thermal/thermal_zone0/temp"],
}

_lock = threading.Lock()
_wake = threading.Event()   # POST 后立即唤醒控制循环，避免等满一个 interval
_conf = dict(DEFAULT_CONF)
_state = {
    "temp": None, "ema": None, "duty": 0, "target": 0, "running": False,
    "mode": "auto", "ts": 0, "load": [0, 0, 0], "uptime_s": 0, "err": "",
}



# ---------------- 自包含：PWM overlay 自愈 / 系统信息 ----------------

PWM_NODES = ("duty_cycle", "period", "enable", "polarity")


def pwm_chip_present():
    """PWM1 控制器是否在内核注册（overlay 由 U-Boot 启动期加载成功后才会出现）。"""
    return os.path.isdir(CHIP)


def pwm_missing_nodes():
    """pwm0 通道缺失的关键节点；空列表表示节点齐全、可读写。"""
    if not os.path.isdir(PWM):
        return ["pwm0"]
    return [n for n in PWM_NODES if not os.path.exists(os.path.join(PWM, n))]


def pwm_channel_present():
    return pwm_missing_nodes() == []


def pwm_ready():
    """PWM 真就绪判定：必须 pwmchip0 存在且 pwm0 的 duty_cycle/period/enable/polarity 都在。

    只判断 pwmchip0 目录会让「overlay 未加载 / 通道未导出」的系统误报就绪，
    进而让前端隐去告警、让自愈逻辑判定"无需重启"，实际写 duty_cycle 直接抛
    FileNotFoundError。
    """
    return pwm_channel_present()


def _write_atomic(path, text):
    tmp = path + ".fanconsole.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


def _fnenv_user_overlays(fnenv):
    items = []
    try:
        with open(fnenv, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.strip().startswith("user_overlays="):
                    items = [x.strip() for x in line.split("=", 1)[1].replace("\n", "").split(",") if x.strip()]
    except Exception:
        pass
    return items


def overlay_status():
    """overlay 引导配置 + PWM 通道真实状态。

    need_reboot 语义收紧：只有在「引导配置齐全但 pwmchip0 根本没出现」时才为真
    （本内核 # CONFIG_OF_OVERLAY is not set，dtbo 只能由 U-Boot 启动期加载）。
    pwmchip0 已在、只是 pwm0 通道没导出 → 属运行期状态，重新 export 即可，不需要重启。
    """
    dtbo_dst = os.path.join(BOOT_ROOT, "overlay-user", OVERLAY_NAME + ".dtbo")
    fnenv = os.path.join(BOOT_ROOT, "fnEnv.txt")
    has_dtbo = os.path.isfile(dtbo_dst)
    has_line = OVERLAY_NAME in _fnenv_user_overlays(fnenv)
    boot_cfg_ok = bool(has_dtbo and has_line)
    chip = pwm_chip_present()
    missing = pwm_missing_nodes()
    ready = (missing == [])
    if chip and not ready:
        need_reboot = False
        hint = "pwmchip0 已就绪，pwm0 通道节点缺失(%s)，引擎会自动重新导出，无需重启" % ",".join(missing)
    elif boot_cfg_ok and not chip:
        need_reboot = True
        hint = "引导配置已就位，但本次开机未加载 PWM overlay，需重启一次后生效"
    elif not boot_cfg_ok and not chip:
        need_reboot = False
        hint = "引导配置缺失(dtbo=%s, fnEnv 条目=%s)，需一键修复并重启" % (has_dtbo, has_line)
    else:
        need_reboot = False
        hint = "PWM 通道可用"
    return {
        "dtbo_exists": has_dtbo,
        "fnenv_has_overlay": has_line,
        "boot_cfg_ok": boot_cfg_ok,
        "pwm_chip_present": chip,
        "pwm_channel_present": ready,
        "pwm_ready": ready,
        "pwm_missing_nodes": missing,
        "need_reboot": need_reboot,
        "msg": hint,
        "dtbo": dtbo_dst,
        "fnenv": fnenv,
    }


def _ensure_overlay_deploy():
    """幂等部署 pwm1-fan.dtbo 与 fnEnv.txt 的 user_overlays=。

    内核 CONFIG_OF_OVERLAY 未开启，dtbo 只能在 U-Boot 阶段加载，
    本函数只负责把文件与引导参数落盘，由下一次开机生效；已就绪时为 no-op。
    """
    info = {"dtbo_changed": False, "fnenv_changed": False, "changed": False,
            "need_reboot": False, "msg": ""}
    ovl_dir = os.path.join(BOOT_ROOT, "overlay-user")
    dtbo_dst = os.path.join(ovl_dir, OVERLAY_NAME + ".dtbo")
    fnenv = os.path.join(BOOT_ROOT, "fnEnv.txt")
    ts = time.strftime("%Y%m%d_%H%M%S")
    try:
        if not os.path.isfile(DTBO_SRC):
            info["msg"] = "dtbo 源缺失: %s" % DTBO_SRC
            return info
        want = open(DTBO_SRC, "rb").read()
        cur = open(dtbo_dst, "rb").read() if os.path.isfile(dtbo_dst) else None
        if cur != want:
            os.makedirs(ovl_dir, exist_ok=True)
            if cur is not None:
                os.replace(dtbo_dst, dtbo_dst + ".bak." + ts)
            with open(dtbo_dst, "wb") as f:
                f.write(want)
            os.chmod(dtbo_dst, 0o644)
            info["dtbo_changed"] = True
            info["changed"] = True
        if os.path.isfile(fnenv):
            raw = open(fnenv, encoding="utf-8", errors="replace").read()
            lines = raw.split("\n")
            idx = None
            for k, ln in enumerate(lines):
                if ln.strip().startswith("user_overlays="):
                    idx = k
                    break
            if idx is None:
                while lines and lines[-1] == "":
                    lines.pop()
                lines.append("user_overlays=" + OVERLAY_NAME)
                shutil.copyfile(fnenv, fnenv + ".bak." + ts)
                _write_atomic(fnenv, "\n".join(lines) + "\n")
                info["fnenv_changed"] = True
                info["changed"] = True
            else:
                cur_ovl = [x.strip() for x in lines[idx].split("=", 1)[1].split(",") if x.strip()]
                if OVERLAY_NAME not in cur_ovl:
                    cur_ovl.append(OVERLAY_NAME)
                    lines[idx] = "user_overlays=" + ",".join(cur_ovl)
                    shutil.copyfile(fnenv, fnenv + ".bak." + ts)
                    _write_atomic(fnenv, "\n".join(lines) + "\n")
                    info["fnenv_changed"] = True
                    info["changed"] = True
        else:
            info["msg"] = "fnEnv.txt 不存在，跳过引导参数写入: %s" % fnenv
        st = overlay_status()
        info["need_reboot"] = info["changed"] and not st["pwm_ready"]
        if info["changed"] and st["pwm_ready"]:
            info["msg"] = info["msg"] or "overlay 已落盘，当前系统 PWM 已就绪"
        elif info["need_reboot"]:
            info["msg"] = "overlay 已落盘，需重启一次后 PWM 生效"
    except Exception as e:
        info["msg"] = "overlay 部署失败: %s" % e
    return info



def ensure_overlay():
    """部署/更新 overlay 引导件，再复核真实状态给出 need_reboot 与提示。

    内核不支持 configfs overlay：只要本次真的改动了 dtbo 或 fnEnv.txt，
    就必须重启一次才生效，不能因为「当前 PWM 恰好能用」而回 need_reboot=false。
    """
    try:
        info = _ensure_overlay_deploy()
    except Exception as e:
        return {"ok": False, "changed": False, "need_reboot": False,
                "msg": "overlay 部署异常: %s" % e, "overlay": overlay_status()}
    if not isinstance(info, dict):
        info = {"ok": True, "changed": False}
    st = overlay_status()
    changed = bool(info.get("changed") or info.get("dtbo_changed") or info.get("fnenv_changed"))
    chip = st["pwm_chip_present"]
    ready = st["pwm_ready"]
    if changed:
        info["need_reboot"] = True
        info["msg"] = ("PWM overlay 已更新，将在下次重启后生效（当前 PWM 通道仍可用）"
                       if (chip and ready) else
                       "PWM overlay 已写入引导配置，需重启一次后生效")
    elif st["boot_cfg_ok"] and not chip:
        info["need_reboot"] = True
        info["msg"] = "引导配置已就位，但本次开机未加载 PWM overlay，需重启一次后生效"
    elif chip and not ready:
        info["need_reboot"] = False
        info["msg"] = "pwmchip0 已就绪，pwm0 通道节点缺失，引擎会自动重新导出，无需重启"
        try:
            pwm_init()
            st2 = overlay_status()
            if st2["pwm_ready"]:
                info["msg"] = "已重新导出 pwm0 通道，PWM 现在可用"
                info["overlay"] = st2
        except Exception as e:
            info["msg"] = "重新导出 pwm0 通道失败: %s" % e
    else:
        info["need_reboot"] = False
        info["msg"] = info.get("msg") or st["msg"]
    info["overlay"] = st
    return info


def _manifest_candidates():
    """manifest 候选路径：安装后 manifest 在 target 的上一级（/var/apps/<app>/manifest），
    不在 APP_ROOT 内；APP_ROOT 指向 /var/apps/<app>/target 或 /usr/local/apps/@appcenter/<app>。"""
    app = "fanconsole"
    seen, out = set(), []
    for p in [
        os.environ.get("FANCONSOLE_MANIFEST") or "",
        os.path.join(APP_ROOT, "manifest"),
        os.path.join(os.path.dirname(APP_ROOT), "manifest"),
        os.path.join("/var/apps", app, "manifest"),
        os.path.join("/usr/local/apps/@appcenter", app, "manifest"),
        os.path.join(os.path.dirname(os.path.dirname(APP_ROOT)), "manifest"),
    ]:
        if p and p not in seen:
            seen.add(p)
            out.append(p)
    return out


def read_version():
    for mf in _manifest_candidates():
        try:
            if not os.path.isfile(mf):
                continue
            for ln in open(mf, encoding="utf-8", errors="replace"):
                t = ln.strip()
                if t.startswith("version") and "=" in t:
                    v = t.split("=", 1)[1].strip()
                    if v:
                        return v
        except Exception:
            continue
    return VERSION


def setup_logging():
    logger = logging.getLogger("fanctl")
    logger.setLevel(logging.INFO)
    try:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        h = logging.handlers.RotatingFileHandler(
            LOG_PATH, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(h)
    except Exception:
        pass
    sh = logging.StreamHandler()
    sh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(sh)
    return logger


log = setup_logging()


def load_conf():
    global _conf
    try:
        with open(CONF_PATH, "r", encoding="utf-8") as f:
            c = json.load(f)
        merged = dict(DEFAULT_CONF)
        merged.update(c)
        _conf = merged
    except Exception:
        _conf = dict(DEFAULT_CONF)
    return _conf


def save_conf(new):
    global _conf
    merged = dict(DEFAULT_CONF)
    merged.update(_conf)
    for k in ("mode", "manual_duty", "start_temp", "stop_temp", "min_duty",
              "max_duty", "curve", "emergency_temp", "ema_alpha"):
        if k in new and new[k] is not None:
            merged[k] = new[k]
    # 数值合法性
    merged["start_temp"] = float(merged["start_temp"])
    merged["stop_temp"] = float(merged["stop_temp"])
    if merged["stop_temp"] >= merged["start_temp"]:
        merged["stop_temp"] = merged["start_temp"] - 2.0
    merged["min_duty"] = max(0, min(100, int(merged["min_duty"])))
    merged["max_duty"] = max(merged["min_duty"], min(100, int(merged["max_duty"])))
    merged["manual_duty"] = max(0, min(100, int(merged["manual_duty"])))
    if merged["mode"] not in ("auto", "manual", "off", "full"):
        merged["mode"] = "auto"
    try:
        os.makedirs(APP_DIR, exist_ok=True)
        tmp = CONF_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(merged, f, ensure_ascii=False, indent=2)
        os.replace(tmp, CONF_PATH)
    except Exception as e:
        log.error("保存配置失败: %s", e)
        return False
    _conf = merged
    return True


def pwm_write(name, val):
    with open(os.path.join(PWM, name), "w") as f:
        f.write(str(val))


def pwm_init():
    """确保 PWM 通道已导出并启用 25kHz。"""
    if not os.path.isdir(PWM):
        for attempt in range(3):
            try:
                with open(os.path.join(CHIP, "export"), "w") as f:
                    f.write("0")
                time.sleep(0.6)
                if os.path.isdir(PWM):
                    break
            except Exception as e:
                log.warning("export pwm0 尝试%d失败: %s", attempt + 1, e)
                time.sleep(1)
        # 已 requested 但节点缺失时，先 unexport 再 export
        if not os.path.isdir(PWM):
            try:
                with open(os.path.join(CHIP, "unexport"), "w") as f:
                    f.write("0")
                time.sleep(0.6)
                with open(os.path.join(CHIP, "export"), "w") as f:
                    f.write("0")
                time.sleep(0.6)
            except Exception as e:
                log.warning("unexport/re-export 失败: %s", e)
    if not os.path.isdir(PWM):
        log.error("PWM 通道不可用: %s", PWM)
        return False
    try:
        pwm_write("enable", 0)
    except Exception:
        pass
    try:
        pwm_write("period", PERIOD)
    except Exception as e:
        log.warning("写 period 失败: %s", e)
    try:
        pwm_write("polarity", "inversed")
    except Exception:
        pass
    try:
        pwm_write("duty_cycle", 0)
    except Exception:
        pass
    try:
        pwm_write("enable", 1)
    except Exception as e:
        log.error("enable 失败: %s", e)
        return False
    log.info("PWM 初始化完成 period=%d polarity=inversed", PERIOD)
    return True


_pwm_node_err_ts = 0.0


def set_duty(pct):
    """写占空比。节点缺失时先尝试重新导出通道，并做 30s 限流，避免每轮刷异常栈。"""
    global _pwm_node_err_ts
    try:
        pct = float(pct)
    except Exception:
        return False
    pct = max(0.0, min(100.0, pct))
    path = os.path.join(PWM, "duty_cycle")
    if not os.path.exists(path):
        now = time.time()
        if now - _pwm_node_err_ts >= 30:
            _pwm_node_err_ts = now
            log.warning("PWM 节点缺失(%s)，尝试重新导出 pwm0 通道", path)
            try:
                pwm_init()
            except Exception as e:
                log.warning("PWM 通道重导出失败: %s", e)
        if not os.path.exists(path):
            return False
    try:
        with open(path, "w") as f:
            f.write(str(int(round(pct * PERIOD / 100.0))))
        return True
    except Exception as e:
        now = time.time()
        if now - _pwm_node_err_ts >= 30:
            _pwm_node_err_ts = now
            log.warning("写 duty_cycle 失败(%s): %s", path, e)
        return False


def read_temp():
    vals = []
    for p in _conf.get("temp_paths") or DEFAULT_CONF["temp_paths"]:
        try:
            with open(p, "r") as f:
                vals.append(int(f.read().strip()) / 1000.0)
        except Exception:
            continue
    return max(vals) if vals else None


def read_load():
    try:
        with open("/proc/loadavg") as f:
            parts = f.read().split()
        return [float(parts[0]), float(parts[1]), float(parts[2])]
    except Exception:
        return [0.0, 0.0, 0.0]


def curve_eval(t, conf):
    pts = conf.get("curve") or DEFAULT_CONF["curve"]
    pts = sorted(pts, key=lambda x: x[0])
    if t <= pts[0][0]:
        return float(pts[0][1])
    if t >= pts[-1][0]:
        return float(pts[-1][1])
    for i in range(len(pts) - 1):
        t0, d0 = pts[i]
        t1, d1 = pts[i + 1]
        if t0 <= t <= t1:
            if t1 == t0:
                return float(d1)
            r = (t - t0) / (t1 - t0)
            return d0 + (d1 - d0) * r
    return float(pts[-1][1])


def write_state():
    try:
        os.makedirs(RUN_DIR, exist_ok=True)
        tmp = STATE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_state, f, ensure_ascii=False)
        os.replace(tmp, STATE_PATH)
    except Exception:
        pass


def control_loop():
    ema = None
    prev_t = None
    prev_ts = None
    last_duty = None
    running = False
    t_start = 0.0
    t_stop = 0.0
    last_log = 0.0
    rate_prev = 0.0
    boot = time.time()

    if not pwm_init():
        log.error("PWM 初始化失败，全速兜底")
        try:
            set_duty(100)
        except Exception:
            pass

    while True:
        try:
            conf = load_conf()
            interval = float(conf.get("interval") or 2.0)
            now = time.time()
            t = read_temp()
            target = 0.0
            err = ""
            emergency = False

            if t is None:
                target = 100.0
                err = "温度读取失败，全速兜底"
                emergency = True
                running = True
            else:
                if ema is None:
                    ema = t
                else:
                    a = float(conf.get("ema_alpha") or 0.35)
                    ema = ema + a * (t - ema)

                raw_rate = 0.0
                if prev_t is not None and prev_ts is not None and now > prev_ts:
                    raw_rate = (t - prev_t) / (now - prev_ts)
                rate = 0.5 * rate_prev + 0.5 * raw_rate
                rate_prev = rate

                mode = conf.get("mode", "auto")
                start_t = float(conf.get("start_temp", 44))
                stop_t = float(conf.get("stop_temp", 38))
                min_d = float(conf.get("min_duty") or 22)
                emg_t = float(conf.get("emergency_temp", 78))

                if ema >= emg_t:
                    emergency = True
                    target = 100.0
                    err = "紧急高温保护"
                    if not running:
                        running = True
                        t_start = now
                elif mode == "off":
                    target = 0.0
                    running = False
                elif mode == "full":
                    target = 100.0
                    running = True
                elif mode == "manual":
                    target = float(conf.get("manual_duty") or 0)
                    running = target > 0
                else:
                    if not running:
                        if ema >= start_t and (now - t_stop) >= float(conf.get("min_off_time") or 60):
                            running = True
                            t_start = now
                            target = min_d
                            log.info("风扇启动 温度%.1f℃ 初始%.0f%%", ema, target)
                        else:
                            target = 0.0
                    if running:
                        if ema <= stop_t and (now - t_start) >= float(conf.get("min_run_time") or 90) and rate <= 0.15:
                            running = False
                            t_stop = now
                            target = 0.0
                            log.info("风扇停止 温度%.1f℃", ema)
                        else:
                            target = curve_eval(ema, conf)
                            if rate > 0.08:
                                target += min(20.0, rate * 50.0)
                            target = max(target, min_d)
                            target = min(target, float(conf.get("max_duty") or 100))

            if emergency:
                set_duty(100.0)
                last_duty = 100.0
            else:
                if last_duty is not None and conf.get("mode", "auto") == "auto":
                    step = float(conf.get("max_step") or 10)
                    if target > last_duty + step:
                        target = last_duty + step
                    elif target < last_duty - step:
                        target = last_duty - step
                if last_duty is None or abs(target - last_duty) >= 0.5:
                    set_duty(target)
                    last_duty = target

            prev_t = t
            prev_ts = now

            with _lock:
                _state.update({
                    "temp": None if t is None else round(t, 1),
                    "ema": None if ema is None else round(ema, 1),
                    "duty": round(last_duty or 0, 0),
                    "target": round(target, 0),
                    "running": bool(running),
                    "mode": conf.get("mode", "auto"),
                    "ts": now,
                    "load": read_load(),
                    "uptime_s": int(now - boot),
                    "err": err,
                    "curve": conf.get("curve"),
                })
            write_state()

            if now - last_log >= float(conf.get("log_interval") or 60):
                last_log = now
                log.info("温度%.1f℃(平滑%.1f) 占空比%.0f%% 状态%s",
                         t if t is not None else -1, ema if ema is not None else -1,
                         last_duty or 0, "转" if running else "停")
        except Exception as e:
            log.exception("控制循环异常: %s", e)
        # 可被 POST 立即唤醒：指令生效延迟从 0~interval 压到毫秒级
        _wake.wait(max(1.0, interval))
        _wake.clear()


INDEX_HTML = """<!DOCTYPE html>
<html lang="zh-CN"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<meta name="theme-color" content="#0e1116">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="风扇">
<link rel="manifest" href="/manifest.webmanifest">
<link rel="apple-touch-icon" href="/icon.svg">
<title>风扇控制台</title>
<style>
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
body{margin:0;padding:16px;background:#0e1116;color:#e6e9ef;
font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif}
.wrap{max-width:760px;margin:0 auto}
.card{background:#181c24;border:1px solid #252b36;border-radius:16px;padding:18px;margin-bottom:14px}
.temp{font-size:56px;font-weight:700;line-height:1;letter-spacing:-2px}
.temp small{font-size:20px;font-weight:400;color:#8b93a3}
.row{display:flex;justify-content:space-between;align-items:center;margin:8px 0;font-size:14px}
.k{color:#8b93a3}.v{font-weight:600}
.bar{height:8px;background:#252b36;border-radius:6px;overflow:hidden;margin-top:8px}
.bar>i{display:block;height:100%;width:0;background:linear-gradient(90deg,#3d7eff,#54d1ff);
transition:width .35s ease;border-radius:6px}
.modes{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin-top:4px}
.modes button{min-height:46px}
svg#chart{min-height:190px}
@media(max-width:430px){.modes{grid-template-columns:repeat(2,1fr)}.wrap{padding:0}}
button{background:#232936;color:#c9d1e0;border:1px solid #2e3542;border-radius:12px;
padding:12px 4px;font-size:14px;font-family:inherit;transition:background .12s,border-color .12s,color .12s,transform .08s}
button.on{background:#2563eb;border-color:#2563eb;color:#fff;font-weight:600}
button:active{transform:scale(.97);background:#2c3444}
button.busy{opacity:.75}
.slider{width:100%;margin:14px 0 4px;-webkit-appearance:none;height:6px;border-radius:6px;
background:#252b36;outline:none}
.slider::-webkit-slider-thumb{-webkit-appearance:none;width:26px;height:26px;border-radius:50%;
background:#3d7eff;border:3px solid #181c24;box-shadow:0 0 0 1px #3d7eff}
.stepper{display:flex;align-items:center;gap:10px;margin:10px 0}
.stepper button{width:44px;padding:10px 0;font-size:18px}
.stepper input{flex:1;background:#232936;border:1px solid #2e3542;border-radius:10px;
color:#e6e9ef;text-align:center;font-size:16px;padding:10px;font-family:inherit}
h3{margin:0 0 12px;font-size:15px;color:#aab3c5;font-weight:600}
.badge{display:inline-block;padding:3px 10px;border-radius:20px;font-size:12px;font-weight:600}
.b-on{background:#14351f;color:#4ade80}.b-off{background:#2a2f3a;color:#8b93a3}
.b-hot{background:#3a1c1c;color:#f87171}
.foot{text-align:center;color:#4d5566;font-size:12px;margin-top:18px;line-height:1.6}
</style></head><body>
<div class="wrap">

<div class="card">
  <div class="row"><span class="k">CPU 温度</span><span id="badge" class="badge b-off">停转</span></div>
  <div class="temp"><span id="temp">--</span><small>℃</small></div>
  <div class="bar"><i id="bar"></i></div>
  <div class="row" style="margin-top:12px"><span class="k">风扇输出</span><span class="v" id="duty">0%</span></div>
  <div class="row"><span class="k">平滑温度</span><span class="v" id="ema">--</span></div>
  <div class="row"><span class="k">系统负载</span><span class="v" id="load">--</span></div>
</div>

<div class="card">
  <h3>运行模式</h3>
  <div class="modes">
    <button data-m="auto">自动</button>
    <button data-m="manual">手动</button>
    <button data-m="off">停转</button>
    <button data-m="full">全速</button>
  </div>
  <div id="manualBox" style="display:none">
    <input type="range" id="slider" class="slider" min="0" max="100" step="5" value="50">
    <div class="row"><span class="k">手动占空比</span><span class="v" id="sv">50%</span></div>
  </div>
</div>

<div class="card">
  <h3>自动温控参数</h3>
  <div class="row"><span class="k">启动温度</span></div>
  <div class="stepper">
    <button onclick="bump('start_temp',-1)">−</button>
    <input id="start_temp" type="number" step="1" min="30" max="85">
    <button onclick="bump('start_temp',1)">+</button>
  </div>
  <div class="row"><span class="k">停止温度（回差）</span></div>
  <div class="stepper">
    <button onclick="bump('stop_temp',-1)">−</button>
    <input id="stop_temp" type="number" step="1" min="20" max="80">
    <button onclick="bump('stop_temp',1)">+</button>
  </div>
  <div class="row"><span class="k">启动最低转速</span></div>
  <div class="stepper">
    <button onclick="bump('min_duty',-5)">−</button>
    <input id="min_duty" type="number" step="1" min="0" max="100">
    <button onclick="bump('min_duty',5)">+</button>
  </div>
  <button style="width:100%;margin-top:12px" onclick="saveCfg()">保存参数</button>
</div>

<div class="card">
  <h3>自动温控曲线</h3>
  <svg id="chart" viewBox="0 0 340 150" style="width:100%;height:auto">
    <g id="cGrid"></g><g id="cDyn"></g>
  </svg>
  <div class="row"><span class="k">实线=目标曲线　圆点=当前温度</span></div>
</div>

<div class="foot">YNH-990 · PWM1 / BL-PWM 25kHz<br>改动即时生效，掉电保持</div>

<script>
var CFG={},TIMER=null,CHART_KEY='',OPT={mode:null,ts:0},DRAGGING=false,POLL_MS=1000,LAST_TS=0,PENDING=0,MODE_SEQ=0,Q=Promise.resolve();
function q(id){return document.getElementById(id)}

function drawChart(curve,t){
  var sv=q('chart'); if(!curve||!curve.length||!sv) return;
  var W=340,H=150,pl=34,pr=10,pt=10,pb=24,xmin=30,xmax=85,ymin=0,ymax=100;
  function X(v){return pl+(Math.min(xmax,Math.max(xmin,v))-xmin)/(xmax-xmin)*(W-pl-pr)}
  function Y(v){return H-pb-(Math.min(ymax,Math.max(ymin,v))-ymin)/(ymax-ymin)*(H-pt-pb)}
  var key=JSON.stringify(curve);
  if(key!==CHART_KEY){
    CHART_KEY=key;
    var g='';
    for(var tv=30;tv<=85;tv+=10){
      g+='<line x1="'+X(tv)+'" y1="'+pt+'" x2="'+X(tv)+'" y2="'+(H-pb)+'" stroke="#232936" stroke-width="1"/>'+
         '<text x="'+X(tv)+'" y="'+(H-8)+'" fill="#5b6377" font-size="9" text-anchor="middle">'+tv+'</text>';
    }
    for(var dv=0;dv<=100;dv+=25){
      g+='<line x1="'+pl+'" y1="'+Y(dv)+'" x2="'+(W-pr)+'" y2="'+Y(dv)+'" stroke="#232936" stroke-width="1"/>'+
         '<text x="'+(pl-6)+'" y="'+(Y(dv)+3)+'" fill="#5b6377" font-size="9" text-anchor="end">'+dv+'</text>';
    }
    var pts=curve.map(function(c){return X(c[0])+','+Y(c[1])}).join(' ');
    g+='<polyline points="'+X(xmin)+','+Y(curve[0][1])+' '+pts+' '+X(xmax)+','+Y(curve[curve.length-1][1])+
       '" fill="none" stroke="#3d7eff" stroke-width="2.5" stroke-linejoin="round"/>';
    q('cGrid').innerHTML=g;
  }
  if(t===null||t===undefined){q('cDyn').innerHTML='';return}
  var d=curve[0][1];
  for(var i=0;i<curve.length;i++){if(t>=curve[i][0])d=curve[i][1]}
  if(t<curve[0][0])d=curve[0][1];
  if(t>curve[curve.length-1][0])d=curve[curve.length-1][1];
  q('cDyn').innerHTML='<line x1="'+X(t)+'" y1="'+pt+'" x2="'+X(t)+'" y2="'+(H-pb)+
    '" stroke="#54d1ff" stroke-width="1" stroke-dasharray="3 3"/>'+
    '<circle cx="'+X(t)+'" cy="'+Y(d)+'" r="5" fill="#54d1ff"/>';
}

function setModeUI(m){
  document.querySelectorAll('.modes button').forEach(function(el){
    el.classList.toggle('on',el.dataset.m===m)});
  q('manualBox').style.display=(m==='manual')?'block':'none';
}

function paint(s){
  if(!s) return;
  if(s.ts!==undefined&&s.ts!==null){
    var ts=Number(s.ts);
    if(LAST_TS&&ts<LAST_TS-0.0005) return;
    if(ts>LAST_TS) LAST_TS=ts;
  }
  var opt=!!(OPT.mode&&OPT.mode!==s.mode&&(PENDING>0||Date.now()-OPT.ts<2500));
  if(OPT.mode&&s.mode===OPT.mode) OPT.mode=null;
  q('temp').textContent=(s.temp===null||s.temp===undefined)?'--':Number(s.temp).toFixed(1);
  q('ema').textContent=(s.ema===null||s.ema===undefined)?'--':Number(s.ema).toFixed(1)+'℃';
  q('load').textContent=(s.load||[0,0,0]).map(function(x){return Number(x).toFixed(2)}).join(' / ');
  if(!opt){
    var duty=Math.round(Number(s.duty)||0);
    q('duty').textContent=duty+'%';
    q('bar').style.width=Math.min(100,duty)+'%';
    var b=q('badge');
    if(s.err){b.className='badge b-hot';b.textContent=s.err}
    else if(s.running){b.className='badge b-on';b.textContent='运转中'}
    else{b.className='badge b-off';b.textContent='停转'}
  }
  setModeUI(opt?OPT.mode:s.mode);
  if(!opt&&s.mode==='manual'&&!DRAGGING){
    var dv=Math.round(Number(s.duty)||0);
    q('slider').value=dv;q('sv').textContent=dv+'%';
  }
  drawChart(s.curve,s.temp);
}

function poll(){
  return fetch('/api/status',{cache:'no-store'}).then(function(r){return r.json()})
    .then(function(d){paint(d.state)}).catch(function(){});
}

function applyCfg(c){
  if(!c) return;
  CFG=c;
  ['start_temp','stop_temp','min_duty'].forEach(function(k){
    if(document.activeElement&&document.activeElement.id===k) return;
    if(c[k]!==undefined) q(k).value=c[k]});
  if(!DRAGGING&&c.manual_duty!==undefined){
    q('slider').value=c.manual_duty;q('sv').textContent=c.manual_duty+'%';
  }
}

function post(url,body,seq){
  PENDING++;
  var run=Q.then(function(){
    return fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(body)}).then(function(r){return r.json()}).then(function(j){
        if(seq!==undefined&&seq!==MODE_SEQ) return j;
        if(j&&j.state) paint(j.state);
        if(j&&j.config) applyCfg(j.config);
        setTimeout(poll,120);
        setTimeout(poll,450);
        return j;
      });
  });
  Q=run.catch(function(){});
  return run.catch(function(){poll()}).finally(function(){PENDING=Math.max(0,PENDING-1)});
}

function setMode(m,btn){
  var seq=++MODE_SEQ;
  OPT.mode=m;OPT.ts=Date.now();
  setModeUI(m);
  if(btn){btn.classList.add('busy')}
  if(m==='off'){q('duty').textContent='0%';q('bar').style.width='0%'}
  else if(m==='full'){q('duty').textContent='100%';q('bar').style.width='100%'}
  else if(m==='manual'){
    var v=Number(q('slider').value)||0;
    q('duty').textContent=v+'%';q('bar').style.width=v+'%';
  }
  var p=post('/api/mode',{mode:m},seq);
  if(btn){p.then(function(){btn.classList.remove('busy')},function(){btn.classList.remove('busy')})}
  return p;
}

function sendDuty(){
  var v=Number(q('slider').value)||0;
  var seq=++MODE_SEQ;
  OPT.mode='manual';OPT.ts=Date.now();
  q('sv').textContent=v+'%';q('duty').textContent=v+'%';q('bar').style.width=v+'%';
  return post('/api/duty',{duty:v},seq);
}

function refresh(){
  return fetch('/api/config',{cache:'no-store'}).then(function(r){return r.json()})
    .then(function(c){applyCfg(c);return c});
}

function bump(k,d){
  CFG[k]=Math.max(0,Number(CFG[k]||0)+d);
  q(k).value=CFG[k];
}

function clampNum(id,lo,hi){
  var el=document.getElementById(id);var v=parseFloat(el.value);
  if(isNaN(v))v=lo;if(v<lo)v=lo;if(v>hi)v=hi;el.value=v;return v;
}

function saveCfg(){
  var st=clampNum('start_temp',30,85),sp=clampNum('stop_temp',25,80);
  if(sp>=st){document.getElementById('stop_temp').value=st-2;sp=st-2}
  var b={start_temp:st,stop_temp:sp,min_duty:clampNum('min_duty',0,100)};
  var btn=event&&event.target;
  if(btn){btn.classList.add('busy')}
  var p=post('/api/config',b);
  if(btn){p.then(function(){btn.classList.remove('busy')},function(){btn.classList.remove('busy')})}
}

function startPoll(){
  if(TIMER) clearInterval(TIMER);
  TIMER=setInterval(poll,POLL_MS);
}

document.addEventListener('visibilitychange',function(){
  if(document.hidden){if(TIMER){clearInterval(TIMER);TIMER=null}}
  else{poll();startPoll()}
});

document.addEventListener('DOMContentLoaded',function(){
  document.querySelectorAll('.modes button').forEach(function(el){
    el.onclick=function(){setMode(el.dataset.m,el)};
  });
  q('slider').oninput=function(e){
    DRAGGING=true;
    q('sv').textContent=e.target.value+'%';
    q('duty').textContent=e.target.value+'%';
    q('bar').style.width=e.target.value+'%';
  };
  q('slider').onchange=function(e){
    DRAGGING=false;
    sendDuty();
  };
  if(q('slider').addEventListener){q('slider').addEventListener('pointerup',function(){DRAGGING=false})}
  refresh().then(function(){
    poll();
    startPoll();
  });
});
</script></div>
</body></html>"""


MANIFEST = json.dumps({
    "name": "风扇控制台",
    "short_name": "风扇",
    "start_url": "/",
    "display": "standalone",
    "background_color": "#0e1116",
    "theme_color": "#0e1116",
    "icons": [{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml"}],
}, ensure_ascii=False)

ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 192 192">
<rect width="192" height="192" rx="42" fill="#0e1116"/>
<g fill="#3d7eff">
<path d="M96 88c0-20 6-34 10-40 8-11 26-6 26 8 0 12-14 24-36 32z"/>
<path d="M104 96c20 0 34 6 40 10 11 8 6 26-8 26-12 0-24-14-32-36z"/>
<path d="M96 104c0 20-6 34-10 40-8 11-26 6-26-8 0-12 14-24 36-32z"/>
<path d="M88 96c-20 0-34-6-40-10-11-8-6-26 8-26 12 0 24 14 32 36z"/>
</g>
<circle cx="96" cy="96" r="11" fill="#54d1ff"/></svg>"""


class Handler(BaseHTTPRequestHandler):
    server_version = "fanctl/1.0"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    STATIC = {
        "/": ("index.html", "text/html; charset=utf-8"),
        "/index.html": ("index.html", "text/html; charset=utf-8"),
        "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json; charset=utf-8"),
        "/icon.svg": ("icon.svg", "image/svg+xml"),
        "/icon-64.png": ("icon-64.png", "image/png"),
        "/icon-256.png": ("icon-256.png", "image/png"),
    }
    FALLBACK = {"/": "INDEX_HTML", "/index.html": "INDEX_HTML",
                "/manifest.webmanifest": "MANIFEST", "/icon.svg": "ICON_SVG"}

    def _send_static(self, name):
        ctype = self.STATIC[name][1]
        path = os.path.join(WWW_DIR, self.STATIC[name][0])
        if os.path.isfile(path):
            with open(path, "rb") as f:
                body = f.read()
        else:
            fb = self.FALLBACK.get(name)
            body = globals()[fb].encode("utf-8") if fb else b""
        if not body:
            self._send(404, "not found", "text/plain; charset=utf-8")
            return
        self._send(200, body, ctype)

    def do_GET(self):
        p = self.path.split("?")[0]
        if p in self.STATIC:
            self._send_static(p)
        elif p == "/api/status":
            with _lock:
                st = dict(_state)
            self._json({"state": st, "config": _conf})
        elif p == "/api/config":
            self._json(_conf)
        elif p == "/api/sysinfo":
            with _lock:
                st = dict(_state)
            self._json({
                "app": {"name": "fanconsole", "version": read_version(), "engine_pid": os.getpid(),
                        "data_dir": DATA_DIR, "www_dir": WWW_DIR, "port": PORT},
                "pwm": {"chip": CHIP, "channel": PWM, "period": PERIOD, "ready": pwm_ready(),
                        "duty": st.get("duty")},
                "overlay": overlay_status(),
                "state": st,
                "config": _conf,
            })
        else:
            self._send(404, "not found", "text/plain; charset=utf-8")

    def do_POST(self):
        p = self.path.split("?")[0]
        try:
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b"{}"
            data = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            self._json({"ok": False, "msg": "bad json"}, 400)
            return

        if p == "/api/mode":
            m = data.get("mode")
            if m not in ("auto", "manual", "off", "full"):
                self._json({"ok": False, "msg": "bad mode"}, 400)
                return
            ok = save_conf({"mode": m})
            with _lock:
                _state["mode"] = m
                _state["ts"] = time.time()
                if m == "off":
                    _state["duty"] = 0
                    _state["target"] = 0
                    _state["running"] = False
                elif m == "full":
                    _state["duty"] = 100
                    _state["target"] = 100
                    _state["running"] = True
                elif m == "manual":
                    d0 = float(_conf.get("manual_duty") or 0)
                    _state["duty"] = round(d0)
                    _state["target"] = round(d0)
                    _state["running"] = d0 > 0
                snap = dict(_state)
            write_state()
            _wake.set()
            log.info("模式切换 -> %s", m)
            self._json({"ok": ok, "config": _conf, "state": snap})
        elif p == "/api/duty":
            d = max(0, min(100, int(data.get("duty", 0))))
            ok = save_conf({"mode": "manual", "manual_duty": d})
            with _lock:
                _state["mode"] = "manual"
                _state["duty"] = d
                _state["target"] = d
                _state["running"] = d > 0
                _state["ts"] = time.time()
                snap = dict(_state)
            write_state()
            _wake.set()
            log.info("手动占空比 -> %d%%", d)
            self._json({"ok": ok, "config": _conf, "state": snap})
        elif p == "/api/config":
            ok = save_conf(data)
            _wake.set()
            with _lock:
                snap = dict(_state)
            log.info("参数更新 -> %s", data)
            self._json({"ok": ok, "config": _conf, "state": snap})
        elif p == "/api/overlay/repair":
            info = ensure_overlay()
            log.info("overlay 自愈 -> %s", info)
            self._json({"ok": not info["msg"].startswith("overlay 部署失败"), "overlay": info,
                        "status": overlay_status(), "config": _conf})
        elif p == "/api/system/reboot":
            if str(data.get("confirm", "")) != "REBOOT":
                self._json({"ok": False, "msg": "需要 confirm=REBOOT"}, 400)
                return
            log.warning("收到重启指令，系统将在 2 秒后重启")
            self._json({"ok": True, "msg": "系统即将重启"})
            threading.Thread(target=_do_reboot, daemon=True).start()
        else:
            self._json({"ok": False, "msg": "not found"}, 404)


def _do_reboot():
    time.sleep(2)
    try:
        set_duty(0)
    except Exception:
        pass
    os.system("systemctl reboot")


def main():
    os.makedirs(RUN_DIR, exist_ok=True)
    makedirs_ok = True
    load_conf()
    if not pwm_chip_present():
        log.warning("pwmchip0 不存在，尝试部署 overlay（需重启生效）")
        log.info("overlay 自愈结果: %s", ensure_overlay())
    t = threading.Thread(target=control_loop, daemon=True)
    t.start()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    log.info("Web 控制台监听 0.0.0.0:%d", PORT)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()