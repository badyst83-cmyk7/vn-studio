import base64
import datetime
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import smtplib
import sqlite3
import time
import urllib.parse
from collections import Counter
from email.message import EmailMessage
from flask import Flask, Response, jsonify, request
import requests

app = Flask(__name__)
app.json.ensure_ascii = False


@app.after_request
def _allow_cross_origin(resp):
    """GitHub Pages 등 다른 출처의 학습 화면이 이 서버를 부를 수 있게 한다.
    공개 학습용 API라 인증 정보가 없어 출처를 제한하지 않는다."""
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
    resp.headers["Access-Control-Max-Age"] = "86400"
    return resp


@app.get("/api/health")
def health():
    return jsonify(ok=True, service="vn-live-studio", backend=True)
# Vercel 서버리스는 작업 폴더가 읽기 전용이라 /tmp 에만 쓸 수 있다.
# Render·로컬에서는 작업 폴더에 그대로 둔다. 환경변수 VN_DB_PATH 로 바꿀 수 있다.
DB_PATH = os.environ.get("VN_DB_PATH") or (
    "/tmp/vn_training.sqlite" if os.environ.get("VERCEL") else os.path.join(os.getcwd(), "vn_training.sqlite")
)
UA = {"User-Agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/120.0.0.0 Mobile Safari/537.36"}

# ── 린 선생님 음성: 마이크로소프트 엣지 신경망 TTS (표준 라이브러리만) ──────────
# 18세 장난기 어린 여성, 톡톡 튀는 귀여운 목소리(vi-VN-HoaiMyNeural pitch +28Hz / rate +12%,
# ko-KR-SunHiNeural pitch +28Hz / rate +12%)로 말한다. 잠시 실패하면 다국어 여성 신경망
# 음성(Ava/Emma)으로 한 번 더 시도하고, 그래도 안 되면 베트남어·영어만 구글 음성(여성)으로
# 넘어간다. 한국어 구글 음성은 남성(실측 약 118Hz)이라 한국어에는 절대 쓰지 않는다.
import base64
import socket
import ssl
import struct
import uuid

_TTS_TAG = "linh-v3"
TRUSTED_CLIENT_TOKEN = "6A5AA1D4EAFF4E9FB37E23D68491D6F4"
_EDGE_VER = "143.0.3650.75"
_SEC_MS_GEC_VERSION = "2-" + _EDGE_VER
_WSS_HOST = "speech.platform.bing.com"
_WSS_PATH = "/consumer/speech/synthesize/readaloud/edge/v1"
_WIN_EPOCH = 11644473600
_U32 = 0xFFFFFFFF

# 린 선생님 목소리 설정: 언어별 여성 음성 + 20살 톤(높이/속도)
LINH_VOICES = {
    "vi": {"voice": "vi-VN-HoaiMyNeural", "pitch": "+28Hz", "rate": "+12%"},
    "ko": {"voice": "ko-KR-SunHiNeural", "pitch": "+28Hz", "rate": "+12%"},
    "en": {"voice": "en-US-AriaNeural", "pitch": "+18Hz", "rate": "+8%"},
}
# 1순위 신경망 음성이 잠시 실패할 때 쓰는 두 번째 여성 신경망 음성(다국어 지원)
LINH_ALT_VOICES = {
    "vi": [{"voice": "en-US-AvaMultilingualNeural", "pitch": "+24Hz", "rate": "+10%"},
           {"voice": "en-US-EmmaMultilingualNeural", "pitch": "+24Hz", "rate": "+10%"}],
    "ko": [{"voice": "en-US-AvaMultilingualNeural", "pitch": "+22Hz", "rate": "+10%"},
           {"voice": "en-US-EmmaMultilingualNeural", "pitch": "+22Hz", "rate": "+10%"}],
    "en": [{"voice": "en-US-EmmaMultilingualNeural", "pitch": "+14Hz", "rate": "+8%"}],
}
# 앱이 요청에 v= 로 넣을 수 있는 음성은 이 여성 음성들뿐이다(남성 음성 이름은 무시한다).
_FEMALE_VOICES = set(
    [c["voice"] for c in LINH_VOICES.values()]
    + [a["voice"] for arr in LINH_ALT_VOICES.values() for a in arr]
)

_SHA256_INITIAL = (0x6A09E667, 0xBB67AE85, 0x3C6EF372, 0xA54FF53A, 0x510E527F, 0x9B05688C, 0x1F83D9AB, 0x5BE0CD19)
_SHA256_STATE = (0xFD9FBEA2, 0x91243CE7, 0xBE499094, 0xCD2E1E0A, 0x6C006F49, 0x04BD35AB, 0xFEB0A7E4, 0x03EFFBD2)
_SHA256_SCHEDULE = (0xEB24BF9E, 0x1558691F, 0xA0C09EE2, 0x0CFA32BA, 0xA622EE8C, 0xD1DD9491, 0xC0DD25A0, 0xF9E70AB6,
                    0xF0C31573, 0x7058CE4E, 0x7188E606, 0x00E5AB33, 0xD258B060, 0x72766564)
_SHA256_ROUND = (0x428A2F98, 0x71374491, 0xB5C0FBCF, 0xE9B5DBA5, 0x3956C25B, 0x59F111F1, 0x923F82A4, 0xAB1C5ED5,
                 0xD807AA98, 0x12835B01, 0x243185BE, 0x550C7DC3, 0x72BE5D74, 0x80DEB1FE, 0x9BDC06A7, 0xC19BF174,
                 0xE49B69C1, 0xEFBE4786, 0x0FC19DC6, 0x240CA1CC, 0x2DE92C6F, 0x4A7484AA, 0x5CB0A9DC, 0x76F988DA,
                 0x983E5152, 0xA831C66D, 0xB00327C8, 0xBF597FC7, 0xC6E00BF3, 0xD5A79147, 0x06CA6351, 0x14292967,
                 0x27B70A85, 0x2E1B2138, 0x4D2C6DFC, 0x53380D13, 0x650A7354, 0x766A0ABB, 0x81C2C92E, 0x92722C85,
                 0xA2BFE8A1, 0xA81A664B, 0xC24B8B70, 0xC76C51A3, 0xD192E819, 0xD6990624, 0xF40E3585, 0x106AA070,
                 0x19A4C116, 0x1E376C08, 0x2748774C, 0x34B0BCB5, 0x391C0CB3, 0x4ED8AA4A, 0x5B9CCA4F, 0x682E6FF3,
                 0x748F82EE, 0x78A5636F, 0x84C87814, 0x8CC70208, 0x90BEFFFA, 0xA4506CEB, 0xBEF9A3F7, 0xC67178F2)
_SHA256_ADJ = 0xC9DC06A7
_SHA256_BLOCK = (*_SHA256_ROUND[:14], _SHA256_ADJ, *_SHA256_ROUND[15:])
_SIG0_ADJ = 0x059C0B80
_SIG1_ADJ = 0x000B92C0
_CS64_C = ((0xE82E91B1, 0xB32700D0), (0x44DE24C6, 0x88DFF51D), (0x3BEB65BC, 0x29514038), (0xC89C5933, 0xB328CBDF),
           (0x8D1EC211, 0xD405B4D5), (0x314EF5D5, 0x26E55F3C), (0xE92491B1, 0x607801C6), (0xF0A5B9D5, 0x82B2C1FB),
           (0x06064CF3, 0xFA51A3DA), (0xDA79FA60, 0x207CC464), (0xBED20560, 0x3C3C74F3), (0x89F9C9F8, 0xD2D14B61),
           (0x35FA38C6, 0xBB04A2C1), (0xCB49E3C6, 0xC5626167))
_CS64_F = 0x82893933
_CS64_A0 = 0xF2F90B1A
_CS64_A1 = 0x0B1A0000


def _rol16(x):
    x &= _U32
    return ((x << 16) | (x >> 16)) & _U32


def _s0(x):
    return ((x >> 7) ^ (x << 25) ^ (x >> 18) ^ (x << 14) ^ (x >> 3)) & _U32


def _s1(x):
    return ((x >> 17) ^ (x << 15) ^ (x >> 19) ^ (x << 13) ^ (x >> 10)) & _U32


def _sha_rounds(state, words, first=0):
    a, b, c, d, e, f, g, h = state
    consts = _SHA256_BLOCK if first == 14 else _SHA256_ROUND
    aligned = min(64, ((first + 7) // 8) * 8)
    for i in range(first, aligned):
        re_, ra = e * 0x100000001, a * 0x100000001
        t1 = h + ((re_ >> 6) ^ (re_ >> 11) ^ (re_ >> 25)) + (g ^ (e & (f ^ g))) + consts[i] + words[i]
        t2 = ((ra >> 2) ^ (ra >> 13) ^ (ra >> 22)) + ((a & b) | (c & (a | b)))
        a, b, c, d, e, f, g, h = (t1 + t2) & _U32, a, b, c, (d + t1) & _U32, e, f, g
    for i in range(aligned, 64, 8):
        re_, ra = e * 0x100000001, a * 0x100000001
        t1 = h + ((re_ >> 6) ^ (re_ >> 11) ^ (re_ >> 25)) + (g ^ (e & (f ^ g))) + consts[i] + words[i]
        d = (d + t1) & _U32
        h = (t1 + ((ra >> 2) ^ (ra >> 13) ^ (ra >> 22)) + ((a & b) | (c & (a | b)))) & _U32
        re_, ra = d * 0x100000001, h * 0x100000001
        t1 = g + ((re_ >> 6) ^ (re_ >> 11) ^ (re_ >> 25)) + (f ^ (d & (e ^ f))) + consts[i + 1] + words[i + 1]
        c = (c + t1) & _U32
        g = (t1 + ((ra >> 2) ^ (ra >> 13) ^ (ra >> 22)) + ((h & a) | (b & (h | a)))) & _U32
        re_, ra = c * 0x100000001, g * 0x100000001
        t1 = f + ((re_ >> 6) ^ (re_ >> 11) ^ (re_ >> 25)) + (e ^ (c & (d ^ e))) + consts[i + 2] + words[i + 2]
        b = (b + t1) & _U32
        f = (t1 + ((ra >> 2) ^ (ra >> 13) ^ (ra >> 22)) + ((g & h) | (a & (g | h)))) & _U32
        re_, ra = b * 0x100000001, f * 0x100000001
        t1 = e + ((re_ >> 6) ^ (re_ >> 11) ^ (re_ >> 25)) + (d ^ (b & (c ^ d))) + consts[i + 3] + words[i + 3]
        a = (a + t1) & _U32
        e = (t1 + ((ra >> 2) ^ (ra >> 13) ^ (ra >> 22)) + ((f & g) | (h & (f | g)))) & _U32
        re_, ra = a * 0x100000001, e * 0x100000001
        t1 = d + ((re_ >> 6) ^ (re_ >> 11) ^ (re_ >> 25)) + (c ^ (a & (b ^ c))) + consts[i + 4] + words[i + 4]
        h = (h + t1) & _U32
        d = (t1 + ((ra >> 2) ^ (ra >> 13) ^ (ra >> 22)) + ((e & f) | (g & (e | f)))) & _U32
        re_, ra = h * 0x100000001, d * 0x100000001
        t1 = c + ((re_ >> 6) ^ (re_ >> 11) ^ (re_ >> 25)) + (b ^ (h & (a ^ b))) + consts[i + 5] + words[i + 5]
        g = (g + t1) & _U32
        c = (t1 + ((ra >> 2) ^ (ra >> 13) ^ (ra >> 22)) + ((d & e) | (f & (d | e)))) & _U32
        re_, ra = g * 0x100000001, c * 0x100000001
        t1 = b + ((re_ >> 6) ^ (re_ >> 11) ^ (re_ >> 25)) + (a ^ (g & (h ^ a))) + consts[i + 6] + words[i + 6]
        f = (f + t1) & _U32
        b = (t1 + ((ra >> 2) ^ (ra >> 13) ^ (ra >> 22)) + ((c & d) | (e & (c | d)))) & _U32
        re_, ra = f * 0x100000001, b * 0x100000001
        t1 = a + ((re_ >> 6) ^ (re_ >> 11) ^ (re_ >> 25)) + (h ^ (f & (g ^ h))) + consts[i + 7] + words[i + 7]
        e = (e + t1) & _U32
        a = (t1 + ((ra >> 2) ^ (ra >> 13) ^ (ra >> 22)) + ((b & c) | (d & (b | c)))) & _U32
    return a, b, c, d, e, f, g, h


def _sha_expand(words, start=16):
    for i in range(start, 64):
        x, y = words[i - 2], words[i - 15]
        s1 = (x >> 17) ^ (x << 15) ^ (x >> 19) ^ (x << 13) ^ (x >> 10)
        s0 = (y >> 7) ^ (y << 25) ^ (y >> 18) ^ (y << 14) ^ (y >> 3)
        words.append((s1 + words[i - 7] + s0 + words[i - 16]) & _U32)


def _sha_init(data):
    words = [0] * 14 + [int.from_bytes(data[:3], "big"), int.from_bytes(data[3:7], "big")]
    for i in range(16, 30):
        v = _SHA256_SCHEDULE[i - 16]
        if i - 2 >= 14:
            v += (_s1(words[i - 2]) ^ _SIG1_ADJ) if i == 16 else _s1(words[i - 2])
        if i - 7 >= 14:
            v += words[i - 7]
        if i - 15 >= 14:
            v += (_s0(words[i - 15]) ^ _SIG0_ADJ) if i == 29 else _s0(words[i - 15])
        words.append(v & _U32)
    words.append((_s1(words[28]) + words[23] + _s0(words[15]) + words[14] + _SHA256_ADJ - _SHA256_ROUND[14]) & _U32)
    _sha_expand(words, 31)
    working = _sha_rounds(_SHA256_STATE, words, 14)
    return tuple((x + y) & _U32 for x, y in zip(_SHA256_INITIAL, working))


def _sha_digest(data):
    length = 57 + len(data)
    pad = data[7:] + b"\x80" + b"\x00" * ((55 - length) % 64) + struct.pack(">Q", length * 8)
    state = _sha_init(data[:7])
    for off in range(0, len(pad), 64):
        words = list(struct.unpack(">16I", pad[off:off + 64]))
        _sha_expand(words)
        working = _sha_rounds(state, words)
        state = tuple((x + y) & _U32 for x, y in zip(state, working))
    return struct.pack(">8I", *state)


def _cs64(data, digest):
    ka, kb = struct.unpack_from("<II", digest)
    ka |= 1
    kb |= 1
    factors = ((ka * _CS64_F) & _U32, (kb * _CS64_F) & _U32)
    terms = [(c * factors[i % 2]) & _U32 for i, (c, _) in enumerate(_CS64_C)]
    offs = [o for _, o in _CS64_C]
    padded = b"\x00" + data + b"\x00" * ((-len(b"\x00" + data)) % 4)
    words = list(struct.unpack(f"<{len(padded) // 4}I", padded)) if padded else []
    if len(words) % 2:
        words.append(0)
    for i, w in enumerate(words):
        term = w * (ka if i % 2 == 0 else kb)
        off = _rol16(w) * (0xEF0569FB if i % 2 == 0 else 0xC31713DB)
        if i == 0:
            term += _CS64_A0 * factors[0]
            off += _CS64_A1
        terms.append(term & _U32)
        offs.append(off & _U32)
    swap_acc = swap_last = state = acc = 0
    for i in range(0, len(terms), 2):
        x, y = terms[i], terms[i + 1]
        t = _rol16((offs[i] + x) & _U32)
        q = (t * 0x76F50F34) & _U32
        swap_acc += (_rol16(q) * 0xC3EFEA97 + q) & _U32
        t = _rol16((offs[i + 1] + y) & _U32)
        q = (t * 0x1881CE3C) & _U32
        swap_last = (_rol16(q) * 0x35BD1EC9 + q) & _U32
        swap_acc = (swap_acc + swap_last) & _U32
        state = (state * ka + x) & _U32
        for c in (0xCF98B111, 0x87085B9F, 0x12CEB96D, 0x257E1D83):
            state = (_rol16(state) * c) & _U32
        acc += state
        t = (state * kb + y) & _U32
        for c in (0xA27416F5, 0xD38396FF):
            t = (_rol16(t) * c) & _U32
        state = (_rol16((_rol16(t) * 0x7C932B89) & _U32) * 0xBFA49F69) & _U32
        acc = (acc + state) & _U32
    return swap_last ^ state, swap_acc ^ acc


def _sec_ms_gec():
    ticks = time.time() + _WIN_EPOCH
    ticks -= ticks % 300
    ticks *= 1e9 / 100
    raw = f"{ticks:.0f}{TRUSTED_CLIENT_TOKEN}".encode("ascii")
    digest = _sha_digest(raw)
    cs = struct.pack("<II", *_cs64(raw, digest)).hex().upper()
    return f"{cs}-{digest.hex().upper()}"


class _WS:
    """아주 작은 웹소켓 클라이언트 (텍스트·바이너리 프레임만)"""

    def __init__(self, sock, rest=b""):
        self.s = sock
        self.buf = rest

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.s.recv(65536)
            if not chunk:
                raise IOError("ws closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, text):
        payload = text.encode("utf-8")
        mask = os.urandom(4)
        head = bytearray([0x81])
        n = len(payload)
        if n < 126:
            head.append(0x80 | n)
        elif n < 65536:
            head.append(0x80 | 126)
            head += struct.pack(">H", n)
        else:
            head.append(0x80 | 127)
            head += struct.pack(">Q", n)
        head += mask
        self.s.sendall(bytes(head) + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def recv(self, timeout=4.0):
        self.s.settimeout(timeout)
        while True:
            h = self._read(2)
            opcode = h[0] & 0x0F
            n = h[1] & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            data = self._read(n)
            if opcode == 8:
                return "close", data
            if opcode == 9:
                continue
            if opcode == 10:
                continue
            return ("text" if opcode == 1 else "bin"), data


def edge_tts_mp3(text, lang="vi", voice=None, pitch=None, rate=None, timeout=4.0):
    """린 선생님 신경망 음성 MP3 바이트. 실패하면 예외를 던진다."""
    cfg = LINH_VOICES.get(lang) or LINH_VOICES["vi"]
    voice = voice or cfg["voice"]
    pitch = pitch or cfg["pitch"]
    rate = rate or cfg["rate"]
    text = (text or "").strip()
    if not text:
        raise ValueError("empty text")
    qs = (f"TrustedClientToken={TRUSTED_CLIENT_TOKEN}&ConnectionId={uuid.uuid4().hex}"
          f"&Sec-MS-GEC={_sec_ms_gec()}&Sec-MS-GEC-Version={_SEC_MS_GEC_VERSION}")
    ctx = ssl.create_default_context()
    # 365일 전에 만료된 루트 인증서를 쓰는 기기를 위해 기본 검증만 사용한다
    sock = socket.create_connection((_WSS_HOST, 443), timeout=timeout)
    try:
        s = ctx.wrap_socket(sock, server_hostname=_WSS_HOST)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f"GET {_WSS_PATH}?{qs} HTTP/1.1\r\nHost: {_WSS_HOST}\r\nUpgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
            "Pragma: no-cache\r\nCache-Control: no-cache\r\n"
            "Origin: chrome-extension://jdiccldimpdaibmpdkjnbmckianbfold\r\n"
            "User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36 Edg/143.0.0.0\r\n"
            "Accept-Encoding: gzip, deflate\r\nAccept-Language: en-US,en;q=0.9\r\n"
            f"Cookie: muid={os.urandom(16).hex().upper()};\r\n\r\n"
        )
        s.sendall(req.encode())
        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = s.recv(4096)
            if not chunk:
                raise IOError("handshake closed")
            resp += chunk
        head, rest = resp.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n")[0] + b" ":
            raise IOError("ws handshake refused: " + head.split(b"\r\n")[0].decode("latin1", "replace"))
        ws = _WS(s, rest)
        stamp = time.strftime("%a %b %d %Y %H:%M:%S GMT+0000 (Coordinated Universal Time)", time.gmtime())
        ws.send(
            f"X-Timestamp:{stamp}\r\nContent-Type:application/json; charset=utf-8\r\nPath:speech.config\r\n\r\n"
            '{"context":{"synthesis":{"audio":{"metadataoptions":{"sentenceBoundaryEnabled":"false",'
            '"wordBoundaryEnabled":"true"},"outputFormat":"audio-24khz-48kbitrate-mono-mp3"}}}}\r\n'
        )
        ssml = (
            "<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' xml:lang='en-US'>"
            f"<voice name='{voice}'><prosody pitch='{pitch}' rate='{rate}' volume='+0%'>"
            f"{html.escape(text[:900])}</prosody></voice></speak>"
        )
        ws.send(f"X-RequestId:{uuid.uuid4().hex}\r\nContent-Type:application/ssml+xml\r\n"
                f"X-Timestamp:{stamp}Z\r\nPath:ssml\r\n\r\n{ssml}")
        audio = bytearray()
        deadline = time.time() + timeout + 3
        while time.time() < deadline:
            kind, data = ws.recv(timeout=max(0.5, deadline - time.time()))
            if kind == "bin":
                hlen = int.from_bytes(data[:2], "big")
                if b"Path:audio" in data[2:2 + hlen]:
                    audio += data[hlen + 2:]
            elif kind == "text":
                if b"Path:turn.end" in data:
                    break
            else:
                break
        if len(audio) < 200:
            raise IOError("no audio")
        return bytes(audio)
    finally:
        try:
            sock.close()
        except Exception:
            pass



# ── 로그인·곡 보관 저장소 ─────────────────────────────────────────────────
# SUPABASE_URL 과 SUPABASE_SERVICE_ROLE_KEY 가 환경변수에 있으면 Supabase(무료 영구 DB)를 쓰고,
# 없으면(피클 미니앱 안에서 도는 경우) 기존 로컬 SQLite 로 이어서 동작한다.
SUPABASE_URL = (os.environ.get("SUPABASE_URL") or "").rstrip("/")
SUPABASE_SERVICE_ROLE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or ""
USE_SUPABASE = bool(SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY)
# 토큰 서명 키. Vercel 환경변수 AUTH_SECRET 을 쓰고, 없으면 로컬용 기본값을 쓴다.
AUTH_SECRET = os.environ.get("AUTH_SECRET") or ("vn-local-" + hashlib.sha256((DB_PATH + ":vn-auth").encode()).hexdigest()[:32])
TOKEN_TTL = 60 * 60 * 24 * 120  # 120일
PBKDF2_ITER = 120000
IDENT_RE = re.compile(r"^[a-z0-9._%+\-]{2,64}(@[a-z0-9.\-]+\.[a-z]{2,})?$")
RESET_TOKEN_TTL = 60 * 30  # 재설정 링크 30분
RECOVERY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # 헷갈리는 I·O·1·0 뺀 32자


def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.execute("CREATE TABLE IF NOT EXISTS tts_cache (k TEXT PRIMARY KEY, mp3 BLOB)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS songs ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "url TEXT, title TEXT, artist TEXT, "
        "lyrics_json TEXT, idioms_json TEXT, "
        "created_at DATETIME DEFAULT CURRENT_TIMESTAMP)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS vn_users ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "email TEXT UNIQUE NOT NULL, nickname TEXT, password_hash TEXT NOT NULL, "
        "created_at DATETIME DEFAULT CURRENT_TIMESTAMP)"
    )
    cols = [r[1] for r in conn.execute("PRAGMA table_info(songs)").fetchall()]
    if "user_id" not in cols:
        conn.execute("ALTER TABLE songs ADD COLUMN user_id INTEGER")
    if "title_ko" not in cols:
        conn.execute("ALTER TABLE songs ADD COLUMN title_ko TEXT")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS vn_song_overrides ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, song_key TEXT NOT NULL, "
        "mv_url TEXT, kar_url TEXT, card_json TEXT, "
        "updated_at DATETIME DEFAULT CURRENT_TIMESTAMP, UNIQUE(user_id, song_key))"
    )
    # 계정별 가사 수정본(인기차트 가사수정 = 곡 트레이닝 가사수정). 곡 키(chart-0 …)마다 한 벌.
    conn.execute(
        "CREATE TABLE IF NOT EXISTS vn_lyrics_overrides ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, song_key TEXT NOT NULL, "
        "lyrics_json TEXT NOT NULL, "
        "updated_at DATETIME DEFAULT CURRENT_TIMESTAMP, UNIQUE(user_id, song_key))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS vn_chat_messages ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, nickname TEXT, kind TEXT, "
        "body TEXT, song_json TEXT, created_at DATETIME DEFAULT CURRENT_TIMESTAMP)"
    )
    # 비밀번호 찾기: 복구 코드(해시 저장) + 메일 재설정 토큰(해시 저장)
    ucols = [r[1] for r in conn.execute("PRAGMA table_info(vn_users)").fetchall()]
    if "recovery_hash" not in ucols:
        conn.execute("ALTER TABLE vn_users ADD COLUMN recovery_hash TEXT")
    if "recovery_created_at" not in ucols:
        conn.execute("ALTER TABLE vn_users ADD COLUMN recovery_created_at TEXT")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS vn_reset_tokens ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, token_hash TEXT UNIQUE NOT NULL, "
        "expires_at TEXT NOT NULL, used_at TEXT, created_at DATETIME DEFAULT CURRENT_TIMESTAMP)"
    )
    # 📞 린 선생님 1:1 전화 과외 상태(진도·약점 성조/단어·코멘트·알람 스케줄)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS vn_tutor_state ("
        "user_id INTEGER PRIMARY KEY, state_json TEXT, "
        "updated_at DATETIME DEFAULT CURRENT_TIMESTAMP)"
    )
    conn.commit()
    return conn


# ── 비밀번호·토큰 ─────────────────────────────────────────────────────────
def hash_password(pw):
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt.encode("utf-8"), PBKDF2_ITER)
    return "pbkdf2_sha256${}${}${}".format(PBKDF2_ITER, salt, dk.hex())


def verify_password(pw, stored):
    try:
        algo, it, salt, digest = (stored or "").split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt.encode("utf-8"), int(it))
        return hmac.compare_digest(dk.hex(), digest)
    except Exception:
        return False


