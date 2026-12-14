"""PIN-gated home LAN relay. The existing desktop server remains loopback only."""
import hashlib
import http.client
import ipaddress
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from collections import deque
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

import segno
from common import load_config

PORT = load_config()["dashboard_port"]
PAIR = PORT + 1
HOME = Path(__file__).with_name(".home-router")
LOCAL = f"http://127.0.0.1:{PAIR}"
lock = threading.Lock()
attempts = deque()
pin = f"{secrets.randbelow(1000000):06d}"
sessions = {}
lifetime = 12 * 3600


def network():
    def read(*args):
        return subprocess.check_output(args, text=True, timeout=3, stderr=subprocess.DEVNULL).strip()
    summary = read("/usr/sbin/ipconfig","getsummary","en0")
    def field(pattern):
        match = re.search(pattern,summary)
        if not match:
            raise ValueError("Home Wi-Fi information unavailable")
        return match[1]
    address = field(r"yiaddr = ([0-9.]+)")
    router = field(r"Router : ([0-9.]+)")
    mask = field(r"subnet_mask \(ip\): ([0-9.]+)")
    subnet = ipaddress.IPv4Network(f"{address}/{mask}", strict=False)
    mac = re.search(r"source link-address option [^\n]*?: ([0-9a-f:]+)",summary)
    if not mac or not subnet.is_private or ipaddress.IPv4Address(router) not in subnet:
        raise ValueError("No private home network")
    fingerprint = hashlib.sha256(f"{subnet}/{router}/{mac[1]}".encode()).hexdigest()
    return address, subnet, fingerprint


def page(content):
    return ("""<!doctype html><html lang="en"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Energy monitor · Home Wi-Fi</title>
    <style>*{box-sizing:border-box}body{margin:0;min-height:100svh;display:grid;place-items:center;
    background:radial-gradient(ellipse at top left,#681b30,transparent 60%),#101014;color:white;
    font:16px/1.5 system-ui}main{width:min(92%,410px);padding:28px;border:1px solid #ffffff29;
    background:#211f26dc;border-radius:24px;text-align:center}h1{font-size:23px;margin:0}
    p{color:#d0cad3}img{border-radius:12px;width:190px}b,input{display:block;font-size:27px;
    font-weight:600;letter-spacing:.2em;font-variant-numeric:tabular-nums}
    input,button{margin-top:14px;padding:12px;border-radius:12px;color:white;width:100%}
    input{text-align:center;background:#101014;border:1px solid #ffffff44}
    button{background:#ca1c41;font:bold 16px system-ui;border:none;cursor:pointer}
    small{color:#c8c1c7}a{color:#ffabb3}</style><main>""" + content + "</main></html>").encode()


