#!/usr/bin/env python3
import base64
import hashlib
import http.server
import json
import math
import os
import re
import socket
import socketserver
import ssl
import struct
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

ENDPOINT = "https://overpass-api.de/api/interpreter"
CACHE = {}
CACHE_BYTES = 0
CACHE_TTL = 86400
CACHE_MAX_BYTES = 10 * 1024 * 1024
RETRYABLE = (429, 502, 503, 504)

OSAPI = "https://opensky-network.org/api/states/all"
OSAPI_TOKEN_URL = (
    "https://auth.opensky-network.org/auth/realms/"  # nosec B105 - token endpoint URL, not a secret
    "opensky-network/protocol/openid-connect/token"
)
OSAPI_USER_AGENT = "https://github.com/ways/rwr"
OSAPI_CACHE = {}
OSAPI_CACHE_BYTES = 0
OSAPI_CACHE_MAX_BYTES = 2 * 1024 * 1024
OSAPI_CACHE_MAX_AGE = 3600
RATE_LIMIT = {}
RATE_WINDOW = 60.0
try:
    RATE_MAX = int(os.environ.get("RWR_RATE_MAX", 60))
except ValueError:
    RATE_MAX = 60
OSAPI_CLIENT_ID = os.environ.get("OPENSKY_CLIENT_ID", "").strip()
OSAPI_CLIENT_SECRET = os.environ.get("OPENSKY_CLIENT_SECRET", "").strip()
OSAPI_CREDENTIALS = bool(OSAPI_CLIENT_ID and OSAPI_CLIENT_SECRET)
API_BASE = os.environ.get("RWR_API_BASE", "").strip()
_DEFAULT_OSAPI_TTL = 10 if OSAPI_CREDENTIALS else 240
try:
    OSAPI_TTL = int(os.environ.get("RWR_OSAPI_TTL", _DEFAULT_OSAPI_TTL))
except ValueError:
    OSAPI_TTL = _DEFAULT_OSAPI_TTL
OSAPI_REMAINING = None
OSAPI_BACKOFF_UNTIL = 0.0

AISSTREAM_HOST = "stream.aisstream.io"
AISSTREAM_PATH = "/v0/stream"
AISSTREAM_KEY = (
    os.environ.get("AISSTREAM_KEY", "") or os.environ.get("AISSTREAM_API_KEY", "")
).strip()
AISSTREAM_SHIP_TTL = 600.0
AISSTREAM_ACTIVE_TTL = 20.0
AISSTREAM_USER_AGENT = "rwr/1.0 (https://github.com/ways/rwr)"

PRESENCE = {}
PRESENCE_TTL = 60.0
PRESENCE_LOCK = threading.Lock()
PRESENCE_RATE_LIMIT = {}
try:
    PRESENCE_RATE_MAX = int(os.environ.get("RWR_PRESENCE_RATE_MAX", 60))
except ValueError:
    PRESENCE_RATE_MAX = 60


def _normalize_key(payload):
    def round_coord(m):
        lat = "%.2f" % float(m.group(2))
        lon = "%.2f" % float(m.group(4))
        return m.group(1) + lat.encode() + m.group(3) + lon.encode() + m.group(5)

    return re.sub(
        rb"(around:\d+,)(-?\d+\.\d+)(,)(-?\d+\.\d+)(\))",
        round_coord,
        payload,
    )


def _prune_cache():
    global CACHE_BYTES
    now = time.time()
    for k, v in list(CACHE.items()):
        if v["time"] + CACHE_TTL < now:
            CACHE_BYTES -= v["size"]
            del CACHE[k]
    while CACHE and CACHE_BYTES > CACHE_MAX_BYTES:
        k = min(CACHE, key=lambda k: CACHE[k]["time"])
        CACHE_BYTES -= CACHE[k]["size"]
        del CACHE[k]


def _stale_fallback():
    if CACHE:
        return CACHE[max(CACHE, key=lambda k: CACHE[k]["time"])]
    return None


