#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Detect the OS and EPUBCheck/Java state, then propose or run a setup.

This script is cross-platform and never assumes Homebrew. It:

1. identifies macOS / Windows / Linux (and the Linux distribution family);
2. detects Java, an existing EPUBCheck, and available package managers;
3. prints the commands that fit this machine;
4. with --install (and confirmation), runs a package-manager install, or falls
   back to downloading the official EPUBCheck release into a user-local folder.

Examples:
    python3 setup_epubcheck.py --check
    python3 setup_epubcheck.py --check --probe
    python3 setup_epubcheck.py --install --dry-run
    python3 setup_epubcheck.py --install

Nothing is downloaded, installed, or executed without --install and a
confirmation (or --yes).
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from epubcheck_runner import _java_usable, find_epubcheck  # noqa: E402

RELEASES_API = "https://api.github.com/repos/w3c/epubcheck/releases/latest"
RELEASES_PAGE = "https://github.com/w3c/epubcheck/releases"


def detect_os() -> str:
    system = platform.system().lower()
    if system == "darwin":
        return "macos"
    if system == "windows":
        return "windows"
    if system == "linux":
        return "linux"
    return system or "unknown"


def linux_distro() -> Dict[str, str]:
    info: Dict[str, str] = {}
    try:
        with open("/etc/os-release", "r", encoding="utf-8") as fh:
            for line in fh:
                if "=" in line:
                    key, value = line.strip().split("=", 1)
                    info[key] = value.strip('"')
    except OSError:
        pass
    return info


def have(command: str) -> Optional[str]:
    return shutil.which(command)


