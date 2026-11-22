"""Serve the bundled kiosk UI and forward authenticated requests to local FastAPI."""

import json
import os
import re
import time
from functools import lru_cache
from datetime import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from urllib.parse import parse_qs, urlsplit, urlencode

ASSETS = Path(__file__).resolve().parents[1] / "kiosk-android/app/src/main/assets/kiosk"
ROOT = Path(__file__).resolve().parents[1]
API_URL = f"http://127.0.0.1:{int(os.environ.get('KEEPER_PORT', '18000'))}"
KIOSK_PORT = int(os.environ.get("KEEPER_KIOSK_PORT", "18765"))
PAYMENT_PORT = int(os.environ.get("KEEPER_PAYMENT_PORT", "18766"))
ROUTES = {"/ingest/heartbeat", "/ingest/assistant/answer", "/ingest/events",
          "/ingest/replies/pull", "/ingest/settings"}


def credentials():
    return json.loads((ROOT / ".demo/credentials.json").read_text())


@lru_cache(maxsize=1)
def owner_token():
    saved=credentials()
    request=Request(API_URL + "/api/auth/login",
                    data=json.dumps({"email":saved["email"],"password":saved["password"]}).encode(),
                    headers={"Content-Type":"application/json"})
    with urlopen(request,timeout=5) as response:
        return json.load(response)["token"]


class PreviewHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ASSETS), **kwargs)

    def do_GET(self):
        if urlsplit(self.path).path == "/preview/guidance":
            params=parse_qs(urlsplit(self.path).query)
            camera=params.get("camera",[""])[0]
            try:
                after=float(params.get("after",[str(time.time()-60)])[0])
                since=datetime.now().astimezone().replace(hour=0,minute=0,second=0,microsecond=0).isoformat()
                request=Request(API_URL + "/api/dashboard?"+urlencode({"since":since}),
                                headers={"Authorization":"Bearer "+owner_token()})
                with urlopen(request,timeout=5) as response:
                    dashboard=json.load(response)
                matches=[a for a in dashboard["alerts"]
                         if a["cameraId"]==camera and a.get("category")=="door_open_suspected"
                         and datetime.fromisoformat(a["occurredAt"]).timestamp()>=after]
                body=json.dumps({"alert":matches[0] if matches else None},ensure_ascii=False).encode()
                self.send_response(200)
            except (OSError,ValueError,KeyError):
                body=b'{"alert":null}'
                self.send_response(503)
            self.send_header("Content-Type","application/json")
            self.send_header("Cache-Control","no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/preview/status":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                request = Request(API_URL + "/ingest/heartbeat",
                                  data=b"{}", headers={"Content-Type": "application/json",
                                  "X-Device-Key": credentials()["deviceKey"]})
                with urlopen(request, timeout=5):
                    self.wfile.write(b'{"connected":true}')
            except (OSError, ValueError, KeyError):
                self.wfile.write(b'{"connected":false}')
            return
        if self.path == "/owner" or self.path.startswith("/owner?"):
            try:
                token = owner_token()
                with urlopen(API_URL + "/", timeout=5) as response:
                    html = response.read().decode()
                bootstrap = "<script>localStorage.setItem('keeper.token'," + json.dumps(token) + ");</script>"
                body = html.replace("<head>", "<head>" + bootstrap).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            except (OSError, ValueError, KeyError):
                self.send_error(503, "Demo owner login unavailable")
            return
        if self.path.startswith(("/api/", "/assets/", "/brand/", "/media/")):
            self.proxy("GET")
            return
        super().do_GET()

    def do_POST(self):
        if self.path == "/preview/payment":
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 4096:
                    self.send_error(413)
                    return
                payload = json.loads(self.rfile.read(size))
                from datetime import datetime, timezone
                event = {"eventId": payload["eventId"],
                         "occurredAt": datetime.now(timezone.utc).isoformat()}
                request = Request(f"http://127.0.0.1:{PAYMENT_PORT}/payments",
                                  data=json.dumps(event).encode(),
                                  headers={"Content-Type": "application/json",
                                           "X-Device-Key": credentials()["deviceKey"]})
                with urlopen(request, timeout=5) as response:
                    body = response.read()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            except (OSError, ValueError, KeyError):
                self.send_error(503, "Live payment analyzer unavailable")
            return
        if (self.path not in ROUTES and not self.path.startswith("/api/")
                and not re.fullmatch(r"/ingest/replies/[A-Za-z0-9_-]+/delivered", self.path)):
            self.send_error(404)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.send_error(400)
            return
        if not 0 <= size <= 65536:
            self.send_error(413)
            return
        self.proxy("POST", self.rfile.read(size))

    def do_PUT(self):
        if not self.path.startswith("/api/"):
            self.send_error(404)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.send_error(400)
            return
        if not 0 < size <= 65536:
            self.send_error(413)
            return
        self.proxy("PUT", self.rfile.read(size))

    def proxy(self, method, data=None):
        key = self.headers.get("X-Device-Key", "")
        if not key and self.path.startswith("/ingest/"):
            try:
                key = credentials()["deviceKey"]
            except (OSError, ValueError, KeyError):
                self.send_error(503, "Demo credentials unavailable")
                return
        request = Request(
            API_URL + self.path,
            data=data,
            headers={
                "Content-Type": "application/json",
                "X-Device-Key": key,
                "X-Device-Id": "kiosk-browser-preview",
                "Authorization": self.headers.get("Authorization", ""),
            },
            method=method,
        )
        try:
            # Let the API's 12s model deadline return its safe fallback before
            # the browser's 15s deadline; equal proxy/model deadlines race.
            timeout = 14 if self.path == "/ingest/assistant/answer" else 12
            with urlopen(request, timeout=timeout) as response:
                status, body = response.status, response.read()
                content_type = response.headers.get("Content-Type", "application/json")
        except HTTPError as error:
            status, body = error.code, error.read()
            content_type = "application/json"
        except (URLError, TimeoutError):
            status, body = 503, b'{"detail":"Local API unavailable"}'
            content_type = "application/json"
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    print(f"Keeper kiosk: http://127.0.0.1:{KIOSK_PORT}/", flush=True)
    ThreadingHTTPServer(("127.0.0.1", KIOSK_PORT), PreviewHandler).serve_forever()
