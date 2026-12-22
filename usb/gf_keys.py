"""GF key setup. Never print secrets or store them in project files."""
import ctypes
from ctypes import wintypes
import getpass
import os
from pathlib import Path
import re
import sys
import tempfile


PROVIDERS = {"OPENAI_API_KEY": "OpenAI（Luna、Terra、Sol）", "DEEPSEEK_API_KEY": "DeepSeek"}


def normalize_key(name, value):
    """Remove known copy/paste wrappers without guessing missing key characters."""
    if name not in PROVIDERS:
        raise ValueError("未知服务")
    if "\x16" in value:
        raise ValueError("没有收到粘贴内容。请在密码框中按 Ctrl+V，控制台可用右键粘贴。")
    value = re.sub("[\ufeff\u200b\u2060]", "", value).strip()
    if "\n" in value or "\r" in value:
        raise ValueError("检测到多行内容。请单独复制一条密钥。")
    pairs = {'"':'"', "'":"'", "“":"”", "‘":"’", chr(96):chr(96)}
    for _ in range(5):
        if len(value)>1 and pairs.get(value[0])==value[-1]:
            value=value[1:-1].strip()
            continue
        assignment=re.fullmatch(
            r"(?i)(?:(?:export|setx|set)\s+|\$env:)?(OPENAI_API_KEY|DEEPSEEK_API_KEY)"
            r"(?:\s*[=:：]\s*|\s+)(.*)", value)
        if assignment:
            if assignment[1].upper()!=name:
                raise ValueError("变量名与当前服务不符，请检查 OpenAI 和 DeepSeek 输入框。")
            value=assignment[2].strip()
            continue
        stripped = re.sub(r"(?i)^(?:authorization\s*[:：]\s*)?bearer\s+|^api[_ ]?key\s*[:：=]\s*", "", value)
        if stripped==value:
            break
        value=stripped.strip()
    if not value:
        raise ValueError("未收到密钥，请重新粘贴。")
    if re.search(r"\*{2,}|\.{3}|[•●…]|[<>]|your_api_key|your-api-key", value, re.I):
        raise ValueError("像是打码、截断或示例内容。请粘贴创建时保存的完整密钥。")
    if value.lower().startswith(("http:", "https:", "org-", "proj_", "gpt-")):
        raise ValueError("这里需要 API Key，请勿填写网址、组织、项目或模型名称。")
    if re.search(r"\s",value):
        raise ValueError("密钥中间有空格或换行，请只复制完整的一条密钥。")
    if not value.isascii() or not value.isprintable() or re.search(r'''["']''',value):
        raise ValueError("含有非英文字符、引号或控制字符，请重新复制原始密钥。")
    if len(value)<16:
        raise ValueError(f"只收到 {len(value)} 个字符，可能粘贴不完整，请重新复制。")
    if len(value)>8192:
        raise ValueError("输入内容过长，请只粘贴单条密钥。")
    return value


class Blob(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("data", ctypes.c_void_p)]


def protect(raw, decrypt=False):
    if os.name != "nt":
        raise OSError("其他系统请使用环境变量")
    src = ctypes.create_string_buffer(raw)
    arg = Blob(len(raw), ctypes.addressof(src))
    result = Blob()
    lib = ctypes.WinDLL("crypt32", use_last_error=True)
    api = lib.CryptUnprotectData if decrypt else lib.CryptProtectData
    api.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                    ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    api.restype = wintypes.BOOL
    if not api(ctypes.byref(arg), None, None, None, None, 1, ctypes.byref(result)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(result.data, result.length)
    finally:
        ctypes.memset(result.data, 0, result.length)
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(result.data))


def location(name):
    if name not in PROVIDERS or os.name != "nt" or not os.environ.get("LOCALAPPDATA"):
        raise OSError("不支持本地凭据文件")
    return Path(os.environ["LOCALAPPDATA"])/"GoldenFish"/(name+".dpapi")


def environment_key(name):
    if name not in PROVIDERS:
        raise ValueError("未知服务")
    value = os.environ.get(name, "").strip()
    if value:
        return value
    if os.name == "nt":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                value = winreg.QueryValueEx(key, name)[0]
                if isinstance(value, str) and value.strip():
                    return value.strip()
        except OSError:
            pass
    return ""


def secret(name):
    value = environment_key(name)
    if value:
        try:
            return normalize_key(name,value)
        except ValueError as exc:
            raise ValueError(f"环境变量 {name} 优先于已保存密钥。{exc}") from None
    if os.name == "nt":
        try:
            raw = protect(location(name).read_bytes(), True).decode("ascii")
        except (OSError, UnicodeError):
            return ""
        return normalize_key(name,raw)
    return ""


def save(name, value):
    value = normalize_key(name,value)
    path = location(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    sealed = protect(value.encode("ascii"))
    if protect(sealed, True) != value.encode("ascii"):
        raise OSError("加密回读失败")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(sealed)
    Path(tmp.name).replace(path)


def update(entries):
    # Validate both fields before touching either saved credential.
    changes = {}
    for name,title in PROVIDERS.items():
        raw=entries.get(name,"").strip()
        if not raw:
            continue
        try:
            changes[name]=raw if raw=="REMOVE" else normalize_key(name,raw)
        except ValueError as exc:
            raise ValueError(f"{title}　{exc}") from None
    messages=[]
    for name,value in changes.items():
        if value=="REMOVE":
            location(name).unlink(missing_ok=True)
            status="已清除工具保存的密钥"
        else:
            save(name,value)
            status="已加密保存，尚未联网验证"
        if environment_key(name):
            status+=f"。注意，环境变量 {name} 仍优先使用"
        messages.append(PROVIDERS[name]+"　"+status)
    return "\n".join(messages) or "没有填写新密钥，原配置未改动。"


def console():
    if not sys.stdin.isatty():
        raise SystemExit("请在本机控制台运行，不接受重定向输入。")
    print("GF · AI 密钥配置\n密钥只保存在本机 Windows 当前用户的加密文件中。")
    print("输入时不显示字符。回车跳过，输入 REMOVE 仅删除工具保存的对应密钥。")
    print("若设置同名环境变量，环境变量优先。无需在聊天或网页输入密钥。\n")
    for name, title in PROVIDERS.items():
        print(title,"可用右键粘贴。")
        while True:
            value = getpass.getpass("API Key > ").strip()
            if not value:
                break
            try:
                print(update({name:value}))
                break
            except ValueError as exc:
                print(exc)
    print("完成。回到找车页面刷新模型状态即可。")


if __name__ == "__main__":
    try:
        if os.name=="nt" and "--console" not in sys.argv:
            try:
                from gf_key_dialog import prompt
                prompt(PROVIDERS,update)
            except (ImportError,OSError):
                print("无法显示密钥窗口，已切换到控制台。")
                console()
        else:
            console()
    except (OSError,ValueError,KeyboardInterrupt,EOFError) as exc:
        raise SystemExit("配置中止。请检查输入及文件权限。" if not isinstance(exc,ValueError) else str(exc))
