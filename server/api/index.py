import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import sqlite3
import time
import urllib.parse
from collections import Counter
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
    conn.execute(
        "CREATE TABLE IF NOT EXISTS vn_chat_messages ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, nickname TEXT, kind TEXT, "
        "body TEXT, song_json TEXT, created_at DATETIME DEFAULT CURRENT_TIMESTAMP)"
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
            params={"email": "eq." + ident, "select": "id,email,nickname,password_hash", "limit": "1"},
        )
        if err:
            return None, err
        return (rows[0] if rows else None), None
    conn = get_db()
    row = conn.execute(
        "SELECT id, email, nickname, password_hash FROM vn_users WHERE email = ?", (ident,)
    ).fetchone()
    conn.close()
    if not row:
        return None, None
    return {"id": row[0], "email": row[1], "nickname": row[2], "password_hash": row[3]}, None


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


def store_create_user(ident, nickname, pw_hash):
    if USE_SUPABASE:
        rows, err = sb_request(
            "POST", "vn_users",
            payload={"email": ident, "nickname": nickname or None, "password_hash": pw_hash},
            prefer="return=representation",
        )
        if err:
            return None, err
        return (rows[0] if rows else None), None
    conn = get_db()
    try:
        cur = conn.execute(
            "INSERT INTO vn_users (email, nickname, password_hash) VALUES (?, ?, ?)",
            (ident, nickname or None, pw_hash),
        )
        conn.commit()
        uid = cur.lastrowid
    except sqlite3.IntegrityError:
        conn.close()
        return None, "duplicate"
    conn.close()
    return {"id": uid, "email": ident, "nickname": nickname or None}, None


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


@app.post("/api/ai_chat")
def ai_chat():
    body = request.get_json(silent=True) or {}
    relation = (body.get("relation") or "틱톡 팬 ↔ 한국 가수").strip()
    situation = (body.get("situation") or "틱톡 라이브 소통").strip()
    my_role = (body.get("my_role") or "한국 보컬 케이").strip()
    ai_role = (body.get("ai_role") or "베트남 팬").strip()
    user_text = (body.get("user_text") or "").strip()
    turn_idx = int(body.get("turn_idx") or 0)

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
        return txt

    def vi_to_ko(txt):
        return translate_batch_vi_to_ko([txt])[0] if txt else ""

    # Scenario script pools tailored by situation keyword
    if "공연" in situation or "미팅" in situation or "기획" in relation:
        ai_turns = [
            ("Chào anh Kei! Tôi rất ấn tượng với giọng hát của anh. Anh có kế hoạch biểu diễn ở Việt Nam chưa?", "케이 님 안녕하세요! 목소리가 정말 인상적이에요. 베트남 공연 계획 있으신가요?"),
            ("Nếu chúng tôi mời anh hát khách mời tại TP.HCM tháng sau, anh thấy thế nào?", "다음 달 호치민 무대에 게스트로 초대하면 어떠실까요?"),
            ("Tuyệt vời! Anh muốn hát bài tiếng Việt nào trên sân khấu cùng khán giả?", "좋아요! 무대에서 관객들과 어떤 베트남 노래를 부르고 싶으세요?"),
        ]
        hints = [
            ("Tôi rất sẵn sàng! Nếu có cơ hội, tôi muốn hát ở Sài Gòn.", "저는 준비되어 있어요! 기회가 되면 사이공에서 노래하고 싶어요."),
            ("Chúng ta có thể bàn thêm về lịch trình và bài hát nhé.", "일정과 곡에 대해 더 이야기 나눠볼 수 있어요."),
        ]
    elif "카페" in situation or "식당" in situation or "주문" in situation:
        ai_turns = [
            ("Xin chào quý khách! Hôm nay anh muốn dùng món gì ạ?", "어서 오세요 손님! 오늘 어떤 메뉴 드시겠어요?"),
            ("Dạ có ngay ạ! Anh muốn uống ít đá hay bình thường ạ?", "네 바로 준비해 드릴게요! 얼음은 적게 드릴까요, 보통으로 드릴까요?"),
            ("Tổng cộng của anh hết năm mươi nghìn đồng. Anh dùng tiền mặt hay chuyển khoản?", "총 5만 동입니다. 현금으로 하시겠어요, 계좌이체로 하시겠어요?"),
        ]
        hints = [
            ("Cho tôi một ly cà phê sữa đá ít ngọt nhé.", "연유 아이스 커피 덜 달게 한 잔 주세요."),
            ("Tôi trả bằng tiền mặt. Cảm ơn bạn!", "현금으로 계산할게요. 감사합니다!"),
        ]
    else:
        ai_turns = [
            ("Chào anh Kei! Hôm nay anh khỏe không? Tối nay anh định hát bài gì thế?", "케이 오빠 안녕하세요! 오늘 컨디션 어떠세요? 오늘 밤엔 무슨 노래 부르실 거예요?"),
            ("Em thích nghe giọng trầm ấm của anh lắm! Anh học tiếng Việt lâu chưa?", "오빠의 중저음 따뜻한 목소리 너무 좋아요! 베트남어 배우신 지 오래됐나요?"),
            ("Bao giờ anh ra bài hát tiếng Việt mới vậy? Tụi em hóng lắm luôn!", "언제 새 베트남어 곡 나오나요? 저희 진짜 손꼽아 기다리고 있어요!"),
        ]
        hints = [
            ("Hôm nay tôi rất vui! Cảm ơn bạn đã vào xem live nhé.", "오늘 기분 정말 좋아요! 라이브 보러 와줘서 고마워요."),
            ("Tôi đang luyện hát mỗi ngày để sớm ra mắt bài mới.", "신곡을 빨리 내려고 매일 노래 연습하고 있어요."),
        ]

    if user_text == "__START__":
        vi, ko = ai_turns[0]
        return jsonify(
            ok=True,
            feedback="",
            better_vi="",
            better_ko="",
            hints=hints,
            reply_vi=vi,
            reply_ko=ko,
        )

    is_dont_know = any(k in user_text.lower() for k in ("모르겠", "힌트", "모름", "어떻게", "도와줘", "hint", "help", "?")) and len(user_text) < 20
    if is_dont_know:
        return jsonify(
            ok=True,
            feedback="💡 괜찮아! 이럴 땐 아래 추천 문장 중 하나를 눌러서 소리 먼저 듣고 그대로 따라 말해 봐!",
            better_vi=hints[0][0],
            better_ko=hints[0][1],
            hints=hints,
            reply_vi="",
            reply_ko="",
        )

    has_ko = bool(re.search(r"[가-힣]", user_text))
    if has_ko:
        converted = ko_to_vi(user_text)
        feedback = f"🗣️ 방금 한국어로 말한 내용을 베트남어로 바꾸면 이렇게 표현할 수 있어! (성조 살려서 소리 내어 따라 읽어 봐!)"
        better_vi = converted
        better_ko = user_text
    else:
        back_ko = vi_to_ko(user_text)
        polished = ko_to_vi(back_ko) if back_ko else user_text
        if polished.lower().strip(".!? ") == user_text.lower().strip(".!? "):
            feedback = f"👏 자연스러운 베트남어 문장이야! ('{back_ko}') 끝 성조만 또렷하게 마무리하면 완벽해."
            better_vi = user_text + (" nhé!" if "nhé" not in user_text.lower() else "")
            better_ko = back_ko
        else:
            feedback = f"👍 뜻은 잘 통했어! ('{back_ko}') 원어민처럼 더 자연스럽게 다듬으면 아래 문장도 좋아."
            better_vi = polished
            better_ko = back_ko

    nxt = ai_turns[(turn_idx + 1) % len(ai_turns)]
    return jsonify(
        ok=True,
        feedback=feedback,
        better_vi=better_vi,
        better_ko=better_ko,
        hints=hints,
        reply_vi=nxt[0],
        reply_ko=nxt[1],
    )


