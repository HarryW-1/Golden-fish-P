"""Local Win32 password edits for the embeddable Python runtime (no Tk required)."""
import ctypes as ct
from ctypes import wintypes as wt
import struct


def template(labels):
    # Standard DLGTEMPLATE, in dialog units. Windows handles keyboard navigation,
    # Ctrl+V and password masking. Never preload a saved key or read the clipboard.
    def wide(text):
        return (text+"\0").encode("utf-16le")

    items = [
        ("STATIC", 0, 12, 10, 318, 14, "在下方粘贴 API Key，未填写的服务保留原配置。", 0),
        ("STATIC", 0, 12, 29, 210, 12, labels[0], 0),
        ("STATIC", 111, 225, 29, 104, 12, "未输入", 2),
        ("EDIT", 101, 12, 43, 317, 18, "", 0x008100a0),
        ("STATIC", 0, 12, 70, 210, 12, labels[1], 0),
        ("STATIC", 112, 225, 70, 104, 12, "未输入", 2),
        ("EDIT", 102, 12, 84, 317, 18, "", 0x008100a0),
        ("STATIC", 0, 12, 112, 317, 26,
         "仅在当前 Windows 账户加密保存。输入 REMOVE 可清除对应本机密钥，环境变量优先。", 0),
        ("STATIC", 120, 12, 141, 317, 32, "粘贴后检查字符数，保存时不会发起 API 请求。", 0),
        ("BUTTON", 1, 185, 179, 70, 20, "保存", 0x10001),
        ("BUTTON", 2, 261, 179, 68, 20, "取消", 0x10000),
    ]
    # WS_CAPTION | WS_SYSMENU | DS_CENTER | DS_SETFONT | DS_MODALFRAME
    buf=bytearray(struct.pack("<IIHhhhhHH",0x00c808c0,0,len(items),0,0,341,212,0,0))
    buf.extend(wide("GF · 配置 AI 密钥")+struct.pack("<H",10)+wide("Microsoft YaHei UI"))
    for kind,ident,x,y,w,h,title,style in items:
        buf.extend(bytes(-len(buf)%4))
        buf.extend(struct.pack("<IIhhhhH",0x50000000|style,0,x,y,w,h,ident))
        buf.extend(wide(kind)+wide(title)+b"\0\0")
    return ct.create_string_buffer(bytes(buf))


def function(lib,name,restype,*argtypes):
    fn=getattr(lib,name)
    fn.argtypes=argtypes
    fn.restype=restype
    return fn


def prompt(providers, update):
    user=ct.WinDLL("user32",use_last_error=True)
    proc=ct.WINFUNCTYPE(ct.c_ssize_t,wt.HWND,wt.UINT,wt.WPARAM,wt.LPARAM)
    dialog=function(user,"DialogBoxIndirectParamW",ct.c_ssize_t,wt.HINSTANCE,ct.c_void_p,wt.HWND,proc,wt.LPARAM)
    finish=function(user,"EndDialog",wt.BOOL,wt.HWND,ct.c_ssize_t)
    get=function(user,"GetDlgItemTextW",wt.UINT,wt.HWND,ct.c_int,wt.LPWSTR,ct.c_int)
    put=function(user,"SetDlgItemTextW",wt.BOOL,wt.HWND,ct.c_int,wt.LPCWSTR)
    message=function(user,"MessageBoxW",ct.c_int,wt.HWND,wt.LPCWSTR,wt.LPCWSTR,wt.UINT)
    item=function(user,"GetDlgItem",wt.HWND,wt.HWND,ct.c_int)
    length=function(user,"GetWindowTextLengthW",ct.c_int,wt.HWND)

    @proc
    def handle(hwnd,msg,wp,lp):
        if msg==0x110:  # WM_INITDIALOG
            return 1
        if msg==0x10:  # WM_CLOSE
            return finish(hwnd,0)
        if msg!=0x111:  # WM_COMMAND
            return 0
        ident=wp & 0xffff
        if ident in (101,102) and wp>>16==0x300:  # EN_CHANGE
            count=length(item(hwnd,ident))
            put(hwnd,ident+10,f"已输入 {count} 个字符" if count else "未输入")
            put(hwnd,120,"留空保留原有配置。保存时不会发起 API 请求。")
            return 1
        if ident==2:
            return finish(hwnd,0)
        if ident!=1:
            return 0
        fields={}
        try:
            for i,name in enumerate(providers,101):
                n=length(item(hwnd,i))
                if n>16384:
                    raise ValueError("输入过长，请只粘贴单条密钥。")
                buf=ct.create_unicode_buffer(n+1)
                try:
                    if get(hwnd,i,buf,n+1)!=n:
                        raise OSError()
                    fields[name]=buf.value
                finally:
                    ct.memset(ct.addressof(buf),0,ct.sizeof(buf))
            result=update(fields)
        except ValueError as exc:
            put(hwnd,120,str(exc))
            return 1
        except Exception:
            put(hwnd,120,"未能完成保存，请检查 Windows 当前账户的文件权限后重试。")
            return 1
        finally:
            fields.clear()
        message(hwnd,result,"GF · 密钥配置",0x40)
        return finish(hwnd,1)

    if dialog(None,template(list(providers.values())),None,handle,0)==-1:
        raise ct.WinError(ct.get_last_error())