def _prune_osapi_cache():
    global OSAPI_CACHE_BYTES
    now = time.time()
    for k, v in list(OSAPI_CACHE.items()):
        if v["ts"] + OSAPI_CACHE_MAX_AGE < now:
            OSAPI_CACHE_BYTES -= v["size"]
            del OSAPI_CACHE[k]
    while OSAPI_CACHE and OSAPI_CACHE_BYTES > OSAPI_CACHE_MAX_BYTES:
        k = min(OSAPI_CACHE, key=lambda k: OSAPI_CACHE[k]["ts"])
        OSAPI_CACHE_BYTES -= OSAPI_CACHE[k]["size"]
        del OSAPI_CACHE[k]


def _effective_ttl():
    """Cache TTL, stretched to stretch the daily credit budget when it runs low."""
    ttl = OSAPI_TTL
    if OSAPI_REMAINING is not None and OSAPI_REMAINING < 100:
        pace = 3600 * 12 / max(1, OSAPI_REMAINING)
        if pace > ttl:
            ttl = int(pace)
    return ttl


def _rate_allowed(ip):
    now = time.time()
    if len(RATE_LIMIT) > 10000:
        for k, (t, _) in list(RATE_LIMIT.items()):
            if t + RATE_WINDOW < now:
                del RATE_LIMIT[k]
    bucket = RATE_LIMIT.get(ip)
    if bucket is None or bucket[0] + RATE_WINDOW < now:
        bucket = [now, 0]
        RATE_LIMIT[ip] = bucket
    bucket[1] += 1
    return bucket[1] <= RATE_MAX


def _is_num(v):
    try:
        float(v)
        return True
    except (TypeError, ValueError):
        return False


def _presence_rate_allowed(ip):
    now = time.time()
    if len(PRESENCE_RATE_LIMIT) > 10000:
        for k, (t, _) in list(PRESENCE_RATE_LIMIT.items()):
            if t + RATE_WINDOW < now:
                del PRESENCE_RATE_LIMIT[k]
    bucket = PRESENCE_RATE_LIMIT.get(ip)
    if bucket is None or bucket[0] + RATE_WINDOW < now:
        bucket = [now, 0]
        PRESENCE_RATE_LIMIT[ip] = bucket
    bucket[1] += 1
    return bucket[1] <= PRESENCE_RATE_MAX


def _prune_presence():
    now = time.time()
    for uid in [uid for uid, v in PRESENCE.items() if v["ts"] + PRESENCE_TTL < now]:
        del PRESENCE[uid]


