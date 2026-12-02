"""모의 보일러 API (실제 설비 대신 사용). 실행: python mock_boiler_api.py  → http://127.0.0.1:8765/status"""
import json
import random
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer


def make_server(port=8765, delay=0.0, payload=None, status_code=200, control_status=200):
    state = {"target": 65.0}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.split("?")[0] != "/status":
                self.send_response(404); self.end_headers(); return
            if delay:
                time.sleep(delay)
            body = payload if payload is not None else {
                "temperature": round(state["target"] + random.uniform(-0.5, 0.5), 1),
                "target_temperature": state["target"],
                "pressure": round(random.uniform(1.0, 1.6), 2),
                "state": "ON",
                "queried_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            # 요청 본문을 먼저 읽어야 한다. 안 읽고 응답하면 Windows에서 연결이 리셋(10053)된다.
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b""
            if self.path.split("?")[0] != "/control/target-temperature":
                return self._reply(405, {"error": "method not allowed"}, allow="GET")
            if control_status != 200:
                return self._reply(control_status, {"error": "control rejected"})
            try:
                value = float(json.loads(raw.decode("utf-8"))["target_temperature"])
            except (ValueError, KeyError, TypeError):
                return self._reply(400, {"error": "invalid body"})
            if not 35 <= value <= 85:
                return self._reply(400, {"error": "out of range 35~85"})
            previous, state["target"] = state["target"], value
            self._reply(200, {"ok": True, "target_temperature": value, "previous": previous})

        def _reply(self, code, body, allow=None):
            data = json.dumps(body).encode("utf-8")
            self.send_response(code)
            if allow:
                self.send_header("Allow", allow)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(data)

        do_PUT = do_DELETE = do_PATCH = lambda self: self._reply(405, {"error": "method not allowed"}, allow="GET, POST")

        def log_message(self, *args):
            pass

    return HTTPServer(("127.0.0.1", port), Handler)


def start_in_thread(**kw):
    server = make_server(**kw)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return server


if __name__ == "__main__":
    print("모의 보일러 API: http://127.0.0.1:8765/status (Ctrl+C로 종료)")
    make_server().serve_forever()
