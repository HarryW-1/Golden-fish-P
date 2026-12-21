"""One-click updater for the portable Windows USB build. Standard library only."""
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from zipfile import BadZipFile, ZipFile

ROOT = Path(__file__).resolve().parent
BASE = "https://raw.githubusercontent.com/HarryW-1/Golden-fish-P/main/downloads/"
API = "https://api.github.com/repos/HarryW-1/Golden-fish-P/contents/downloads/"
FILES = ("ui_probe.py", "usb_pages.py", "gf.py", "listings.py", "report.html",
         "USB检测说明.txt", "check-usb.bat", "update.py", "update.bat", "VERSION")
LIMIT = 4 * 1024 * 1024


def version(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,6}){2}", value):
        raise ValueError("版本信息不正确，请重新下载完整包。")
    return tuple(map(int, value.split(".")))


def download(name):
    for url in (BASE + name, API + name + "?ref=main"):
        request = urllib.request.Request(url, headers={"Cache-Control": "no-cache",
                                                       "Accept": "application/vnd.github.raw+json"})
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                if not response.url.startswith("https://"):
                    raise ValueError("更新地址无效。")
                data = response.read(LIMIT + 1)
            break
        except OSError:
            if url.startswith(API):
                raise
            print("主下载地址不可用，正在尝试 GitHub API…")
    if len(data) > LIMIT:
        raise ValueError("更新文件过大，请下载完整包。")
    return data


def verified_files(data, manifest):
    if not isinstance(manifest, dict) or manifest.get("format") != 1:
        raise ValueError("请下载最新完整包。")
    if len(data) > LIMIT or hashlib.sha256(data).hexdigest() != manifest.get("sha256"):
        raise ValueError("更新包与校验值不一致，未安装。请稍后再试。")
    with ZipFile(io.BytesIO(data)) as archive:
        if sorted(archive.namelist()) != sorted(FILES) or sum(f.file_size for f in archive.infolist()) > LIMIT:
            raise ValueError("文件列表与本版不兼容，请下载完整包。")
        files = {name: archive.read(name) for name in FILES}
    if files["VERSION"].decode("ascii").strip() != manifest.get("version"):
        raise ValueError("包内版本不匹配。")
    for name, contents in files.items():
        if not contents:
            raise ValueError("更新包中存在空文件。")
        if name.endswith(".py"):
            compile(contents, name, "exec")
    return files


def install(root, files):
    # Only replace recognized application files, never sync/delete the directory.
    changed = []
    for name, contents in files.items():
        path = root / name
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError("程序目录中有异常路径，已停止。")
        if not path.exists() or path.read_bytes() != contents:
            changed.append(name)
    if not changed:
        return None
    backups = root / "update-backups"
    if backups.is_symlink() or getattr(backups, "is_junction", lambda: False)():
        raise ValueError("备份路径不可用。")
    backups.mkdir(exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=backups))
    with tempfile.TemporaryDirectory(dir=root, prefix=".fish-stage-") as directory:
        stage = Path(directory)
        for name in FILES:
            if (root / name).exists():
                shutil.copy2(root / name, backup / name)
        for name in changed:
            (stage / name).write_bytes(files[name])
        applied = []
        try:
            for name in changed:
                os.replace(stage / name, root / name)
                applied.append(name)
        except (OSError, KeyboardInterrupt):
            for name in reversed(applied):
                old = backup / name
                if old.exists():
                    shutil.copy2(old, stage / name)
                    os.replace(stage / name, root / name)
                else:
                    (root / name).unlink()
            raise
    return backup


def update(root=ROOT, fetch=download):
    if not (root / "ui_probe.py").is_file() or not (root / "check-usb.bat").is_file():
        raise ValueError("请把 update.bat 和 update.py 放在 check-usb.bat 所在目录。")
    installed = root / "VERSION"
    current = installed.read_text(encoding="ascii").strip() if installed.is_file() else "0.0.0"
    print("正在检查 GitHub 最新版本…", flush=True)
    manifest = json.loads(fetch("latest.json"))
    if not isinstance(manifest, dict) or version(manifest.get("version")) < version(current):
        raise ValueError("远程版本无效或较旧，保留本地版本。")
    latest = manifest["version"]
    files = verified_files(fetch("Golden-Fish-Update.zip"), manifest)
    backup = install(root, files)
    if backup:
        print(f"已更新到 {latest}。旧程序备份位于 {backup}")
    else:
        print(f"已经是最新版本 {latest}，文件校验通过。")
    print("双击 check-usb.bat 即可使用。")


if __name__ == "__main__":
    try:
        update()
    except (OSError, ValueError, SyntaxError, BadZipFile, RuntimeError, EOFError, KeyboardInterrupt) as exc:
        print(f"更新未完成。{exc}")
        print("请关闭正在运行的检测工具，检查 GitHub 网络连接后重试。如已开始替换，旧文件备份位于 update-backups。")
        sys.exit(1)