def java_info() -> Dict[str, object]:
    exe = shutil.which("java")
    if not exe:
        return {"found": False, "path": ""}
    try:
        proc = subprocess.run(
            [exe, "-version"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"found": False, "path": exe, "error": str(exc)}
    output = (proc.stderr or proc.stdout or "").strip()
    return {
        "found": proc.returncode == 0,
        "path": exe,
        "version": output.splitlines()[0] if output else "",
    }


def epubcheck_info() -> Dict[str, object]:
    command, description = find_epubcheck()
    if not command:
        return {"found": False}
    return {"found": True, "path": description, "command": command}


def package_managers(os_name: str) -> Dict[str, str]:
    candidates: Dict[str, List[str]] = {
        "macos": ["brew"],
        "windows": ["winget", "choco", "scoop"],
        "linux": ["apt-get", "dnf", "pacman", "zypper", "apk"],
    }
    found = {}
    for name in candidates.get(os_name, []):
        path = have(name)
        if path:
            found[name] = path
    return found


def probe(command: List[str], timeout: int = 20) -> bool:
    try:
        proc = subprocess.run(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def package_plan(os_name: str, distro: Dict[str, str], managers: Dict[str, str]):
    """Return (probe_command, install_command, label) or None."""
    if os_name == "macos":
        if "brew" in managers:
            return (
                ["brew", "info", "epubcheck"],
                ["brew", "install", "epubcheck"],
                "Homebrew",
            )
        return None

    if os_name == "windows":
        if "choco" in managers:
            return (
                ["choco", "search", "epubcheck", "--exact"],
                ["choco", "install", "epubcheck", "-y"],
                "Chocolatey",
            )
        if "scoop" in managers:
            return (
                ["scoop", "search", "epubcheck"],
                ["scoop", "install", "epubcheck"],
                "Scoop",
            )
        return None

    if os_name == "linux":
        if "apt-get" in managers:
            return (
                ["apt-cache", "show", "epubcheck"],
                ["sudo", "apt-get", "install", "-y", "epubcheck"],
                "Debian/Ubuntu apt",
            )
        if "dnf" in managers:
            return (
                ["dnf", "info", "-q", "epubcheck"],
                ["sudo", "dnf", "install", "-y", "epubcheck"],
                "Fedora/RHEL dnf",
            )
        if "pacman" in managers:
            return (
                ["pacman", "-Si", "epubcheck"],
                ["sudo", "pacman", "-S", "--noconfirm", "epubcheck"],
                "Arch pacman",
            )
        if "zypper" in managers:
            return (
                ["zypper", "info", "epubcheck"],
                ["sudo", "zypper", "--non-interactive", "install", "epubcheck"],
                "openSUSE zypper",
            )
        if "apk" in managers:
            return (
                ["apk", "info", "-e", "epubcheck"],
                ["sudo", "apk", "add", "epubcheck"],
                "Alpine apk",
            )
    return None


def java_plan(os_name: str, distro: Dict[str, str], managers: Dict[str, str]):
    """Return (install_command, label) or None."""
    if os_name == "macos":
        if "brew" in managers:
            return (["brew", "install", "openjdk"], "Homebrew OpenJDK")
        return None

    if os_name == "windows":
        if "winget" in managers:
            return (
                [
                    "winget",
                    "install",
                    "--id",
                    "EclipseAdoptium.Temurin.21.JDK",
                    "-e",
                ],
                "winget Temurin 21 JDK",
            )
        if "choco" in managers:
            return (
                ["choco", "install", "temurin21", "-y"],
                "Chocolatey Temurin 21",
            )
        return None

    if os_name == "linux":
        if "apt-get" in managers:
            return (
                ["sudo", "apt-get", "install", "-y", "default-jre-headless"],
                "apt default-jre-headless",
            )
        if "dnf" in managers:
            return (
                ["sudo", "dnf", "install", "-y", "java-21-openjdk-headless"],
                "dnf java-21-openjdk-headless",
            )
        if "pacman" in managers:
            return (
                ["sudo", "pacman", "-S", "--noconfirm", "jre-openjdk-headless"],
                "pacman jre-openjdk-headless",
            )
        if "zypper" in managers:
            return (
                ["sudo", "zypper", "--non-interactive", "install",
                 "java-21-openjdk-headless"],
                "zypper java-21-openjdk-headless",
            )
        if "apk" in managers:
            return (
                ["sudo", "apk", "add", "openjdk21-jre-headless"],
                "apk openjdk21-jre-headless",
            )
    return None


def data_dir() -> str:
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "epubcheck")


def build_plan(os_name: str, distro: Dict[str, str]) -> Dict[str, object]:
    managers = package_managers(os_name)
    java = java_info()
    epubcheck = epubcheck_info()
    pkg = package_plan(os_name, distro, managers)
    java_cmd = java_plan(os_name, distro, managers)

    recommendations: List[Dict[str, object]] = []
    if epubcheck.get("found"):
        recommendations.append(
            {
                "kind": "done",
                "label": "EPUBCheck 已安装",
                "detail": epubcheck.get("path", ""),
            }
        )
    else:
        if pkg:
            recommendations.append(
                {
                    "kind": "epubcheck-package",
                    "label": "通过 %s 安装 EPUBCheck" % pkg[2],
                    "command": pkg[1],
                }
            )
        if not java.get("found"):
            if java_cmd:
                recommendations.append(
                    {
                        "kind": "java",
                        "label": "安装 Java（%s）" % java_cmd[1],
                        "command": java_cmd[0],
                    }
                )
            else:
                recommendations.append(
                    {
                        "kind": "java-manual",
                        "label": "手动安装 Java 21+（Temurin/OpenJDK）",
                        "detail": "然后重新运行本脚本",
                    }
                )
        recommendations.append(
            {
                "kind": "portable",
                "label": "下载官方 EPUBCheck 便携版到用户目录",
                "detail": data_dir(),
            }
        )
        recommendations.append(
            {
                "kind": "manual",
                "label": "手动下载官方 EPUBCheck",
                "url": RELEASES_PAGE,
            }
        )

    return {
        "os": os_name,
        "os_version": platform.platform(),
        "distro": distro,
        "package_managers": managers,
        "java": java,
        "epubcheck": epubcheck,
        "package_plan": {
            "label": pkg[2],
            "probe": pkg[0],
            "install": pkg[1],
        }
        if pkg
        else None,
        "java_plan": {"label": java_cmd[1], "install": java_cmd[0]}
        if java_cmd
        else None,
        "recommendations": recommendations,
    }


def print_plan(plan: Dict[str, object]) -> None:
    os_name = plan["os"]
    labels = {"macos": "macOS", "windows": "Windows", "linux": "Linux"}
    print("# EPUBCheck 环境检测")
    print("")
    print("- 系统：%s（%s）" % (labels.get(os_name, os_name), plan["os_version"]))
    distro = plan.get("distro") or {}
    if distro.get("PRETTY_NAME"):
        print("- 发行版：%s" % distro["PRETTY_NAME"])
    managers = plan.get("package_managers") or {}
    print(
        "- 包管理器：%s"
        % (", ".join(sorted(managers)) if managers else "未检测到")
    )
    java = plan.get("java") or {}
    if java.get("found"):
        print("- Java：%s" % java.get("version", java.get("path", "已安装")))
    else:
        print("- Java：未找到或不可用")
    epubcheck = plan.get("epubcheck") or {}
    if epubcheck.get("found"):
        print("- EPUBCheck：%s" % epubcheck.get("path", "已安装"))
    else:
        print("- EPUBCheck：未找到")
    print("")
    print("## 建议")
    print("")
    for item in plan.get("recommendations") or []:
        label = item.get("label", "")
        command = item.get("command")
        detail = item.get("detail")
        url = item.get("url")
        if command:
            print("- %s：`%s`" % (label, " ".join(command)))
        elif detail:
            print("- %s：%s" % (label, detail))
        elif url:
            print("- %s：%s" % (label, url))
        else:
            print("- %s" % label)
    print("")
    print("自动执行：`python3 setup_epubcheck.py --install`（会先确认）")
    print("只预览命令：`python3 setup_epubcheck.py --install --dry-run`")


def confirm(commands: List[List[str]]) -> bool:
    print("")
    print("将执行：")
    for command in commands:
        print("  %s" % " ".join(command))
    try:
        answer = input("继续？[y/N] ").strip().lower()
    except EOFError:
        return False
    return answer in ("y", "yes")


def run(command: List[str]) -> bool:
    print("> %s" % " ".join(command))
    try:
        proc = subprocess.run(command)
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError) as exc:
        print("失败：%s" % exc)
        return False