# ── 회원가입 / 로그인 ──────────────────────────────────────────────────────
def _auth_response(user_row, created=False):
    user = {
        "id": user_row.get("id"),
        "email": user_row.get("email"),
        "nickname": user_row.get("nickname") or "",
    }
    return jsonify(ok=True, token=make_token(user), user=user, created=created,
                   storage="supabase" if USE_SUPABASE else "local")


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

    row, err = store_create_user(ident, nickname, hash_password(password))
    if err:
        if "duplicate" in err or "23505" in err or "409" in err:
            return jsonify(ok=False, error="이미 가입된 아이디예요. 로그인해 주세요."), 409
        return jsonify(ok=False, error="가입을 처리하지 못했어요. 잠시 뒤 다시 시도해 주세요."), 502
    return _auth_response(row, created=True)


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


@app.get("/api/tts")
def tts():
    q = (request.args.get("q") or "").strip()[:180]
    lang = (request.args.get("lang") or "vi").strip()
    if lang not in ("vi", "ko", "en"):
        lang = "vi"
    if not q:
        return Response(b"", status=400)
    key = f"{lang}:{q}"
    conn = get_db()
    row = conn.execute("SELECT mp3 FROM tts_cache WHERE k = ?", (key,)).fetchone()
    if row and row[0]:
        conn.close()
        return Response(row[0], mimetype="audio/mpeg")
    try:
        r = requests.get(
            "https://translate.google.com/translate_tts",
            params={"ie": "UTF-8", "client": "tw-ob", "tl": lang, "q": q},
            headers=UA,
            timeout=6,
        )
        if r.status_code == 200 and len(r.content) > 200:
            conn.execute("INSERT OR REPLACE INTO tts_cache (k, mp3) VALUES (?, ?)", (key, r.content))
            conn.commit()
            conn.close()
            return Response(r.content, mimetype="audio/mpeg")
    except Exception:
        pass
    conn.close()
    return Response(b"", status=502)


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
