"""Build the portable Windows distribution and small update packages."""
import hashlib
import io
import json
import sys
import urllib.request
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from update import FILES, ROOT, version, verified_files

PYTHON_URL = "https://www.python.org/ftp/python/3.13.12/python-3.13.12-embed-amd64.zip"
PYTHON_SHA256 = "76f238f606250c87c6beac75dccd35ee99070a13490555936abb6cb64ecce3d0"


def archive(files):
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as z:
        for name, data in files.items():
            info = ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            info.create_system = 0
            info.external_attr = 32
            z.writestr(info, data, compress_type=ZIP_DEFLATED)
    return buffer.getvalue()


def build(runtime):
    if hashlib.sha256(runtime).hexdigest() != PYTHON_SHA256:
        raise ValueError("Python runtime checksum mismatch")
    out = ROOT / "downloads"
    out.mkdir(exist_ok=True)
    files = {}
    for name in FILES:
        data = (ROOT / name).read_bytes().replace(b"\r\n", b"\n")
        if name.endswith((".bat", ".txt")):
            data = data.replace(b"\n", b"\r\n")
        if name.endswith(".txt"):
            data = b"\xef\xbb\xbf" + data
        files[name] = data
    release = files["VERSION"].decode("ascii").strip()
    version(release)
    payload = archive(files)
    manifest = {"format": 1, "version": release, "sha256": hashlib.sha256(payload).hexdigest()}
    assert verified_files(payload, manifest) == files
    prefix = "Golden-Fish-USB/"
    portable = {}
    with ZipFile(io.BytesIO(runtime)) as rt:
        for name in rt.namelist():
            data = rt.read(name)
            if name == "python313._pth":
                data += b"\r\n..\r\n"
            portable[prefix + "runtime/" + name] = data
    portable.update({prefix + k: v for k, v in files.items()})
    full = archive(portable)
    bootstrap = archive({n: files[n] for n in ("update.bat", "update.py")})
    (out / "Golden-Fish-USB-Windows.zip").write_bytes(full)
    (out / "Golden-Fish-Updater.zip").write_bytes(bootstrap)
    (out / "Golden-Fish-Update.zip").write_bytes(payload)
    (out / "latest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="ascii")
    print("Windows USB", release, hashlib.sha256(full).hexdigest())


if __name__ == "__main__":
    if len(sys.argv) == 2:
        build(Path(sys.argv[1]).read_bytes())
    else:
        with urllib.request.urlopen(PYTHON_URL, timeout=60) as response:
            build(response.read())
