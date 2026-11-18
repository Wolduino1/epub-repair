#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Optional EPUBCheck integration.

Detects a local `epubcheck` executable or `EPUBCHECK_JAR`, runs it with JSON
output, and returns a compact summary. It never uploads anything and never
installs software.

Usage:
    python3 epubcheck_runner.py book.epub
    python3 epubcheck_runner.py book.epub --json epubcheck.json
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
from typing import Dict, List, Optional, Tuple


def _java_usable() -> bool:
    exe = shutil.which("java")
    if not exe:
        return False
    try:
        result = subprocess.run(
            [exe, "-version"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _jar_command(jar: str) -> Optional[List[str]]:
    if os.path.isfile(jar) and _java_usable():
        return ["java", "-jar", jar]
    return None


def find_epubcheck() -> Tuple[Optional[List[str]], str]:
    """Return (command_prefix, human_description) or (None, '')."""
    exe = shutil.which("epubcheck")
    if exe:
        return [exe], exe

    env_jar = os.environ.get("EPUBCHECK_JAR", "")
    if env_jar:
        cmd = _jar_command(env_jar)
        if cmd:
            return cmd, env_jar

    common = [
        "/opt/homebrew/bin/epubcheck",
        "/usr/local/bin/epubcheck",
        os.path.expanduser("~/.local/bin/epubcheck"),
        os.path.expanduser("~/bin/epubcheck"),
    ]
    for path in common:
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return [path], path

    patterns = [
        os.path.expanduser("~/Downloads/epubcheck-*/epubcheck.jar"),
        os.path.expanduser("~/epubcheck*/epubcheck.jar"),
        os.path.expanduser("~/.local/share/epubcheck*/epubcheck.jar"),
    ]
    for pattern in patterns:
        for jar in sorted(glob.glob(pattern), reverse=True):
            cmd = _jar_command(jar)
            if cmd:
                return cmd, jar

    # Portable installs created by setup_epubcheck.py.
    data_roots = []
    xdg = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    data_roots.append(os.path.join(xdg, "epubcheck"))
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        data_roots.append(os.path.join(local_app, "epubcheck"))
    for root in data_roots:
        for jar in sorted(
            glob.glob(os.path.join(root, "**", "epubcheck.jar"), recursive=True),
            reverse=True,
        ):
            cmd = _jar_command(jar)
            if cmd:
                return cmd, jar
    return None, ""


def _normalize_message(raw: Dict[str, object]) -> Dict[str, object]:
    locations = raw.get("locations") or []
    if isinstance(locations, dict):
        locations = [locations]
    location = locations[0] if locations else {}
    if not isinstance(location, dict):
        location = {}
    return {
        "id": str(raw.get("id") or ""),
        "severity": str(raw.get("severity") or "").upper(),
        "message": str(raw.get("message") or ""),
        "path": str(location.get("path") or ""),
        "line": location.get("line") or 0,
        "column": location.get("column") or 0,
    }


def run_epubcheck(epub_path: str, mode: str = "auto") -> Dict[str, object]:
    """Run EPUBCheck locally.

    mode: 'auto' (detect), 'off' (skip), or a path to an executable/jar.
    """
    if mode == "off":
        return {"available": False, "skipped": True, "reason": "用户关闭了 EPUBCheck"}

    if mode == "auto":
        command, description = find_epubcheck()
        if not command:
            reason = "未找到本地 EPUBCheck"
            if not _java_usable():
                reason += "（也没有可用的 Java 运行时）"
            return {"available": False, "skipped": False, "reason": reason}
    else:
        path = os.path.abspath(os.path.expanduser(mode))
        if os.path.isdir(path):
            jar = os.path.join(path, "epubcheck.jar")
            command = _jar_command(jar)
            description = jar
        elif path.lower().endswith(".jar"):
            command = _jar_command(path)
            description = path
        elif os.path.isfile(path) and os.access(path, os.X_OK):
            command = [path]
            description = path
        else:
            return {
                "available": False,
                "skipped": False,
                "reason": "指定的 EPUBCheck 不存在或不可执行：%s" % mode,
            }
        if not command:
            return {
                "available": False,
                "skipped": False,
                "reason": "无法运行 EPUBCheck（jar 需要 Java）：%s" % mode,
            }

    fd, json_path = tempfile.mkstemp(prefix="epubcheck_", suffix=".json")
    os.close(fd)
    try:
        cmd = list(command) + ["--json", json_path, epub_path]
        try:
            proc = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=180,
            )
            returncode = proc.returncode
            stderr = proc.stderr.decode("utf-8", "replace")[-2000:]
        except FileNotFoundError:
            return {
                "available": False,
                "skipped": False,
                "reason": "找不到 EPUBCheck 可执行文件",
            }
        except subprocess.TimeoutExpired:
            return {
                "available": False,
                "skipped": False,
                "reason": "EPUBCheck 超时（180 秒）",
            }

        data: Dict[str, object] = {}
        if os.path.exists(json_path) and os.path.getsize(json_path) > 0:
            try:
                with open(json_path, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
            except (json.JSONDecodeError, OSError):
                data = {}

        raw_messages = data.get("messages") or []
        if not isinstance(raw_messages, list):
            raw_messages = []
        messages = [_normalize_message(m) for m in raw_messages if isinstance(m, dict)]
        counts = {"ERROR": 0, "WARNING": 0, "INFO": 0, "FATAL": 0, "USAGE": 0}
        for message in messages:
            severity = message["severity"]
            counts[severity] = counts.get(severity, 0) + 1

        checker = data.get("checker") or {}
        version = str(checker.get("version") or "") if isinstance(checker, dict) else ""
        return {
            "available": True,
            "skipped": False,
            "tool": description,
            "version": version,
            "returncode": returncode,
            "counts": counts,
            "messages": messages,
            "stderr": stderr,
        }
    finally:
        try:
            os.remove(json_path)
        except OSError:
            pass


def format_summary(result: Dict[str, object], limit: int = 10) -> str:
    if not result.get("available"):
        return "EPUBCheck：未运行（%s）" % (result.get("reason") or "不可用")

    counts = result.get("counts") or {}
    version = result.get("version") or ""
    header = "EPUBCheck%s：ERROR %d / WARNING %d / INFO %d" % (
        (" " + version) if version else "",
        counts.get("ERROR", 0) + counts.get("FATAL", 0),
        counts.get("WARNING", 0),
        counts.get("INFO", 0),
    )
    lines = [header]
    interesting = [
        m
        for m in (result.get("messages") or [])
        if m.get("severity") in ("ERROR", "FATAL", "WARNING")
    ]
    for message in interesting[:limit]:
        location = message.get("path") or ""
        if message.get("line"):
            location += ":%s" % message.get("line")
            if message.get("column"):
                location += ":%s" % message.get("column")
        lines.append(
            "- [%s] %s %s %s"
            % (
                message.get("severity"),
                message.get("id"),
                location,
                message.get("message"),
            )
        )
    if len(interesting) > limit:
        lines.append("- …另有 %d 条" % (len(interesting) - limit))
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="运行本地 EPUBCheck 并输出摘要。")
    parser.add_argument("epub")
    parser.add_argument("--json", dest="json_path", help="保存原始 JSON 摘要")
    parser.add_argument(
        "--epubcheck",
        default="auto",
        help="auto、off，或 epubcheck 可执行文件/jar 的路径",
    )
    args = parser.parse_args(argv)

    result = run_epubcheck(args.epub, args.epubcheck)
    print(format_summary(result, limit=50))
    if args.json_path:
        with open(args.json_path, "w", encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2)
    if not result.get("available"):
        return 2
    counts = result.get("counts") or {}
    return 1 if counts.get("ERROR", 0) + counts.get("FATAL", 0) else 0


if __name__ == "__main__":
    raise SystemExit(main())
