"""Serve the local GF finder or produce one JSON response for another program."""
import argparse
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import webbrowser
from urllib.parse import parse_qsl, urlsplit

from gf_finder import search, LIMITS


ASSETS = {"/": ("finder.html", "text/html"),
          "/finder.js": ("finder.js", "text/javascript"),
          "/finder.css": ("finder.css", "text/css")}
ALLOWED = set(LIMITS) | {"q", "sort", "scope", "city", "series", "badge"}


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

    def do_GET(self):
        host = f"127.0.0.1:{self.server.server_port}"
        if (self.headers.get("Host") != host or self.headers.get("Sec-Fetch-Site") == "cross-site"
                or self.headers.get("Origin", "http://"+host) != "http://"+host):
            return self.send({"error":"只接受本机同源请求"}, 403)
        try:
            url = urlsplit(self.path)
            if url.path in ASSETS:
                name, mime = ASSETS[url.path]
                return self.send(Path(__file__).with_name(name).read_bytes(), mime=mime)
            if url.path != "/api/search":
                return self.send({"error":"无此路径"}, 404)
            pairs = parse_qsl(url.query, max_num_fields=16, errors="strict")
            args = dict(pairs)
            if len(pairs) != len(args) or not args.keys() <= ALLOWED:
                raise ValueError("筛选参数重复或不受支持")
            self.send(search(**args))
        except ValueError as exc:
            self.send({"error":str(exc)}, 400)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (OSError, sqlite3.Error, KeyError, TypeError):
            self.send({"error":"无法读取本地文件，请检查程序和采集数据库。"}, 500)


def same_app(port):
    """Reopen this app on a second double-click. Do not open an unrelated service."""
    client = HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        client.request("GET", "/")
        page = client.getresponse()
        expected = Path(__file__).with_name("finder.html").read_bytes()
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
    args = parser.parse_args()
    if args.query is not None:
        print(json.dumps(search(args.query), ensure_ascii=False))
        return
    if not 0 <= args.port <= 65535:
        parser.error("端口超出范围")
    if not args.no_open and args.port and same_app(args.port):
        webbrowser.open(f"http://127.0.0.1:{args.port}/")
        return
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print("GF 本地找车", url, "\n请保留此窗口，按 Ctrl+C 关闭服务。", flush=True)
        if not args.no_open:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, sqlite3.Error) as exc:
        raise SystemExit(f"无法启动或查询。请检查端口和数据库。{exc}")
