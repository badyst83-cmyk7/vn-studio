import html
import json
import os
import re
import sqlite3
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
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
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
    conn.commit()
    return conn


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
    if isinstance(sid, int):
        conn = get_db()
        conn.execute(
            "UPDATE songs SET lyrics_json = ?, idioms_json = ? WHERE id = ?",
            (json.dumps(lyrics, ensure_ascii=False), json.dumps(idioms, ensure_ascii=False), sid),
        )
        conn.commit()
        conn.close()
    return jsonify(ok=True, lyrics=lyrics, idioms=idioms)


@app.post("/api/delete")
def delete_song():
    body = request.get_json(silent=True) or {}
    sid = body.get("id")
    if isinstance(sid, int):
        conn = get_db()
        conn.execute("DELETE FROM songs WHERE id = ?", (sid,))
        conn.commit()
        conn.close()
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

    conn = get_db()
    cur = conn.execute(
        "INSERT INTO songs (url, title, artist, lyrics_json, idioms_json) VALUES (?, ?, ?, ?, ?)",
        (yt_url, title, artist, json.dumps(lyrics, ensure_ascii=False), json.dumps(idioms, ensure_ascii=False)),
    )
    song_id = cur.lastrowid
    conn.commit()
    conn.close()

    title_ko = translate_batch_vi_to_ko([title])[0] if title else ""
    return jsonify(
        ok=True,
        song={
            "id": song_id,
            "url": yt_url,
            "title": title,
            "title_ko": title_ko,
            "artist": artist,
            "lyrics": lyrics,
            "idioms": idioms,
        },
    )