class Relay(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def reply(self, status, content=b"", mime="text/html; charset=utf-8", headers=()):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in headers:
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(content)

    def login(self, message="Enter the six-digit PIN shown on your Mac.", status=200):
        self.reply(status, page(f"""<h1>Energy monitor</h1><p>{message}</p>
        <form action="/pair" method="post"><input name="pin" inputmode="numeric"
        aria-label="Pairing PIN" maxlength="6" pattern="[0-9]{{6}}" required autofocus autocomplete="off">
        <button>Connect to dashboard</button></form><p><small>Use only on trusted home Wi-Fi. Local HTTP is unencrypted.</small></p>"""))

    def pair(self, body):
        global pin
        supplied = parse_qs(body.decode("ascii", "ignore")).get("pin", [""])[0]
        now = time.monotonic()
        with lock:
            while attempts and attempts[0] < now - 60:
                attempts.popleft()
            if len(attempts) >= 5:
                return self.login("Too many attempts. Wait one minute.", 429)
            if not secrets.compare_digest(supplied.encode(), pin.encode()):
                attempts.append(now)
                return self.login("Check the PIN on your Mac and try again.", 403)
            token = secrets.token_urlsafe(32)
            sessions[token] = time.time() + lifetime
            pin = f"{secrets.randbelow(1000000):06d}"
        self.reply(303, headers=[("Location", "/"), ("Set-Cookie",
            f"tapo_home={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={lifetime}")])

    def handle_request(self):
        global pin
        local = self.server.server_port == PAIR
        origin = LOCAL if local else url
        if self.headers.get("Host") != origin[7:]:
            return self.reply(403)
        post = self.command == "POST"
        if post and self.headers.get("Origin") != origin:
            return self.reply(403)
        if local:
            if self.path != "/":
                return self.reply(404)
            if post:
                with lock:
                    sessions.clear()
                    pin = f"{secrets.randbelow(1000000):06d}"
                return self.reply(303, headers=[("Location", "/")])
            return self.reply(200, page(f"""<h1>Connect your phone</h1>
              <p>Scan on home Wi-Fi or visit<br><a href="{url}">{url}</a></p>
              <img alt="Home dashboard address" src="{qr}">
              <p>One-time PIN<b>{pin}</b></p>
              <small>Refresh for another PIN after pairing. Access lasts up to 12 hours or until the monitor stops. HTTP is unencrypted.</small>
              <form method="post"><button>Disconnect all phones</button></form>"""))
        if ipaddress.ip_address(self.client_address[0]) not in subnet:
            return self.reply(403)
        body = None
        if post:
            length = self.headers.get("Content-Length","")
            if not length.isdecimal() or len(length)>4 or int(length)>4096:
                return self.reply(400)
            body = self.rfile.read(int(length))
            if self.path == "/pair":
                return self.pair(body)
        cookies = SimpleCookie(self.headers.get("Cookie",""))
        cookie = cookies.get("tapo_home")
        with lock:
            valid = cookie and sessions.get(cookie.value, 0) > time.time()
        if not valid:
            if not post and self.path in ("/","/index.html"):
                return self.login()
            return self.reply(401)
        if post:
            if self.path != "/sessions" or self.headers.get("Content-Type") != "application/json":
                return self.reply(403)
        elif not re.fullmatch(r"/(?:index\.html|data\.json(?:\?range=(?:5m|15m|1h|24h|7d|all))?|readings\.csv(?:\?tagged=1)?)?", self.path):
            return self.reply(404)
        upstream = http.client.HTTPConnection("127.0.0.1", PORT, timeout=12)
        try:
            upstream.request(self.command, self.path, body, {"Origin":f"http://127.0.0.1:{PORT}",
                                                             "Content-Type":"application/json"})
            result = upstream.getresponse()
            self.send_response(result.status)
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Frame-Options","DENY")
            for key in ("Content-Type","Content-Length","Content-Disposition"):
                if result.getheader(key):
                    self.send_header(key,result.getheader(key))
            self.end_headers()
            while chunk := result.read(65536):
                self.wfile.write(chunk)
        finally:
            upstream.close()

    do_GET = do_POST = handle_request


if __name__ == "__main__":
    address, subnet, fingerprint = network()
    if sys.argv[1:] == ["--remember-home"]:
        HOME.write_text(fingerprint)
        sys.exit(0)
    pid = int(sys.argv[1])
    if not HOME.exists() or HOME.read_text() != fingerprint:
        sys.exit("Phone access off. Home router not matched.")
    url = f"http://{address}:{PORT}"
    qr = segno.make_qr(url).png_data_uri(scale=8)
    with ThreadingHTTPServer(("127.0.0.1", PAIR), Relay) as admin, ThreadingHTTPServer((address,PORT), Relay) as lan:
        for server in (admin,lan):
            threading.Thread(target=server.serve_forever,daemon=True).start()
        print(f"Connect phone on this Mac: {LOCAL}",flush=True)
        while True:
            time.sleep(5)
            try:
                os.kill(pid, 0)
                if network() != (address,subnet,fingerprint):
                    break
            except (OSError, ValueError, subprocess.SubprocessError):
                break
            with lock:
                sessions = {k:v for k,v in sessions.items() if v > time.time()}
