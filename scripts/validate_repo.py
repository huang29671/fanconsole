#!/usr/bin/env python3
"""fanconsole 仓库结构与清单自检（CI 与本地通用，无第三方依赖）。

检查项对应 fnOS fpk 打包的硬性要求与本人踩过的坑：
  1. manifest 必填字段齐全，appname/platform 口径正确
  2. 9 个 cmd 生命周期钩子齐全非空，POSIX 下需可执行
  3. app/ui/config 的 icon 必须写 images/icon_{0}.png（多一级 ui/ 即桌面破图）
  4. 图标文件存在且非空
  5. engine.py 语法可编译，兜底 VERSION 与 manifest 一致
  6. overlay dtbo 存在
  7. wizard/ 若存在必须为空目录（写 {"steps":[]} 会让 fnpack build 失败）
  8. CHANGELOG / cmd/main / index.html 的版本注释与 manifest 一致

用法：python3 scripts/validate_repo.py [-v]
退出码：0 全通过，1 有失败项。
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERBOSE = "-v" in sys.argv

CMD_HOOKS = [
    "install_init", "install_callback",
    "config_init", "config_callback",
    "upgrade_init", "upgrade_callback",
    "uninstall_init", "uninstall_callback",
    "main",
]
MANIFEST_REQUIRED = [
    "appname", "version", "display_name", "desc", "platform",
    "departitioner", "source", "maintainer", "service_port",
    "install_type", "checksum",
]

errors = []
oks = []


def ok(msg):
    oks.append(msg)
    if VERBOSE:
        print("  OK   " + msg)


def fail(msg):
    errors.append(msg)
    print("  FAIL " + msg)


def path(*p):
    return os.path.join(ROOT, *p)


def read_manifest():
    data = {}
    p = path("manifest")
    if not os.path.isfile(p):
        fail("manifest 缺失")
        return data
    with open(p, encoding="utf-8", errors="replace") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            data[k.strip()] = v.strip()
    return data


def check_manifest(mf):
    for k in MANIFEST_REQUIRED:
        if not mf.get(k):
            fail("manifest 缺字段或为空: %s" % k)
    if mf.get("appname") != "fanconsole":
        fail("manifest appname 应为 fanconsole，实际 %r" % mf.get("appname"))
    else:
        ok("manifest appname=fanconsole")
    if mf.get("platform") != "arm":
        fail("manifest platform 应为 arm，实际 %r" % mf.get("platform"))
    else:
        ok("manifest platform=arm")
    if mf.get("service_port") != "8900":
        fail("manifest service_port 应为 8900，实际 %r" % mf.get("service_port"))
    else:
        ok("manifest service_port=8900")
    ver = mf.get("version", "")
    if not re.fullmatch(r"\d+\.\d+\.\d+", ver):
        fail("manifest version 不是 x.y.z 形式: %r" % ver)
    else:
        ok("manifest version=%s" % ver)
    return ver


def check_cmd():
    for h in CMD_HOOKS:
        p = path("cmd", h)
        if not os.path.isfile(p):
            fail("cmd 钩子缺失: cmd/%s" % h)
            continue
        size = os.path.getsize(p)
        if size == 0:
            fail("cmd 钩子为空: cmd/%s" % h)
            continue
        if os.name == "posix" and not (os.stat(p).st_mode & 0o111):
            fail("cmd 钩子不可执行（需 chmod 755）: cmd/%s" % h)
            continue
        ok("cmd/%s (%dB)" % (h, size))


def check_ui_config():
    p = path("app", "ui", "config")
    if not os.path.isfile(p):
        fail("app/ui/config 缺失")
        return
    try:
        cfg = json.load(open(p, encoding="utf-8"))
    except Exception as e:
        fail("app/ui/config 不是合法 JSON: %s" % e)
        return
    entries = cfg.get(".url") or {}
    if not entries:
        fail("app/ui/config 没有 .url 入口")
        return
    for name, ent in entries.items():
        icon = str(ent.get("icon", ""))
        if icon.startswith("ui/"):
            fail("%s.icon 不能以 ui/ 开头（会桌面破图）: %r" % (name, icon))
        elif not icon.startswith("images/"):
            fail("%s.icon 应以 images/ 开头: %r" % (name, icon))
        elif "{0}" not in icon:
            fail("%s.icon 缺少 {0} 尺寸占位: %r" % (name, icon))
        else:
            ok("%s.icon=%s" % (name, icon))
        if str(ent.get("type")) == "iframe" and not ent.get("port"):
            fail("%s 为 iframe 入口但缺 port" % name)
        else:
            ok("%s port=%s type=%s" % (ent.get("port"), ent.get("type"), name))


def check_icons():
    for f in ("icon_64.png", "icon_256.png"):
        p = path("app", "ui", "images", f)
        if not os.path.isfile(p) or os.path.getsize(p) == 0:
            fail("图标缺失或为空: app/ui/images/%s" % f)
        else:
            ok("app/ui/images/%s (%dB)" % (f, os.path.getsize(p)))


def check_engine(ver):
    p = path("app", "engine.py")
    if not os.path.isfile(p):
        fail("app/engine.py 缺失")
        return
    src = open(p, encoding="utf-8", errors="replace").read()
    try:
        compile(src, p, "exec")
        ok("app/engine.py 语法编译通过")
    except SyntaxError as e:
        fail("app/engine.py 语法错误: %s" % e)
    m = re.search(r'^VERSION\s*=\s*"([0-9.]+)"', src, re.M)
    if not m:
        fail("app/engine.py 未找到 VERSION 兜底常量")
    elif ver and m.group(1) != ver:
        fail("engine.py VERSION=%s 与 manifest version=%s 不一致" % (m.group(1), ver))
    else:
        ok("engine.py VERSION=%s 与 manifest 一致" % m.group(1))
    if "def _manifest_candidates" not in src:
        fail("engine.py 缺少 _manifest_candidates()：自报版本可能回退硬编码常量")
    else:
        ok("engine.py 具备多候选 manifest 读取")


def check_overlay():
    p = path("app", "overlay", "pwm1-fan.dtbo")
    if not os.path.isfile(p) or os.path.getsize(p) == 0:
        fail("PWM overlay 缺失或为空: app/overlay/pwm1-fan.dtbo")
    else:
        ok("app/overlay/pwm1-fan.dtbo (%dB)" % os.path.getsize(p))


def check_wizard():
    p = path("wizard")
    if not os.path.isdir(p):
        ok("wizard/ 不存在（允许）")
        return
    if os.listdir(p):
        fail("wizard/ 存在但非空：fnpack 要求 wizard 为空目录或不存在")
    else:
        ok("wizard/ 为空目录")


def check_version_notes(ver):
    if not ver:
        return
    checks = [
        ("CHANGELOG.md", r"^##\s+" + re.escape(ver) + r"\b", "CHANGELOG 顶层版本"),
        (os.path.join("cmd", "main"), r"#\s*fanconsole\s+" + re.escape(ver), "cmd/main 版本注释"),
        (os.path.join("app", "www", "index.html"), re.escape(ver), "app/www/index.html 版本注释"),
    ]
    for rel, pat, label in checks:
        p = path(rel)
        if not os.path.isfile(p):
            fail("%s 缺失" % rel)
            continue
        txt = open(p, encoding="utf-8", errors="replace").read()
        if re.search(pat, txt, re.M):
            ok("%s 含 %s" % (label, ver))
        else:
            fail("%s 未包含 %s" % (label, ver))


def check_docs():
    for rel in ("README.md", "CHANGELOG.md", "CREDITS.md", "LICENSE"):
        p = path(rel)
        if not os.path.isfile(p) or os.path.getsize(p) == 0:
            fail("缺少必需文档: %s" % rel)
        else:
            ok("%s (%dB)" % (rel, os.path.getsize(p)))


def main():
    print("== fanconsole 仓库自检 ==")
    print("[1/8] manifest")
    mf = read_manifest()
    ver = check_manifest(mf)
    print("[2/8] cmd 生命周期钩子")
    check_cmd()
    print("[3/8] 桌面入口配置")
    check_ui_config()
    print("[4/8] 图标")
    check_icons()
    print("[5/8] 温控引擎")
    check_engine(ver)
    print("[6/8] PWM overlay")
    check_overlay()
    print("[7/8] wizard 目录")
    check_wizard()
    print("[8/8] 版本注释与文档")
    check_version_notes(ver)
    check_docs()

    print("\n通过 %d 项，失败 %d 项" % (len(oks), len(errors)))
    if errors:
        print("\n失败明细：")
        for e in errors:
            print(" - " + e)
        return 1
    print("全项通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())