def _b64e(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64d(txt):
    pad = "=" * (-len(txt) % 4)
    return base64.urlsafe_b64decode((txt + pad).encode("ascii"))


def make_token(user):
    payload = {
        "uid": user.get("id"),
        "email": user.get("email"),
        "nickname": user.get("nickname") or "",
        "exp": int(time.time()) + TOKEN_TTL,
    }
    body = _b64e(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    sig = hmac.new(AUTH_SECRET.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest()
    return body + "." + _b64e(sig)


def read_token(token):
    try:
        body, sig = token.split(".", 1)
        want = hmac.new(AUTH_SECRET.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest()
        if not hmac.compare_digest(_b64d(sig), want):
            return None
        payload = json.loads(_b64d(body).decode("utf-8"))
        if int(payload.get("exp") or 0) < int(time.time()):
            return None
        if payload.get("uid") in (None, ""):
            return None
        return payload
    except Exception:
        return None


def current_user():
    """Authorization: Bearer <token> 이 있으면 로그인 사용자(dict)를 돌려준다."""
    auth = request.headers.get("Authorization") or ""
    if not auth.lower().startswith("bearer "):
        return None
    return read_token(auth.split(None, 1)[1].strip())


def norm_identifier(raw):
    return (raw or "").strip().lower()


# ── 시간 도우미(재설정 토큰 만료) ─────────────────────────────────────────
def iso_now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_in(seconds):
    when = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=int(seconds))
    return when.replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(value):
    """ISO 문자열·epoch 를 초 단위 시간으로. 못 읽으면 0."""
    if value in (None, ""):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    txt = str(value).strip().replace("Z", "+00:00")
    try:
        d = datetime.datetime.fromisoformat(txt)
        if d.tzinfo is None:
            d = d.replace(tzinfo=datetime.timezone.utc)
        return d.timestamp()
    except Exception:
        return 0.0


# ── 복구 코드(비밀번호 찾기) ──────────────────────────────────────────────
def make_recovery_code():
    raw = "".join(secrets.choice(RECOVERY_ALPHABET) for _ in range(12))
    return "-".join(raw[i:i + 4] for i in range(0, 12, 4))


def norm_recovery(code):
    return re.sub(r"[^A-Z0-9]", "", (code or "").upper())


def hash_recovery(code):
    return hashlib.sha256(("vn-recovery:" + norm_recovery(code)).encode("utf-8")).hexdigest()


def hash_reset_token(token):
    return hashlib.sha256(("vn-reset:" + (token or "")).encode("utf-8")).hexdigest()


def app_base_url():
    """재설정 링크가 돌아올 주소. 환경변수 APP_BASE_URL 로 바꿀 수 있다."""
    base = (os.environ.get("APP_BASE_URL") or "").strip()
    if base:
        return base.rstrip("/") + "/"
    if os.environ.get("VERCEL"):
        return "https://badyst83-cmyk7.github.io/vn-studio/"
    try:
        return request.host_url
    except Exception:
        return "/"


def mail_ready():
    return bool(os.environ.get("RESEND_API_KEY") or os.environ.get("SMTP_HOST"))


def send_mail(to_addr, subject, text_body, html_body=None):
    """메일 발송. (보냈는지, 방식 또는 실패 이유).
    RESEND_API_KEY 가 있으면 Resend, SMTP_HOST/SMTP_USER/SMTP_PASS 가 있으면 SMTP.
    둘 다 없으면 아무것도 보내지 않고 not-configured 를 돌려준다."""
    key = os.environ.get("RESEND_API_KEY") or ""
    if key:
        try:
            r = requests.post(
                "https://api.resend.com/emails",
                headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
                json={
                    "from": os.environ.get("MAIL_FROM") or "VN Studio <onboarding@resend.dev>",
                    "to": [to_addr],
                    "subject": subject,
                    "text": text_body,
                    "html": html_body or ("<pre style='font:14px/1.6 sans-serif'>" + html.escape(text_body) + "</pre>"),
                },
                timeout=12,
            )
            if r.status_code < 300:
                return True, "resend"
            return False, "resend %s: %s" % (r.status_code, (r.text or "")[:200])
        except Exception as exc:
            return False, "resend network: %s" % exc

    host = os.environ.get("SMTP_HOST") or ""
    if not host:
        return False, "not-configured"
    port = int(os.environ.get("SMTP_PORT") or 587)
    user = os.environ.get("SMTP_USER") or ""
    pw = os.environ.get("SMTP_PASS") or ""
    sender = os.environ.get("MAIL_FROM") or user or ("no-reply@" + host)
    try:
        msg = EmailMessage()
        msg["From"] = sender
        msg["To"] = to_addr
        msg["Subject"] = subject
        msg.set_content(text_body)
        if html_body:
            msg.add_alternative(html_body, subtype="html")
        if port == 465:
            server = smtplib.SMTP_SSL(host, port, timeout=12)
        else:
            server = smtplib.SMTP(host, port, timeout=12)
            try:
                server.starttls()
            except Exception:
                pass
        try:
            if user:
                server.login(user, pw)
            server.send_message(msg)
        finally:
            try:
                server.quit()
            except Exception:
                pass
        return True, "smtp"
    except Exception as exc:
        return False, "smtp failed: %s" % exc


# ── 저장소 계층: Supabase REST ↔ 로컬 SQLite ──────────────────────────────
def sb_request(method, path, params=None, payload=None, prefer=None):
    """Supabase REST(PostgREST). (data, error) 를 돌려준다."""
    if not USE_SUPABASE:
        return None, "no-supabase"
    headers = {
        "apikey": SUPABASE_SERVICE_ROLE_KEY,
        "Authorization": "Bearer " + SUPABASE_SERVICE_ROLE_KEY,
        "Content-Type": "application/json",
    }
    if prefer:
        headers["Prefer"] = prefer
    try:
        r = requests.request(
            method, SUPABASE_URL + "/rest/v1/" + path, headers=headers,
            params=params, json=payload, timeout=12,
        )
    except Exception as exc:
        return None, "network: %s" % exc
    if r.status_code >= 400:
        return None, "%s: %s" % (r.status_code, (r.text or "")[:300])
    if not r.text:
        return [], None
    try:
        return r.json(), None
    except Exception:
        return [], None


def store_find_user(ident):
    if USE_SUPABASE:
        rows, err = sb_request(
            "GET", "vn_users",
            params={"email": "eq." + ident, "select": "id,email,nickname,password_hash,recovery_hash", "limit": "1"},
        )
        if err:
            return None, err
        return (rows[0] if rows else None), None
    conn = get_db()
    row = conn.execute(
        "SELECT id, email, nickname, password_hash, recovery_hash FROM vn_users WHERE email = ?", (ident,)
    ).fetchone()
    conn.close()
    if not row:
        return None, None
    return {"id": row[0], "email": row[1], "nickname": row[2], "password_hash": row[3], "recovery_hash": row[4]}, None


def store_get_user(user_id):
    if USE_SUPABASE:
        rows, err = sb_request(
            "GET", "vn_users",
            params={"id": "eq.%s" % user_id, "select": "id,email,nickname", "limit": "1"},
        )
        if err:
            return None, err
        return (rows[0] if rows else None), None
    conn = get_db()
    row = conn.execute("SELECT id, email, nickname FROM vn_users WHERE id = ?", (user_id,)).fetchone()
    conn.close()
    if not row:
        return None, None
    return {"id": row[0], "email": row[1], "nickname": row[2]}, None


def store_create_user(ident, nickname, pw_hash, recovery_hash=None):
    if USE_SUPABASE:
        rows, err = sb_request(
            "POST", "vn_users",
            payload={"email": ident, "nickname": nickname or None, "password_hash": pw_hash,
                     "recovery_hash": recovery_hash},
            prefer="return=representation",
        )
        if err:
            return None, err
        return (rows[0] if rows else None), None
    conn = get_db()
    try:
        cur = conn.execute(
            "INSERT INTO vn_users (email, nickname, password_hash, recovery_hash) VALUES (?, ?, ?, ?)",
            (ident, nickname or None, pw_hash, recovery_hash),
        )
        conn.commit()
        uid = cur.lastrowid
    except sqlite3.IntegrityError:
        conn.close()
        return None, "duplicate"
    conn.close()
    return {"id": uid, "email": ident, "nickname": nickname or None}, None


def store_set_password(user_id, pw_hash, recovery_hash=None):
    """비밀번호를 바꾸고, 복구 코드 해시가 오면 함께 갱신한다."""
    payload = {"password_hash": pw_hash}
    if recovery_hash is not None:
        payload["recovery_hash"] = recovery_hash
    if USE_SUPABASE:
        rows, err = sb_request(
            "PATCH", "vn_users", params={"id": "eq.%s" % user_id}, payload=payload,
            prefer="return=representation",
        )
        if err:
            return False, err
        return bool(rows), None
    conn = get_db()
    if recovery_hash is not None:
        conn.execute(
            "UPDATE vn_users SET password_hash = ?, recovery_hash = ? WHERE id = ?",
            (pw_hash, recovery_hash, user_id),
        )
    else:
        conn.execute("UPDATE vn_users SET password_hash = ? WHERE id = ?", (pw_hash, user_id))
    conn.commit()
    conn.close()
    return True, None


def store_set_recovery(user_id, recovery_hash):
    if USE_SUPABASE:
        rows, err = sb_request(
            "PATCH", "vn_users", params={"id": "eq.%s" % user_id},
            payload={"recovery_hash": recovery_hash}, prefer="return=representation",
        )
        if err:
            return False, err
        return bool(rows), None
    conn = get_db()
    conn.execute("UPDATE vn_users SET recovery_hash = ? WHERE id = ?", (recovery_hash, user_id))
    conn.commit()
    conn.close()
    return True, None


def store_add_reset_token(user_id, token_hash, expires_at):
    if USE_SUPABASE:
        rows, err = sb_request(
            "POST", "vn_reset_tokens",
            payload={"user_id": user_id, "token_hash": token_hash, "expires_at": expires_at},
            prefer="return=representation",
        )
        if err:
            return False, err
        return True, None
    conn = get_db()
    conn.execute(
        "INSERT INTO vn_reset_tokens (user_id, token_hash, expires_at) VALUES (?, ?, ?)",
        (user_id, token_hash, expires_at),
    )
    conn.commit()
    conn.close()
    return True, None


def store_find_reset_token(token_hash):
    """아직 안 쓴 재설정 토큰 한 건. (row, error) — 없거나 이미 쓰였으면 (None, None)."""
    if USE_SUPABASE:
        rows, err = sb_request(
            "GET", "vn_reset_tokens",
            params={"token_hash": "eq." + token_hash,
                    "select": "id,user_id,expires_at,used_at", "limit": "1"},
        )
        if err:
            return None, err
        row = rows[0] if rows else None
    else:
        conn = get_db()
        cur = conn.execute(
            "SELECT id, user_id, expires_at, used_at FROM vn_reset_tokens WHERE token_hash = ?", (token_hash,)
        ).fetchone()
        conn.close()
        row = {"id": cur[0], "user_id": cur[1], "expires_at": cur[2], "used_at": cur[3]} if cur else None
    if not row or row.get("used_at"):
        return None, None
    if parse_time(row.get("expires_at")) < time.time():
        return None, None
    return row, None


def store_use_reset_token(token_id, user_id):
    """토큰을 쓴 것으로 표시하고, 그 계정의 다른 미사용 토큰도 함께 무효로 만든다."""
    now = iso_now()
    if USE_SUPABASE:
        sb_request("PATCH", "vn_reset_tokens", params={"id": "eq.%s" % token_id},
                   payload={"used_at": now}, prefer="return=minimal")
        sb_request("PATCH", "vn_reset_tokens",
                   params={"user_id": "eq.%s" % user_id, "used_at": "is.null"},
                   payload={"used_at": now}, prefer="return=minimal")
        return True, None
    conn = get_db()
    conn.execute("UPDATE vn_reset_tokens SET used_at = ? WHERE id = ?", (now, token_id))
    conn.execute("UPDATE vn_reset_tokens SET used_at = ? WHERE user_id = ? AND used_at IS NULL", (now, user_id))
    conn.commit()
    conn.close()
    return True, None

def _song_row_to_dict(row):
    return {
        "id": row.get("id"),
        "url": row.get("url") or "",
        "title": row.get("title") or "",
        "title_ko": row.get("title_ko") or "",
        "artist": row.get("artist") or "",
        "lyrics": row.get("lyrics_json") or [],
        "idioms": row.get("idioms_json") or [],
        "created_at": row.get("created_at"),
        "saved": True,
    }


def store_list_songs(user_id, limit=50):
    if USE_SUPABASE:
        rows, err = sb_request(
            "GET", "vn_songs",
            params={
                "user_id": "eq.%s" % user_id,
                "select": "id,url,title,title_ko,artist,lyrics_json,idioms_json,created_at",
                "order": "id.desc",
                "limit": str(limit),
            },
        )
        if err:
            return None, err
        return [_song_row_to_dict(r) for r in (rows or [])], None
    conn = get_db()
    rows = conn.execute(
        "SELECT id, url, title, title_ko, artist, lyrics_json, idioms_json, created_at "
        "FROM songs WHERE user_id = ? ORDER BY id DESC LIMIT ?", (user_id, limit)
    ).fetchall()
    conn.close()
    out = []
    for r in rows:
        out.append({
            "id": r[0], "url": r[1] or "", "title": r[2] or "", "title_ko": r[3] or "",
            "artist": r[4] or "",
            "lyrics": json.loads(r[5] or "[]"), "idioms": json.loads(r[6] or "[]"),
            "created_at": r[7], "saved": True,
        })
    return out, None


def store_add_song(user_id, url, title, title_ko, artist, lyrics, idioms):
    if USE_SUPABASE:
        rows, err = sb_request(
            "POST", "vn_songs",
            payload={
                "user_id": user_id, "url": url or "", "title": title or "",
                "title_ko": title_ko or "", "artist": artist or "",
                "lyrics_json": lyrics or [], "idioms_json": idioms or [],
            },
            prefer="return=representation",
        )
        if err:
            return None, err
        return (rows[0].get("id") if rows else None), None
    conn = get_db()
    cur = conn.execute(
        "INSERT INTO songs (user_id, url, title, title_ko, artist, lyrics_json, idioms_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (user_id, url or "", title or "", title_ko or "", artist or "",
         json.dumps(lyrics or [], ensure_ascii=False), json.dumps(idioms or [], ensure_ascii=False)),
    )
    sid = cur.lastrowid
    conn.commit()
    conn.close()
    return sid, None


def store_own_song(user_id, song_id):
    """곡이 그 사용자 소유인지 확인한다."""
    if USE_SUPABASE:
        rows, err = sb_request(
            "GET", "vn_songs",
            params={"id": "eq.%s" % song_id, "user_id": "eq.%s" % user_id, "select": "id"},
        )
        if err:
            return False
        return bool(rows)
    conn = get_db()
    row = conn.execute("SELECT 1 FROM songs WHERE id = ? AND user_id = ?", (song_id, user_id)).fetchone()
    conn.close()
    return bool(row)


def store_update_lyrics(user_id, song_id, lyrics, idioms):
    if USE_SUPABASE:
        _, err = sb_request(
            "PATCH", "vn_songs",
            params={"id": "eq.%s" % song_id, "user_id": "eq.%s" % user_id},
            payload={"lyrics_json": lyrics or [], "idioms_json": idioms or []},
        )
        return err
    conn = get_db()
    conn.execute(
        "UPDATE songs SET lyrics_json = ?, idioms_json = ? WHERE id = ? AND user_id = ?",
        (json.dumps(lyrics or [], ensure_ascii=False), json.dumps(idioms or [], ensure_ascii=False),
         song_id, user_id),
    )
    conn.commit()
    conn.close()
    return None


def store_delete_song(user_id, song_id):
    if USE_SUPABASE:
        _, err = sb_request(
            "DELETE", "vn_songs",
            params={"id": "eq.%s" % song_id, "user_id": "eq.%s" % user_id},
        )
        return err
    conn = get_db()
    conn.execute("DELETE FROM songs WHERE id = ? AND user_id = ?", (song_id, user_id))
    conn.commit()
    conn.close()
    return None


# ── 곡별 커스텀 영상 주소 · 요약 카드 (vn_song_overrides) ────────────────
# 인기차트/트레이닝 카드에서 사용자가 직접 넣은 가사뮤비·가라오케 주소와
# 한 장 요약 카드 설정을 계정별로 보관한다. (로그인 시 영구 저장)
def _override_row_to_dict(row):
    card = row.get("card_json")
    if isinstance(card, str):
        try:
            card = json.loads(card)
        except Exception:
            card = None
    return {
        "song_key": row.get("song_key") or "",
        "mv_url": row.get("mv_url") or "",
        "kar_url": row.get("kar_url") or "",
        "card": card if isinstance(card, dict) else None,
        "updated_at": row.get("updated_at"),
    }


def store_list_overrides(user_id):
    if USE_SUPABASE:
        rows, err = sb_request(
            "GET", "vn_song_overrides",
            params={
                "user_id": "eq.%s" % user_id,
                "select": "song_key,mv_url,kar_url,card_json,updated_at",
                "order": "updated_at.desc",
                "limit": "200",
            },
        )
        if err:
            return None, err
        return [_override_row_to_dict(r) for r in (rows or [])], None
    conn = get_db()
    rows = conn.execute(
        "SELECT song_key, mv_url, kar_url, card_json, updated_at FROM vn_song_overrides "
        "WHERE user_id = ? ORDER BY updated_at DESC LIMIT 200", (user_id,)
    ).fetchall()
    conn.close()
    return [
        _override_row_to_dict({"song_key": r[0], "mv_url": r[1], "kar_url": r[2],
                               "card_json": r[3], "updated_at": r[4]})
        for r in rows
    ], None


def store_save_override(user_id, song_key, mv_url, kar_url, card):
    card_json = json.dumps(card, ensure_ascii=False) if isinstance(card, dict) else None
    if USE_SUPABASE:
        payload = {"user_id": user_id, "song_key": song_key,
                   "mv_url": mv_url or "", "kar_url": kar_url or ""}
        if card_json is not None:
            payload["card_json"] = card
        _, err = sb_request(
            "POST", "vn_song_overrides",
            params={"on_conflict": "user_id,song_key"},
            payload=payload,
            prefer="resolution=merge-duplicates,return=minimal",
        )
        return err
    conn = get_db()
    conn.execute(
        "INSERT INTO vn_song_overrides (user_id, song_key, mv_url, kar_url, card_json, updated_at) "
        "VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP) "
        "ON CONFLICT(user_id, song_key) DO UPDATE SET "
        "mv_url = excluded.mv_url, kar_url = excluded.kar_url, "
        "card_json = COALESCE(excluded.card_json, vn_song_overrides.card_json), "
        "updated_at = CURRENT_TIMESTAMP",
        (user_id, song_key, mv_url or "", kar_url or "", card_json),
    )
    conn.commit()
    conn.close()
    return None


def store_delete_override(user_id, song_key):
    if USE_SUPABASE:
        _, err = sb_request(
            "DELETE", "vn_song_overrides",
            params={"user_id": "eq.%s" % user_id, "song_key": "eq." + song_key},
        )
        return err
    conn = get_db()
    conn.execute("DELETE FROM vn_song_overrides WHERE user_id = ? AND song_key = ?", (user_id, song_key))
    conn.commit()
    conn.close()
    return None


# ── 계정별 가사 수정본 (vn_lyrics_overrides) ───────────────────────────────
def _lyrics_row_to_dict(row):
    lyrics = row.get("lyrics_json")
    if isinstance(lyrics, str):
        try:
            lyrics = json.loads(lyrics)
        except Exception:
            lyrics = []
    if not isinstance(lyrics, list):
        lyrics = []
    return {"song_key": row.get("song_key"), "lyrics": lyrics,
            "updated_at": row.get("updated_at")}


def store_list_lyrics_overrides(user_id):
    if USE_SUPABASE:
        rows, err = sb_request(
            "GET", "vn_lyrics_overrides",
            params={
                "user_id": "eq.%s" % user_id,
                "select": "song_key,lyrics_json,updated_at",
                "order": "updated_at.desc",
                "limit": "200",
            },
        )
        if err:
            return None, err
        return [_lyrics_row_to_dict(r) for r in (rows or [])], None
    conn = get_db()
    rows = conn.execute(
        "SELECT song_key, lyrics_json, updated_at FROM vn_lyrics_overrides "
        "WHERE user_id = ? ORDER BY updated_at DESC LIMIT 200", (user_id,)
    ).fetchall()
    conn.close()
    return [_lyrics_row_to_dict({"song_key": r[0], "lyrics_json": r[1], "updated_at": r[2]}) for r in rows], None


def store_save_lyrics_override(user_id, song_key, lyrics):
    lyrics_json = json.dumps(lyrics, ensure_ascii=False)
    if USE_SUPABASE:
        _, err = sb_request(
            "POST", "vn_lyrics_overrides",
            params={"on_conflict": "user_id,song_key"},
            payload={"user_id": user_id, "song_key": song_key, "lyrics_json": lyrics},
            prefer="resolution=merge-duplicates,return=minimal",
        )
        return err
    conn = get_db()
    conn.execute(
        "INSERT INTO vn_lyrics_overrides (user_id, song_key, lyrics_json, updated_at) "
        "VALUES (?, ?, ?, CURRENT_TIMESTAMP) "
        "ON CONFLICT(user_id, song_key) DO UPDATE SET "
        "lyrics_json = excluded.lyrics_json, updated_at = CURRENT_TIMESTAMP",
        (user_id, song_key, lyrics_json),
    )
    conn.commit()
    conn.close()
    return None


def store_delete_lyrics_override(user_id, song_key):
    if USE_SUPABASE:
        _, err = sb_request(
            "DELETE", "vn_lyrics_overrides",
            params={"user_id": "eq.%s" % user_id, "song_key": "eq." + song_key},
        )
        return err
    conn = get_db()
    conn.execute("DELETE FROM vn_lyrics_overrides WHERE user_id = ? AND song_key = ?", (user_id, song_key))
    conn.commit()
    conn.close()
    return None


# ── V 채팅 (vn_chat_messages) ─────────────────────────────────────────────
def _chat_row_to_dict(row):
    song = row.get("song_json")
    if isinstance(song, str):
        try:
            song = json.loads(song)
        except Exception:
            song = None
    return {
        "id": row.get("id"),
        "kind": row.get("kind") or "text",
        "nickname": row.get("nickname") or "V팬",
        "text": row.get("body") or "",
        "song": song if isinstance(song, dict) else None,
        "created_at": row.get("created_at"),
    }


def store_list_chat(after_id=0, limit=80):
    if USE_SUPABASE:
        params = {
            "select": "id,kind,nickname,body,song_json,created_at",
            "order": "id.desc",
            "limit": str(limit),
        }
        if after_id:
            params["id"] = "gt.%s" % after_id
        rows, err = sb_request("GET", "vn_chat_messages", params=params)
        if err:
            return None, err
        out = [_chat_row_to_dict(r) for r in (rows or [])]
        out.reverse()  # 오래된 메시지부터 보여 준다
        return out, None
    conn = get_db()
    if after_id:
        rows = conn.execute(
            "SELECT id, kind, nickname, body, song_json, created_at FROM vn_chat_messages "
            "WHERE id > ? ORDER BY id ASC LIMIT ?", (after_id, limit)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT id, kind, nickname, body, song_json, created_at FROM vn_chat_messages "
            "ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        rows = list(reversed(rows))
    conn.close()
    return [
        _chat_row_to_dict({"id": r[0], "kind": r[1], "nickname": r[2], "body": r[3],
                           "song_json": r[4], "created_at": r[5]})
        for r in rows
    ], None


def store_add_chat(user_id, nickname, kind, text, song):
    song_json = json.dumps(song, ensure_ascii=False) if isinstance(song, dict) else None
    if USE_SUPABASE:
        payload = {"user_id": user_id, "nickname": nickname, "kind": kind, "body": text or "",
                   "song_json": song if isinstance(song, dict) else None}
        rows, err = sb_request("POST", "vn_chat_messages", payload=payload,
                               prefer="return=representation")
        if err:
            return None, err
        return (_chat_row_to_dict(rows[0]) if rows else None), None
    conn = get_db()
    cur = conn.execute(
        "INSERT INTO vn_chat_messages (user_id, nickname, kind, body, song_json) VALUES (?, ?, ?, ?, ?)",
        (user_id, nickname, kind, text or "", song_json),
    )
    mid = cur.lastrowid
    conn.commit()
    row = conn.execute(
        "SELECT id, kind, nickname, body, song_json, created_at FROM vn_chat_messages WHERE id = ?", (mid,)
    ).fetchone()
    conn.close()
    return _chat_row_to_dict({"id": row[0], "kind": row[1], "nickname": row[2], "body": row[3],
                              "song_json": row[4], "created_at": row[5]}), None


def _me_nickname(user):
    """토큰 안의 이름 대신 계정의 닉네임/아이디를 쓴다."""
    row, err = store_get_user(user.get("uid"))
    if err or not row:
        return None
    return (row.get("nickname") or "").strip() or (row.get("email") or "").strip() or None


# ══════════════════════════════════════════════════════════════════════════
# 📞 린 선생님 1:1 전화 과외 (2026-12-27)
#   · 알람 스케줄·진도 단계·약점 성조/단어·수업 코멘트를 계정별로 누적 저장
#   · 통화에서 한 턴(User 발화)을 분석해 칭찬·성조 지적·발음 지적·다음 안내를 돌려준다
#   · 저장 위치: Supabase(vn_song_overrides 의 예약 키 TUTOR_ROW_KEY, jsonb) ↔ 로컬 SQLite(vn_tutor_state)
#     ※ Supabase 관리 API 토큰이 만료돼 새 표(vn_tutor_state)를 만들 수 없어,
#       기존 jsonb 카드 칸(card_json)을 '한 줄 = 한 계정의 과외 상태'로 쓴다.
#       화면 쪽 pullOverrides 도 TUTOR_ROW_KEY 를 건너뛰도록 맞춰 두었다.
# ══════════════════════════════════════════════════════════════════════════
import difflib as _tutor_difflib
import unicodedata as _tutor_unicodedata

TUTOR_ROW_KEY = "__linh_tutor__"
TUTOR_TONES = ["ngang", "sac", "huyen", "hoi", "nga", "nang"]
TUTOR_TONE_KO = {
    "ngang": "평성(기호 없음)",
    "sac": "올림조(ˊ)",
    "huyen": "내림조(ˋ)",
    "hoi": "물음조(̉)",
    "nga": "꺾임조(~)",
    "nang": "점조(̣)",
}
TUTOR_TONE_TIP = {
    "ngang": "기호가 없으니 높지도 낮지도 않게 평평하게 이어서 말해요.",
    "sac": "‘á·é·ó’처럼 오른쪽 위 사선(ˊ) — 끝음을 부드럽게 위로 올려요.",
    "huyen": "‘à·è·ò’처럼 왼쪽 위 사선(ˋ) — 낮게 길게 끌어 내려요.",
    "hoi": "‘ả·ẻ·ỏ’처럼 위에 물음표(̉) — 살짝 내렸다가 올려 물어보듯 말해요.",
    "nga": "‘ã·ẽ·õ’처럼 위 물결(~) — 올렸다가 꺾어 내리며 살짝 흔들어요.",
    "nang": "‘ạ·ẹ·ọ’처럼 아래 점(̣) — 짧고 무겁게 툭 끊어요.",
}
_VN_TONE_MARKS = {"\u0301": "sac", "\u0300": "huyen", "\u0309": "hoi", "\u0303": "nga", "\u0323": "nang"}
_TUTOR_PRAISES = {
    "perfect": [
        "정말 완벽해요! 베트남 원어민처럼 자연스러웠어요!",
        "와, 이번 건 완벽해요! 성조까지 딱 맞았어요!",
        "대박이에요! 지금 발음 그대로 라이브에서 써도 돼요!",
    ],
    "good": [
        "정말 잘했어요! 단어는 다 맞혔어요. 성조만 조금 더 살려 볼까요?",
        "좋아요, 거의 다 왔어요! 성조 하나만 잡으면 완벽해요!",
        "잘 들었어요! 이제 성조에 신경 쓰면 원어민 같아질 거예요!",
    ],
    "ok": [
        "좋아요, 절반 넘게 들렸어요! 조금만 더 다듬어 봐요.",
        "괜찮아요, 흐름은 잡았어요! 제가 다시 들려줄게요, 천천히 따라 해요.",
        "아쉽지만 잘하고 있어요! 한 번 더 천천히 말해 볼까요?",
    ],
    "low": [
        "괜찮아요, 처음엔 다 그래요! 제가 정답을 천천히 들려줄게요.",
        "서두르지 않아도 돼요! 제가 한 번 읽어 줄게요, 그대로 따라 해 봐요.",
        "조급해하지 마요! 한 음절씩 천천히 따라 해 봐요.",
    ],
}


def _tutor_vn_tokens(text):
    """베트남어 음절(글자 덩어리)만 뽑는다. 숫자·기호·공백은 버린다."""
    try:
        return re.findall(r"[^\W\d_]+", (text or "").lower(), flags=re.UNICODE)
    except Exception:
        return []


def _tutor_split_tone(syllable):
    """음절 → (성조 기호를 뺀 기본 글자, 성조 코드 6종)."""
    nfd = _tutor_unicodedata.normalize("NFD", (syllable or "").lower())
    tone = "ngang"
    out = []
    for ch in nfd:
        if ch in _VN_TONE_MARKS:
            tone = _VN_TONE_MARKS[ch]
        else:
            out.append(ch)
    base = _tutor_unicodedata.normalize("NFC", "".join(out))
    return base, tone


def _tutor_analyze(expected, said, retry=0):
    """기대 문장과 사용자 발화를 음절 단위로 맞춰 성조·발음·누락을 짚는다."""
    expected = (expected or "").strip()[:300]
    said = (said or "").strip()[:300]
    exp = _tutor_vn_tokens(expected)
    got = _tutor_vn_tokens(said)
    e_pairs = [_tutor_split_tone(t) for t in exp]
    g_pairs = [_tutor_split_tone(t) for t in got]
    tone_errors, pron_errors, missing = [], [], []
    tone_counts = {}
    correct = 0.0
    if exp:
        sm = _tutor_difflib.SequenceMatcher(
            None, [b for b, _ in e_pairs], [b for b, _ in g_pairs], autojunk=False)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "equal":
                for k in range(i2 - i1):
                    eb, et = e_pairs[i1 + k]
                    _, gt = g_pairs[j1 + k]
                    if et == gt:
                        correct += 1.0
                    else:
                        correct += 0.5
                        tone_counts[et] = tone_counts.get(et, 0) + 1
                        tone_errors.append({
                            "syllable": exp[i1 + k], "base": eb,
                            "expected_tone": et, "got_tone": gt,
                            "expected_ko": TUTOR_TONE_KO.get(et, et),
                            "got_ko": TUTOR_TONE_KO.get(gt, gt),
                            "tip": TUTOR_TONE_TIP.get(et, ""),
                        })
            elif tag == "replace":
                n = min(i2 - i1, j2 - j1)
                for k in range(n):
                    eb, et = e_pairs[i1 + k]
                    gb, gt = g_pairs[j1 + k]
                    pron_errors.append({"expected": exp[i1 + k], "got": got[j1 + k], "expected_base": eb, "got_base": gb})
                    if et != gt and eb == gb:
                        correct += 0.5
                        tone_counts[et] = tone_counts.get(et, 0) + 1
                        tone_errors.append({
                            "syllable": exp[i1 + k], "base": eb,
                            "expected_tone": et, "got_tone": gt,
                            "expected_ko": TUTOR_TONE_KO.get(et, et),
                            "got_ko": TUTOR_TONE_KO.get(gt, gt),
                            "tip": TUTOR_TONE_TIP.get(et, ""),
                        })
                    else:
                        correct += 0.25
                for k in range(i1 + n, i2):
                    missing.append(exp[k])
                for k in range(j1 + n, j2):
                    pron_errors.append({"expected": "", "got": got[k], "expected_base": "", "got_base": g_pairs[k][0]})
            elif tag == "delete":
                for k in range(i1, i2):
                    missing.append(exp[k])
            elif tag == "insert":
                for k in range(j1, j2):
                    pron_errors.append({"expected": "", "got": got[k], "expected_base": "", "got_base": g_pairs[k][0]})
    total = len(exp)
    score = int(round(100.0 * correct / total)) if total else 0
    if score > 100:
        score = 100
    passed = bool(total and score >= 70)
    if score >= 90:
        bucket, mood = "perfect", "정말 완벽해요!"
    elif score >= 75:
        bucket, mood = "good", "정말 잘했어요!"
    elif score >= 50:
        bucket, mood = "ok", "조금만 더 다듬어 봐요!"
    else:
        bucket, mood = "low", "괜찮아요, 다시 해 봐요!"
    seed = (len(said) + len(expected) + int(retry or 0) + score) % 3
    if not said:
        praise = "마이크가 잘 안 잡혔나 봐요. 제가 다시 들려줄게요, 키보드로 입력해도 돼요!"
        correction = ""
        tip = "지금 해야 할 말을 화면에서 확인하고, 한 번 더 말해 보세요."
    else:
        praise = _TUTOR_PRAISES[bucket][seed % 3]
        parts = []
        for te in tone_errors[:2]:
            got_t = te["got_tone"]
            got_txt = "" if got_t == "ngang" else "(%s)" % got_t
            parts.append("‘%s’ — %s인데 %s로 들렸어요. %s" % (
                te["syllable"], te["expected_ko"], te["got_ko"], te["tip"]))
        if pron_errors:
            for pe in pron_errors[:2]:
                if pe["expected"]:
                    parts.append("‘%s’ → ‘%s’처럼 들렸어요. ‘%s’를 또박또박 다시 한 번!" % (
                        pe["expected"], pe["got"], pe["expected"]))
                else:
                    parts.append("‘%s’ 소리는 원래 문장에 없어요. 빼고 말해 봐요." % pe["got"])
        if missing:
            parts.append("‘%s’ 소리가 빠졌어요. 끝까지 다 말해 봐요." % ", ".join(missing[:2]))
        correction = " ".join(parts[:3])
        if not correction:
            correction = "성조도 발음도 아주 좋아요. 이 문장 완벽하게 통과예요!"
        tip = ("지금 이 문장을 한 번 더 또박또박 말해 볼까요?" if not passed
               else "다음 문장으로 넘어가 볼게요!")
    return {
        "ok": True,
        "expected": expected, "said": said,
        "score": score, "pass": passed, "matched": int(correct), "total": total,
        "tone_errors": tone_errors[:4], "pron_errors": pron_errors[:4], "missing": missing[:4],
        "tone_counts": tone_counts,
        "mood": mood, "praise": praise, "correction": correction, "tip": tip,
    }


def _tutor_default_state():
    return {
        "step": 0,
        "weak_tones": {t: 0 for t in TUTOR_TONES},
        "weak_words": [],
        "comments": [],
        "sessions": 0,
        "total_turns": 0,
        "passes": 0,
        "last_finished": "",
        "schedule": {"days": [], "time": "21:00", "enabled": False},
        "updated_at": "",
    }


def _tutor_norm_state(raw):
    st = _tutor_default_state()
    if not isinstance(raw, dict):
        return st
    try:
        st["step"] = max(0, min(5000, int(raw.get("step") or 0)))
    except Exception:
        pass
    wt = raw.get("weak_tones")
    if isinstance(wt, dict):
        for t in TUTOR_TONES:
            try:
                st["weak_tones"][t] = max(0, min(100000, int(wt.get(t) or 0)))
            except Exception:
                pass
    ww = raw.get("weak_words")
    if isinstance(ww, list):
        out = []
        for it in ww[:40]:
            if not isinstance(it, dict):
                continue
            vi = str(it.get("vi") or "").strip()[:60]
            if not vi:
                continue
            try:
                cnt = max(1, min(1000, int(it.get("count") or 1)))
            except Exception:
                cnt = 1
            out.append({"vi": vi, "ko": str(it.get("ko") or "")[:80],
                        "tone": str(it.get("tone") or "")[:10], "count": cnt})
        st["weak_words"] = out[:30]
    cm = raw.get("comments")
    if isinstance(cm, list):
        out = []
        for it in cm[:10]:
            if isinstance(it, dict) and it.get("text"):
                out.append({"at": str(it.get("at") or "")[:32], "text": str(it.get("text"))[:240]})
        st["comments"] = out[:8]
    for k in ("sessions", "total_turns", "passes"):
        try:
            st[k] = max(0, min(1000000, int(raw.get(k) or 0)))
        except Exception:
            pass
    st["last_finished"] = str(raw.get("last_finished") or "")[:32]
    sc = raw.get("schedule")
    if isinstance(sc, dict):
        days = []
        if isinstance(sc.get("days"), list):
            for d in sc["days"][:7]:
                try:
                    d = int(d)
                except Exception:
                    continue
                if 0 <= d <= 6 and d not in days:
                    days.append(d)
        t = str(sc.get("time") or "21:00")
        if not re.match(r"^\d{2}:\d{2}$", t):
            t = "21:00"
        hh, mm = t.split(":")
        hh = min(23, max(0, int(hh)))
        mm = min(59, max(0, int(mm)))
        st["schedule"] = {"days": sorted(days), "time": "%02d:%02d" % (hh, mm), "enabled": bool(sc.get("enabled"))}
    st["updated_at"] = str(raw.get("updated_at") or "")[:32]
    return st


def _tutor_merge_state(cur, patch):
    st = _tutor_norm_state(cur)
    if not isinstance(patch, dict):
        return st
    for k in ("step", "sessions", "total_turns", "passes", "last_finished"):
        if k in patch and patch[k] not in (None, ""):
            try:
                st[k] = int(patch[k])
            except Exception:
                pass
    if isinstance(patch.get("weak_tones"), dict):
        for t in TUTOR_TONES:
            if t in patch["weak_tones"]:
                try:
                    st["weak_tones"][t] = int(patch["weak_tones"][t] or 0)
                except Exception:
                    pass
    for k in ("weak_words", "comments", "schedule"):
        if k in patch:
            tmp = dict(st)
            tmp[k] = patch[k]
            st = _tutor_norm_state(tmp)
    st["updated_at"] = iso_now()
    return _tutor_norm_state(st)


def store_get_tutor_state(user_id):
    if USE_SUPABASE:
        rows, err = sb_request(
            "GET", "vn_song_overrides",
            params={"user_id": "eq.%s" % user_id, "song_key": "eq." + TUTOR_ROW_KEY,
                    "select": "card_json,updated_at", "limit": "1"},
        )
        if err:
            return None, err
        if rows:
            card = rows[0].get("card_json")
            if isinstance(card, str):
                try:
                    card = json.loads(card)
                except Exception:
                    card = None
            if isinstance(card, dict):
                return card, None
        return None, None
    conn = get_db()
    row = conn.execute("SELECT state_json FROM vn_tutor_state WHERE user_id = ?", (user_id,)).fetchone()
    conn.close()
    if row and row[0]:
        try:
            return json.loads(row[0]), None
        except Exception:
            return None, None
    return None, None


def store_save_tutor_state(user_id, state):
    if USE_SUPABASE:
        _, err = sb_request(
            "POST", "vn_song_overrides",
            params={"on_conflict": "user_id,song_key"},
            payload={"user_id": user_id, "song_key": TUTOR_ROW_KEY,
                     "mv_url": "", "kar_url": "", "card_json": state},
            prefer="resolution=merge-duplicates,return=minimal",
        )
        return err
    conn = get_db()
    conn.execute(
        "INSERT INTO vn_tutor_state (user_id, state_json, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP) "
        "ON CONFLICT(user_id) DO UPDATE SET state_json = excluded.state_json, updated_at = CURRENT_TIMESTAMP",
        (user_id, json.dumps(state, ensure_ascii=False)),
    )
    conn.commit()
    conn.close()
    return None


def _tutor_apply_finish(cur, body):
    st = _tutor_norm_state(cur)
    st["sessions"] = int(st.get("sessions") or 0) + 1
    try:
        st["total_turns"] = int(st.get("total_turns") or 0) + max(0, min(999, int(body.get("turns") or 0)))
        st["passes"] = int(st.get("passes") or 0) + max(0, min(999, int(body.get("passed") or 0)))
    except Exception:
        pass
    if body.get("step") is not None:
        try:
            st["step"] = max(0, min(5000, int(body.get("step"))))
        except Exception:
            pass
    # 약점 성조 누적
    wt = body.get("weak_tones")
    if isinstance(wt, dict):
        for t in TUTOR_TONES:
            try:
                st["weak_tones"][t] = int(st["weak_tones"].get(t) or 0) + max(0, min(999, int(wt.get(t) or 0)))
            except Exception:
                pass
    # 약점 단어 누적(같은 단어는 횟수 합산)
    ww = body.get("weak_words")
    if isinstance(ww, list):
        by_vi = {x["vi"]: x for x in st.get("weak_words") or []}
        for it in ww[:40]:
            if not isinstance(it, dict):
                continue
            vi = str(it.get("vi") or "").strip()[:60]
            if not vi:
                continue
            cur_it = by_vi.get(vi)
            try:
                add = max(1, min(50, int(it.get("count") or 1)))
            except Exception:
                add = 1
            if cur_it:
                cur_it["count"] = int(cur_it.get("count") or 1) + add
                if it.get("tone"):
                    cur_it["tone"] = str(it.get("tone"))[:10]
            else:
                cur_it = {"vi": vi, "ko": str(it.get("ko") or "")[:80],
                          "tone": str(it.get("tone") or "")[:10], "count": add}
                by_vi[vi] = cur_it
        st["weak_words"] = sorted(by_vi.values(), key=lambda x: -int(x.get("count") or 0))[:30]
    # 이번 수업 코멘트
    comment = str(body.get("comment") or "").strip()[:240]
    if comment:
        st["comments"] = ([{"at": iso_now(), "text": comment}] + list(st.get("comments") or []))[:8]
    st["last_finished"] = iso_now()
    st["updated_at"] = iso_now()
    return _tutor_norm_state(st)


@app.get("/api/tutor_state")
def tutor_state_get():
    """📞 린 선생님 1:1 전화 과외 — 이 계정의 진도·약점·알람 스케줄을 돌려준다."""
    user = current_user()
    state = None
    if user:
        state, err = store_get_tutor_state(user.get("uid"))
        if err:
            return jsonify(ok=False, error="과외 기록을 불러오지 못했어요. 잠시 뒤 다시 시도해 주세요."), 502
    return jsonify(ok=True, logged_in=bool(user), persisted=bool(user),
                   state=_tutor_norm_state(state), tones=TUTOR_TONES,
                   tone_ko=TUTOR_TONE_KO, tone_tip=TUTOR_TONE_TIP)


@app.post("/api/tutor_state")
def tutor_state_save():
    """알람 스케줄·진도 등 과외 상태를 저장한다(로그인 계정이면 서버에 누적)."""
    body = request.get_json(silent=True) or {}
    user = current_user()
    cur = _tutor_default_state()
    if user:
        cur0, err = store_get_tutor_state(user.get("uid"))
        if err:
            return jsonify(ok=False, error="과외 기록을 확인하지 못했어요."), 502
        if cur0:
            cur = cur0
    patch = body.get("state") if isinstance(body.get("state"), dict) else body
    merged = _tutor_merge_state(cur, patch)
    if user:
        err = store_save_tutor_state(user.get("uid"), merged)
        if err:
            return jsonify(ok=False, error="과외 기록을 저장하지 못했어요."), 502
    return jsonify(ok=True, logged_in=bool(user), persisted=bool(user), state=merged)


@app.post("/api/tutor_turn")
def tutor_turn():
    """통화 중 한 턴: 수완 님 발화를 기대 문장과 비교해 칭찬·성조/발음 지적을 돌려준다."""
    body = request.get_json(silent=True) or {}
    expected = str(body.get("expected") or "").strip()
    said = str(body.get("said") or "").strip()
    try:
        retry = int(body.get("retry") or 0)
    except Exception:
        retry = 0
    if not expected:
        return jsonify(ok=False, error="지금 해야 할 문장이 없어요."), 400
    return jsonify(_tutor_analyze(expected, said, retry))


@app.post("/api/tutor_finish")
def tutor_finish():
    """통화 종료: 이번 수업의 약점·코멘트·다음 단계를 계정에 누적 저장한다."""
    body = request.get_json(silent=True) or {}
    user = current_user()
    cur = _tutor_default_state()
    if user:
        cur0, err = store_get_tutor_state(user.get("uid"))
        if err:
            return jsonify(ok=False, error="과외 기록을 확인하지 못했어요."), 502
        if cur0:
            cur = cur0
    merged = _tutor_apply_finish(cur, body)
    if user:
        err = store_save_tutor_state(user.get("uid"), merged)
        if err:
            return jsonify(ok=False, error="과외 기록을 저장하지 못했어요."), 502
    return jsonify(ok=True, logged_in=bool(user), persisted=bool(user), state=merged)


# ══════════════════════════════════════════════════════════════════════════
# 📢 공지사항 (2026-12-28) — 관리자만 작성·수정·삭제, 누구나 읽는다
#   · 저장 위치: Supabase(vn_song_overrides 의 예약 키 NOTICE_ROW_KEY, user_id=NOTICE_OWNER_UID)
#                ↔ 로컬 SQLite(vn_song_overrides, user_id=NOTICE_OWNER_UID)
#   · card_json = {"notices": [ {id,title,body,date,ts,pinned,author}, ... ]}
#   · 관리자: 계정 id 가 VN_ADMIN_UIDS(기본 9 = 수완 님 '미래' 계정) 이거나
#            닉네임·아이디·이메일이 VN_ADMIN_IDENTS / VN_ADMIN_NICKS 에 있는 계정
# ══════════════════════════════════════════════════════════════════════════
NOTICE_ROW_KEY = "__vn_notices__"
# Supabase 는 vn_song_overrides.user_id 가 vn_users 를 참조(FK)하므로, 수완 님 계정
# (Supabase id 9 · 닉네임 '미래')의 행에 예약 키로 공지 목록을 보관한다. 로컬 SQLite 엔 FK 가 없어도 그대로 동작.
NOTICE_OWNER_UID = int(os.environ.get("VN_NOTICE_OWNER_UID") or 9)
VN_ADMIN_NICKS = {"미래", "케이", "김수완"}
VN_ADMIN_IDENTS = {"badyst83@gmail.com", "badyst", "미래"}


def _vn_admin_uids():
    raw = os.environ.get("VN_ADMIN_UIDS") or "9"
    out = set()
    for x in str(raw).split(","):
        x = x.strip()
        if x.isdigit():
            out.add(int(x))
    return out


def _vn_is_admin(user_row=None, token_user=None):
    uids = _vn_admin_uids()
    env_ids = {x.strip().lower() for x in (os.environ.get("VN_ADMIN_IDENTS") or "").split(",") if x.strip()}
    allow = {x.lower() for x in VN_ADMIN_IDENTS} | env_ids
    nicks = VN_ADMIN_NICKS | {x.strip() for x in (os.environ.get("VN_ADMIN_NICKS") or "").split(",") if x.strip()}
    for src in (user_row or {}, token_user or {}):
        try:
            uid = int(src.get("id") if src.get("id") is not None else src.get("uid"))
            if uid in uids:
                return True
        except Exception:
            pass
        nk = str(src.get("nickname") or "").strip()
        em = str(src.get("email") or "").strip().lower()
        if nk and (nk in nicks or nk.lower() in allow):
            return True
        if em and em in allow:
            return True
    return False


def _notice_norm(n):
    n = n if isinstance(n, dict) else {}
    try:
        ts = int(float(n.get("ts") or 0))
    except Exception:
        ts = 0
    return {
        "id": str(n.get("id") or ("n-%d" % int(time.time() * 1000)))[:60],
        "title": str(n.get("title") or "").strip()[:120],
        "body": str(n.get("body") or "").strip()[:8000],
        "date": str(n.get("date") or "")[:20],
        "ts": ts,
        "pinned": bool(n.get("pinned")),
        "author": str(n.get("author") or "운영자")[:30],
    }


def _notice_sort(items):
    return sorted(items, key=lambda x: (0 if x.get("pinned") else 1, -(x.get("ts") or 0)))


def store_get_notices():
    if USE_SUPABASE:
        rows, err = sb_request(
            "GET", "vn_song_overrides",
            params={"user_id": "eq.%s" % NOTICE_OWNER_UID, "song_key": "eq." + NOTICE_ROW_KEY,
                    "select": "card_json,updated_at", "limit": "1"},
        )
        if err:
            return None, err
        if rows:
            card = rows[0].get("card_json")
            if isinstance(card, str):
                try:
                    card = json.loads(card)
                except Exception:
                    card = None
            if isinstance(card, dict) and isinstance(card.get("notices"), list):
                return [_notice_norm(x) for x in card.get("notices")], None
        return [], None
    conn = get_db()
    row = conn.execute(
        "SELECT card_json FROM vn_song_overrides WHERE user_id = ? AND song_key = ?",
        (NOTICE_OWNER_UID, NOTICE_ROW_KEY),
    ).fetchone()
    conn.close()
    if row and row[0]:
        try:
            card = json.loads(row[0])
            if isinstance(card, dict) and isinstance(card.get("notices"), list):
                return [_notice_norm(x) for x in card.get("notices")], None
        except Exception:
            pass
    return [], None


def store_save_notices(items):
    card = {"notices": _notice_sort([_notice_norm(x) for x in (items or [])])}
    if USE_SUPABASE:
        _, err = sb_request(
            "POST", "vn_song_overrides",
            params={"on_conflict": "user_id,song_key"},
            payload={"user_id": NOTICE_OWNER_UID, "song_key": NOTICE_ROW_KEY,
                     "mv_url": "", "kar_url": "", "card_json": card},
            prefer="resolution=merge-duplicates,return=minimal",
        )
        return err
    conn = get_db()
    conn.execute(
        "INSERT INTO vn_song_overrides (user_id, song_key, mv_url, kar_url, card_json, updated_at) "
        "VALUES (?, ?, '', '', ?, CURRENT_TIMESTAMP) "
        "ON CONFLICT(user_id, song_key) DO UPDATE SET card_json = excluded.card_json, updated_at = CURRENT_TIMESTAMP",
        (NOTICE_OWNER_UID, NOTICE_ROW_KEY, json.dumps(card, ensure_ascii=False)),
    )
    conn.commit()
    conn.close()
    return None


@app.get("/api/notices")
def notices_get():
    """공지사항 목록 — 누구나 읽고, can_edit 은 관리자만 true."""
    user = current_user()
    can_edit = False
    if user:
        row, _err = store_get_user(user.get("uid"))
        can_edit = _vn_is_admin(row, user)
    items, err = store_get_notices()
    if err:
        return jsonify(ok=False, error="공지사항을 불러오지 못했어요."), 502
    return jsonify(ok=True, notices=_notice_sort(items or []), can_edit=can_edit)


@app.post("/api/notices/save")
def notices_save():
    """관리자만: notice 하나를 추가/수정하거나 notices 전체를 저장한다."""
    user = current_user()
    if not user:
        return jsonify(ok=False, login_required=True, error="관리자만 공지를 작성할 수 있어요."), 401
    row, _err = store_get_user(user.get("uid"))
    if not _vn_is_admin(row, user):
        return jsonify(ok=False, forbidden=True, error="관리자만 공지를 작성·수정할 수 있어요."), 403
    body = request.get_json(silent=True) or {}
    items, err = store_get_notices()
    if err:
        return jsonify(ok=False, error="공지사항을 확인하지 못했어요."), 502
    items = list(items or [])
    one = body.get("notice")
    if isinstance(one, dict):
        n = _notice_norm(one)
        if not n["title"] or not n["body"]:
            return jsonify(ok=False, error="제목과 본문을 입력해 주세요."), 400
        if not n["ts"]:
            n["ts"] = int(time.time() * 1000)
        found = False
        for i, x in enumerate(items):
            if str(x.get("id")) == n["id"]:
                items[i] = n
                found = True
                break
        if not found:
            items.append(n)
    elif isinstance(body.get("notices"), list):
        items = [_notice_norm(x) for x in body.get("notices")
                 if isinstance(x, dict) and str(x.get("title") or "").strip()]
    else:
        return jsonify(ok=False, error="저장할 공지가 없어요."), 400
    err = store_save_notices(items)
    if err:
        return jsonify(ok=False, error="공지사항을 저장하지 못했어요. 잠시 뒤 다시 시도해 주세요."), 502
    return jsonify(ok=True, notices=_notice_sort(items), can_edit=True)


@app.get("/api/overrides")
def overrides_get():
    user = current_user()
    if not user:
        return jsonify(ok=False, error="로그인이 필요해요.", login_required=True), 401
    items, err = store_list_overrides(user["uid"])
    if err:
        return jsonify(ok=False, error="저장된 영상 주소를 불러오지 못했어요."), 502
    return jsonify(ok=True, overrides=items)


@app.post("/api/overrides/save")
def overrides_save():
    body = request.get_json(silent=True) or {}
    song_key = (body.get("song_key") or "").strip()[:80]
    if not song_key:
        return jsonify(ok=False, error="곡을 찾지 못했어요."), 400
    mv_url = (body.get("mv_url") or "").strip()[:500]
    kar_url = (body.get("kar_url") or "").strip()[:500]
    card = body.get("card") if isinstance(body.get("card"), dict) else None
    user = current_user()
    if not user:
        # 비로그인: 이 기기(localStorage)에만 저장되고 있다는 것을 알려 준다.
        return jsonify(ok=True, saved=False, login_required=True,
                       notice="이 기기에 저장했어요. 로그인하면 계정에도 남아 다른 기기에서도 그대로 나와요.")
    err = store_save_override(user["uid"], song_key, mv_url, kar_url, card)
    if err:
        return jsonify(ok=False, error="영상 주소를 저장하지 못했어요. 잠시 뒤 다시 시도해 주세요."), 502
    return jsonify(ok=True, saved=True, song_key=song_key)


@app.post("/api/overrides/reset")
def overrides_reset():
    body = request.get_json(silent=True) or {}
    song_key = (body.get("song_key") or "").strip()[:80]
    if not song_key:
        return jsonify(ok=False, error="곡을 찾지 못했어요."), 400
    user = current_user()
    if not user:
        return jsonify(ok=True, saved=False, login_required=True)
    err = store_delete_override(user["uid"], song_key)
    if err:
        return jsonify(ok=False, error="기본 주소로 되돌리지 못했어요."), 502
    return jsonify(ok=True, saved=True)


@app.get("/api/lyrics_overrides")
def lyrics_overrides_get():
    """로그인한 계정이 인기차트·곡 트레이닝에서 고쳐 둔 가사를 모두 내려준다."""
    user = current_user()
    if not user:
        return jsonify(ok=False, error="로그인이 필요해요.", login_required=True), 401
    items, err = store_list_lyrics_overrides(user["uid"])
    if err:
        return jsonify(ok=False, error="저장된 가사를 불러오지 못했어요."), 502
    return jsonify(ok=True, overrides=items)


@app.post("/api/lyrics_overrides/save")
def lyrics_overrides_save():
    body = request.get_json(silent=True) or {}
    song_key = (body.get("song_key") or "").strip()[:80]
    lyrics = body.get("lyrics") if isinstance(body.get("lyrics"), list) else []
    if not song_key:
        return jsonify(ok=False, error="곡을 찾지 못했어요."), 400
    pairs = []
    for p in lyrics[:150]:
        if not isinstance(p, (list, tuple)) or len(p) < 2:
            continue
        pairs.append([str(p[0] or "")[:400], str(p[1] or "")[:400]])
    if not pairs:
        return jsonify(ok=False, error="저장할 가사가 비어 있어요."), 400
    user = current_user()
    if not user:
        return jsonify(ok=True, saved=False, login_required=True,
                       notice="이 기기에 저장했어요. 로그인하면 계정에도 남아 다른 기기에서도 그대로 나와요.")
    err = store_save_lyrics_override(user["uid"], song_key, pairs)
    if err:
        return jsonify(ok=False, error="가사를 저장하지 못했어요. 잠시 뒤 다시 시도해 주세요."), 502
    return jsonify(ok=True, saved=True, song_key=song_key)


@app.post("/api/lyrics_overrides/reset")
def lyrics_overrides_reset():
    body = request.get_json(silent=True) or {}
    song_key = (body.get("song_key") or "").strip()[:80]
    if not song_key:
        return jsonify(ok=False, error="곡을 찾지 못했어요."), 400
    user = current_user()
    if not user:
        return jsonify(ok=True, saved=False, login_required=True)
    err = store_delete_lyrics_override(user["uid"], song_key)
    if err:
        return jsonify(ok=False, error="기본 가사로 되돌리지 못했어요."), 502
    return jsonify(ok=True, saved=True)


@app.post("/api/songs/save")
def songs_save():
    """인기차트·V 채팅에서 고른 곡을 내 트레이닝 목록에 저장한다."""
    body = request.get_json(silent=True) or {}
    title = (body.get("title") or "").strip()[:120]
    artist = (body.get("artist") or "").strip()[:120]
    title_ko = (body.get("title_ko") or "").strip()[:160]
    lyrics = body.get("lyrics") if isinstance(body.get("lyrics"), list) else []
    idioms = body.get("idioms") if isinstance(body.get("idioms"), list) else []
    if not title:
        return jsonify(ok=False, error="곡 제목이 없어요."), 400
    user = current_user()
    if not user:
        return jsonify(ok=True, saved=False, login_required=True,
                       notice="이 기기에 저장했어요. 로그인하면 계정에도 남아 다른 기기에서도 그대로 나와요.")
    songs, err = store_list_songs(user["uid"], limit=100)
    if not err:
        for s in songs or []:
            if ((s.get("title") or "").strip().lower() == title.lower()
                    and (s.get("artist") or "").strip().lower() == artist.lower()):
                return jsonify(ok=True, saved=True, id=s.get("id"), duplicate=True)
    sid, err = store_add_song(
        user["uid"], body.get("url") or "", title, title_ko, artist,
        lyrics[:120], idioms[:60],
    )
    if err:
        return jsonify(ok=False, error="곡을 저장하지 못했어요. 잠시 뒤 다시 시도해 주세요."), 502
    return jsonify(ok=True, saved=True, id=sid)


@app.get("/api/chat/list")
def chat_list():
    # 회원 전용: 토큰이 없거나 무효면 채팅 내용을 내려주지 않는다.
    user = current_user()
    if not user:
        return jsonify(ok=False, error="로그인해야 V 채팅을 볼 수 있어요.",
                       login_required=True), 401
    try:
        after_id = int(request.args.get("after_id") or 0)
    except Exception:
        after_id = 0
    try:
        limit = max(1, min(120, int(request.args.get("limit") or 80)))
    except Exception:
        limit = 80
    msgs, err = store_list_chat(after_id, limit)
    if err:
        return jsonify(ok=False, error="채팅을 불러오지 못했어요."), 502
    return jsonify(ok=True, messages=msgs, server_time=int(time.time()))


@app.post("/api/chat/send")
def chat_send():
    user = current_user()
    if not user:
        return jsonify(ok=False, error="로그인해야 V 채팅에 글을 남길 수 있어요.",
                       login_required=True), 401
    nickname = _me_nickname(user) or "V팬"
    body = request.get_json(silent=True) or {}
    kind = "song" if (body.get("kind") == "song") else "text"
    text = (body.get("text") or "").strip()[:600]
    song = body.get("song") if isinstance(body.get("song"), dict) else None
    if kind == "song":
        if not song or not (song.get("title") or "").strip():
            return jsonify(ok=False, error="공유할 곡 정보가 없어요."), 400
        # 메시지 하나가 너무 커지지 않게 가사는 60줄까지만 담는다.
        if isinstance(song.get("lyrics"), list):
            song["lyrics"] = song["lyrics"][:60]
        if isinstance(song.get("idioms"), list):
            song["idioms"] = song["idioms"][:30]
        text = text or (song.get("title") or "")[:120]
    elif not text:
        return jsonify(ok=False, error="메시지를 입력해 주세요."), 400
    msg, err = store_add_chat(user["uid"], nickname, kind, text, song)
    if err:
        return jsonify(ok=False, error="메시지를 보내지 못했어요. 잠시 뒤 다시 시도해 주세요."), 502
    return jsonify(ok=True, message=msg)


def translate_batch_vi_to_ko(lines):
    if not lines:
        return []
    joined = "\n".join(line.replace("\n", " ").strip() for line in lines)
    try:
        r = requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": "vi", "tl": "ko", "dt": "t", "q": joined},
            headers=UA,
            timeout=5,
        )
        if r.status_code == 200:
            data = r.json()
            translated_text = "".join(seg[0] for seg in data[0] if seg and seg[0])
            out = [x.strip() for x in translated_text.split("\n")]
            if len(out) == len(lines):
                return out
    except Exception:
        pass
    # Fallback line-by-line for short lists
    out = []
    for ln in lines[:25]:
        try:
            r = requests.get(
                "https://translate.googleapis.com/translate_a/single",
                params={"client": "gtx", "sl": "vi", "tl": "ko", "dt": "t", "q": ln},
                headers=UA,
                timeout=3,
            )
            data = r.json()
            out.append("".join(seg[0] for seg in data[0] if seg and seg[0]).strip())
        except Exception:
            out.append("")
    while len(out) < len(lines):
        out.append("")
    return out


def extract_idioms(lines):
    stop = {
        "và", "là", "của", "có", "không", "trong", "cho", "một", "những", "các",
        "đã", "sẽ", "đang", "này", "đó", "khi", "thì", "mà", "như", "với", "vì",
        "để", "từ", "đến", "về", "lại", "ra", "vào", "lên", "xuống", "đi",
        "ta", "mình", "anh", "em", "người", "nơi", "gì", "sao", "nào", "ai"
    }
    words_all = []
    bigrams = Counter()
    unigrams = Counter()
    for ln in lines:
        toks = re.findall(r"[A-Za-zÀ-ỹà-ỹđĐ]+", ln)
        lows = [t.lower() for t in toks]
        words_all.extend(lows)
        for i in range(len(lows) - 1):
            a, b = lows[i], lows[i + 1]
            if len(a) >= 2 and len(b) >= 2 and not (a in stop and b in stop):
                bigrams[f"{toks[i]} {toks[i+1]}".lower()] += 1
        for t in lows:
            if len(t) >= 3 and t not in stop:
                unigrams[t] += 1

    picked = []
    seen = set()
    for phrase, cnt in bigrams.most_common(12):
        if cnt >= 2 and phrase not in seen:
            picked.append((phrase, cnt))
            seen.add(phrase)
    for word, cnt in unigrams.most_common(15):
        if cnt >= 2 and word not in seen and len(picked) < 12:
            picked.append((word, cnt))
            seen.add(word)
    if not picked:
        for word, cnt in unigrams.most_common(8):
            picked.append((word, cnt))

    if not picked:
        return []
    ko_list = translate_batch_vi_to_ko([p[0] for p in picked])
    return [[picked[i][0], ko_list[i] or "", picked[i][1]] for i in range(len(picked))]


def parse_yt_title(raw_title, author_name):
    t = re.sub(r"\[[^\]]*\]|\([^)]*(Official|MV|Lyric|Lyrics|Video|Audio|HD|4K)[^)]*\)", "", raw_title, flags=re.I).strip()
    t = re.sub(r"\s*\|\s*Official.*$", "", t, flags=re.I).strip()
    artist = (author_name or "").replace(" - Topic", "").strip()
    title = t
    if " - " in t:
        parts = [x.strip() for x in t.split(" - ", 1)]
        if len(parts[0]) <= 30 and len(parts[1]) >= 2:
            artist, title = parts[0], parts[1]
    return title or raw_title, artist or "V-POP Artist"


def fetch_yt_captions(yt_url):
    try:
        r = requests.get(yt_url, headers=UA, timeout=5)
        if r.status_code != 200:
            return []
        m = re.search(r'"captionTracks":(\[.*?\])', r.text)
        if not m:
            return []
        tracks = json.loads(m.group(1))
        chosen = None
        for lang in ("vi", "en"):
            for tr in tracks:
                if tr.get("languageCode", "").startswith(lang):
                    chosen = tr
                    break
            if chosen:
                break
        if not chosen and tracks:
            chosen = tracks[0]
        if not chosen or not chosen.get("baseUrl"):
            return []
        xml_r = requests.get(chosen["baseUrl"], headers=UA, timeout=4)
        texts = re.findall(r"<text[^>]*>(.*?)</text>", xml_r.text, flags=re.S)
        lines = []
        for tx in texts:
            clean = html.unescape(re.sub(r"<[^>]+>", " ", tx)).strip()
            clean = re.sub(r"\s+", " ", clean)
            if clean and clean not in ("[Music]", "[Âm nhạc]"):
                if not lines or lines[-1] != clean:
                    lines.append(clean)
        return lines[:45]
    except Exception:
        return []


def fetch_lrclib_lyrics(title, artist):
    q = f"{title} {artist}".strip()
    for query in (q, title):
        if not query:
            continue
        try:
            r = requests.get(
                "https://lrclib.net/api/search",
                params={"q": query},
                headers={"User-Agent": "VNLiveStudio/1.0"},
                timeout=4,
            )
            if r.status_code == 200:
                items = r.json() or []
                # Prefer non-remix items with plainLyrics
                items.sort(key=lambda x: (
                    0 if not any(w in (x.get("trackName") or "").lower() for w in ("remix", "vinahouse", "lofi", "cover")) else 1,
                    -(len(x.get("plainLyrics") or ""))
                ))
                for it in items:
                    pl = (it.get("plainLyrics") or "").strip()
                    if len(pl) >= 40:
                        lines = [ln.strip() for ln in pl.splitlines() if ln.strip()]
                        if len(lines) >= 4:
                            return lines[:45]
        except Exception:
            pass
    return []


def fetch_lyrics_ovh(title, artist):
    if not title or not artist:
        return []
    try:
        u = f"https://api.lyrics.ovh/v1/{urllib.parse.quote(artist)}/{urllib.parse.quote(title)}"
        r = requests.get(u, headers=UA, timeout=3)
        if r.status_code == 200:
            lyr = (r.json().get("lyrics") or "").strip()
            lines = [ln.strip() for ln in lyr.splitlines() if ln.strip()]
            if len(lines) >= 4:
                return lines[:45]
    except Exception:
        pass
    return []


def search_lyrics_web(title, artist):
    lines = fetch_lrclib_lyrics(title, artist)
    if lines:
        return lines
    lines = fetch_lyrics_ovh(title, artist)
    if lines:
        return lines
    q = f"{title} {artist} lời bài hát"
    try:
        r = requests.get(
            "https://html.duckduckgo.com/html/",
            params={"q": q},
            headers=UA,
            timeout=4,
        )
        links = re.findall(r'uddg=(https?[^"&]+)', r.text)
        for enc in links[:4]:
            url = urllib.parse.unquote(enc)
            if any(d in url for d in ("lyricsvn.com", "mp3indie.com", "loibaihat", "nhaccuatui", "zingmp3", "hopamchuan", "download.vn")):
                try:
                    pr = requests.get(url, headers=UA, timeout=3)
                    if pr.status_code == 200:
                        # Extract paragraph-like lines with Vietnamese diacritics
                        text = re.sub(r"<br\s*/?>", "\n", pr.text, flags=re.I)
                        text = re.sub(r"</p>|</div>|</li>", "\n", text, flags=re.I)
                        text = html.unescape(re.sub(r"<[^>]+>", " ", text))
                        cand = []
                        for ln in text.splitlines():
                            ln = re.sub(r"\s+", " ", ln).strip()
                            if 12 <= len(ln) <= 110 and re.search(r"[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]", ln, re.I):
                                if not any(bad in ln.lower() for bad in ("lời bài hát", "đăng nhập", "bình luận", "hợp âm", "copyright", "cookie", "xem thêm")):
                                    cand.append(ln)
                        if len(cand) >= 6:
                            return cand[:40]
                except Exception:
                    continue
    except Exception:
        pass
    return []


# ── AI 프리토킹 (린 선생님) · 시나리오 엔진 v2 ──────────────────────────────
AIV_SCENARIOS = {
    "coffee": {
        "rel": "카페 직원 ↔ 손님", "sit": "호치민 카페에서 음료 주문하기", "my": "손님", "ai": "카페 직원",
        "open": ("Dạ em chào anh! Anh muốn uống gì hôm nay ạ?", "네 안녕하세요! 오늘 어떤 음료를 드릴까요?"),
        "turns": [
            ("Dạ, anh muốn uống cà phê sữa đá hay cà phê đen ạ?", "연유 아이스커피로 하시겠어요, 블랙커피로 하시겠어요?"),
            ("Dạ vâng. Anh muốn ít đá hay nhiều đá ạ?", "네. 얼음은 적게 드릴까요, 많이 드릴까요?"),
            ("Dạ của anh năm mươi nghìn đồng ạ. Anh trả tiền mặt hay quét mã ạ?", "총 5만 동이에요. 현금으로 하시겠어요, QR 결제로 하시겠어요?"),
            ("Cảm ơn anh nhiều! Mời anh ngồi đợi một chút ạ.", "감사합니다! 잠시 앉아서 기다려 주세요."),
        ],
        "hints": [
            ("Cho tôi một ly cà phê sữa đá nhé.", "연유 아이스커피 한 잔 주세요."),
            ("Cho tôi ít đá thôi ạ.", "얼음은 조금만 주세요."),
            ("Tôi trả bằng tiền mặt.", "현금으로 계산할게요."),
        ],
    },
    "taxi": {
        "rel": "그랩 기사 ↔ 승객", "sit": "그랩으로 시내 목적지까지 가기", "my": "승객", "ai": "그랩 기사",
        "open": ("Chào anh! Anh đi đâu ạ? Anh đặt xe trên ứng dụng rồi phải không ạ?", "안녕하세요! 어디로 가시나요? 앱으로 차를 부르셨죠?"),
        "turns": [
            ("Dạ vâng, điểm đến của anh ở Quận 1 đúng không ạ?", "네, 목적지는 1군이 맞으세요?"),
            ("Đường đang hơi đông, anh có muốn đi đường khác cho nhanh không ạ?", "길이 좀 막히는데, 더 빠른 길로 돌아갈까요?"),
            ("Dạ tới rồi ạ. Tổng cộng là tám mươi nghìn đồng ạ.", "다 왔습니다. 총 8만 동이에요."),
            ("Dạ cảm ơn anh! Chúc anh một ngày tốt lành ạ.", "감사합니다! 좋은 하루 보내세요."),
        ],
        "hints": [
            ("Cho tôi đến phố đi bộ Nguyễn Huệ nhé.", "응우옌후에 보행자 거리로 가 주세요."),
            ("Đi đường nào nhanh hơn cũng được ạ.", "더 빠른 길로 가 주세요."),
            ("Anh cho tôi xuống ở đây là được ạ.", "여기서 내려주시면 돼요."),
        ],
    },
    "food": {
        "rel": "식당 직원 ↔ 손님", "sit": "베트남 식당에서 음식 주문하기", "my": "손님", "ai": "식당 직원",
        "open": ("Dạ em chào anh! Anh dùng gì ạ? Hôm nay quán có phở bò và bún chả ạ.", "안녕하세요! 무엇을 드시겠어요? 오늘 소고기 쌀국수와 분짜가 있어요."),
        "turns": [
            ("Dạ anh muốn một tô lớn hay tô nhỏ ạ?", "큰 그릇으로 드릴까요, 작은 그릇으로 드릴까요?"),
            ("Anh có ăn được rau thơm và ớt không ạ?", "향채와 고추는 드실 수 있으세요?"),
            ("Dạ đồ uống thì anh dùng trà đá hay nước cam ạ?", "음료는 얼음차로 하시겠어요, 오렌지주스로 하시겠어요?"),
            ("Dạ món của anh ra ngay ạ. Chúc anh ăn ngon miệng!", "음식 바로 나갑니다. 맛있게 드세요!"),
        ],
        "hints": [
            ("Cho tôi một tô phở bò, tô lớn nhé.", "소고기 쌀국수 큰 그릇으로 주세요."),
            ("Tôi không ăn được cay ạ.", "저는 매운 걸 못 먹어요."),
            ("Cho tôi một ly trà đá ạ.", "얼음차 한 잔 주세요."),
        ],
    },
    "tiktok": {
        "rel": "베트남 시청자 ↔ 라이브 진행자", "sit": "틱톡 라이브에서 시청자와 소통하기", "my": "라이브 진행자", "ai": "베트남 시청자",
        "open": ("Chào mọi người! Em đang live đây ạ. Anh gửi lời chào đến khán giả Việt Nam nhé?", "여러분 안녕하세요! 라이브 중이에요. 베트남 시청자에게 인사 한마디 해주세요?"),
        "turns": [
            ("Khán giả đang hỏi anh học tiếng Việt bao lâu rồi ạ?", "시청자들이 베트남어 배운 지 얼마나 됐는지 물어봐요."),
            ("Mọi người muốn nghe anh hát một câu tiếng Việt đó ạ!", "다들 베트남어로 한 소절 들려달래요!"),
            ("Anh có muốn hẹn gặp khán giả ở Việt Nam không ạ?", "베트남에서 시청자들을 만날 계획 있으세요?"),
            ("Cảm ơn anh đã lên sóng cùng em! Hẹn gặp lại mọi người ạ.", "함께해 주셔서 감사합니다! 다음에 또 만나요."),
        ],
        "hints": [
            ("Xin chào các bạn Việt Nam! Tôi rất vui được gặp các bạn.", "베트남 여러분 안녕하세요! 만나서 반가워요."),
            ("Tôi đang học tiếng Việt mỗi ngày ạ.", "저는 매일 베트남어를 공부하고 있어요."),
            ("Cảm ơn các bạn đã xem live nhé!", "라이브 봐주셔서 감사해요!"),
        ],
    },
    "hotel": {
        "rel": "호텔 프런트 ↔ 투숙객", "sit": "호텔 체크인하고 조식 문의하기", "my": "투숙객", "ai": "호텔 프런트",
        "open": ("Dạ em chào anh! Anh cho em xem giấy tờ và mã đặt phòng ạ.", "안녕하세요! 신분증과 예약 번호를 보여주세요."),
        "turns": [
            ("Dạ phòng của anh ở tầng bảy, nhìn ra biển ạ.", "객실은 7층이고 바다가 보여요."),
            ("Bữa sáng từ sáu giờ đến chín giờ ạ. Anh muốn ăn lúc mấy giờ ạ?", "조식은 6시부터 9시까지예요. 몇 시에 드시겠어요?"),
            ("Anh có cần thêm khăn tắm hay nước suối không ạ?", "수건이나 생수 더 필요하세요?"),
            ("Dạ nếu cần gì anh cứ gọi lễ tân ạ. Chúc anh nghỉ ngơi vui vẻ!", "필요한 게 있으면 프런트로 연락 주세요. 편히 쉬세요!"),
        ],
        "hints": [
            ("Tôi đã đặt phòng rồi ạ.", "예약해 두었어요."),
            ("Bữa sáng ở đâu ạ?", "조식은 어디서 먹나요?"),
            ("Cho tôi thêm một chai nước ạ.", "물 한 병 더 주세요."),
        ],
    },
    "shop": {
        "rel": "가게 점원 ↔ 손님", "sit": "시장에서 옷과 기념품 사기", "my": "손님", "ai": "가게 점원",
        "open": ("Dạ em chào anh! Anh xem áo dài hay đồ lưu niệm ạ?", "안녕하세요! 아오자이 보세요, 기념품 보세요?"),
        "turns": [
            ("Cái này là hàng thủ công, một trăm hai mươi nghìn đồng ạ.", "이건 수공예품이고 12만 동이에요."),
            ("Anh muốn màu khác không ạ? Em có màu xanh và màu hồng ạ.", "다른 색 원하세요? 파란색과 분홍색이 있어요."),
            ("Nếu anh lấy hai cái em giảm cho anh hai mươi nghìn ạ.", "두 개 사시면 2만 동 깎아 드릴게요."),
            ("Dạ em gói lại cho anh nhé. Cảm ơn anh nhiều ạ!", "포장해 드릴게요. 감사합니다!"),
        ],
        "hints": [
            ("Cái này bao nhiêu tiền ạ?", "이거 얼마예요?"),
            ("Đắt quá, giảm giá cho tôi nhé.", "너무 비싸요, 좀 깎아 주세요."),
            ("Tôi lấy cái này ạ.", "이거로 할게요."),
        ],
    },
}

AIV_DEFAULT = {
    "rel": "베트남어 선생님 ↔ 학습자", "sit": "자유 대화", "my": "학습자", "ai": "베트남어 선생님",
    "open": ("Chào anh! Chúng ta bắt đầu nhé. Anh thử nói một câu tiếng Việt xem ạ?", "안녕하세요! 시작해 볼까요. 베트남어로 한 문장 말해 볼래요?"),
    "turns": [
        ("Hay quá! Anh nói lại câu đó chậm hơn một chút nhé.", "좋아요! 그 문장을 조금 천천히 다시 말해볼래요?"),
        ("Dạ em hiểu rồi. Anh muốn hỏi em điều gì nữa ạ?", "이해했어요. 저에게 더 물어보고 싶은 게 있나요?"),
        ("Anh nói tiếng Việt ngày càng tốt đó ạ!", "베트남어가 점점 좋아지고 있어요!"),
        ("Cảm ơn anh! Mình luyện thêm một câu nữa nhé.", "감사합니다! 한 문장만 더 연습해 봐요."),
    ],
    "hints": [
        ("Xin chào, tôi là người Hàn Quốc.", "안녕하세요, 저는 한국 사람이에요."),
        ("Anh nói chậm hơn một chút được không ạ?", "조금 천천히 말해 줄 수 있나요?"),
        ("Tôi muốn học tiếng Việt mỗi ngày.", "저는 매일 베트남어를 배우고 싶어요."),
    ],
}

AIV_VI_MARK = re.compile(r"[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]", re.I)


@app.post("/api/ai_chat")
def ai_chat():
    """AI 프리토킹: 시나리오별 첫 인사·대사·추천 답변 + 사용자 문장 교정 피드백."""
    body = request.get_json(silent=True) or {}
    sc_id = (body.get("scenario") or "").strip()
    sc = AIV_SCENARIOS.get(sc_id) or AIV_DEFAULT
    relation = (body.get("relation") or sc["rel"]).strip()
    situation = (body.get("situation") or sc["sit"]).strip()
    my_role = (body.get("my_role") or sc["my"]).strip()
    ai_role = (body.get("ai_role") or sc["ai"]).strip()
    user_text = (body.get("user_text") or "").strip()
    try:
        turn_idx = int(body.get("turn_idx") or 0)
    except (TypeError, ValueError):
        turn_idx = 0
    turns = sc["turns"]
    hints = [list(h) for h in sc["hints"]]

    # 0) 따라말하기 발음 피드백 — 목표 문장(target)과 인식된 말(heard)을 비교해 린 선생님 코멘트
    if (body.get("kind") or "").strip() == "pron":
        import unicodedata

        def _pw(s):
            s = re.sub(r"[.,!?…~\"'“”‘’]", " ", (s or "").lower())
            return [w for w in s.split() if w]

        def _bare(w):
            w = unicodedata.normalize("NFD", w)
            w = "".join(ch for ch in w if not unicodedata.combining(ch))
            return w.replace("đ", "d")

        tgt = _pw(body.get("target") or "")
        hrd = _pw(body.get("heard") or user_text or "")
        hrd_b = [_bare(w) for w in hrd]
        ok_w, near_w, miss_w = [], [], []
        for w in tgt:
            if w in hrd:
                ok_w.append(w)
            elif _bare(w) in hrd_b:
                near_w.append(w)
            else:
                miss_w.append(w)
        pct = int(round((len(ok_w) + len(near_w)) * 100 / len(tgt))) if tgt else 0
        focus_w = (miss_w + near_w)[:3]
        focus = focus_w[0] if focus_w else ""
        if pct >= 100 and not focus_w:
            fb_txt = "정말 완벽해요! 발음도 성조도 원어민 같아요. 이 문장은 이제 자신 있게 말해도 되겠는데요?"
            tip = "다음 문장에도 도전해 볼까요?"
        elif pct >= 80:
            if near_w and not miss_w:
                fb_txt = f"정말 잘했어요! 단어는 다 맞혔는데 '{near_w[0]}'처럼 성조가 있는 단어는 성조를 또박또박 살려 볼까요?"
                tip = "성조가 빠진 단어: " + ", ".join(near_w[:3])
            else:
                fb_txt = f"정말 잘했어요! '{focus}' 발음만 한 번 더 같이 해 볼까요?"
                tip = "조금 아쉬운 단어: " + ", ".join(focus_w)
        elif pct >= 60:
            fb_txt = f"아쉬워요, 거의 다 왔어요! '{focus}' 부분만 성조를 살짝 더 신경 써서 한 번 더 따라해 봐요!"
            tip = "다시 들을 단어: " + ", ".join(focus_w)
        elif pct >= 30:
            fb_txt = f"좋아요, 조금씩 들려요! '{focus}' 부분을 한 번 더 천천히 따라해 봐요!"
            tip = "다시 들을 단어: " + ", ".join(focus_w)
        else:
            fb_txt = "괜찮아요, 처음엔 다 그래요! 제가 정답 문장을 천천히 다시 들려줄게요. 한 번 더 따라해 봐요!"
            tip = "정답 문장을 린 선생님 목소리로 들려줄게요."
        return jsonify(ok=True, engine="linh_pron", pron=True, feedback=fb_txt, tip=tip,
                       score=pct, missing=miss_w[:4], tone=near_w[:4],
                       target=(body.get("target") or "").strip(),
                       heard=(body.get("heard") or user_text or "").strip())

    def ko_to_vi(txt):
        try:
            r = requests.get(
                "https://translate.googleapis.com/translate_a/single",
                params={"client": "gtx", "sl": "ko", "tl": "vi", "dt": "t", "q": txt},
                headers=UA,
                timeout=4,
            )
            if r.status_code == 200:
                return "".join(seg[0] for seg in (r.json()[0] or []) if seg and seg[0])
        except Exception:
            pass
        return ""

    def vi_to_ko(txt):
        try:
            return translate_batch_vi_to_ko([txt])[0] if txt else ""
        except Exception:
            return ""

    def out(**kw):
        base = dict(ok=True, engine="aiv2", scenario=sc_id or "default",
                    relation=relation, situation=situation,
                    my_role=my_role, ai_role=ai_role,
                    feedback="", better_vi="", better_ko="", hints=hints,
                    reply_vi="", reply_ko="")
        base.update(kw)
        return jsonify(base)

    # 1) 대화 시작 → 시나리오 첫 인사
    if user_text == "__START__":
        vi, ko = sc["open"]
        return out(reply_vi=vi, reply_ko=ko)

    # 2) 도움 요청
    is_dont_know = any(k in user_text.lower() for k in ("모르겠", "힌트", "모름", "도와줘", "hint", "help")) or user_text.strip() in ("?", "??")
    if is_dont_know:
        h = hints[turn_idx % len(hints)]
        return out(feedback="괜찮아! 아래 추천 문장을 눌러 소리를 먼저 듣고 그대로 따라 말해 봐.",
                   better_vi=h[0], better_ko=h[1])

    nxt = turns[turn_idx % len(turns)]
    h = hints[turn_idx % len(hints)]

    # 3) 한국어로 답한 경우 → 베트남어 표현 제안
    if re.search(r"[가-힣]", user_text):
        converted = ko_to_vi(user_text)
        return out(
            feedback="한국어로 말한 내용을 베트남어로 바꾸면 이렇게 말할 수 있어! 성조 살려서 따라 읽어 봐.",
            better_vi=converted or h[0],
            better_ko=user_text,
            reply_vi=nxt[0], reply_ko=nxt[1],
        )

    # 4) 베트남어로 답한 경우 → 뜻 확인 + 표현 다듬기
    back_ko = vi_to_ko(user_text)
    label = (" (" + back_ko + ")") if back_ko else ""
    if not AIV_VI_MARK.search(user_text):
        return out(
            feedback="성조 기호 없이 입력했어. 같은 글자도 성조에 따라 뜻이 달라지니 기호까지 넣어 보자!" + label,
            better_vi=h[0], better_ko=h[1],
            reply_vi=nxt[0], reply_ko=nxt[1],
        )
    polite = re.search(r"(ạ|nhé|nhá|ơi|dạ)\b", user_text, re.I) is not None
    if polite:
        return out(
            feedback="자연스러운 베트남어야! 공손한 말투까지 좋았어." + label,
            better_vi="", better_ko="",
            reply_vi=nxt[0], reply_ko=nxt[1],
        )
    return out(
        feedback="뜻은 잘 통했어! 끝에 'ạ' 나 'nhé' 를 붙이면 원어민처럼 더 자연스러워져." + label,
        better_vi="", better_ko="",
        reply_vi=nxt[0], reply_ko=nxt[1],
    )


# ── 회원가입 / 로그인 ──────────────────────────────────────────────────────
def _auth_response(user_row, created=False, **extra):
    user = {
        "id": user_row.get("id"),
        "email": user_row.get("email"),
        "nickname": user_row.get("nickname") or "",
    }
    return jsonify(ok=True, token=make_token(user), user=user, created=created,
                   storage="supabase" if USE_SUPABASE else "local", **extra)


@app.post("/api/auth/register")
def auth_register():
    body = request.get_json(silent=True) or {}
    ident = norm_identifier(body.get("email") or body.get("username") or body.get("id"))
    password = (body.get("password") or "").strip()
    nickname = (body.get("nickname") or "").strip()[:24]
    if not ident or not password:
        return jsonify(ok=False, error="아이디(또는 이메일)와 비밀번호를 입력해 주세요."), 400
    if not IDENT_RE.match(ident):
        return jsonify(ok=False, error="아이디는 영문·숫자·. _ - 2자 이상이어야 해요. (이메일도 돼요)"), 400
    if len(password) < 4:
        return jsonify(ok=False, error="비밀번호는 4자 이상으로 정해 주세요."), 400

    existing, err = store_find_user(ident)
    if err:
        return jsonify(ok=False, error="가입 정보를 확인하지 못했어요. 잠시 뒤 다시 시도해 주세요."), 502
    if existing:
        return jsonify(ok=False, error="이미 가입된 아이디예요. 로그인해 주세요."), 409

    recovery_code = make_recovery_code()
    row, err = store_create_user(ident, nickname, hash_password(password), hash_recovery(recovery_code))
    if err:
        if "duplicate" in err or "23505" in err or "409" in err:
            return jsonify(ok=False, error="이미 가입된 아이디예요. 로그인해 주세요."), 409
        return jsonify(ok=False, error="가입을 처리하지 못했어요. 잠시 뒤 다시 시도해 주세요."), 502
    # 복구 코드는 이 응답에서만 보인다(서버에는 해시만 남는다)
    return _auth_response(row, created=True, recovery_code=recovery_code)

@app.post("/api/auth/login")
def auth_login():
    body = request.get_json(silent=True) or {}
    ident = norm_identifier(body.get("email") or body.get("username") or body.get("id"))
    password = (body.get("password") or "").strip()
    if not ident or not password:
        return jsonify(ok=False, error="아이디(또는 이메일)와 비밀번호를 입력해 주세요."), 400
    row, err = store_find_user(ident)
    if err:
        return jsonify(ok=False, error="로그인 정보를 확인하지 못했어요. 잠시 뒤 다시 시도해 주세요."), 502
    if not row or not verify_password(password, row.get("password_hash")):
        return jsonify(ok=False, error="아이디 또는 비밀번호가 맞지 않아요."), 401
    return _auth_response(row)


@app.get("/api/auth/me")
def auth_me():
    user = current_user()
    if not user:
        return jsonify(ok=False, error="로그인이 필요해요.", login_required=True), 401
    row, err = store_get_user(user["uid"])
    if err:
        return jsonify(ok=False, error="계정 정보를 확인하지 못했어요."), 502
    if not row:
        return jsonify(ok=False, error="계정을 찾을 수 없어요. 다시 로그인해 주세요.", login_required=True), 401
    songs, err = store_list_songs(user["uid"])
    return jsonify(
        ok=True,
        user={"id": row.get("id"), "email": row.get("email"), "nickname": row.get("nickname") or ""},
        songs=([] if err else songs),
    )


# ── 비밀번호 찾기(재설정) ──────────────────────────────────────────────
# 두 가지 길을 둔다.
#  1) 복구 코드: 가입할 때(또는 로그인 뒤) 발급받은 코드 + 새 비밀번호 → 바로 변경
#  2) 메일 링크: 계정이 이메일일 때 /api/auth/reset/request 를 부르면 30분짜리
#     토큰을 만들어 메일로 보낸다. 메일 서비스 환경변수(RESEND_API_KEY 또는
#     SMTP_HOST...)가 없으면 발송하지 않고 mail_configured=false 로 알린다.
def _body_ident(body):
    """요청 본문에서 아이디·이메일을 꺼낸다(어느 이름으로 와도 받는다)."""
    body = body or {}
    for key in ("email", "username", "identifier", "id"):
        val = body.get(key)
        if isinstance(val, str) and val.strip():
            return norm_identifier(val)
    return ""


def _reset_result(user_row, extra=None):
    data = {"ok": True, "user": {"id": user_row.get("id"), "email": user_row.get("email"),
                                    "nickname": user_row.get("nickname") or ""}}
    if extra:
        data.update(extra)
    data["token"] = make_token(data["user"])
    return jsonify(**data)


@app.post("/api/auth/reset/request")
def auth_reset_request():
    """비밀번호 재설정 링크를 메일로 보낸다."""
    body = request.get_json(silent=True) or {}
    ident = _body_ident(body)
    if not ident:
        return jsonify(ok=False, error="아이디(또는 이메일)를 입력해 주세요."), 400
    if "@" not in ident:
        return jsonify(ok=False, mail_configured=mail_ready(),
                       error="이 아이디는 이메일 형식이 아니라서 메일을 보낼 수 없어요. 복구 코드로 재설정해 주세요."), 400

    row, err = store_find_user(ident)
    if err:
        return jsonify(ok=False, error="계정을 확인하지 못했어요. 잠시 뒤 다시 시도해 주세요."), 502
    if not mail_ready():
        # 계정이 있는디 없는지는 알리지 않는다(계정 탐색 방지)
        return jsonify(ok=False, mail_configured=False, sent=False,
                       error="메일 발송이 아직 설정되지 않았어요. 복구 코드로 재설정해 주세요."), 503
    if not row:
        return jsonify(ok=True, sent=True, mail_configured=True,
                       message="그 계정이 있으면 메일을 보냈을 거야. 메일함(스팸함 포함)을 확인해 줘!"), 200

    token = secrets.token_urlsafe(32)
    expires = iso_in(RESET_TOKEN_TTL)
    saved, serr = store_add_reset_token(row.get("id"), hash_reset_token(token), expires)
    if not saved:
        return jsonify(ok=False, error="재설정 링크를 만들지 못했어요. 잠시 뒤 다시 시도해 주세요."), 502

    link = app_base_url() + "?reset=" + urllib.parse.quote(token, safe="")
    nick = (row.get("nickname") or "").strip()
    subject = "[베트남 가수 만들기] 비밀번호 재설정 링크"
    text_body = (
        (nick + " 님,\n\n" if nick else "\n")
        + "비밀번호를 다시 정할 수 있는 링크야. 30분 동안만 쓸 수 있어.\n\n"
        + link + "\n\n"
        + "본인이 요청한 게 아니라면 이 메일은 그냥 지우면 돼. 지금 비밀번호는 그대로야.\n"
    )
    html_body = (
        '<div style="font:15px/1.65 -apple-system,BlinkMacSystemFont,sans-serif;color:#241f27;">'
        + ("<p><b>" + html.escape(nick) + "</b> 님,</p>" if nick else "<p>")
        + "<p>비밀번호를 다시 정할 수 있는 링크야. <b>30분 동안만</b> 쓸 수 있어.</p>"
        + '<p style="margin:22px 0;"><a href="' + html.escape(link, quote=True) + '" '
        + 'style="background:#e2607c;color:#fff;padding:12px 20px;border-radius:12px;text-decoration:none;font-weight:700;">'
        + "새 비밀번호 정하기</a></p>"
        + '<p style="color:#6b6470;font-size:13px;">본인이 요청한 게 아니라면 그냥 지우면 돼. 지금 비밀번호는 그대로야.</p>'
        + "</div>"
    )
    sent, how = send_mail(ident, subject, text_body, html_body)
    if not sent:
        return jsonify(ok=False, sent=False, mail_configured=True,
                       error="메일을 보내지 못했어요. 잠시 뒤 다시 시도하거나 복구 코드로 재설정해 주세요."), 502
    return jsonify(ok=True, sent=True, mail_configured=True, via=how,
                   message="재설정 링크를 " + ident + " 로 보냈어. 메일함(스팸함도) 확인해 줘! 30분 안에 눌러 줘."), 200


@app.post("/api/auth/reset/confirm")
def auth_reset_confirm():
    """메일 링크로 받은 토큰 + 새 비밀번호."""
    body = request.get_json(silent=True) or {}
    token = (body.get("token") or "").strip()
    password = (body.get("password") or "").strip()
    if not token or not password:
        return jsonify(ok=False, error="새 비밀번호를 입력해 주세요."), 400
    if len(password) < 4:
        return jsonify(ok=False, error="비밀번호는 4자 이상으로 정해 주세요."), 400
    row, err = store_find_reset_token(hash_reset_token(token))
    if err:
        return jsonify(ok=False, error="링크를 확인하지 못했어요. 잠시 뒤 다시 시도해 주세요."), 502
    if not row:
        return jsonify(ok=False, error="링크가 만료됐거나 이미 썼어요. 다시 요청해 줘!"), 400
    user_row, uerr = store_get_user(row.get("user_id"))
    if uerr or not user_row:
        return jsonify(ok=False, error="계정을 찾을 수 없어요."), 404
    ok, serr = store_set_password(user_row.get("id"), hash_password(password))
    if not ok:
        return jsonify(ok=False, error="비밀번호를 바꾸지 못했어요. 잠시 뒤 다시 시도해 주세요."), 502
    store_use_reset_token(row.get("id"), user_row.get("id"))
    return _reset_result(user_row, {"changed": True})


@app.post("/api/auth/reset/code")
def auth_reset_code():
    """복구 코드 + 새 비밀번호로 바로 변경. 성공하면 복구 코드도 새로 바꿔 준다."""
    body = request.get_json(silent=True) or {}
    ident = _body_ident(body)
    code = body.get("recovery_code") or ""
    password = (body.get("password") or "").strip()
    if not ident or not norm_recovery(code) or not password:
        return jsonify(ok=False, error="아이디·복구 코드·새 비밀번호를 모두 입력해 줘!"), 400
    if len(password) < 4:
        return jsonify(ok=False, error="비밀번호는 4자 이상으로 정해 주세요."), 400
    row, err = store_find_user(ident)
    if err:
        return jsonify(ok=False, error="계정을 확인하지 못했어요. 잠시 뒤 다시 시도해 주세요."), 502
    stored = (row or {}).get("recovery_hash") or ""
    if not row or not stored or not hmac.compare_digest(stored, hash_recovery(code)):
        return jsonify(ok=False, error="아이디나 복구 코드가 맞지 않아요."), 401
    new_code = make_recovery_code()
    ok, serr = store_set_password(row.get("id"), hash_password(password), hash_recovery(new_code))
    if not ok:
        return jsonify(ok=False, error="비밀번호를 바꾸지 못했어요. 잠시 뒤 다시 시도해 주세요."), 502
    return _reset_result(row, {"changed": True, "recovery_code": new_code})


@app.post("/api/auth/recovery/new")
def auth_recovery_new():
    """로그인한 상태에서 복구 코드를 새로 발급(기존 코드는 무효)."""
    user = current_user()
    if not user:
        return jsonify(ok=False, error="로그인이 필요해요.", login_required=True), 401
    row, err = store_get_user(user["uid"])
    if err or not row:
        return jsonify(ok=False, error="계정을 찾을 수 없어요. 다시 로그인해 주세요."), 401
    code = make_recovery_code()
    ok, serr = store_set_recovery(row.get("id"), hash_recovery(code))
    if not ok:
        return jsonify(ok=False, error="복구 코드를 만들지 못했어요. 잠시 뒤 다시 시도해 주세요."), 502
    return jsonify(ok=True, recovery_code=code)


@app.post("/api/auth/change_password")
def auth_change_password():
    """로그인한 상태에서 지금 비밀번호를 알고 바꾸는 길."""
    user = current_user()
    if not user:
        return jsonify(ok=False, error="로그인이 필요해요.", login_required=True), 401
    body = request.get_json(silent=True) or {}
    current = (body.get("current_password") or "").strip()
    password = (body.get("new_password") or "").strip()
    if not current or not password:
        return jsonify(ok=False, error="지금 비밀번호와 새 비밀번호를 입력해 줘!"), 400
    if len(password) < 4:
        return jsonify(ok=False, error="새 비밀번호는 4자 이상으로 정해 주세요."), 400
    row, err = store_find_user((user.get("email") or ""))
    if err:
        return jsonify(ok=False, error="계정을 확인하지 못했어요. 잠시 뒤 다시 시도해 주세요."), 502
    if not row or row.get("id") != user.get("uid") or not verify_password(current, row.get("password_hash")):
        return jsonify(ok=False, error="지금 비밀번호가 맞지 않아요."), 401
    ok, serr = store_set_password(row.get("id"), hash_password(password))
    if not ok:
        return jsonify(ok=False, error="비밀번호를 바꾸지 못했어요. 잠시 뒤 다시 시도해 주세요."), 502
    return jsonify(ok=True, changed=True, message="비밀번호를 바꿨어!")


@app.post("/api/update_lyrics")
def update_lyrics():
    body = request.get_json(silent=True) or {}
    sid = body.get("id")
    raw = (body.get("custom_lyrics") or "").strip()
    if not raw:
        return jsonify(ok=False, error="가사를 입력해 주세요."), 400
    vi_lines = [ln.strip() for ln in raw.splitlines() if ln.strip()][:45]
    ko_lines = translate_batch_vi_to_ko(vi_lines)
    lyrics = [[vi_lines[i], ko_lines[i]] for i in range(len(vi_lines))]
    idioms = extract_idioms(vi_lines)
    user = current_user()
    if isinstance(sid, int) and sid > 0:
        if not user:
            return jsonify(ok=True, lyrics=lyrics, idioms=idioms, saved=False,
                           login_required=True,
                           notice="로그인하면 이 가사가 내 계정에 저장돼요.")
        if not store_own_song(user["uid"], sid):
            return jsonify(ok=False, error="내 계정의 저장곡이 아니에요."), 403
        err = store_update_lyrics(user["uid"], sid, lyrics, idioms)
        if err:
            return jsonify(ok=False, error="가사를 저장하지 못했어요. 잠시 뒤 다시 시도해 주세요."), 502
    return jsonify(ok=True, lyrics=lyrics, idioms=idioms, saved=bool(user))


@app.post("/api/delete")
def delete_song():
    body = request.get_json(silent=True) or {}
    sid = body.get("id")
    if not isinstance(sid, int) or sid <= 0:
        return jsonify(ok=True)
    if not USE_SUPABASE and not current_user():
        # 피클 미니앱 안(로컬 SQLite)에서는 예전처럼 로그인 없이 지울 수 있게 둔다.
        conn = get_db()
        conn.execute("DELETE FROM songs WHERE id = ?", (sid,))
        conn.commit()
        conn.close()
        return jsonify(ok=True)
    user = current_user()
    if not user:
        return jsonify(ok=False, error="로그인이 필요해요.", login_required=True), 401
    if not store_own_song(user["uid"], sid):
        return jsonify(ok=False, error="내 계정의 저장곡이 아니에요."), 403
    err = store_delete_song(user["uid"], sid)
    if err:
        return jsonify(ok=False, error="삭제하지 못했어요. 잠시 뒤 다시 시도해 주세요."), 502
    return jsonify(ok=True)


@app.get("/api/yt_resolve")
def yt_resolve():
    q = (request.args.get("q") or "").strip()
    if not q:
        return jsonify(ok=False)
    try:
        r = requests.get(
            "https://www.youtube.com/results",
            params={"search_query": q},
            headers={**UA, "Accept-Language": "en-US,en;q=0.9"},
            cookies={"CONSENT": "YES+cb.20210328-17-p0.en+FX+667"},
            timeout=5,
        )
        m = re.search(r'"videoId":"([a-zA-Z0-9_-]{11})"', r.text)
        if m:
            return jsonify(ok=True, videoId=m.group(1), url=f"https://www.youtube.com/watch?v={m.group(1)}")
    except Exception:
        pass
    try:
        br = requests.get(
            "https://www.bing.com/videos/search",
            params={"q": f"site:youtube.com {q}"},
            headers=UA,
            timeout=5,
        )
        m2 = re.search(r'youtube\.com/watch\?v=([a-zA-Z0-9_-]{11})', urllib.parse.unquote(br.text))
        if m2:
            return jsonify(ok=True, videoId=m2.group(1), url=f"https://www.youtube.com/watch?v={m2.group(1)}")
    except Exception:
        pass
    return jsonify(ok=False)


@app.get("/api/load")
def load():
    user = current_user()
    if user:
        songs, err = store_list_songs(user["uid"])
        if err:
            return jsonify(ok=False, error="저장곡을 불러오지 못했어요."), 502
        return jsonify(ok=True, songs=songs, user={
            "id": user["uid"], "email": user.get("email"), "nickname": user.get("nickname") or "",
        })
    if USE_SUPABASE:
        # 공개 주소로 남의 곡이 새어 나가지 않도록 비로그인에는 빈 목록만 준다.
        return jsonify(ok=True, songs=[], login_required=True)
    conn = get_db()
    rows = conn.execute(
        "SELECT id, url, title, artist, lyrics_json, idioms_json FROM songs ORDER BY id DESC LIMIT 20"
    ).fetchall()
    conn.close()
    songs = []
    for r in rows:
        songs.append({
            "id": r[0],
            "url": r[1],
            "title": r[2],
            "artist": r[3],
            "lyrics": json.loads(r[4] or "[]"),
            "idioms": json.loads(r[5] or "[]"),
        })
    return jsonify(ok=True, songs=songs)


@app.get("/api/title_ko")
def get_title_ko():
    q = (request.args.get("q") or "").strip()[:120]
    if not q:
        return jsonify(ok=False, ko="")
    ko = translate_batch_vi_to_ko([q])[0]
    return jsonify(ok=True, ko=ko)


def _edge_down_until(conn):
    """신경망 음성 서버가 잠시 막혔을 때 그 사실을 기억해 두고, 곧바로 구글 음성으로 간다."""
    try:
        row = conn.execute("SELECT mp3 FROM tts_cache WHERE k = ?", ("_edge_down",)).fetchone()
        if row and row[0]:
            return float(row[0].decode() or 0)
    except Exception:
        pass
    return 0.0


def _edge_mark_down(conn, seconds=120):
    """신경망 음성이 연달아 실패하면 잠시(2분) 건너뛰고 구글 음성으로 빠르게 응답한다."""
    try:
        row = conn.execute("SELECT mp3 FROM tts_cache WHERE k = ?", ("_edge_fail",)).fetchone()
        n = int(row[0].decode() or 0) + 1 if row and row[0] else 1
        conn.execute("INSERT OR REPLACE INTO tts_cache (k, mp3) VALUES (?, ?)",
                     ("_edge_fail", str(n).encode()))
        if n >= 3:
            conn.execute("INSERT OR REPLACE INTO tts_cache (k, mp3) VALUES (?, ?)",
                         ("_edge_down", str(time.time() + seconds).encode()))
        conn.commit()
    except Exception:
        pass


def _edge_clear_down(conn):
    try:
        conn.execute("DELETE FROM tts_cache WHERE k IN ('_edge_down', '_edge_fail')")
        conn.commit()
    except Exception:
        pass


@app.get("/api/tts")
def tts():
    """🎀 린 선생님 목소리(18세 장난기 어린 여성 톡톡 튀는 톤) — 앱의 모든 음성이 이 한 곳을 거친다.

    1순위: 마이크로소프트 엣지 신경망 음성 — vi HoaiMy +28Hz/+12%, ko SunHi +28Hz/+12%
    2순위: 같은 신경망의 다국어 여성 음성(Ava / Emma Multilingual) — 첫 음성이 잠시 실패할 때
    3순위: 구글 번역 음성 — 베트남어·영어만(여성). 한국어 구글 음성은 남성(실측 118Hz)이라 절대 쓰지 않는다.
    성공한 음성은 tts_cache 에 남겨 다음 요청은 곧바로 재생된다.
    """
    q = (request.args.get("q") or "").strip()[:180]
    lang = (request.args.get("lang") or "vi").strip()
    if lang not in ("vi", "ko", "en"):
        lang = "vi"
    if not q:
        return Response(b"", status=400)
    voice = (request.args.get("v") or "").strip() or None
    if voice not in _FEMALE_VOICES:   # 남성 음성 이름을 넣어도 여성 음성만 쓴다
        voice = None
    cfg = LINH_VOICES.get(lang) or LINH_VOICES["vi"]
    key = f"{_TTS_TAG}:{lang}:{voice or ''}:{q}"
    conn = get_db()
    try:
        row = conn.execute("SELECT mp3 FROM tts_cache WHERE k = ?", (key,)).fetchone()
        if row and row[0]:
            return Response(row[0], mimetype="audio/mpeg",
                            headers={"Cache-Control": "public, max-age=2592000", "X-VN-Voice": "cache"})
    except Exception:
        pass
    # 1) 린 선생님 신경망 음성 (요청 한도 10초 안에 끝나도록 전체 시간을 묶어 둔다)
    t_start = time.time()
    mp3 = None
    used = ""
    down_until = _edge_down_until(conn)
    if time.time() >= down_until:
        try:
            mp3 = edge_tts_mp3(q, lang, voice=voice, timeout=4.0)
            if mp3:
                used = voice or cfg["voice"]
        except Exception:
            mp3 = None
        if not mp3:
            # 빨리 끊긴 경우(연결 오류)만 곧바로 한 번 더 시도한다.
            # 오래 기다려 시간 초과된 경우에는 다음 음성으로 바로 넘어간다(긴 침묵 방지).
            if (time.time() - t_start) < 1.2:
                try:
                    time.sleep(0.2)
                    mp3 = edge_tts_mp3(q, lang, voice=voice, timeout=2.0)
                    if mp3:
                        used = voice or cfg["voice"]
                except Exception:
                    mp3 = None
            if not mp3:
                # 2) 신경망 다국어 여성 음성으로 한 번 더 (같은 엣지 TTS, 다른 여성 목소리)
                for alt in LINH_ALT_VOICES.get(lang, []):
                    left = 8.5 - (time.time() - t_start)
                    if left < 1.0:
                        break
                    try:
                        mp3 = edge_tts_mp3(q, lang, voice=alt["voice"], pitch=alt["pitch"], rate=alt["rate"],
                                           timeout=min(3.0, left))
                        if mp3:
                            used = alt["voice"]
                            break
                    except Exception:
                        mp3 = None
            if mp3:
                _edge_clear_down(conn)
            else:
                _edge_mark_down(conn)
    if mp3:
        try:
            conn.execute("INSERT OR REPLACE INTO tts_cache (k, mp3) VALUES (?, ?)", (key, mp3))
            conn.commit()
        except Exception:
            pass
        conn.close()
        return Response(mp3, mimetype="audio/mpeg",
                        headers={"Cache-Control": "public, max-age=2592000", "X-VN-Voice": used or "neural"})
    # 3) 구글 음성 — 베트남어·영어는 여성이라 쓴다. 한국어는 남성 음성(실측 118Hz)이라 쓰지 않는다!
    if lang == "ko":
        conn.close()
        return Response(b"", status=502)
    gkey = f"g:{lang}:{q}"
    try:
        row = conn.execute("SELECT mp3 FROM tts_cache WHERE k = ?", (gkey,)).fetchone()
        if row and row[0]:
            conn.close()
            return Response(row[0], mimetype="audio/mpeg", headers={"X-VN-Voice": "google-cache"})
    except Exception:
        pass
    try:
        r = requests.get(
            "https://translate.google.com/translate_tts",
            params={"ie": "UTF-8", "client": "tw-ob", "tl": lang, "q": q},
            headers=UA,
            timeout=4,
        )
        if r.status_code == 200 and len(r.content) > 200:
            try:
                conn.execute("INSERT OR REPLACE INTO tts_cache (k, mp3) VALUES (?, ?)", (gkey, r.content))
                conn.commit()
            except Exception:
                pass
            conn.close()
            return Response(r.content, mimetype="audio/mpeg", headers={"X-VN-Voice": "google"})
    except Exception:
        pass
    conn.close()
    return Response(b"", status=502)


@app.get("/api/tts_diag")
def tts_diag():
    """음성 진단: 신경망 음성 서버까지 닿는지, 막히면 무슨 이유인지."""
    t0 = time.time()
    q = (request.args.get("q") or "Xin chào")[:160]
    lang = (request.args.get("lang") or "vi")
    cfg = LINH_VOICES.get(lang) or LINH_VOICES["vi"]
    try:
        mp3 = edge_tts_mp3(q, lang, timeout=6.0)
        return jsonify(ok=True, ms=int((time.time() - t0) * 1000), bytes=len(mp3),
                       voice=cfg["voice"], pitch=cfg["pitch"], rate=cfg["rate"], q=q)
    except Exception as e:
        return jsonify(ok=False, ms=int((time.time() - t0) * 1000),
                       error=type(e).__name__, detail=str(e)[:300])


@app.get("/api/tts_voice")
def tts_voice():
    """앱이 '지금 어떤 린 선생님 목소리로 읽는지' 확인할 수 있는 안내용."""
    return jsonify(ok=True, tag=_TTS_TAG, voices=LINH_VOICES, alt=LINH_ALT_VOICES,
                   google_allowed={"vi": True, "en": True, "ko": False})


@app.post("/api/analyze")
def analyze():
    body = request.get_json(silent=True) or {}
    query = (body.get("query") or "").strip()
    custom_lyrics = (body.get("custom_lyrics") or "").strip()
    if not query and not custom_lyrics:
        return jsonify(ok=False, error="유튜브 링크나 곡명을 입력해 주세요."), 400

    title = query
    artist = "V-POP"
    yt_url = query if ("youtube.com" in query or "youtu.be" in query) else ""

    if yt_url:
        try:
            oe = requests.get(
                "https://www.youtube.com/oembed",
                params={"url": yt_url, "format": "json"},
                headers=UA,
                timeout=4,
            )
            if oe.status_code == 200:
                j = oe.json()
                title, artist = parse_yt_title(j.get("title", query), j.get("author_name", ""))
        except Exception:
            pass
    elif " - " in query:
        parts = [x.strip() for x in query.split(" - ", 1)]
        title, artist = parts[0], parts[1]

    vi_lines = []
    if custom_lyrics:
        vi_lines = [ln.strip() for ln in custom_lyrics.splitlines() if ln.strip()][:45]
    else:
        if yt_url:
            vi_lines = fetch_yt_captions(yt_url)
        if not vi_lines:
            vi_lines = search_lyrics_web(title, artist)

    ko_lines = translate_batch_vi_to_ko(vi_lines) if vi_lines else []
    lyrics = [[vi_lines[i], ko_lines[i]] for i in range(len(vi_lines))]
    idioms = extract_idioms(vi_lines) if vi_lines else []
    title_ko = translate_batch_vi_to_ko([title])[0] if title else ""

    user = current_user()
    song_id = None
    if user:
        song_id, err = store_add_song(user["uid"], yt_url, title, title_ko, artist, lyrics, idioms)
        if err:
            app.logger.warning("song save failed: %s", err)
    elif not USE_SUPABASE:
        # 피클 미니앱 안(로컬 SQLite)에서는 예전처럼 저장해 둔다.
        song_id, err = store_add_song(None, yt_url, title, title_ko, artist, lyrics, idioms)

    resp = {
        "ok": True,
        "song": {
            "id": song_id,
            "url": yt_url,
            "title": title,
            "title_ko": title_ko,
            "artist": artist,
            "lyrics": lyrics,
            "idioms": idioms,
            "saved": bool(song_id and isinstance(song_id, int) and song_id > 0),
        },
        "saved": bool(song_id and isinstance(song_id, int) and song_id > 0),
    }
    if not user:
        resp["login_required"] = True
        resp["notice"] = "로그인하면 분석한 곡이 내 계정에 영구 저장돼요!"
    return jsonify(resp)


# ══════════════════════════════════════════════════════════════════════════
#  KLBA 회원 계정 · 💬 팬채팅 백엔드 (Supabase: klba_users / klba_chat_messages)
#  · vn-studio 의 기존 /api/* 라우트와 표는 절대 건드리지 않는다(이름 앞에 klba_).
#  · Supabase 환경변수(SUPABASE_URL·SUPABASE_SERVICE_ROLE_KEY)가 있으면 Supabase,
#    없으면(피클 미니앱 안 로컬 실행) SQLite 로 동작한다.
#  · 카카오 1초 로그인은 KAKAO_CLIENT_ID 가 환경변수에 있을 때만 열린다(없으면 503).
#  · 이 파일은 vn_server_build.py 가 server/api/index.py 뒤에 그대로 붙인다.
# ══════════════════════════════════════════════════════════════════════════
import base64 as _klba_b64
import datetime as _klba_dt
import hashlib as _klba_hashlib
import hmac as _klba_hmac
import json as _klba_json
import os as _klba_os
import re as _klba_re
import secrets as _klba_secrets
import sqlite3 as _klba_sqlite3
import time as _klba_time
import urllib.parse as _klba_urlparse

import requests as _klba_requests
from flask import jsonify as _klba_jsonify, redirect as _klba_redirect, request as _klba_request

_KLBA_SB_URL = (_klba_os.environ.get("SUPABASE_URL") or "").rstrip("/")
_KLBA_SB_KEY = _klba_os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or ""
_KLBA_USE_SB = bool(_KLBA_SB_URL and _KLBA_SB_KEY)
_KLBA_SECRET = (_klba_os.environ.get("AUTH_SECRET") or "klba-local-secret").encode("utf-8") + b":klba"
_KLBA_TOKEN_TTL = 60 * 60 * 24 * 90          # 90일
_KLBA_PBKDF2_ITER = 120000
_KLBA_DB_PATH = _klba_os.environ.get("KLBA_DB_PATH") or (
    "/tmp/klba_hub.sqlite" if _klba_os.environ.get("VERCEL") else _klba_os.path.join(_klba_os.getcwd(), "klba_hub.sqlite")
)
_KLBA_WEB_ORIGIN = (_klba_os.environ.get("KLBA_WEB_ORIGIN") or "https://badyst83-cmyk7.github.io").rstrip("/")
_KLBA_WEB_PATH = _klba_os.environ.get("KLBA_WEB_PATH") or "/klba-hub/"
_KLBA_KAKAO_ID = _klba_os.environ.get("KAKAO_CLIENT_ID") or ""
_KLBA_KAKAO_SECRET = _klba_os.environ.get("KAKAO_CLIENT_SECRET") or ""
_KLBA_ROLES = ["일반", "팀리더", "공연장", "이사", "사외이사", "고문", "부이사장", "이사장"]
# 예전 데이터·예전 토큰에 남아 있을 수 있는 이름 (임원 = 이사, 2026-12-18 통일)
_KLBA_LEGACY_ROLE_MAP = {"임원": "이사"}
# 회원가입에서 기본으로 고를 수 있는 등급(권한은 임원·사외이사·고문이 같다)
_KLBA_SELF_SIGNUP_ROLES = ["일반", "팀리더", "공연장", "이사", "사외이사", "고문"]
# 전체 1명만 존재할 수 있는 단일 정원 등급 — DB에 0명일 때만 가입 선택지에 나온다
_KLBA_SINGLE_ROLES = ["부이사장", "이사장"]
# 관리자 페이지(회원 목록·등급 변경)를 쓸 수 있는 등급
_KLBA_ADMIN_ROLES = ["이사장", "부이사장"]
# 임원과 같은 권한을 갖는 등급들
_KLBA_EXEC_ROLES = ["이사", "사외이사", "고문", "부이사장", "이사장"]
# KLBA 15팀 (klba/teams.json · build_hub.py DATA.teams 와 같은 순서·이름)
_KLBA_TEAMS = [
    "RUNE", "HASE", "MADKEEN", "1WATT", "MUUM", "SURPLUS", "Big9", "Adress", "로건",
    "브레이크오브데이", "비브라인", "갓진동", "레미디", "끈", "클로젯라디오",
]
# 이 등급들은 소속 팀(15팀 중 1팀)을 꼬 고른다 (사외이사는 외부 직책이라 제외)
_KLBA_TEAM_REQUIRED_ROLES = ["팀리더", "이사", "고문", "이사장", "부이사장"]
# ── 가입 승인 상태 (관리자 페이지 '가입 승인 관리') ────────────────────────
#  approved  승인 완료 · pending 승인 대기 · on_hold 보류 · blocked 차단
_KLBA_APPROVAL_STATUSES = ["approved", "pending", "on_hold", "blocked"]
_KLBA_APPROVAL_LABELS = {"approved": "승인 완료", "pending": "승인 대기",
                         "on_hold": "보류", "blocked": "차단"}
# 아래 등급은 가입 신청 뒤 이사장·부이사장 승인을 거쳐야 로그인할 수 있다.
# (일반·팀리더·공연장은 예전처럼 바로 가입 — 2026-12-10 수완 님 결정)
_KLBA_APPROVAL_ROLES = ["이사", "사외이사", "고문", "부이사장", "이사장"]
_KLBA_STATUS_BLOCK_MSG = {
    "pending": "가입 승인 대기 중이에요. 이사장·부이사장이 승인하면 로그인할 수 있어요.",
    "on_hold": "가입이 보류된 계정이에요. 협회 사무국에 문의해 주세요.",
    "blocked": "이용이 제한된 계정이에요. 협회 사무국에 문의해 주세요.",
}
_KLBA_LOGIN_RE = _klba_re.compile(r"^[a-z0-9][a-z0-9._\-]{2,31}$|^[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}$")
_KLBA_LAST_SEND = {}                                      # 프로세스 단위 도배 방지(서버리스라 보조 수단)


# ── 작은 도구 ───────────────────────────────────────────────────────────────
def _klba_norm_role(role):
    """'임원' 처럼 예전 이름으로 저장된 등급을 지금 이름('이사')으로 읽는다."""
    r = (role or "").strip()
    return _KLBA_LEGACY_ROLE_MAP.get(r, r or "일반")


def _klba_norm_row(row):
    """DB 행 하나의 role_name 을 지금 등급 이름으로 맞춘다(값이 없으면 그대로)."""
    if isinstance(row, dict) and row.get("role_name"):
        row["role_name"] = _klba_norm_role(row["role_name"])
    return row


def _klba_now_iso():
    return _klba_dt.datetime.now(_klba_dt.timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def _klba_b64e(raw):
    return _klba_b64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _klba_b64d(txt):
    pad = "=" * (-len(txt) % 4)
    return _klba_b64.urlsafe_b64decode((txt + pad).encode("ascii"))


def _klba_hash_pw(pw):
    salt = _klba_secrets.token_hex(16)
    dk = _klba_hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt.encode("utf-8"), _KLBA_PBKDF2_ITER)
    return "pbkdf2_sha256${}${}${}".format(_KLBA_PBKDF2_ITER, salt, dk.hex())


def _klba_verify_pw(pw, stored):
    try:
        algo, it, salt, digest = (stored or "").split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = _klba_hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt.encode("utf-8"), int(it))
        return _klba_hmac.compare_digest(dk.hex(), digest)
    except Exception:
        return False


def _klba_make_token(row):
    payload = {
        "app": "klba",
        "kuid": row.get("id"),
        "lid": row.get("login_id") or "",
        "nick": row.get("nickname") or "",
        "role": row.get("role_name") or row.get("role") or "일반",
        "exp": int(_klba_time.time()) + _KLBA_TOKEN_TTL,
    }
    body = _klba_b64e(_klba_json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    sig = _klba_hmac.new(_KLBA_SECRET, body.encode("ascii"), _klba_hashlib.sha256).digest()
    return body + "." + _klba_b64e(sig)


def _klba_read_token(token):
    try:
        body, sig = token.split(".", 1)
        want = _klba_hmac.new(_KLBA_SECRET, body.encode("ascii"), _klba_hashlib.sha256).digest()
        if not _klba_hmac.compare_digest(_klba_b64d(sig), want):
            return None
        payload = _klba_json.loads(_klba_b64d(body).decode("utf-8"))
        if payload.get("app") != "klba":
            return None
        if int(payload.get("exp") or 0) < int(_klba_time.time()):
            return None
        if not payload.get("kuid"):
            return None
        return payload
    except Exception:
        return None


def _klba_token_user():
    auth = _klba_request.headers.get("Authorization") or ""
    if not auth.lower().startswith("bearer "):
        return None
    return _klba_read_token(auth.split(None, 1)[1].strip())


def _klba_status_of(row):
    """승인 상태 — 값이 없던 예전 계정(마이그레이션 전)은 '승인 완료'로 본다."""
    st = (row or {}).get("approval_status") or ""
    return st if st in _KLBA_APPROVAL_STATUSES else "approved"


def _klba_admin_exists():
    """이사장·부이사장이 한 명이라도 있는지. 없으면 첫 관리자는 승인 없이 통과시킨다
    (스스로 승인할 사람이 없어 잠기는 일을 막는다)."""
    taken = _klba_taken_roles()
    return bool(taken)


def _klba_signup_status(role):
    """가입 직후 상태 — 관리자 등급이 있는데 관리자 등급으로 신청하면 승인 대기."""
    if role in _KLBA_APPROVAL_ROLES and _klba_admin_exists():
        return "pending"
    return "approved"


def _klba_status_denied(row):
    """상태 때문에 로그인·채팅이 막히면 (jsonify, code), 아니면 None."""
    st = _klba_status_of(row)
    if st in ("pending", "on_hold", "blocked"):
        return _klba_jsonify(
            ok=False,
            error=_KLBA_STATUS_BLOCK_MSG.get(st, "이용할 수 없는 계정이에요."),
            approval_status=st,
            approval_label=_KLBA_APPROVAL_LABELS.get(st, ""),
        ), 403
    return None


def _klba_user_public(row):
    if not row:
        return None
    role = _klba_norm_role(row.get("role_name") or row.get("role") or "일반")
    return {
        "id": row.get("id"),
        "login_id": row.get("login_id") or "",
        "nickname": row.get("nickname") or "",
        "role": role,
        "team": row.get("team") or "",
        "venue": row.get("venue") or "",
        "provider": row.get("provider") or "local",
        "admin": role in _KLBA_ADMIN_ROLES,
        "approval_status": _klba_status_of(row),
        "approval_label": _KLBA_APPROVAL_LABELS[_klba_status_of(row)],
    }


def _klba_user_admin_view(row):
    """관리자 목록용 — 비밀번호 해시는 절대 싣지 않는다."""
    pub = _klba_user_public(row) or {}
    pub["created_at"] = row.get("created_at") or ""
    return pub


# ── 저장소: Supabase REST ↔ SQLite ──────────────────────────────────────────
def _klba_db():
    conn = _klba_sqlite3.connect(_KLBA_DB_PATH, timeout=10)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS klba_users ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, login_id TEXT UNIQUE, nickname TEXT NOT NULL, "
        "password_hash TEXT, role_name TEXT NOT NULL DEFAULT '일반', team TEXT, venue TEXT, "
        "kakao_id TEXT UNIQUE, provider TEXT NOT NULL DEFAULT 'local', "
        "created_at TEXT DEFAULT CURRENT_TIMESTAMP, "
        "approval_status TEXT NOT NULL DEFAULT 'approved')"
    )
    # 예전 파일 DB 에는 없는 열이라 한 번만 붙인다
    try:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(klba_users)").fetchall()]
        if "approval_status" not in cols:
            conn.execute("ALTER TABLE klba_users ADD COLUMN approval_status TEXT NOT NULL DEFAULT 'approved'")
    except Exception:
        pass
    conn.execute(
        "CREATE TABLE IF NOT EXISTS klba_cert_requests ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, requester_id INTEGER, requester_nick TEXT, "
        "requester_role TEXT, recipient_name TEXT NOT NULL, team_name TEXT, issue_date TEXT, "
        "years TEXT, status TEXT NOT NULL DEFAULT 'pending_vice', approved_by INTEGER, "
        "approved_by_nick TEXT, approved_at TEXT, reject_reason TEXT, "
        "created_at TEXT DEFAULT CURRENT_TIMESTAMP, "
        "drafter_at TEXT, vice_status TEXT, vice_by INTEGER, vice_nick TEXT, vice_at TEXT, "
        "president_status TEXT, president_by INTEGER, president_nick TEXT, president_at TEXT, "
        "reject_by INTEGER, reject_by_nick TEXT, reject_at TEXT, reject_stage TEXT, "
        "issued_count INTEGER NOT NULL DEFAULT 0, first_issued_at TEXT, last_issued_at TEXT, "
        "last_issued_by INTEGER, last_issued_nick TEXT)"
    )
    # 예전 파일 DB 에는 없는 결재 이력·발급 이력 열을 한 번씩 붙인다
    try:
        ccols = [r[1] for r in conn.execute("PRAGMA table_info(klba_cert_requests)").fetchall()]
        for _col, _typ in (
            ("drafter_at", "TEXT"), ("vice_status", "TEXT"), ("vice_by", "INTEGER"),
            ("vice_nick", "TEXT"), ("vice_at", "TEXT"), ("president_status", "TEXT"),
            ("president_by", "INTEGER"), ("president_nick", "TEXT"), ("president_at", "TEXT"),
            ("reject_by", "INTEGER"), ("reject_by_nick", "TEXT"), ("reject_at", "TEXT"),
            ("reject_stage", "TEXT"), ("issued_count", "INTEGER NOT NULL DEFAULT 0"),
            ("first_issued_at", "TEXT"), ("last_issued_at", "TEXT"),
            ("last_issued_by", "INTEGER"), ("last_issued_nick", "TEXT"),
        ):
            if _col not in ccols:
                conn.execute("ALTER TABLE klba_cert_requests ADD COLUMN %s %s" % (_col, _typ))
    except Exception:
        pass
    conn.execute(
        "CREATE TABLE IF NOT EXISTS klba_chat_messages ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, nickname TEXT, role_name TEXT, "
        "team TEXT, body TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP)"
    )
    conn.commit()
    return conn


def _klba_sb(method, path, params=None, payload=None, prefer=None):
    if not _KLBA_USE_SB:
        return None, "no-supabase"
    headers = {
        "apikey": _KLBA_SB_KEY,
        "Authorization": "Bearer " + _KLBA_SB_KEY,
        "Content-Type": "application/json",
    }
    if prefer:
        headers["Prefer"] = prefer
    try:
        r = _klba_requests.request(
            method, _KLBA_SB_URL + "/rest/v1/" + path, headers=headers,
            params=params, json=payload, timeout=12,
        )
    except Exception as exc:
        return None, "network: %s" % exc
    if r.status_code >= 400:
        return None, "%s: %s" % (r.status_code, (r.text or "")[:300])
    if not r.text:
        return [], None
    try:
        return r.json(), None
    except Exception:
        return [], None


_KLBA_USER_COLS = ("id,login_id,nickname,password_hash,role_name,team,venue,kakao_id,provider,"
                    "created_at,approval_status")


def _klba_find_user_by_login(login_id):
    if _KLBA_USE_SB:
        rows, err = _klba_sb("GET", "klba_users",
                             params={"login_id": "eq." + login_id, "select": _KLBA_USER_COLS, "limit": "1"})
        if err:
            return None, err
        return (rows[0] if rows else None), None
    conn = _klba_db()
    row = conn.execute("SELECT " + _KLBA_USER_COLS + " FROM klba_users WHERE login_id = ?", (login_id,)).fetchone()
    conn.close()
    if not row:
        return None, None
    return dict(zip([c for c in _KLBA_USER_COLS.split(",")], row)), None


def _klba_find_user_by_kakao(kakao_id):
    if _KLBA_USE_SB:
        rows, err = _klba_sb("GET", "klba_users",
                             params={"kakao_id": "eq." + str(kakao_id), "select": _KLBA_USER_COLS, "limit": "1"})
        if err:
            return None, err
        return (rows[0] if rows else None), None
    conn = _klba_db()
    row = conn.execute("SELECT " + _KLBA_USER_COLS + " FROM klba_users WHERE kakao_id = ?", (str(kakao_id),)).fetchone()
    conn.close()
    if not row:
        return None, None
    return dict(zip([c for c in _KLBA_USER_COLS.split(",")], row)), None


def _klba_norm_text(s):
    return _klba_re.sub(r"\s+", " ", str(s or "").strip()).lower()


def _klba_identity_problem(nickname, role, team, venue):
    """아이디 찾기·비밀번호 재설정 입력 검증 — 문제가 있으면 오류 문구, 없으면 None."""
    if len(nickname) < 2:
        return "닉네임(활동명)을 2자 이상 입력해 주세요."
    if role not in _KLBA_ROLES:
        return "가입할 때 고른 등급을 선택해 주세요."
    if role in _KLBA_TEAM_REQUIRED_ROLES and team not in _KLBA_TEAMS:
        return "%s 등급은 소속 팀(KLBA 15팀 중 1팀)을 골라 주세요." % role
    if role == "공연장" and not venue:
        return "공연장 등급은 소속 공연장을 골라 주세요."
    return None


def _klba_row_matches_identity(row, nickname, role, team, venue):
    """저장된 회원 행이 닉네임·등급·소속(팀/공연장)과 모두 맞는지."""
    if not row:
        return False
    if _klba_norm_text(row.get("nickname")) != _klba_norm_text(nickname):
        return False
    if _klba_norm_role(row.get("role_name") or "일반") != role:
        return False
    if role in _KLBA_TEAM_REQUIRED_ROLES and (row.get("team") or "") != team:
        return False
    if role == "공연장" and (row.get("venue") or "") != venue:
        return False
    return True


def _klba_find_users_by_nickname(nickname):
    """닉네임이 같은 회원 행 전체(대소문자·공백 무시)."""
    want = _klba_norm_text(nickname)
    if not want:
        return [], None
    rows, err = _klba_list_users()
    if err:
        return None, err
    return [r for r in (rows or []) if _klba_norm_text(r.get("nickname")) == want], None


def _klba_set_password(user_id, pw_hash):
    if _KLBA_USE_SB:
        rows, err = _klba_sb("PATCH", "klba_users", params={"id": "eq.%s" % user_id},
                              payload={"password_hash": pw_hash}, prefer="return=representation")
        if err:
            return None, err
        return (_klba_norm_row(rows[0]) if rows else None), None
    conn = _klba_db()
    conn.execute("UPDATE klba_users SET password_hash = ? WHERE id = ?", (pw_hash, user_id))
    conn.commit()
    conn.close()
    return _klba_get_user(user_id)


def _klba_get_user(user_id):
    if _KLBA_USE_SB:
        rows, err = _klba_sb("GET", "klba_users", params={"id": "eq.%s" % user_id, "select": _KLBA_USER_COLS, "limit": "1"})
        if err:
            return None, err
        return (_klba_norm_row(rows[0]) if rows else None), None
    conn = _klba_db()
    row = conn.execute("SELECT " + _KLBA_USER_COLS + " FROM klba_users WHERE id = ?", (user_id,)).fetchone()
    conn.close()
    if not row:
        return None, None
    return _klba_norm_row(dict(zip([c for c in _KLBA_USER_COLS.split(",")], row))), None


def _klba_count_role(role):
    if _KLBA_USE_SB:
        rows, err = _klba_sb("GET", "klba_users", params={"role_name": "eq." + role, "select": "id", "limit": "10"})
        if err:
            return None, err
        return len(rows or []), None
    conn = _klba_db()
    n = conn.execute("SELECT COUNT(*) FROM klba_users WHERE role_name = ?", (role,)).fetchone()[0]
    conn.close()
    return int(n), None


def _klba_role_occupied(role):
    n, err = _klba_count_role(role)
    if err:
        return None, err
    return bool(n), None


def _klba_taken_roles():
    """지금 1명 이상 있는 단일 정원 등급(부이사장·이사장) 목록."""
    if _KLBA_USE_SB:
        rows, err = _klba_sb("GET", "klba_users", params={"role_name": "in.(이사장,부이사장)", "select": "role_name"})
        if err:
            return None
        have = {(r.get("role_name") or "") for r in (rows or [])}
        return [r for r in _KLBA_SINGLE_ROLES if r in have]
    conn = _klba_db()
    rows = conn.execute("SELECT DISTINCT role_name FROM klba_users WHERE role_name IN ('이사장','부이사장')").fetchall()
    conn.close()
    have = {r[0] for r in rows}
    return [r for r in _KLBA_SINGLE_ROLES if r in have]


def _klba_role_occupied_by_other(role, target_id):
    """target_id 를 제외하고 role 을 가진 회원이 있는지."""
    if _KLBA_USE_SB:
        rows, err = _klba_sb("GET", "klba_users", params={"role_name": "eq." + role, "select": "id"})
        if err:
            return None, err
        return any(str(r.get("id")) != str(target_id) for r in (rows or [])), None
    conn = _klba_db()
    rows = conn.execute("SELECT id FROM klba_users WHERE role_name = ?", (role,)).fetchall()
    conn.close()
    return any(str(r[0]) != str(target_id) for r in rows), None


def _klba_list_users():
    if _KLBA_USE_SB:
        rows, err = _klba_sb("GET", "klba_users", params={"select": _KLBA_USER_COLS, "order": "id.asc"})
        if err:
            return None, err
        return [_klba_norm_row(r) for r in (rows or [])], None
    conn = _klba_db()
    rows = conn.execute("SELECT " + _KLBA_USER_COLS + " FROM klba_users ORDER BY id ASC").fetchall()
    conn.close()
    cols = [c for c in _KLBA_USER_COLS.split(",")]
    return [_klba_norm_row(dict(zip(cols, r))) for r in rows], None


def _klba_update_user_role(user_id, role):
    return _klba_update_user(user_id, role=role)


def _klba_update_user(user_id, role=None, team=None, set_team=False, nickname=None, status=None):
    payload = {}
    if role is not None:
        if role not in _KLBA_ROLES:
            return None, "bad-role"
        payload["role_name"] = role
    if set_team:
        payload["team"] = (team or None)
    if nickname is not None:
        payload["nickname"] = nickname
    if status is not None:
        if status not in _KLBA_APPROVAL_STATUSES:
            return None, "bad-status"
        payload["approval_status"] = status
    if not payload:
        return _klba_get_user(user_id)
    if _KLBA_USE_SB:
        rows, err = _klba_sb("PATCH", "klba_users", params={"id": "eq.%s" % user_id},
                              payload=payload, prefer="return=representation")
        if err:
            return None, err
        if rows:
            return rows[0], None
        return _klba_get_user(user_id)
    conn = _klba_db()
    sets = []
    vals = []
    for col in ("role_name", "team", "nickname", "approval_status"):
        if col in payload:
            sets.append(col + " = ?")
            vals.append(payload[col])
    vals.append(user_id)
    conn.execute("UPDATE klba_users SET " + ", ".join(sets) + " WHERE id = ?", tuple(vals))
    conn.commit()
    conn.close()
    return _klba_get_user(user_id)


def _klba_delete_user(user_id):
    if _KLBA_USE_SB:
        _, err = _klba_sb("DELETE", "klba_users", params={"id": "eq.%s" % user_id})
        return err
    conn = _klba_db()
    conn.execute("DELETE FROM klba_users WHERE id = ?", (user_id,))
    conn.commit()
    conn.close()
    return None


def _klba_create_user(login_id, nickname, pw_hash, role="일반", team=None, venue=None,
                      kakao_id=None, provider="local", approval_status="approved"):
    payload = {
        "login_id": login_id, "nickname": nickname, "password_hash": pw_hash,
        "role_name": role if role in _KLBA_ROLES else "일반",
        "team": team or None, "venue": venue or None,
        "kakao_id": (str(kakao_id) if kakao_id else None), "provider": provider,
        "approval_status": approval_status if approval_status in _KLBA_APPROVAL_STATUSES else "approved",
    }
    if _KLBA_USE_SB:
        rows, err = _klba_sb("POST", "klba_users", payload=payload, prefer="return=representation")
        if err and "approval_status" in err:
            # 아직 열이 없는 DB 라면(마이그레이션 전) 상태 없이 저장하고 승인 완료로 본다
            payload.pop("approval_status", None)
            rows, err = _klba_sb("POST", "klba_users", payload=payload, prefer="return=representation")
        if err:
            low = err.lower()
            if "duplicate" in low or "23505" in low or "unique" in low:
                return None, "duplicate"
            return None, err
        return (rows[0] if rows else None), None
    conn = _klba_db()
    try:
        cur = conn.execute(
            "INSERT INTO klba_users (login_id, nickname, password_hash, role_name, team, venue, "
            "kakao_id, provider, approval_status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (login_id, nickname, pw_hash, payload["role_name"], payload["team"], payload["venue"],
             payload["kakao_id"], provider, payload["approval_status"]),
        )
        conn.commit()
        uid = cur.lastrowid
    except _klba_sqlite3.IntegrityError:
        conn.close()
        return None, "duplicate"
    conn.close()
    return {"id": uid, "login_id": login_id, "nickname": nickname, "password_hash": pw_hash,
            "role_name": payload["role_name"], "team": team, "venue": venue,
            "kakao_id": payload["kakao_id"], "provider": provider,
            "approval_status": payload["approval_status"]}, None


