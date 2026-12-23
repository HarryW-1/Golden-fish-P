"""Serve the local GF finder or produce one JSON response for another program."""
import argparse
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import threading
import webbrowser
from urllib.parse import parse_qsl, urlsplit

from gf_finder import search, LIMITS, inventory, select
from gf_availability import set_accident
from gf_locate import locate
from gf_device import phones
from gf_jobs import Queue
from gf_cloud import AIError, Clarify, MODES, ai_search, models, validate


ASSETS = {"/": ("finder.html", "text/html"),
          "/collect": ("collector.html", "text/html"),
          "/collector.js": ("collector.js", "text/javascript"),
          "/collector.css": ("collector.css", "text/css"),
          "/finder.js": ("finder.js", "text/javascript"),
          "/finder.css": ("finder.css", "text/css")}
ALLOWED = set(LIMITS) | {"q", "sort", "scope", "city", "series", "badge", "body", "interior"}
AI_LOCK = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, value, status=200, mime="application/json"):
        if not isinstance(value, bytes):
            value = json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime+"; charset=utf-8")
        self.send_header("Content-Length", str(len(value)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(value)

    def allowed(self):
        host = f"127.0.0.1:{self.server.server_port}"
        return (self.headers.get("Host") == host and self.headers.get("Sec-Fetch-Site") != "cross-site"
                and self.headers.get("Origin", "http://"+host) == "http://"+host)

    def do_POST(self):
        phone=self.path=="/api/locate"
        tasks=self.path=="/api/collect"
        mark=self.path=="/api/accident"
        rerank=self.path=="/api/rerank"
        action="collect" if tasks else "locate" if phone else "accident" if mark else "search"
        if (not self.allowed() or self.headers.get("X-GF-Action") != action
                or ((tasks or phone or mark or rerank) and not self.headers.get("Origin"))):
            return self.send({"error":"需要本机找车页面提交"},403)
        if not (phone or tasks or mark or rerank) and self.path != "/api/ai-search":
            return self.send({"error":"无此路径"},404)
        if self.headers.get_content_type()!="application/json":
            return self.send({"error":"只接受 JSON 请求"},415)
        try:
            length=int(self.headers.get("Content-Length","0"))
            if not 0<length<=4096:
                raise ValueError("请求长度有误")
            self.connection.settimeout(10)
            args=json.loads(self.rfile.read(length))
            if mark:
                return self.send(set_accident(args,self.server.jobs.path))
            if rerank:
                # Reuse the previously parsed AI conditions without billing another request.
                if (not isinstance(args,dict) or set(args)!={"filters","scope"}
                        or not isinstance(args["scope"],str)):
                    raise ValueError("请重新核对筛选条件")
                data,runs=inventory(self.server.jobs.path,args["scope"])
                cities=sorted({r["city"] for r in data if r["city"]})
                criteria=validate({"filters":args["filters"]},"",cities,{})
                return self.send(select(data,runs,cities,criteria))
            if tasks:
                return self.send(self.server.jobs.handle(args))
            if phone:
                try:
                    if not isinstance(args,dict):
                        raise ValueError("缺少定位参数")
                    serial=args.pop("serial",None)
                    if serial is not None and (not isinstance(serial,str) or not serial):
                        raise ValueError("设备参数无效")
                    return self.send(locate(args,serial=serial))
                except RuntimeError as exc:
                    return self.send({"error":str(exc)},409)
                except (OSError,sqlite3.Error):
                    return self.send({"error":"手机操作或本地保存失败，请核对手机画面和 USB 连接"},500)
            if (not isinstance(args,dict) or not {"model","q"}<=args.keys()<=ALLOWED|{"model"}
                    or any(not isinstance(v,(str,int,float)) or isinstance(v,bool) for v in args.values())):
                raise ValueError("请检查找车参数")
            if not AI_LOCK.acquire(blocking=False):
                return self.send({"error":"已有 AI 请求正在进行，请稍后再试"},409)
            try:
                result=ai_search(**args)
            finally:
                AI_LOCK.release()
            self.send(result)
        except AIError as exc:
            self.send({"error":str(exc),"ai":getattr(exc,"stats",None)},422 if isinstance(exc,Clarify) else 502)
        except RuntimeError as exc:
            self.send({"error":str(exc)},409)
        except (ValueError,RecursionError) as exc:
            self.send({"error":str(exc)},400)
        except (BrokenPipeError,ConnectionResetError):
            pass
        except (OSError,sqlite3.Error,KeyError,TypeError):
            self.send({"error":"读取车源或配置失败，请检查本机数据库与密钥设置"},500)

    def do_GET(self):
        if not self.allowed():
            return self.send({"error":"只接受本机同源请求"}, 403)
        try:
            url = urlsplit(self.path)
            if url.path in ("/api/phones","/api/collect"):
                try:
                    return self.send({"phones":phones()} if url.path=="/api/phones" else self.server.jobs.dashboard())
                except RuntimeError as exc:
                    return self.send({"error":str(exc)},409)
            if url.path == "/api/models":
                return self.send(models())
            if url.path in ASSETS:
                name, mime = ASSETS[url.path]
                content=asset(name)
                return self.send(content, mime=mime)
            if url.path != "/api/search":
                return self.send({"error":"无此路径"}, 404)
            pairs = parse_qsl(url.query, max_num_fields=16, errors="strict")
            args = dict(pairs)
            if len(pairs) != len(args) or not args.keys() <= ALLOWED|{"reuse"}:
                raise ValueError("筛选参数重复或不受支持")
            if "reuse" in args:
                from gf_reuse import reuse
                raw=args.pop("reuse")
                if len(raw)>1500 or args.pop("scope","latest")!="latest":
                    raise ValueError("复用计划无效")
                plan=json.loads(raw)
                if not isinstance(plan,dict):
                    raise ValueError("复用计划无效")
                return self.send(reuse(plan,**args))
            self.send(search(**args))
        except ValueError as exc:
            self.send({"error":str(exc)}, 400)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (OSError, sqlite3.Error, KeyError, TypeError):
            self.send({"error":"无法读取本地文件，请检查程序和采集数据库。"}, 500)


def asset(name):
    content=Path(__file__).with_name(name).read_bytes()
    if name in ("finder.html","collector.html"):
        from gf_colors import OPTIONS
        for key,colors in OPTIONS.items():
            tags="".join("<option>"+v+"</option>" for v in colors)
            content=content.replace(("<!--"+key+"-->").encode(),tags.encode())
    return content


def same_app(port):
    """Reopen this app on a second double-click. Do not open an unrelated service."""
    client = HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        client.request("GET", "/api/models")
        if client.getresponse().status != 200:
            return False
        client.close()
        client.request("GET", "/")
        page = client.getresponse()
        expected = asset("finder.html")
        return page.status == 200 and page.read(len(expected)+1) == expected
    except (OSError, HTTPException):
        return False
    finally:
        client.close()


def main():
    parser = argparse.ArgumentParser(description="GF 本地找车")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument("--query", help="输出 JSON 后退出")
    parser.add_argument("--model", choices=tuple(MODES), help="配合 --query 使用，发起真实模型请求")
    args = parser.parse_args()
    if args.query is not None:
        result = ai_search(args.model,args.query) if args.model else search(args.query)
        print(json.dumps(result, ensure_ascii=False))
        return
    if args.model:
        parser.error("--model 需要同时提供 --query")
    if not 0 <= args.port <= 65535:
        parser.error("端口超出范围")
    if not args.no_open and args.port and same_app(args.port):
        webbrowser.open(f"http://127.0.0.1:{args.port}/")
        return
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.jobs=Queue()
        server.jobs.start()
        url = f"http://127.0.0.1:{server.server_port}/"
        print("GF 本地找车", url, "\n请保留此窗口，按 Ctrl+C 关闭服务。", flush=True)
        if not args.no_open:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.jobs.shutdown()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, sqlite3.Error, AIError) as exc:
        raise SystemExit(f"无法启动或查询。请检查端口和数据库。{exc}")