class _TokenManager:
    def __init__(self):
        self.token = None
        self.expires_at = 0

    def get(self):
        if self.token and time.time() < self.expires_at:
            return self.token
        self.token = None
        if not OSAPI_CREDENTIALS:
            return None
        data = urllib.parse.urlencode(
            {
                "grant_type": "client_credentials",
                "client_id": OSAPI_CLIENT_ID,
                "client_secret": OSAPI_CLIENT_SECRET,
            }
        ).encode()
        req = urllib.request.Request(OSAPI_TOKEN_URL, data=data, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:  # nosec B310 - constant https URL
                j = json.loads(resp.read().decode("utf-8", "replace"))
            self.token = j.get("access_token")
            self.expires_at = time.time() + int(j.get("expires_in", 1800)) - 30
        except (OSError, ValueError):
            self.token = None
        return self.token


TOKENS = _TokenManager()


def _osapi_bbox(lat, lon, rng):
    dlat = rng / 111320.0
    dlon = rng / (111320.0 * math.cos(math.radians(lat)))
    return {
        "lamin": max(-90.0, lat - dlat),
        "lamax": min(90.0, lat + dlat),
        "lomin": max(-180.0, lon - dlon),
        "lomax": min(180.0, lon + dlon),
    }


def _haversine(a_lat, a_lon, b_lat, b_lon):
    d_lat = math.radians(b_lat - a_lat)
    d_lon = math.radians(b_lon - a_lon)
    s = (
        math.sin(d_lat / 2) ** 2
        + math.cos(math.radians(a_lat))
        * math.cos(math.radians(b_lat))
        * math.sin(d_lon / 2) ** 2
    )
    return 2 * 6371000.0 * math.asin(math.sqrt(s))


def _bearing(a_lat, a_lon, b_lat, b_lon):
    p1 = math.radians(a_lat)
    p2 = math.radians(b_lat)
    d_lon = math.radians(b_lon - a_lon)
    y = math.sin(d_lon) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(d_lon)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def _clean_ais_name(v):
    if v is None:
        return ""
    return str(v).replace("@", " ").strip()


def _ais_dimensions(dim):
    if not isinstance(dim, dict):
        return None, None
    try:
        length = float(dim.get("A") or 0) + float(dim.get("B") or 0)
        beam = float(dim.get("C") or 0) + float(dim.get("D") or 0)
    except (TypeError, ValueError):
        return None, None
    return (length if length > 0 else None, beam if beam > 0 else None)


def _new_ship(mmsi):
    return {
        "id": mmsi,
        "cs": mmsi,
        "lat": None,
        "lon": None,
        "v": None,
        "t": None,
        "tg": None,
        "nav": None,
        "ty": None,
        "len": None,
        "bm": None,
        "ts": time.time(),
    }


def _apply_static(ship, name, type_code, dim):
    name = _clean_ais_name(name)
    if name:
        ship["cs"] = name
    if _is_num(type_code):
        ship["ty"] = int(type_code)
    length, beam = _ais_dimensions(dim)
    if length is not None:
        ship["len"] = round(length, 1)
    if beam is not None:
        ship["bm"] = round(beam, 1)


WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class _WsClient:
    """Minimal RFC 6455 WebSocket client with permessage-deflate support."""

    def __init__(self, host, port, path):
        self.host = host
        self.port = port
        self.path = path
        self.sock = None
        self.pending = b""
        self.deflate = False
        self.nc = False
        self._dobj = None

    def connect(self):
        ctx = ssl.create_default_context()
        raw = socket.create_connection((self.host, self.port), timeout=20)
        self.sock = ctx.wrap_socket(raw, server_hostname=self.host)
        self.sock.settimeout(5.0)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            "GET %s HTTP/1.1\r\n"
            "Host: %s\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            "Sec-WebSocket-Key: %s\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "Sec-WebSocket-Extensions: permessage-deflate; server_no_context_takeover\r\n"
            "User-Agent: %s\r\n\r\n"
        ) % (self.path, self.host, key, AISSTREAM_USER_AGENT)
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise OSError("aisstream handshake: connection closed")
            buf += chunk
        head, self.pending = buf.split(b"\r\n\r\n", 1)
        lines = head.decode("utf-8", "replace").split("\r\n")
        try:
            code = int(lines[0].split(" ", 2)[1])
        except (ValueError, IndexError):
            raise OSError("aisstream handshake: bad status line")
        if code != 101:
            raise OSError("aisstream handshake: %s" % lines[0])
        accept = None
        for line in lines[1:]:
            name, _, value = line.partition(":")
            if name.lower() == "sec-websocket-accept":
                accept = value.strip()
            elif name.lower() == "sec-websocket-extensions":
                self.deflate = "permessage-deflate" in value
                self.nc = "server_no_context_takeover" in value
        expect = base64.b64encode(
            hashlib.sha1((key + WS_GUID).encode()).digest()
        ).decode()
        if accept != expect:
            raise OSError("aisstream handshake: bad sec-websocket-accept")

    def close(self):
        try:
            self.send(0x8, b"")
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass

    def send(self, opcode, payload=b""):
        mask = os.urandom(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        n = len(payload)
        if n < 126:
            head = bytes([0x80 | opcode, 0x80 | n])
        elif n < 65536:
            head = bytes([0x80 | opcode, 0x80 | 126]) + struct.pack(">H", n)
        else:
            head = bytes([0x80 | opcode, 0x80 | 127]) + struct.pack(">Q", n)
        self.sock.sendall(head + mask + masked)

    def _read(self, n):
        while len(self.pending) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise OSError("aisstream connection closed")
            self.pending += chunk
        out, self.pending = self.pending[:n], self.pending[n:]
        return out

    def read(self):
        """Return (opcode, payload) for the next data/close frame, replying to
        pings and inflating permessage-deflate payloads on the fly."""
        while True:
            b0, b1 = self._read(2)
            opcode = b0 & 0x0F
            rsv1 = b0 & 0x40
            masked = b1 & 0x80
            ln = b1 & 0x7F
            if ln == 126:
                ln = struct.unpack(">H", self._read(2))[0]
            elif ln == 127:
                ln = struct.unpack(">Q", self._read(8))[0]
            mask = self._read(4) if masked else None
            payload = self._read(ln)
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 0x9:  # ping
                self.send(0xA, payload)
                continue
            if opcode == 0xA:  # pong
                continue
            if opcode == 0x8:  # close
                return opcode, payload
            if rsv1 and self.deflate:
                payload = self._inflate(payload)
            return opcode, payload

    def _inflate(self, data):
        if self.nc or self._dobj is None:
            self._dobj = zlib.decompressobj(-zlib.MAX_WBITS)
        out = self._dobj.decompress(data)
        out += self._dobj.flush(zlib.Z_SYNC_FLUSH)
        if self.nc:
            self._dobj = None
        return out


class _AisStream:
    """One long-lived AISStream WebSocket, subscribed to the union bounding box
    of all active client interests. Ships are cached and served cheaply by
    GET /mar."""

    def __init__(self):
        self.lock = threading.RLock()
        self.active = {}
        self.ships = {}
        self.bbox = None
        self.sub_at = 0.0
        self.connected = False
        self.ws = None
        self._stop = False
        self._thread = None
        self._wake = threading.Event()

    def start(self):
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _kick(self):
        self._wake.set()

    def _idle_wait(self, seconds):
        end = time.time() + seconds
        while not self._stop:
            if self._bbox() is not None:
                return
            left = end - time.time()
            if left <= 0:
                return
            self._wake.clear()
            self._wake.wait(min(1.0, left))

    def _run(self):
        backoff = 5.0
        while not self._stop:
            if self._bbox() is None:
                self._idle_wait(30.0)
                continue
            ws = None
            try:
                ws = _WsClient(AISSTREAM_HOST, 443, AISSTREAM_PATH)
                ws.connect()
                self.ws = ws
                self.connected = True
                backoff = 5.0
                last_tick = time.time()
                self._subscribe(ws, force=True)
                while not self._stop:
                    now = time.time()
                    if now - last_tick >= 1.0:
                        last_tick = now
                        if self._bbox() is None:
                            ws.close()
                            break
                        self._subscribe(ws)
                    try:
                        opcode, payload = ws.read()
                    except socket.timeout:
                        ws.send(0x9, b"")
                        continue
                    if opcode == 0x8:
                        break
                    self._handle(payload)
                    self._prune()
            except OSError as e:
                print(
                    f"[{time.strftime('%H:%M:%S')}] aisstream -> {e} (backoff {backoff:.0f}s)",
                    flush=True,
                )
                backoff = min(backoff * 2, 60.0)
            finally:
                if ws is not None:
                    try:
                        ws.close()
                    except OSError:
                        pass
                self.ws = None
                self.connected = False
            self._idle_wait(backoff)

    def _bbox(self):
        with self.lock:
            now = time.time()
            for ip in [ip for ip, v in self.active.items() if v[3] + AISSTREAM_ACTIVE_TTL < now]:
                del self.active[ip]
            if not self.active:
                return None
            minlat = minlon = 180.0
            maxlat = maxlon = -180.0
            for lat, lon, rng, _ in self.active.values():
                b = _osapi_bbox(lat, lon, rng)
                minlat = min(minlat, b["lamin"])
                maxlat = max(maxlat, b["lamax"])
                minlon = min(minlon, b["lomin"])
                maxlon = max(maxlon, b["lomax"])
            return [minlat, maxlat, minlon, maxlon]

    def _subscribe(self, ws, force=False):
        b = self._bbox()
        if b is None:
            return
        with self.lock:
            now = time.time()
            if self.bbox is not None and not force:
                if all(abs(x - y) < 0.001 for x, y in zip(b, self.bbox)):
                    self.sub_at = now
                    return
            if now - self.sub_at < 1.0:
                return
            sub = {
                "APIKey": AISSTREAM_KEY,
                "BoundingBoxes": [[[b[0], b[2]], [b[1], b[3]]]],
                "FilterMessageTypes": [
                    "PositionReport",
                    "StandardClassBPositionReport",
                    "ExtendedClassBPositionReport",
                    "ShipStaticData",
                    "StaticDataReport",
                ],
            }
            ws.send(0x1, json.dumps(sub).encode())
            self.bbox = b
            self.sub_at = now
            print(
                f"[{time.strftime('%H:%M:%S')}] aisstream subscribed "
                f"%.4f,%.4f %.4f,%.4f" % (b[0], b[1], b[2], b[3]),
                flush=True,
            )

    _POSITION_TYPES = (
        "PositionReport",
        "StandardClassBPositionReport",
        "ExtendedClassBPositionReport",
    )

    def _handle(self, payload):
        try:
            m = json.loads(payload.decode("utf-8", "replace"))
        except (ValueError, TypeError):
            return
        mt = m.get("MessageType")
        md = m.get("MetaData") or {}
        msg = (m.get("Message") or {}).get(mt) or {}
        mmsi = md.get("MMSI") or msg.get("UserID")
        if mmsi is None:
            return
        mmsi = str(mmsi)
        now = time.time()
        if mt in self._POSITION_TYPES:
            lat = msg.get("Latitude")
            if lat is None:
                lat = md.get("latitude")
            lon = msg.get("Longitude")
            if lon is None:
                lon = md.get("longitude")
            if lat is None or lon is None:
                return
            with self.lock:
                s = self.ships.get(mmsi)
                if s is None:
                    s = self.ships[mmsi] = _new_ship(mmsi)
                name = _clean_ais_name(md.get("ShipName"))
                if name:
                    s["cs"] = name
                s["lat"] = lat
                s["lon"] = lon
                s["v"] = msg.get("Sog")
                s["t"] = msg.get("Cog")
                tg = msg.get("TrueHeading")
                if _is_num(tg) and 0 <= tg < 360:
                    s["tg"] = tg
                nav = msg.get("NavigationalStatus")
                if _is_num(nav):
                    s["nav"] = int(nav)
                if mt == "ExtendedClassBPositionReport":
                    _apply_static(
                        s, msg.get("Name"), msg.get("Type"), msg.get("Dimension")
                    )
                s["ts"] = now
            return
        if mt == "ShipStaticData":
            with self.lock:
                s = self.ships.get(mmsi)
                if s is None:
                    s = self.ships[mmsi] = _new_ship(mmsi)
                _apply_static(
                    s,
                    msg.get("Name") or md.get("ShipName"),
                    msg.get("Type") or md.get("ShipType"),
                    msg.get("Dimension"),
                )
                s["ts"] = now
            return
        if mt == "StaticDataReport":
            ra = msg.get("ReportA") or {}
            rb = msg.get("ReportB") or {}
            with self.lock:
                s = self.ships.get(mmsi)
                if s is None:
                    s = self.ships[mmsi] = _new_ship(mmsi)
                _apply_static(
                    s,
                    ra.get("Name") or md.get("ShipName"),
                    rb.get("ShipType") or md.get("ShipType"),
                    rb.get("Dimension"),
                )
                s["ts"] = now
            return

    def _prune(self):
        now = time.time()
        with self.lock:
            for mmsi in [m for m, s in self.ships.items() if now - s["ts"] > AISSTREAM_SHIP_TTL]:
                del self.ships[mmsi]


AIS = _AisStream()


class Handler(http.server.BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="text/plain; charset=utf-8", extra=None):
        t0 = getattr(self, "_t0", None)
        if t0 is not None:
            print(
                f"[{time.strftime('%H:%M:%S')}] {self.command} {self.path} -> {code} {time.time() - t0:.2f}s",
                flush=True,
            )
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Expose-Headers", "X-RWR-Stale")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        self._t0 = time.time()
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            try:
                with open("index.html", "rb") as f:
                    body = f.read()
            except OSError:
                self._send(500, b"index.html not found")
                return
            if API_BASE:
                body = body.replace(b"__RWR_API_BASE__", API_BASE.encode())
            self._send(200, body, "text/html; charset=utf-8")
        elif path.startswith("/sounds/"):
            name = path[len("/sounds/"):]
            if not name or not name.endswith(".ogg") or "/" in name or ".." in name:
                self._send(404, b"not found")
                return
            try:
                with open(os.path.join("sounds", name), "rb") as f:
                    body = f.read()
            except OSError:
                self._send(404, b"not found")
                return
            self._send(200, body, "audio/ogg")
        elif path.startswith("/fonts/"):
            name = path[len("/fonts/"):]
            if not name or "/" in name or ".." in name or not name.endswith((".woff", ".woff2")):
                self._send(404, b"not found")
                return
            try:
                with open(os.path.join("fonts", name), "rb") as f:
                    body = f.read()
            except OSError:
                self._send(404, b"not found")
                return
            ctype = "font/woff2" if name.endswith(".woff2") else "font/woff"
            self._send(200, body, ctype)
        elif path == "/osapi":
            self._osapi()
        elif path == "/mar":
            self._mar()
        else:
            self._send(404, b"not found")

    def _osapi(self):
        global OSAPI_CACHE_BYTES, OSAPI_REMAINING, OSAPI_BACKOFF_UNTIL
        if not _rate_allowed(self.client_address[0]):
            self._send(429, b"rate limited")
            return
        q = urllib.parse.parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
        try:
            lat = float(q["lat"][0])
            lon = float(q["lon"][0])
            rng = float(q["range"][0])
        except (KeyError, ValueError, IndexError):
            self._send(400, b"lat, lon, range required")
            return
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            self._send(400, b"bad coordinates")
            return
        if not (1000 <= rng <= 50000):
            self._send(400, b"range must be 1000-50000")
            return
        now = time.time()
        key = "%.2f,%.2f,%.0f" % (lat, lon, rng)
        cached = OSAPI_CACHE.get(key)
        if OSAPI_BACKOFF_UNTIL > now:
            if cached is not None:
                self._send(200, cached["data"], "application/json", {"X-RWR-Stale": "1"})
            else:
                self._send(503, b"upstream rate limited", "text/plain")
            return
        if cached is not None and cached["ts"] + _effective_ttl() >= now:
            print(f"[{time.strftime('%H:%M:%S')}] GET /osapi cache hit", flush=True)
            self._send(200, cached["data"], "application/json")
            return
        bbox = _osapi_bbox(lat, lon, rng)
        url = OSAPI + "?" + urllib.parse.urlencode(
            dict({k: "%.4f" % v for k, v in bbox.items()}, extended=1)
        )
        headers = {"User-Agent": OSAPI_USER_AGENT}
        token = TOKENS.get()
        if token:
            headers["Authorization"] = "Bearer " + token
        req = urllib.request.Request(url, headers=headers)
        data = None
        t1 = time.time()
        for attempt in range(2):
            try:
                with urllib.request.urlopen(req, timeout=25) as resp:  # nosec B310 - constant https URL
                    data = json.loads(resp.read().decode("utf-8", "replace"))
                    rem = resp.headers.get("X-Rate-Limit-Remaining")
                    if rem is not None:
                        try:
                            OSAPI_REMAINING = int(rem)
                        except ValueError:
                            pass
                OSAPI_BACKOFF_UNTIL = 0.0
                break
            except urllib.error.HTTPError as e:
                if e.code == 401:
                    TOKENS.token = None
                if e.code == 429:
                    retry = e.headers.get("X-Rate-Limit-Retry-After-Seconds")
                    if retry is not None:
                        try:
                            OSAPI_BACKOFF_UNTIL = time.time() + int(retry)
                        except ValueError:
                            OSAPI_BACKOFF_UNTIL = time.time() + 60
                if e.code in RETRYABLE and attempt == 0:
                    time.sleep(2)
                    continue
                dt = time.time() - t1
                print(
                    f"[{time.strftime('%H:%M:%S')}] GET /osapi upstream -> {e.code} {dt:.2f}s",
                    flush=True,
                )
                stale = OSAPI_CACHE.get(key)
                if stale is not None:
                    self._send(200, stale["data"], "application/json", {"X-RWR-Stale": "1"})
                else:
                    self._send(e.code, str(e.code).encode(), "text/plain")
                return
            except OSError as e:
                dt = time.time() - t1
                print(
                    f"[{time.strftime('%H:%M:%S')}] GET /osapi upstream -> ERR {dt:.2f}s {e}",
                    flush=True,
                )
                stale = OSAPI_CACHE.get(key)
                if stale is not None:
                    self._send(200, stale["data"], "application/json", {"X-RWR-Stale": "1"})
                else:
                    self._send(502, str(e).encode(), "text/plain")
                return
        states = []
        for row in data.get("states") or []:
            if len(row) < 14:
                continue
            a_lon, a_lat = row[5], row[6]
            if a_lat is None or a_lon is None:
                continue
            dist = _haversine(lat, lon, a_lat, a_lon)
            if dist > rng:
                continue
            alt = row[7]
            if alt is None:
                alt = row[13]
            states.append(
                {
                    "id": row[0],
                    "cs": (row[1] or "").strip(),
                    "country": row[2],
                    "lat": a_lat,
                    "lon": a_lon,
                    "alt": alt,
                    "v": row[9],
                    "t": row[10],
                    "vr": row[11],
                    "og": bool(row[8]),
                    "tp": row[3],
                    "lc": row[4],
                    "cat": row[17] if len(row) > 17 else None,
                    "sq": row[14] if len(row) > 14 else None,
                    "spi": row[15] if len(row) > 15 else False,
                    "d": round(dist, 1),
                    "b": round(_bearing(lat, lon, a_lat, a_lon), 1),
                }
            )
        states.sort(key=lambda s: s["d"])
        body = json.dumps({"time": data.get("time"), "states": states}).encode("utf-8")
        _prune_osapi_cache()
        OSAPI_CACHE_BYTES += len(body)
        OSAPI_CACHE[key] = {"data": body, "ts": now, "size": len(body)}
        print(
            f"[{time.strftime('%H:%M:%S')}] GET /osapi upstream -> 200 {time.time() - t1:.2f}s ({len(states)} states)"
            + (f" credits={OSAPI_REMAINING}" if OSAPI_REMAINING is not None else ""),
            flush=True,
        )
        self._send(200, body, "application/json")

    def _mar(self):
        if not AISSTREAM_KEY:
            self._send(503, b"aisstream key not configured", "text/plain")
            return
        if not _rate_allowed(self.client_address[0]):
            self._send(429, b"rate limited")
            return
        q = urllib.parse.parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
        try:
            lat = float(q["lat"][0])
            lon = float(q["lon"][0])
            rng = float(q["range"][0])
        except (KeyError, ValueError, IndexError):
            self._send(400, b"lat, lon, range required")
            return
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            self._send(400, b"bad coordinates")
            return
        if not (1000 <= rng <= 50000):
            self._send(400, b"range must be 1000-50000")
            return
        with AIS.lock:
            AIS.active[
                self.client_address[0]
                + "|%.2f|%.2f|%.0f" % (lat, lon, rng)
            ] = [lat, lon, rng, time.time()]
            AIS._kick()
            ships = []
            if AIS.connected:
                for s in AIS.ships.values():
                    if s.get("lat") is None or s.get("lon") is None:
                        continue
                    d = _haversine(lat, lon, s["lat"], s["lon"])
                    if d > rng:
                        continue
                    row = dict(s)
                    row["d"] = round(d, 1)
                    row["b"] = round(_bearing(lat, lon, s["lat"], s["lon"]), 1)
                    ships.append(row)
                ships.sort(key=lambda s: s["d"])
        body = json.dumps({"time": time.time(), "ships": ships}).encode(
            "utf-8"
        )
        self._send(200, body, "application/json")

    def _presence(self):
        if not _presence_rate_allowed(self.client_address[0]):
            self._send(429, b"rate limited")
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
        except (TypeError, ValueError):
            length = 0
        if length <= 0 or length > 64 * 1024:
            self._send(413, b"payload too large")
            return
        raw = self.rfile.read(length)
        try:
            p = json.loads(raw.decode("utf-8", "replace") or "{}")
        except ValueError:
            self._send(400, b"bad json")
            return
        uid = str(p.get("id", "")).strip()
        try:
            lat = float(p["lat"])
            lon = float(p["lon"])
            rng = float(p.get("range", 5000))
        except (KeyError, TypeError, ValueError):
            self._send(400, b"id, lat, lon, range required")
            return
        hdg = p.get("hdg")
        alt = p.get("alt")
        spd = p.get("spd")
        hdg = int(hdg) if hdg is not None and _is_num(hdg) else None
        alt = int(alt) if alt is not None and _is_num(alt) else None
        spd = int(spd) if spd is not None and _is_num(spd) else None
        if not uid or len(uid) > 64:
            self._send(400, b"bad id")
            return
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            self._send(400, b"bad coordinates")
            return
        if not (1000 <= rng <= 50000):
            self._send(400, b"range must be 1000-50000")
            return
        now = time.time()
        with PRESENCE_LOCK:
            PRESENCE[uid] = {"ts": now, "lat": lat, "lon": lon, "hdg": hdg, "alt": alt, "spd": spd}
            _prune_presence()
            users = []
            for other, v in PRESENCE.items():
                if other == uid:
                    continue
                d = _haversine(lat, lon, v["lat"], v["lon"])
                if d > rng:
                    continue
                users.append(
                    {
                        "id": other,
                        "lat": v["lat"],
                        "lon": v["lon"],
                        "d": round(d, 1),
                        "b": round(_bearing(lat, lon, v["lat"], v["lon"]), 1),
                        "hdg": v.get("hdg"),
                        "alt": v.get("alt"),
                        "spd": v.get("spd"),
                    }
                )
            users.sort(key=lambda u: u["d"])
        body = json.dumps({"users": users}).encode("utf-8")
        self._send(200, body, "application/json")

    def do_POST(self):
        global CACHE_BYTES
        self._t0 = time.time()
        if self.path == "/presence":
            self._presence()
            return
        if self.path != "/overpass":
            self._send(404, b"not found")
            return
        if not _rate_allowed(self.client_address[0]):
            self._send(429, b"rate limited")
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
        except (TypeError, ValueError):
            length = 0
        if length <= 0 or length > 1_000_000:
            self._send(413, b"payload too large")
            return
        payload = self.rfile.read(length)
        query = urllib.parse.parse_qs(payload).get(b"data", [payload])[0]
        key = _normalize_key(query)
        _prune_cache()
        cached = CACHE.get(key)
        if cached is not None:
            print(f"[{time.strftime('%H:%M:%S')}] POST /overpass cache hit", flush=True)
            self._send(200, cached["data"], cached["ctype"])
            return
        req = urllib.request.Request(
            ENDPOINT,
            data=payload,
            headers={
                "User-Agent": "rwr/1.0 local proxy",
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
        for attempt in range(2):
            t1 = time.time()
            try:
                with urllib.request.urlopen(req, timeout=40) as resp:  # nosec B310 - constant https URL
                    data = resp.read()
                    ctype = resp.headers.get("Content-Type", "application/json")
                print(
                    f"[{time.strftime('%H:%M:%S')}] POST /overpass upstream -> 200 {time.time() - t1:.2f}s ({len(data)} bytes)",
                    flush=True,
                )
                CACHE_BYTES += len(data)
                CACHE[key] = {"data": data, "ctype": ctype, "time": time.time(), "size": len(data)}
                self._send(200, data, ctype)
                return
            except urllib.error.HTTPError as e:
                body = e.read() or str(e.code).encode()
                dt = time.time() - t1
                if e.code in RETRYABLE and attempt == 0:
                    print(
                        f"[{time.strftime('%H:%M:%S')}] POST /overpass upstream -> {e.code} {dt:.2f}s retrying",
                        flush=True,
                    )
                    time.sleep(2)
                    continue
                print(
                    f"[{time.strftime('%H:%M:%S')}] POST /overpass upstream -> {e.code} {dt:.2f}s",
                    flush=True,
                )
                stale = _stale_fallback()
                if stale is not None:
                    self._send(200, stale["data"], stale["ctype"], {"X-RWR-Stale": "1"})
                else:
                    self._send(e.code, body, "text/plain")
                return
            except OSError as e:
                dt = time.time() - t1
                print(
                    f"[{time.strftime('%H:%M:%S')}] POST /overpass upstream -> ERR {dt:.2f}s {e}",
                    flush=True,
                )
                stale = _stale_fallback()
                if stale is not None:
                    self._send(200, stale["data"], stale["ctype"], {"X-RWR-Stale": "1"})
                else:
                    self._send(502, str(e).encode())
                return

    def do_OPTIONS(self):
        self._t0 = time.time()
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Max-Age", "86400")
        self.end_headers()

    def log_message(self, *args):
        pass


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    host = sys.argv[2] if len(sys.argv) > 2 else "127.0.0.1"
    if AISSTREAM_KEY:
        AIS.start()
        print("AISStream (MAR) connected proxy: enabled")
    else:
        print("AISStream (MAR) proxy: disabled (set AISSTREAM_KEY)", flush=True)
    with socketserver.ThreadingTCPServer((host, port), Handler) as srv:
        srv.allow_reuse_address = True
        print(f"RWR serving on http://{host}:{port}  (index.html)")
        print(
            "For Firefox mobile (needs HTTPS): cloudflared tunnel --url http://localhost:"
            + str(port)
        )
        srv.serve_forever()


if __name__ == "__main__":
    main()