def _klba_list_chat(after_id=0, limit=60):
    limit = max(1, min(int(limit or 60), 100))
    if _KLBA_USE_SB:
        params = {"select": "id,user_id,nickname,role_name,team,body,created_at", "order": "id.desc", "limit": str(limit)}
        if after_id:
            params["id"] = "gt.%s" % int(after_id)
        rows, err = _klba_sb("GET", "klba_chat_messages", params=params)
        if err:
            return None, err
        out = list(rows or [])
        out.reverse()
        return out, None
    conn = _klba_db()
    if after_id:
        rows = conn.execute(
            "SELECT id,user_id,nickname,role_name,team,body,created_at FROM klba_chat_messages "
            "WHERE id > ? ORDER BY id ASC LIMIT ?", (int(after_id), limit)).fetchall()
    else:
        rows = conn.execute(
            "SELECT id,user_id,nickname,role_name,team,body,created_at FROM klba_chat_messages "
            "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        rows = list(reversed(rows))
    conn.close()
    cols = ["id", "user_id", "nickname", "role_name", "team", "body", "created_at"]
    return [dict(zip(cols, r)) for r in rows], None


def _klba_add_chat(user, body):
    payload = {
        "user_id": user.get("id"), "nickname": user.get("nickname") or "",
        "role_name": user.get("role_name") or "일반", "team": user.get("team") or None,
        "body": body,
    }
    if _KLBA_USE_SB:
        rows, err = _klba_sb("POST", "klba_chat_messages", payload=payload, prefer="return=representation")
        if err:
            return None, err
        return (rows[0] if rows else None), None
    conn = _klba_db()
    cur = conn.execute(
        "INSERT INTO klba_chat_messages (user_id, nickname, role_name, team, body) VALUES (?, ?, ?, ?, ?)",
        (payload["user_id"], payload["nickname"], payload["role_name"], payload["team"], body))
    mid = cur.lastrowid
    conn.commit()
    row = conn.execute(
        "SELECT id,user_id,nickname,role_name,team,body,created_at FROM klba_chat_messages WHERE id = ?", (mid,)).fetchone()
    conn.close()
    cols = ["id", "user_id", "nickname", "role_name", "team", "body", "created_at"]
    return dict(zip(cols, row)), None


# ── 인증 라우트 ────────────────────────────────────────────────────────────
@app.after_request
def _klba_allow_cross_origin(resp):
    """KLBA 허브(GitHub Pages·PWA)가 이 서버를 부를 수 있게 CORS 헤더를 붙인다."""
    try:
        path = _klba_request.path or ""
    except Exception:
        path = ""
    if path.startswith("/api/klba"):
        resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
        resp.headers["Access-Control-Max-Age"] = "86400"
        resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/api/klba/config")
def klba_config():
    taken = _klba_taken_roles()
    # 저장소를 확인하지 못했으면(taken is None) 이사장·부이사장은 열지 않는다 — 이미 1명이 있는데
    # 다시 가입 선택지가 보이는 일을 막는 쪽으로 실패한다(fail-closed).
    available = list(_KLBA_SELF_SIGNUP_ROLES) + (
        [r for r in _KLBA_SINGLE_ROLES if r not in taken] if taken is not None else []
    )
    return _klba_jsonify(
        ok=True,
        service="klba-hub",
        kakao=bool(_KLBA_KAKAO_ID),
        storage=("supabase" if _KLBA_USE_SB else "sqlite"),
        web_url=_KLBA_WEB_ORIGIN + _KLBA_WEB_PATH,
        roles=_KLBA_ROLES,
        signup_roles=_KLBA_SELF_SIGNUP_ROLES,
        single_roles=_KLBA_SINGLE_ROLES,
        taken_roles=(taken or []),
        available_signup_roles=available,
        approval_roles=_KLBA_APPROVAL_ROLES,
        approval_statuses=_KLBA_APPROVAL_STATUSES,
        approval_labels=_KLBA_APPROVAL_LABELS,
    )


@app.post("/api/klba/auth/register")
def klba_auth_register():
    body = _klba_request.get_json(silent=True) or {}
    login_id = (body.get("login_id") or "").strip().lower()
    nickname = (body.get("nickname") or "").strip()
    password = body.get("password") or ""
    role = (body.get("role") or "일반").strip()
    team = (body.get("team") or "").strip()[:40]
    venue = (body.get("venue") or "").strip()[:40]

    if not _KLBA_LOGIN_RE.match(login_id):
        return _klba_jsonify(ok=False, error="아이디는 영문·숫자 3자 이상(또는 이메일)으로 정해 주세요."), 400
    if len(nickname) < 2 or len(nickname) > 20:
        return _klba_jsonify(ok=False, error="닉네임은 2~20자로 입력해 주세요."), 400
    if len(password) < 4:
        return _klba_jsonify(ok=False, error="비밀번호를 4자 이상 입력해 주세요."), 400
    if role not in _KLBA_ROLES:
        role = "일반"
    if role not in _KLBA_SELF_SIGNUP_ROLES and role not in _KLBA_SINGLE_ROLES:
        return _klba_jsonify(ok=False, error="알 수 없는 가입 등급이에요."), 400
    if role in _KLBA_TEAM_REQUIRED_ROLES:
        if team not in _KLBA_TEAMS:
            return _klba_jsonify(ok=False, error="%s 등급은 소속 팀(KLBA 15팀 중 1팀)을 꼭 골라 주세요." % role), 400
    elif team and team not in _KLBA_TEAMS:
        team = ""
    if role in _KLBA_SINGLE_ROLES:
        occupied, oerr = _klba_role_occupied(role)
        if oerr:
            return _klba_jsonify(ok=False, error="회원 저장소에 연결하지 못했어요. 잠시 후 다시 시도해 주세요."), 502
        if occupied:
            taken = _klba_taken_roles() or [role]
            return _klba_jsonify(
                ok=False,
                error="%s 등급은 이미 1명이 등록되어 있어요. %s은(는) 1명만 가입할 수 있어요." % (role, role),
                role_taken=True, taken_roles=taken,
            ), 409

    exist, err = _klba_find_user_by_login(login_id)
    if err:
        return _klba_jsonify(ok=False, error="회원 저장소에 연결하지 못했어요. 잠시 후 다시 시도해 주세요."), 502
    if exist:
        return _klba_jsonify(ok=False, error="이미 사용 중인 아이디예요. 로그인해 주세요.", exists=True), 409

    signup_status = _klba_signup_status(role)
    row, err = _klba_create_user(login_id, nickname, _klba_hash_pw(password), role,
                                 team or None, venue or None, approval_status=signup_status)
    if err == "duplicate":
        return _klba_jsonify(ok=False, error="이미 사용 중인 아이디예요. 로그인해 주세요.", exists=True), 409
    if err or not row:
        return _klba_jsonify(ok=False, error="가입 정보를 저장하지 못했어요."), 502
    if role in _KLBA_SINGLE_ROLES:
        n, nerr = _klba_count_role(role)
        if nerr or (n or 0) > 1:
            # 거의 동시에 들어온 다른 가입이 먼저 자리를 차지한 경우 → 방금 만든 계정을 되돌린다
            _klba_delete_user(row.get("id"))
            if nerr:
                return _klba_jsonify(ok=False, error="가입을 확인하지 못했어요. 잠시 후 다시 시도해 주세요."), 502
            taken = _klba_taken_roles() or [role]
            return _klba_jsonify(
                ok=False,
                error="%s 등급은 이미 1명이 등록되어 있어요. %s은(는) 1명만 가입할 수 있어요." % (role, role),
                role_taken=True, taken_roles=taken,
            ), 409
    if signup_status == "pending":
        # 관리자 등급(임원·사외이사·고문·부이사장·이사장)은 이사장 승인 뒤에 로그인할 수 있다
        return _klba_jsonify(
            ok=True, pending=True, token=None,
            message="가입 신청을 접수했어요. 이사장·부이사장이 승인하면 로그인할 수 있어요.",
            user=_klba_user_public(row),
        ), 202
    return _klba_jsonify(ok=True, token=_klba_make_token(row), user=_klba_user_public(row)), 201


@app.post("/api/klba/auth/login")
def klba_auth_login():
    body = _klba_request.get_json(silent=True) or {}
    login_id = (body.get("login_id") or "").strip().lower()
    password = body.get("password") or ""
    if not login_id or not password:
        return _klba_jsonify(ok=False, error="아이디와 비밀번호를 입력해 주세요."), 400
    row, err = _klba_find_user_by_login(login_id)
    if err:
        return _klba_jsonify(ok=False, error="회원 저장소에 연결하지 못했어요. 잠시 후 다시 시도해 주세요."), 502
    if not row or not row.get("password_hash") or not _klba_verify_pw(password, row.get("password_hash")):
        return _klba_jsonify(ok=False, error="아이디 또는 비밀번호가 맞지 않아요."), 401
    denied = _klba_status_denied(row)
    if denied:
        return denied
    return _klba_jsonify(ok=True, token=_klba_make_token(row), user=_klba_user_public(row))


@app.get("/api/klba/auth/me")
def klba_auth_me():
    token = _klba_token_user()
    if not token:
        return _klba_jsonify(ok=False, error="로그인이 필요해요.", login_required=True), 401
    row, err = _klba_get_user(token.get("kuid"))
    if err:
        return _klba_jsonify(ok=False, error="회원 정보를 불러오지 못했어요."), 502
    if not row:
        return _klba_jsonify(ok=False, error="로그인이 필요해요.", login_required=True), 401
    return _klba_jsonify(ok=True, user=_klba_user_public(row))


@app.post("/api/klba/auth/find-id")
def klba_auth_find_id():
    """아이디 찾기 — 닉네임 + 가입 등급(+ 소속 팀/공연장)이 모두 맞는 계정의 아이디를 알려 준다."""
    body = _klba_request.get_json(silent=True) or {}
    nickname = _klba_re.sub(r"\s+", " ", str(body.get("nickname") or "").strip())
    role = _klba_norm_role(str(body.get("role") or "").strip())
    team = str(body.get("team") or "").strip()
    venue = str(body.get("venue") or "").strip()
    problem = _klba_identity_problem(nickname, role, team, venue)
    if problem:
        return _klba_jsonify(ok=False, error=problem), 400
    rows, err = _klba_find_users_by_nickname(nickname)
    if err:
        return _klba_jsonify(ok=False, error="회원 저장소에 연결하지 못했어요. 잠시 후 다시 시도해 주세요."), 502
    hits = [r for r in (rows or []) if _klba_row_matches_identity(r, nickname, role, team, venue)]
    if not hits:
        return _klba_jsonify(
            ok=False,
            error="입력한 닉네임·가입 등급·소속 정보와 일치하는 계정을 찾지 못했어요. 다시 확인해 주세요.",
        ), 404
    hit = hits[0]
    if (hit.get("provider") or "local") == "kakao" and not hit.get("password_hash"):
        return _klba_jsonify(
            ok=True, kakao=True, login_id="",
            message="카카오 계정으로 가입되어 있어요. 로그인 화면의 '카카오로 1초 로그인'을 눌러 주세요.",
        )
    login_id = hit.get("login_id") or ""
    return _klba_jsonify(
        ok=True, kakao=False, login_id=login_id,
        message="가입하신 아이디는 '%s'예요. 이 아이디로 로그인해 주세요." % login_id,
    )


@app.post("/api/klba/auth/reset-password")
def klba_auth_reset_password():
    """비밀번호 찾기(재설정) — 아이디·닉네임·등급·소속이 모두 맞을 때만 새 비밀번호를 저장한다."""
    body = _klba_request.get_json(silent=True) or {}
    login_id = str(body.get("login_id") or "").strip().lower()
    nickname = _klba_re.sub(r"\s+", " ", str(body.get("nickname") or "").strip())
    role = _klba_norm_role(str(body.get("role") or "").strip())
    team = str(body.get("team") or "").strip()
    venue = str(body.get("venue") or "").strip()
    new_password = body.get("new_password") or body.get("password") or ""
    if not login_id:
        return _klba_jsonify(ok=False, error="아이디를 입력해 주세요."), 400
    problem = _klba_identity_problem(nickname, role, team, venue)
    if problem:
        return _klba_jsonify(ok=False, error=problem), 400
    if len(new_password) < 4:
        return _klba_jsonify(ok=False, error="새 비밀번호를 4자 이상 입력해 주세요."), 400
    row, err = _klba_find_user_by_login(login_id)
    if err:
        return _klba_jsonify(ok=False, error="회원 저장소에 연결하지 못했어요. 잠시 후 다시 시도해 주세요."), 502
    if not row:
        return _klba_jsonify(
            ok=False,
            error="입력한 아이디로 가입된 계정이 없어요. 아이디 찾기로 먼저 확인해 주세요.",
        ), 404
    if (row.get("provider") or "local") == "kakao" and not row.get("password_hash"):
        return _klba_jsonify(
            ok=False, kakao=True,
            error="카카오 계정은 비밀번호가 없어요. '카카오로 1초 로그인'을 눌러 주세요.",
        ), 400
    if not _klba_row_matches_identity(row, nickname, role, team, venue):
        return _klba_jsonify(
            ok=False,
            error="아이디·닉네임·가입 등급·소속 정보가 서로 일치하지 않아요. 다시 확인해 주세요.",
        ), 404
    updated, uerr = _klba_set_password(row.get("id"), _klba_hash_pw(new_password))
    if uerr or not updated:
        return _klba_jsonify(ok=False, error="비밀번호를 바꾸지 못했어요. 잠시 후 다시 시도해 주세요."), 502
    return _klba_jsonify(ok=True, message="비밀번호를 새로 바꿨어요. 새 비밀번호로 로그인해 주세요.")


# ── 팬채팅 라우트 (로그인 토큰이 유효할 때만 내용·전송 허용) ────────────────
@app.get("/api/klba/chat/list")
def klba_chat_list():
    token = _klba_token_user()
    if not token:
        return _klba_jsonify(ok=False, error="회원가입·로그인 후 팬채팅을 볼 수 있어요.", login_required=True), 401
    try:
        after_id = int(_klba_request.args.get("after_id") or 0)
        limit = int(_klba_request.args.get("limit") or 60)
    except Exception:
        after_id, limit = 0, 60
    rows, err = _klba_list_chat(after_id, limit)
    if err:
        return _klba_jsonify(ok=False, error="채팅을 불러오지 못했어요."), 502
    return _klba_jsonify(ok=True, messages=rows or [], me=token.get("kuid"))


@app.post("/api/klba/chat/send")
def klba_chat_send():
    token = _klba_token_user()
    if not token:
        return _klba_jsonify(ok=False, error="로그인 후 팬채팅에 참여할 수 있어요.", login_required=True), 401
    body = _klba_request.get_json(silent=True) or {}
    text = _klba_re.sub(r"\s+", " ", (body.get("text") or "").strip())[:400]
    if not text:
        return _klba_jsonify(ok=False, error="보낼 메시지를 입력해 주세요."), 400
    uid = int(token.get("kuid"))
    now = _klba_time.time()
    if now - _KLBA_LAST_SEND.get(uid, 0) < 1.2:
        return _klba_jsonify(ok=False, error="잠시 후 다시 보내 주세요."), 429
    _KLBA_LAST_SEND[uid] = now
    row, err = _klba_get_user(uid)
    if err:
        return _klba_jsonify(ok=False, error="회원 정보를 확인하지 못했어요."), 502
    if not row:
        return _klba_jsonify(ok=False, error="로그인이 필요해요.", login_required=True), 401
    denied = _klba_status_denied(row)
    if denied:
        return denied
    msg, err = _klba_add_chat(row, text)
    if err:
        return _klba_jsonify(ok=False, error="메시지를 저장하지 못했어요."), 502
    return _klba_jsonify(ok=True, message=msg), 201


# ── 이사장·부이사장 전용 관리자 페이지: 회원 목록 · 등급 수정 ───────────
def _klba_admin_actor():
    """토큰의 회원을 DB에서 다시 확인해 현재 등급이 이사장·부이사장일 때만 통과시킨다."""
    token = _klba_token_user()
    if not token:
        return None, (_klba_jsonify(ok=False, error="로그인이 필요해요.", login_required=True), 401)
    row, err = _klba_get_user(token.get("kuid"))
    if err:
        return None, (_klba_jsonify(ok=False, error="회원 정보를 확인하지 못했어요."), 502)
    if not row:
        return None, (_klba_jsonify(ok=False, error="로그인이 필요해요.", login_required=True), 401)
    role = row.get("role_name") or "일반"
    if role not in _KLBA_ADMIN_ROLES:
        return None, (_klba_jsonify(ok=False, error="관리자 권한이 없어요. 이사장·부이사장만 이용할 수 있어요."), 403)
    return (row, token), None


@app.get("/api/klba/admin/users")
def klba_admin_users():
    actor, fail = _klba_admin_actor()
    if fail:
        return fail
    actor_row, _token = actor
    rows, err = _klba_list_users()
    if err:
        return _klba_jsonify(ok=False, error="회원 목록을 불러오지 못했어요."), 502
    rows = rows or []
    have = {(r.get("role_name") or "") for r in rows}
    taken = [r for r in _KLBA_SINGLE_ROLES if r in have]
    return _klba_jsonify(
        ok=True,
        users=[_klba_user_admin_view(r) for r in rows],
        me=actor_row.get("id"),
        actor_role=actor_row.get("role_name") or "일반",
        roles=_KLBA_ROLES,
        signup_roles=_KLBA_SELF_SIGNUP_ROLES,
        single_roles=_KLBA_SINGLE_ROLES,
        taken_roles=taken,
    )


def _klba_admin_role_check(actor_role, is_self, target_role, new_role):
    """등급 변경 규칙 — 서버가 최종 판단한다. 허용이면 None, 아니면 (jsonify, code).
    · 이사장: 타인을 이사장으로 못 올리고, 다른 이사장 계정은 못 건드린다. 본인은 하위 등급·부이사장으로 내려갈 수 있다.
    · 부이사장: 이사장·부이사장은 건드릴 수 없고, 본인은 하위 등급으로만 내려간다.
    """
    lower_roles = list(_KLBA_SELF_SIGNUP_ROLES)   # 일반·팀리더·공연장·임원·사외이사·고문
    if actor_role == "이사장":
        if is_self:
            if new_role == "이사장":
                return None
            if new_role not in lower_roles and new_role != "부이사장":
                return _klba_jsonify(ok=False, error="이 등급으로는 바꿀 수 없어요."), 403
        else:
            if new_role == "이사장":
                return _klba_jsonify(ok=False, error="이사장 등급은 옮길 수 없어요. 이사장은 1명만 있을 수 있어요."), 403
            if target_role == "이사장":
                return _klba_jsonify(ok=False, error="다른 이사장 계정은 바꿀 수 없어요."), 403
        return None
    if actor_role == "부이사장":
        if is_self:
            if new_role == "이사장":
                return _klba_jsonify(ok=False, error="부이사장은 스스로 이사장이 될 수 없어요."), 403
            if new_role == "부이사장":
                return None
            if new_role not in lower_roles:
                return _klba_jsonify(ok=False, error="이 등급으로는 바꿀 수 없어요."), 403
            return None
        if target_role in _KLBA_ADMIN_ROLES:
            return _klba_jsonify(ok=False, error="부이사장은 이사장·부이사장의 등급을 바꿀 수 없어요."), 403
        if new_role in _KLBA_ADMIN_ROLES:
            return _klba_jsonify(ok=False, error="부이사장은 이사장·부이사장 등급으로 바꿀 수 없어요."), 403
        if new_role not in lower_roles:
            return _klba_jsonify(ok=False, error="이 등급으로는 바꿀 수 없어요."), 403
        return None
    return _klba_jsonify(ok=False, error="관리자 권한이 없어요."), 403


def _klba_admin_change(actor_row, body):
    """관리자 변경 한 번에 처리 — 등급·소속팀·닉네임·승인 상태(있는 항목만).
    회원 등급(/role) · 회원 정보 수정(/update) · 가입 승인(/status)이 모두 이 함수를 쓴다.
    """
    raw_id = body.get("user_id")
    if raw_id is None:
        raw_id = body.get("id")
    try:
        target_id = int(raw_id)
    except Exception:
        return _klba_jsonify(ok=False, error="고칠 회원을 골라 주세요."), 400

    actor_id = int(actor_row.get("id"))
    actor_role = actor_row.get("role_name") or "일반"
    target, err = _klba_get_user(target_id)
    if err:
        return _klba_jsonify(ok=False, error="회원 정보를 불러오지 못했어요."), 502
    if not target:
        return _klba_jsonify(ok=False, error="해당 회원을 찾을 수 없어요."), 404
    target_role = target.get("role_name") or "일반"
    is_self = target_id == actor_id

    has_role = "role" in body and (body.get("role") or "").strip() != ""
    has_team = "team" in body
    has_nick = "nickname" in body
    has_status = "status" in body

    new_role = (body.get("role") or "").strip() if has_role else target_role
    if has_role and new_role not in _KLBA_ROLES:
        return _klba_jsonify(ok=False, error="알 수 없는 등급이에요."), 400
    new_team = ((body.get("team") or "").strip()[:40] if has_team else (target.get("team") or ""))
    if has_team and new_team and new_team not in _KLBA_TEAMS:
        return _klba_jsonify(ok=False, error="소속 팀은 KLBA 15팀 중에서 골라 주세요."), 400
    if new_role in _KLBA_TEAM_REQUIRED_ROLES and new_team not in _KLBA_TEAMS:
        return _klba_jsonify(ok=False, error="%s 등급은 소속 팀(KLBA 15팀 중 1팀)을 꼭 골라 주세요." % new_role), 400

    new_nick = None
    if has_nick:
        new_nick = _klba_re.sub(r"\s+", " ", str(body.get("nickname") or "")).strip()
        if len(new_nick) < 2 or len(new_nick) > 20:
            return _klba_jsonify(ok=False, error="닉네임은 2~20자로 입력해 주세요."), 400

    new_status = None
    if has_status:
        new_status = str(body.get("status") or "").strip()
        if new_status not in _KLBA_APPROVAL_STATUSES:
            return _klba_jsonify(ok=False, error="알 수 없는 승인 상태예요."), 400
        if is_self:
            return _klba_jsonify(ok=False, error="내 계정의 승인 상태는 제가 바꿀 수 없어요. 다른 관리자에게 부탁해 주세요."), 403
        if actor_role == "부이사장" and target_role in _KLBA_ADMIN_ROLES:
            return _klba_jsonify(ok=False, error="부이사장은 이사장·부이사장의 승인 상태를 바꿀 수 없어요."), 403

    if has_role or has_team:
        fail = _klba_admin_role_check(actor_role, is_self, target_role, new_role)
        if fail:
            return fail

    # 단일 정원 등급은 다른 회원이 이미 갖고 있으면 중복 거절
    if new_role in _KLBA_SINGLE_ROLES and new_role != target_role:
        occupied, oerr = _klba_role_occupied_by_other(new_role, target_id)
        if oerr:
            return _klba_jsonify(ok=False, error="회원 정보를 확인하지 못했어요."), 502
        if occupied:
            return _klba_jsonify(
                ok=False,
                error="이미 다른 %s님이 있어요. %s은(는) 1명만 있을 수 있어요." % (new_role, new_role),
                role_taken=True,
            ), 409

    cur_status = _klba_status_of(target)
    changed = (
        (new_role != target_role)
        or bool(has_team and (new_team or "") != (target.get("team") or ""))
        or bool(has_nick and new_nick != (target.get("nickname") or ""))
        or bool(has_status and new_status != cur_status)
    )
    if changed:
        updated, uerr = _klba_update_user(
            target_id,
            role=(new_role if has_role else None),
            team=new_team, set_team=has_team,
            nickname=(new_nick if has_nick else None),
            status=(new_status if has_status else None),
        )
        if uerr or not updated:
            return _klba_jsonify(ok=False, error="회원 정보를 바꾸지 못했어요."), 502
        # 동시에 두 곳에서 바뀐 경우를 막기 위한 마지막 확인
        if new_role in _KLBA_SINGLE_ROLES and new_role != target_role:
            n, nerr = _klba_count_role(new_role)
            if nerr or (n or 0) > 1:
                _klba_update_user(target_id, role=target_role, team=(target.get("team") or ""), set_team=has_team)
                return _klba_jsonify(
                    ok=False,
                    error="이미 다른 %s님이 있어요. %s은(는) 1명만 있을 수 있어요." % (new_role, new_role),
                    role_taken=True,
                ), 409
    else:
        updated = target

    payload = {
        "ok": True,
        "changed": bool(changed),
        "user": _klba_user_admin_view(updated),
        "actor_role": (new_role if is_self else actor_role),
    }
    if is_self and changed:
        # 본인 등급을 바꾸면 새 토큰을 즉시 발급해 세션·UI 를 갱신한다
        payload["token"] = _klba_make_token(updated)
    return _klba_jsonify(**payload)


@app.post("/api/klba/admin/users/role")
def klba_admin_user_role():
    actor, fail = _klba_admin_actor()
    if fail:
        return fail
    return _klba_admin_change(actor[0], _klba_request.get_json(silent=True) or {})


@app.post("/api/klba/admin/users/update")
def klba_admin_user_update():
    """관리자 페이지 '회원 정보 수정' — 닉네임·등급·소속팀·승인 상태를 한 번에."""
    actor, fail = _klba_admin_actor()
    if fail:
        return fail
    return _klba_admin_change(actor[0], _klba_request.get_json(silent=True) or {})


@app.post("/api/klba/admin/users/status")
def klba_admin_user_status():
    """가입 승인 관리 — 승인 완료 / 승인 대기 / 보류 / 차단."""
    actor, fail = _klba_admin_actor()
    if fail:
        return fail
    body = _klba_request.get_json(silent=True) or {}
    if "status" not in body:
        return _klba_jsonify(ok=False, error="바꿀 승인 상태를 골라 주세요."), 400
    return _klba_admin_change(actor[0], body)


# ── 카카오 1초 로그인 (OAuth 2.0) ───────────────────────────────────────────
def _klba_kakao_redirect_uri():
    return (_klba_request.url_root.rstrip("/") or "https://vn-studio-api.vercel.app") + "/api/klba/kakao/callback"


def _klba_sign_state(kind="web"):
    raw = "%s.%d" % (kind, int(_klba_time.time()) + 600)
    sig = _klba_hmac.new(_KLBA_SECRET, raw.encode("utf-8"), _klba_hashlib.sha256).hexdigest()[:32]
    return _klba_b64e((raw + "." + sig).encode("utf-8"))


def _klba_check_state(state):
    try:
        parts = _klba_b64d(state or "").decode("utf-8").split(".")
        if len(parts) != 3:
            return False
        raw, sig = parts[0] + "." + parts[1], parts[2]
        want = _klba_hmac.new(_KLBA_SECRET, raw.encode("utf-8"), _klba_hashlib.sha256).hexdigest()[:32]
        if not _klba_hmac.compare_digest(sig, want):
            return False
        if int(raw.split(".")[1]) < int(_klba_time.time()):
            return False
        return True
    except Exception:
        return False


@app.get("/api/klba/kakao/start")
def klba_kakao_start():
    if not _KLBA_KAKAO_ID:
        return _klba_jsonify(
            ok=False,
            error="카카오 로그인이 아직 설정되지 않았어요. 카카오 디벨로퍼스 앱 키를 등록하면 바로 열립니다.",
            kakao=False,
        ), 503
    params = {
        "response_type": "code",
        "client_id": _KLBA_KAKAO_ID,
        "redirect_uri": _klba_kakao_redirect_uri(),
        "state": _klba_sign_state("web"),
        "scope": "profile_nickname",
    }
    return _klba_redirect("https://kauth.kakao.com/oauth/authorize?" + _klba_urlparse.urlencode(params))


@app.get("/api/klba/kakao/callback")
def klba_kakao_callback():
    code = _klba_request.args.get("code") or ""
    state = _klba_request.args.get("state") or ""
    err = _klba_request.args.get("error") or ""
    back = _KLBA_WEB_ORIGIN + _KLBA_WEB_PATH
    if err:
        return _klba_redirect(back + "#klba_error=" + _klba_urlparse.quote("카카오 로그인이 취소됐어요."))
    if not _KLBA_KAKAO_ID:
        return _klba_redirect(back + "#klba_error=" + _klba_urlparse.quote("카카오 로그인이 아직 설정되지 않았어요."))
    if not code or not _klba_check_state(state):
        return _klba_redirect(back + "#klba_error=" + _klba_urlparse.quote("카카오 로그인 요청이 만료됐어요. 다시 시도해 주세요."))
    try:
        tok = _klba_requests.post(
            "https://kauth.kakao.com/oauth/token",
            data={
                "grant_type": "authorization_code",
                "client_id": _KLBA_KAKAO_ID,
                "redirect_uri": _klba_kakao_redirect_uri(),
                "code": code,
                **({"client_secret": _KLBA_KAKAO_SECRET} if _KLBA_KAKAO_SECRET else {}),
            },
            timeout=15,
        ).json()
        access = tok.get("access_token")
        if not access:
            raise ValueError("no access_token")
        info = _klba_requests.get(
            "https://kapi.kakao.com/v2/user/me",
            headers={"Authorization": "Bearer " + access},
            timeout=15,
        ).json()
        kakao_id = info.get("id")
        if not kakao_id:
            raise ValueError("no kakao id")
        profile = ((info.get("kakao_account") or {}).get("profile") or {})
        nickname = (profile.get("nickname") or "카카오팬").strip()[:20]
        row, ferr = _klba_find_user_by_kakao(kakao_id)
        if ferr:
            raise RuntimeError(ferr)
        if row and _klba_status_of(row) in ("pending", "on_hold", "blocked"):
            return _klba_redirect(back + "#klba_error=" + _klba_urlparse.quote(
                _KLBA_STATUS_BLOCK_MSG.get(_klba_status_of(row), "이용할 수 없는 계정이에요.")))
        created = False
        if not row:
            row, cerr = _klba_create_user("kakao_" + str(kakao_id), nickname, None, "일반",
                                          None, None, kakao_id=kakao_id, provider="kakao")
            if cerr:
                raise RuntimeError(cerr)
            created = True
        token = _klba_make_token(row)
        frag = "#klba_token=%s%s" % (_klba_urlparse.quote(token),
                                     "&klba_new=1" if created else "")
        return _klba_redirect(back + frag)
    except Exception:
        return _klba_redirect(back + "#klba_error=" + _klba_urlparse.quote(
            "카카오 로그인에 실패했어요. 잠시 후 다시 시도하거나 일반 회원가입을 이용해 주세요."))

# ── 📜 활동 증명서 3단계 결재 (klba_cert_requests) ─────────────────────────
#  결재선: 담당(작성자) → 부이사장 → 이사장(최종결재)
#  · 이사·사외이사·고문이 「📝 결재 올리기」를 누르면 담당은 곧바로 결재완료,
#    상태는 pending_vice(부이사장 결재 대기)로 올라간다.
#  · 부이사장이 「부이사장 결재」를 하면 부이사장 결재완료 → pending_president.
#    부이사장 본인이 작성자면 작성과 동시에 부이사장 결재완료 → pending_president.
#  · 이사장이 「최종결재」를 하면 이사장 결재완료 → approved(최종결재 완료).
#    이사장 본인이 직접 작성·발급하면 담당·부이사장(전결)·이사장(전결) 모두 결재완료 → 즉시 발급.
#  · 부이사장이 아예 공석(0명)일 때만 이사장이 pending_vice 도 전결할 수 있다.
#  · 반려: 부이사장은 pending_vice, 이사장은 pending_vice·pending_president.
#  · 용어: 증명서 결재 맥락에서는 '승인' 대신 '결재'. (회원 가입 승인은 회원 관리 맥락 그대로)
_KLBA_CERT_COLS = ("id,requester_id,requester_nick,requester_role,recipient_name,team_name,"
                   "issue_date,years,status,approved_by,approved_by_nick,approved_at,"
                   "reject_reason,created_at,"
                   "drafter_at,vice_status,vice_by,vice_nick,vice_at,"
                   "president_status,president_by,president_nick,president_at,"
                   "reject_by,reject_by_nick,reject_at,reject_stage,"
                   "issued_count,first_issued_at,last_issued_at,last_issued_by,last_issued_nick")
_KLBA_CERT_STATUSES = ["pending_vice", "pending_president", "approved", "rejected"]
_KLBA_CERT_LABELS = {
    "pending_vice": "부이사장 결재 대기",
    "pending_president": "이사장 최종결재 대기",
    "approved": "최종결재 완료",
    "rejected": "반려",
}
# 예전 2단계(승인/반려) 행 호환 — pending 은 부이사장 결재 대기로 읽는다
_KLBA_CERT_LEGACY = {"pending": "pending_vice"}
# 결재를 올릴 수 있는 등급(이사급) — 회원 관리·가입 승인은 이사장·부이사장만
_KLBA_CERT_REQUEST_ROLES = ["이사", "사외이사", "고문", "부이사장", "이사장"]


def _klba_cert_years(raw):
    """'2025,2026' 또는 [2025,2026] → '2025,2026' (2025·2026 밖의 값은 버린다)."""
    if isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        items = str(raw or "").replace(" ", "").split(",")
    have = set()
    for it in items:
        try:
            y = int(str(it).strip())
        except Exception:
            continue
        if y in (2025, 2026):
            have.add(y)
    if not have:
        have = {2025, 2026}
    return ",".join(str(y) for y in sorted(have))


def _klba_cert_status(row):
    """저장된 status 를 지금 4단계 중 하나로 읽는다(예전 pending → pending_vice)."""
    s = (row or {}).get("status") or ""
    s = _KLBA_CERT_LEGACY.get(s, s)
    return s if s in _KLBA_CERT_STATUSES else "pending_vice"


def _klba_cert_vice_vacant():
    """부이사장이 아예 0명인지 — 공석일 때만 이사장이 부이사장 결재를 전결할 수 있다."""
    n, err = _klba_count_role("부이사장")
    if err:
        return False          # 확인이 안 되면 전결을 허용하지 않는다(안전장치)
    return (n or 0) == 0


def _klba_cert_doc_no(row):
    """발급 히스토리·A4 증명서 상단에 쓰는 문서번호 — 증명KLBA-제YYYY-MMDD-NNN (NNN = 접수번호)."""
    issue = str((row or {}).get("issue_date") or "")
    m = _klba_re.match(r"^(\d{4})-(\d{2})-(\d{2})$", issue)
    y, md = (m.group(1), m.group(2) + m.group(3)) if m else ("0000", "0000")
    try:
        num = int((row or {}).get("id") or 0)
    except Exception:
        num = 0
    return "증명KLBA-제%s-%s-%03d" % (y, md, num)


def _klba_cert_view(row):
    if not row:
        return None
    out = dict(row)
    try:
        out["issued_count"] = int(out.get("issued_count") or 0)
    except Exception:
        out["issued_count"] = 0
    out["issued"] = out["issued_count"] > 0
    out["doc_no"] = _klba_cert_doc_no(out)
    years = _klba_cert_years(out.get("years"))
    out["years"] = years
    out["year_list"] = [int(y) for y in years.split(",") if y]
    st = _klba_cert_status(out)
    out["status"] = st
    out["status_label"] = _KLBA_CERT_LABELS.get(st, st)
    out["requester_role"] = _klba_norm_role(out.get("requester_role"))
    out["is_final"] = (st == "approved")
    out["is_rejected"] = (st == "rejected")
    # 단계별 상태 — 화면의 [담당 ✓] → [부이사장 ⏳/✓] → [이사장 🔒/⏳/✓] 결재선 박스가 그대로 쓴다
    vice_raw = (out.get("vice_status") or "").strip()
    pres_raw = (out.get("president_status") or "").strip()
    if not vice_raw:      # 예전 2단계 행 호환
        vice_raw = "approved" if st in ("approved", "pending_president") else "waiting"
    if not pres_raw:
        pres_raw = "approved" if st == "approved" else "waiting"
    if st == "pending_president":
        vice_state = "done"
    elif st == "pending_vice":
        vice_state = "wait"
    elif st == "approved":
        vice_state = "done"
    elif st == "rejected":
        vice_state = "reject" if (out.get("reject_stage") or "") == "vice" else "done"
    elif vice_raw in ("approved", "skipped"):
        vice_state = "done"
    else:
        vice_state = "lock"
    if st == "approved":
        pres_state = "done"
    elif st == "pending_president":
        pres_state = "wait"
    elif st == "rejected" and (out.get("reject_stage") or "") == "president":
        pres_state = "reject"
    else:
        pres_state = "lock"
    out["vice_status"] = vice_raw
    out["president_status"] = pres_raw
    out["stages"] = {
        "drafter": {"state": "done", "nick": out.get("requester_nick") or "",
                    "role": out["requester_role"],
                    "at": out.get("drafter_at") or out.get("created_at")},
        "vice": {"state": vice_state, "nick": out.get("vice_nick") or "",
                 "at": out.get("vice_at"), "note": ("전결" if vice_raw == "skipped" else "")},
        "president": {"state": pres_state, "nick": out.get("president_nick") or "",
                      "at": out.get("president_at")},
    }
    return out


def _klba_cert_list(actor_row, all_requests=False):
    if _KLBA_USE_SB:
        params = {"select": _KLBA_CERT_COLS, "order": "id.desc", "limit": "200"}
        if not all_requests:
            params["requester_id"] = "eq.%s" % int(actor_row.get("id"))
        rows, err = _klba_sb("GET", "klba_cert_requests", params=params)
        if err:
            return None, err
        return rows or [], None
    conn = _klba_db()
    if all_requests:
        rows = conn.execute("SELECT " + _KLBA_CERT_COLS + " FROM klba_cert_requests "
                            "ORDER BY id DESC LIMIT 200").fetchall()
    else:
        rows = conn.execute("SELECT " + _KLBA_CERT_COLS + " FROM klba_cert_requests "
                            "WHERE requester_id = ? ORDER BY id DESC LIMIT 200",
                            (int(actor_row.get("id")),)).fetchall()
    conn.close()
    cols = [c for c in _KLBA_CERT_COLS.split(",")]
    return [dict(zip(cols, r)) for r in rows], None


def _klba_cert_add(actor_row, payload):
    data = {
        "requester_id": int(actor_row.get("id")),
        "requester_nick": (actor_row.get("nickname") or "")[:40],
        "requester_role": _klba_norm_role(actor_row.get("role_name")),
        "recipient_name": payload["recipient_name"],
        "team_name": payload["team_name"],
        "issue_date": payload["issue_date"],
        "years": payload["years"],
        "status": payload["status"],
        "approved_by": payload.get("approved_by"),
        "approved_by_nick": payload.get("approved_by_nick"),
        "approved_at": payload.get("approved_at"),
        "reject_reason": payload.get("reject_reason"),
        "drafter_at": payload.get("drafter_at"),
        "vice_status": payload.get("vice_status") or "waiting",
        "vice_by": payload.get("vice_by"),
        "vice_nick": payload.get("vice_nick"),
        "vice_at": payload.get("vice_at"),
        "president_status": payload.get("president_status") or "waiting",
        "president_by": payload.get("president_by"),
        "president_nick": payload.get("president_nick"),
        "president_at": payload.get("president_at"),
        "reject_by": payload.get("reject_by"),
        "reject_by_nick": payload.get("reject_by_nick"),
        "reject_at": payload.get("reject_at"),
        "reject_stage": payload.get("reject_stage"),
        "issued_count": payload.get("issued_count") or 0,
        "first_issued_at": payload.get("first_issued_at"),
        "last_issued_at": payload.get("last_issued_at"),
        "last_issued_by": payload.get("last_issued_by"),
        "last_issued_nick": payload.get("last_issued_nick"),
    }
    if _KLBA_USE_SB:
        rows, err = _klba_sb("POST", "klba_cert_requests", payload=data, prefer="return=representation")
        if err:
            return None, err
        return (rows[0] if rows else None), None
    conn = _klba_db()
    keys = list(data.keys())
    cur = conn.execute(
        "INSERT INTO klba_cert_requests (" + ", ".join(keys) + ") "
        "VALUES (" + ", ".join("?" for _ in keys) + ")",
        tuple(data[k] for k in keys))
    new_id = cur.lastrowid
    conn.commit()
    row = conn.execute("SELECT " + _KLBA_CERT_COLS + " FROM klba_cert_requests WHERE id = ?",
                       (new_id,)).fetchone()
    conn.close()
    cols = [c for c in _KLBA_CERT_COLS.split(",")]
    return (dict(zip(cols, row)) if row else None), None


def _klba_cert_get(req_id):
    if _KLBA_USE_SB:
        rows, err = _klba_sb("GET", "klba_cert_requests",
                             params={"id": "eq.%s" % int(req_id), "select": _KLBA_CERT_COLS, "limit": "1"})
        if err:
            return None, err
        return (rows[0] if rows else None), None
    conn = _klba_db()
    row = conn.execute("SELECT " + _KLBA_CERT_COLS + " FROM klba_cert_requests WHERE id = ?",
                       (int(req_id),)).fetchone()
    conn.close()
    if not row:
        return None, None
    cols = [c for c in _KLBA_CERT_COLS.split(",")]
    return dict(zip(cols, row)), None


def _klba_cert_set(req_id, fields):
    if _KLBA_USE_SB:
        rows, err = _klba_sb("PATCH", "klba_cert_requests",
                             params={"id": "eq.%s" % int(req_id)}, payload=fields,
                             prefer="return=representation")
        if err:
            return None, err
        return (rows[0] if rows else None), None
    conn = _klba_db()
    sets = ", ".join("%s = ?" % k for k in fields)
    conn.execute("UPDATE klba_cert_requests SET " + sets + " WHERE id = ?",
                 tuple(fields.values()) + (int(req_id),))
    conn.commit()
    row = conn.execute("SELECT " + _KLBA_CERT_COLS + " FROM klba_cert_requests WHERE id = ?",
                       (int(req_id),)).fetchone()
    conn.close()
    cols = [c for c in _KLBA_CERT_COLS.split(",")]
    return (dict(zip(cols, row)) if row else None), None


def _klba_cert_actor():
    """로그인한 회원을 DB에서 다시 확인한다(증명서 결재 공통)."""
    token = _klba_token_user()
    if not token:
        return None, (_klba_jsonify(ok=False, error="로그인이 필요해요.", login_required=True), 401)
    row, err = _klba_get_user(token.get("kuid"))
    if err:
        return None, (_klba_jsonify(ok=False, error="회원 정보를 확인하지 못했어요."), 502)
    if not row:
        return None, (_klba_jsonify(ok=False, error="로그인이 필요해요.", login_required=True), 401)
    denied = _klba_status_denied(row)
    if denied:
        return None, denied
    return row, None


def _klba_cert_payload(body):
    name = _klba_re.sub(r"\s+", " ", str(body.get("recipient_name") or "")).strip()[:20]
    team = _klba_re.sub(r"\s+", " ", str(body.get("team_name") or "")).strip()[:16]
    issue = str(body.get("issue_date") or "").strip()
    if len(name) < 1:
        return None, "수신자 이름을 입력해 주세요."
    if not team:
        team = "기획팀"
    if not _klba_re.match(r"^\d{4}-\d{2}-\d{2}$", issue):
        return None, "발급일자를 골라 주세요."
    return {
        "recipient_name": name,
        "team_name": team,
        "issue_date": issue,
        "years": _klba_cert_years(body.get("years")),
    }, None


@app.get("/api/klba/cert/list")
def klba_cert_list():
    actor, fail = _klba_cert_actor()
    if fail:
        return fail
    role = _klba_norm_role(actor.get("role_name"))
    is_admin = role in _KLBA_ADMIN_ROLES
    can_request = role in _KLBA_CERT_REQUEST_ROLES
    if (_klba_request.args.get("scope") or "") == "history":
        return klba_cert_history()
    scope_all = is_admin and (_klba_request.args.get("scope") or "") == "all"
    if not can_request:
        return _klba_jsonify(ok=False, error="증명서 결재는 이사급(이사·사외이사·고문·부이사장·이사장)만 볼 수 있어요."), 403
    rows, err = _klba_cert_list(actor, all_requests=scope_all)
    if err:
        return _klba_jsonify(ok=False, error="결재 문서 목록을 불러오지 못했어요."), 502
    vacant = _klba_cert_vice_vacant()
    return _klba_jsonify(
        ok=True,
        requests=[_klba_cert_view(r) for r in (rows or [])],
        me=actor.get("id"),
        me_nick=actor.get("nickname") or "",
        actor_role=role,
        can_request=can_request,
        can_approve=is_admin,
        can_vice=(role == "부이사장"),
        can_final=(role == "이사장"),
        can_self_issue=(role == "이사장"),   # 직접 작성 즉시 발급(전결)은 이사장만
        vice_vacant=vacant,                  # 부이사장 공석 여부 — 공석일 때만 이사장 전결 안내
        scope="all" if scope_all else "mine",
        statuses=_KLBA_CERT_STATUSES,
        status_labels=_KLBA_CERT_LABELS,
    )


@app.post("/api/klba/cert/request")
def klba_cert_request():
    actor, fail = _klba_cert_actor()
    if fail:
        return fail
    role = _klba_norm_role(actor.get("role_name"))
    if role not in _KLBA_CERT_REQUEST_ROLES:
        return _klba_jsonify(ok=False, error="증명서 결재 올리기는 이사급만 할 수 있어요."), 403
    data, msg = _klba_cert_payload(_klba_request.get_json(silent=True) or {})
    if msg:
        return _klba_jsonify(ok=False, error=msg), 400
    now = _klba_now_iso()
    nick = actor.get("nickname") or ""
    uid = actor.get("id")
    data["drafter_at"] = now                 # 1단계 담당(작성자)은 올리는 순간 결재완료
    data["vice_status"] = "waiting"
    data["president_status"] = "waiting"
    if role == "이사장":
        # 이사장 본인이 직접 작성·발급 → 담당·부이사장(전결)·이사장(전결) 모두 결재완료, 즉시 발급 가능
        #   자동 생성 + 자동 최종결재 + 발급 기록(issued_count=1)까지 한 번에 남긴다.
        data.update({
            "status": "approved",
            "vice_status": "skipped", "vice_by": uid, "vice_nick": nick, "vice_at": now,
            "president_status": "approved", "president_by": uid, "president_nick": nick, "president_at": now,
            "approved_by": uid, "approved_by_nick": nick, "approved_at": now,
            "issued_count": 1, "first_issued_at": now, "last_issued_at": now,
            "last_issued_by": uid, "last_issued_nick": nick,
        })
        stage = "president"
    elif role == "부이사장":
        # 부이사장 본인이 작성자 → 담당 + 부이사장 결재완료, 이사장 최종결재 대기로 올라간다
        data.update({
            "status": "pending_president",
            "vice_status": "approved", "vice_by": uid, "vice_nick": nick, "vice_at": now,
        })
        stage = "vice"
    else:
        data["status"] = "pending_vice"
        stage = None
    row, err = _klba_cert_add(actor, data)
    if err:
        return _klba_jsonify(ok=False, error="결재 문서를 저장하지 못했어요."), 502
    return _klba_jsonify(ok=True, request=_klba_cert_view(row),
                         auto_stage=stage, auto_approved=(stage == "president")), 201


@app.post("/api/klba/cert/vice-approve")
def klba_cert_vice_approve():
    """2단계 — 부이사장 1차 결재: pending_vice → pending_president."""
    actor, fail = _klba_cert_actor()
    if fail:
        return fail
    role = _klba_norm_role(actor.get("role_name"))
    body = _klba_request.get_json(silent=True) or {}
    try:
        req_id = int(body.get("id"))
    except Exception:
        return _klba_jsonify(ok=False, error="부이사장 결재할 문서를 골라 주세요."), 400
    if role != "부이사장":
        return _klba_jsonify(ok=False, error="부이사장 결재는 부이사장만 할 수 있어요."), 403
    row, err = _klba_cert_get(req_id)
    if err:
        return _klba_jsonify(ok=False, error="결재 문서를 불러오지 못했어요."), 502
    if not row:
        return _klba_jsonify(ok=False, error="해당 결재 문서를 찾을 수 없어요."), 404
    st = _klba_cert_status(row)
    if st != "pending_vice":
        return _klba_jsonify(
            ok=False,
            error="부이사장 결재 대기 상태인 문서만 부이사장 결재를 할 수 있어요(지금: %s)." % _KLBA_CERT_LABELS.get(st, st),
        ), 409
    now = _klba_now_iso()
    nick = actor.get("nickname") or ""
    updated, uerr = _klba_cert_set(req_id, {
        "status": "pending_president",
        "vice_status": "approved",
        "vice_by": actor.get("id"),
        "vice_nick": nick,
        "vice_at": now,
        "reject_reason": None,
    })
    if uerr:
        return _klba_jsonify(ok=False, error="부이사장 결재 처리에 실패했어요."), 502
    return _klba_jsonify(ok=True, request=_klba_cert_view(updated),
                         message="부이사장 결재 완료 — 이사장 최종결재 대기로 올라갔어요.")


@app.post("/api/klba/cert/final-approve")
def klba_cert_final_approve():
    """3단계 — 이사장 최종결재: pending_president → approved.
    부이사장이 공석(0명)일 때만 pending_vice 도 담당·부이사장(전결)·이사장(전결)로 한 번에 마친다."""
    actor, fail = _klba_cert_actor()
    if fail:
        return fail
    role = _klba_norm_role(actor.get("role_name"))
    body = _klba_request.get_json(silent=True) or {}
    try:
        req_id = int(body.get("id"))
    except Exception:
        return _klba_jsonify(ok=False, error="최종결재할 문서를 골라 주세요."), 400
    if role != "이사장":
        return _klba_jsonify(ok=False, error="최종결재는 이사장만 할 수 있어요."), 403
    row, err = _klba_cert_get(req_id)
    if err:
        return _klba_jsonify(ok=False, error="결재 문서를 불러오지 못했어요."), 502
    if not row:
        return _klba_jsonify(ok=False, error="해당 결재 문서를 찾을 수 없어요."), 404
    st = _klba_cert_status(row)
    now = _klba_now_iso()
    nick = actor.get("nickname") or ""
    uid = actor.get("id")
    if st == "pending_president":
        fields = {
            "status": "approved",
            "president_status": "approved", "president_by": uid, "president_nick": nick, "president_at": now,
            "approved_by": uid, "approved_by_nick": nick, "approved_at": now,
        }
        message = "최종결재 완료 — 이제 작성한 이사가 A4 증명서로 발급할 수 있어요."
        shortcut = False
    elif st == "pending_vice":
        if not _klba_cert_vice_vacant():
            return _klba_jsonify(
                ok=False,
                error="아직 부이사장 1차 결재 전이에요. 부이사장이 결재하면 이사장 최종결재로 올라가요.",
            ), 409
        # 부이사장 공석 — 이사장 전결(담당·부이사장·이사장 모두 결재완료)
        fields = {
            "status": "approved",
            "vice_status": "skipped", "vice_by": uid, "vice_nick": nick, "vice_at": now,
            "president_status": "approved", "president_by": uid, "president_nick": nick, "president_at": now,
            "approved_by": uid, "approved_by_nick": nick, "approved_at": now,
        }
        message = "부이사장이 공석이라 이사장이 1차 결재까지 전결했어요 — 최종결재 완료."
        shortcut = True
    else:
        return _klba_jsonify(
            ok=False,
            error="최종결재할 수 없는 상태예요(%s)." % _KLBA_CERT_LABELS.get(st, st),
        ), 409
    updated, uerr = _klba_cert_set(req_id, fields)
    if uerr:
        return _klba_jsonify(ok=False, error="최종결재 처리에 실패했어요."), 502
    return _klba_jsonify(ok=True, request=_klba_cert_view(updated),
                         message=message, vice_vacant_shortcut=shortcut)


@app.post("/api/klba/cert/approve")
def klba_cert_approve():
    """예전 클라이언트 호환 — 지금 등급·단계에 맞는 결재로 넘긴다.
    부이사장 → 부이사장 결재 / 이사장 → 최종결재(부이사장 공석 시 전결 포함)."""
    actor, fail = _klba_cert_actor()
    if fail:
        return fail
    role = _klba_norm_role(actor.get("role_name"))
    if role == "부이사장":
        return klba_cert_vice_approve()
    if role == "이사장":
        return klba_cert_final_approve()
    return _klba_jsonify(ok=False, error="결재는 부이사장·이사장만 할 수 있어요."), 403


@app.post("/api/klba/cert/reject")
def klba_cert_reject():
    actor, fail = _klba_cert_actor()
    if fail:
        return fail
    role = _klba_norm_role(actor.get("role_name"))
    if role not in _KLBA_ADMIN_ROLES:
        return _klba_jsonify(ok=False, error="반려는 부이사장·이사장만 할 수 있어요."), 403
    body = _klba_request.get_json(silent=True) or {}
    try:
        req_id = int(body.get("id"))
    except Exception:
        return _klba_jsonify(ok=False, error="반려할 문서를 골라 주세요."), 400
    reason = _klba_re.sub(r"\s+", " ", str(body.get("reason") or "")).strip()[:120]
    row, err = _klba_cert_get(req_id)
    if err:
        return _klba_jsonify(ok=False, error="결재 문서를 불러오지 못했어요."), 502
    if not row:
        return _klba_jsonify(ok=False, error="해당 결재 문서를 찾을 수 없어요."), 404
    st = _klba_cert_status(row)
    if st == "pending_vice":
        stage = "vice"            # 부이사장·이사장 모두 반려할 수 있다
    elif st == "pending_president":
        if role != "이사장":
            return _klba_jsonify(ok=False, error="이사장 최종결재 대기 문서는 이사장만 반려할 수 있어요."), 403
        stage = "president"
    else:
        return _klba_jsonify(
            ok=False,
            error="결재 대기 중인 문서만 반려할 수 있어요(지금: %s)." % _KLBA_CERT_LABELS.get(st, st),
        ), 409
    updated, uerr = _klba_cert_set(req_id, {
        "status": "rejected",
        "reject_stage": stage,
        "reject_by": actor.get("id"),
        "reject_by_nick": actor.get("nickname") or "",
        "reject_at": _klba_now_iso(),
        "reject_reason": reason or None,
    })
    if uerr:
        return _klba_jsonify(ok=False, error="반려 처리에 실패했어요."), 502
    return _klba_jsonify(ok=True, request=_klba_cert_view(updated))


def _klba_cert_history_rows():
    """결재완료(approved)이면서 실제로 한 번 이상 발급(issued_count>0)된 전체 내역."""
    if _KLBA_USE_SB:
        rows, err = _klba_sb("GET", "klba_cert_requests",
                             params={"select": _KLBA_CERT_COLS, "status": "eq.approved",
                                     "order": "id.desc", "limit": "300"})
        if err:
            return None, err
        out = [dict(r) for r in (rows or []) if int(r.get("issued_count") or 0) > 0]
    else:
        conn = _klba_db()
        rows = conn.execute(
            "SELECT " + _KLBA_CERT_COLS + " FROM klba_cert_requests "
            "WHERE status = 'approved' AND COALESCE(issued_count, 0) > 0 "
            "ORDER BY COALESCE(last_issued_at, '') DESC, id DESC LIMIT 300").fetchall()
        conn.close()
        cols = [c for c in _KLBA_CERT_COLS.split(",")]
        out = [dict(zip(cols, r)) for r in rows]

    def _sort_key(r):
        return (str(r.get("last_issued_at") or ""), int(r.get("id") or 0))

    out.sort(key=_sort_key, reverse=True)
    return out, None


@app.post("/api/klba/cert/issue")
def klba_cert_issue():
    """실제 발급(A4 이미지 저장) 기록 — 최종결재 완료(approved) 문서만.
    권한: 작성자 본인 또는 이사장·부이사장. issued_count + 1, 최초/최종 발급일시 갱신."""
    actor, fail = _klba_cert_actor()
    if fail:
        return fail
    role = _klba_norm_role(actor.get("role_name"))
    if role not in _KLBA_CERT_REQUEST_ROLES:
        return _klba_jsonify(ok=False, error="증명서 발급은 이사급만 할 수 있어요."), 403
    body = _klba_request.get_json(silent=True) or {}
    try:
        req_id = int(body.get("id"))
    except Exception:
        return _klba_jsonify(ok=False, error="발급 기록을 남길 문서를 골라 주세요."), 400
    row, err = _klba_cert_get(req_id)
    if err:
        return _klba_jsonify(ok=False, error="결재 문서를 불러오지 못했어요."), 502
    if not row:
        return _klba_jsonify(ok=False, error="해당 결재 문서를 찾을 수 없어요."), 404
    st = _klba_cert_status(row)
    if st != "approved":
        return _klba_jsonify(
            ok=False,
            error="최종결재 완료된 문서만 발급할 수 있어요(지금: %s)." % _KLBA_CERT_LABELS.get(st, st),
        ), 409
    is_admin = role in _KLBA_ADMIN_ROLES
    is_drafter = str(row.get("requester_id")) == str(actor.get("id"))
    if not (is_admin or is_drafter):
        return _klba_jsonify(ok=False, error="발급 기록은 작성자 본인 또는 이사장·부이사장만 남길 수 있어요."), 403
    now = _klba_now_iso()
    try:
        count = int(row.get("issued_count") or 0) + 1
    except Exception:
        count = 1
    updated, uerr = _klba_cert_set(req_id, {
        "issued_count": count,
        "first_issued_at": row.get("first_issued_at") or now,
        "last_issued_at": now,
        "last_issued_by": actor.get("id"),
        "last_issued_nick": actor.get("nickname") or "",
    })
    if uerr:
        return _klba_jsonify(ok=False, error="발급 기록을 저장하지 못했어요."), 502
    return _klba_jsonify(ok=True, request=_klba_cert_view(updated), issued_count=count)


@app.get("/api/klba/cert/history")
def klba_cert_history():
    """📚 발급 히스토리 — 이사장·부이사장·이사(사외이사·고문 포함) 모두 조회.
    최종결재 완료(approved)이면서 실제 발급된(issued_count>0) 내역만 보인다.
    결재 진행 중인 남의 pending_* / rejected 문서는 여기에 나오지 않는다."""
    actor, fail = _klba_cert_actor()
    if fail:
        return fail
    role = _klba_norm_role(actor.get("role_name"))
    if role not in _KLBA_CERT_REQUEST_ROLES:
        return _klba_jsonify(ok=False, error="발급 히스토리는 이사급(이사·사외이사·고문·부이사장·이사장)만 볼 수 있어요."), 403
    rows, err = _klba_cert_history_rows()
    if err:
        return _klba_jsonify(ok=False, error="발급 히스토리를 불러오지 못했어요."), 502
    hist = [_klba_cert_view(r) for r in (rows or [])]
    return _klba_jsonify(
        ok=True,
        history=hist,
        requests=hist,
        count=len(hist),
        actor_role=role,
        statuses=_KLBA_CERT_STATUSES,
        status_labels=_KLBA_CERT_LABELS,
    )