def latest_release() -> Optional[Tuple[str, str]]:
    request = urllib.request.Request(
        RELEASES_API,
        headers={"User-Agent": "epub-repair-skill"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.load(response)
    except Exception as exc:  # noqa: BLE001 - network errors are expected
        print("无法读取 GitHub 最新发行版：%s" % exc)
        return None
    tag = data.get("tag_name") or "latest"
    for asset in data.get("assets") or []:
        name = asset.get("name") or ""
        if name.endswith(".zip"):
            return tag, asset.get("browser_download_url") or ""
    return tag, ""


def safe_extract(zf: zipfile.ZipFile, destination: str) -> None:
    base = os.path.realpath(destination)
    for info in zf.infolist():
        name = info.filename
        if not name or name.endswith("/"):
            continue
        parts = name.replace("\\", "/").split("/")
        if name.startswith("/") or ".." in parts:
            raise RuntimeError("压缩包包含不安全路径：%s" % name)
        target = os.path.realpath(os.path.join(base, *parts))
        if not (target == base or target.startswith(base + os.sep)):
            raise RuntimeError("压缩包包含越界路径：%s" % name)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with zf.open(info) as src, open(target, "wb") as dst:
            shutil.copyfileobj(src, dst)


def install_portable(dry_run: bool) -> Optional[str]:
    release = latest_release()
    if not release:
        return None
    tag, url = release
    if not url:
        print("没有找到 EPUBCheck zip 资源，请手动访问：%s" % RELEASES_PAGE)
        return None
    destination = os.path.join(data_dir(), tag)
    print("发行版：%s" % tag)
    print("下载地址：%s" % url)
    print("安装目录：%s" % destination)
    if dry_run:
        return ""
    if not confirm([["download", url], ["extract", destination]]):
        return None
    os.makedirs(destination, exist_ok=True)
    fd, archive = tempfile.mkstemp(prefix="epubcheck_", suffix=".zip")
    os.close(fd)
    try:
        request = urllib.request.Request(
            url, headers={"User-Agent": "epub-repair-skill"}
        )
        with urllib.request.urlopen(request, timeout=120) as response, open(
            archive, "wb"
        ) as fh:
            shutil.copyfileobj(response, fh)
        with zipfile.ZipFile(archive) as zf:
            safe_extract(zf, destination)
    except Exception as exc:  # noqa: BLE001
        print("下载/解压失败：%s" % exc)
        print("请手动下载：%s" % RELEASES_PAGE)
        return None
    finally:
        try:
            os.remove(archive)
        except OSError:
            pass

    jar = ""
    for root, _dirs, files in os.walk(destination):
        if "epubcheck.jar" in files:
            jar = os.path.join(root, "epubcheck.jar")
            break
    if not jar:
        print("解压后没有找到 epubcheck.jar。")
        return None
    print("")
    print("已安装：%s" % jar)
    print("设置环境变量即可让技能直接使用：")
    print('  EPUBCHECK_JAR="%s"' % jar)
    return jar


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="跨平台检测并安装 EPUBCheck（macOS/Windows/Linux）。"
    )
    parser.add_argument(
        "--check", action="store_true", help="只检测并给出建议（默认）"
    )
    parser.add_argument(
        "--install", action="store_true", help="在确认后执行安装"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="只打印将执行的命令/下载地址"
    )
    parser.add_argument(
        "--yes", action="store_true", help="跳过交互确认（谨慎使用）"
    )
    parser.add_argument(
        "--portable",
        action="store_true",
        help="跳过系统包管理器，直接使用官方便携版 + 用户目录",
    )
    parser.add_argument(
        "--probe",
        action="store_true",
        help="额外探测包管理器是否真的有 epubcheck 包",
    )
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)

    os_name = detect_os()
    distro = linux_distro() if os_name == "linux" else {}
    plan = build_plan(os_name, distro)

    if args.json:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
    else:
        print_plan(plan)

    if not args.install:
        if args.probe:
            pkg = plan.get("package_plan")
            if pkg:
                ok = probe(pkg["probe"])
                print("")
                print(
                    "包管理器探测：%s"
                    % ("有 epubcheck 包" if ok else "未确认到 epubcheck 包")
                )
        return 0

    epubcheck = plan.get("epubcheck") or {}
    if epubcheck.get("found"):
        print("")
        print("EPUBCheck 已经可用，无需安装。")
        return 0

    # 1) Try a native package first, unless the user asked for portable.
    pkg = plan.get("package_plan")
    if pkg and not args.portable:
        available = True
        if not args.probe:
            available = probe(pkg["probe"])
        if available:
            commands = [pkg["install"]]
            if args.dry_run:
                print("")
                print("将执行：`%s`" % " ".join(commands[0]))
                return 0
            if args.yes or confirm(commands):
                if run(commands[0]):
                    found, description = find_epubcheck()
                    if found:
                        print("")
                        print("安装成功：%s" % description)
                        return 0
            print("包管理器安装后仍未探测到 EPUBCheck，继续尝试便携版。")

    # 2) Ensure Java, then use the official portable release.
    java = plan.get("java") or {}
    if not java.get("found"):
        java_cmd = plan.get("java_plan")
        if java_cmd:
            if args.dry_run:
                print("")
                print("将执行：`%s`" % " ".join(java_cmd["install"]))
            elif args.yes or confirm([java_cmd["install"]]):
                run(java_cmd["install"])
        if not args.dry_run and not _java_usable():
            print("")
            print("没有可用的 Java，无法运行 EPUBCheck jar。")
            print("请先安装 Java 21+（Temurin/OpenJDK），再重新运行本脚本。")
            return 1

    jar = install_portable(args.dry_run)
    if args.dry_run:
        return 0
    if jar:
        found, description = find_epubcheck()
        if found:
            print("EPUBCheck 现在可用：%s" % description)
        else:
            print(
                "EPUBCheck 已下载，但自动探测未发现它。请设置 EPUBCHECK_JAR。"
            )
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
