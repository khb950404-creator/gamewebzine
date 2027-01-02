"""인스타그램 자동 게시 (Instagram API with Instagram Login).

  python ig_post.py prepare   # 올릴 기사 고르고 캐러셀 이미지를 site/ig/ 에 생성 (사이트 배포 전에)
  python ig_post.py publish   # 배포된 이미지 주소로 캐러셀 게시 (사이트 배포 후에)
  python ig_post.py check     # 토큰·계정 확인 (data/state.json 에 기록)

환경변수: IG_ACCESS_TOKEN, IG_USER_ID (GitHub Secrets)
          IG_ENABLED=1 일 때만 실제 게시 (기본은 준비·확인만)
          IG_PER_RUN(기본 1), IG_DAILY(기본 4)
"""
import hashlib, json, os, re, shutil, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).parent
DATA, SITE = ROOT / "data", ROOT / "site"
API = "https://graph.instagram.com/v23.0"
PROFILE = os.environ.get("IG_PROFILE", "ko")  # ko | en
SUF = "" if PROFILE == "ko" else "_" + PROFILE
QUEUE, POSTED, TOKEN_FILE = DATA / f"ig_queue{SUF}.json", DATA / f"ig_posted{SUF}.json", DATA / f"ig_token{SUF}.enc"
TOKEN_ENV = "IG_ACCESS_TOKEN" if PROFILE == "ko" else "IG_EN_ACCESS_TOKEN"
UID_ENV = "IG_USER_ID" if PROFILE == "ko" else "IG_EN_USER_ID"
ENABLED_ENV = "IG_ENABLED" if PROFILE == "ko" else "IG_EN_ENABLED"
HANDLE_P = "@webzinealttab" if PROFILE == "ko" else os.environ.get("IG_EN_HANDLE", "@alttab.en")
IGDIR = "ig" if PROFILE == "ko" else "ig_" + PROFILE
HASHTAG = {"신작": "신작게임", "업데이트": "게임업데이트", "업계": "게임업계", "하드웨어": "게임기",
           "할인·이벤트": "게임할인", "e스포츠": "e스포츠"}


def load(p, d):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else d


def save(p, o):
    p.write_text(json.dumps(o, ensure_ascii=False, indent=1), encoding="utf-8")


# ---------- 토큰 (60일 → 주기적으로 연장, 바뀐 토큰은 암호화해 저장소에 보관) ----------
def _stream(key, n):
    out, i = b"", 0
    while len(out) < n:
        out += hashlib.sha256(key + i.to_bytes(4, "big")).digest()
        i += 1
    return out[:n]


def _crypt(data, key):
    return bytes(a ^ b for a, b in zip(data, _stream(key, len(data))))


def token():
    base = os.environ.get(TOKEN_ENV, "")
    key = hashlib.sha256(("alttab-ig:" + base).encode()).digest()  # 처음 넣은 Secret 이 열쇠
    t = load(TOKEN_FILE, None)
    if t and t.get("for") == hashlib.sha256(base.encode()).hexdigest()[:12]:
        try:
            return _crypt(bytes.fromhex(t["v"]), key).decode(), t
        except Exception:
            pass
    return base, None


def save_token(new):
    base = os.environ.get(TOKEN_ENV, "")
    key = hashlib.sha256(("alttab-ig:" + base).encode()).digest()
    save(TOKEN_FILE, {"for": hashlib.sha256(base.encode()).hexdigest()[:12],
                      "v": _crypt(new.encode(), key).hex(), "refreshed": time.time()})


def api(method, path, **params):
    tok, _ = token()
    params["access_token"] = tok
    url = f"{API}/{path}"
    data = None
    if method == "GET":
        url += "?" + urllib.parse.urlencode(params)
    else:
        data = urllib.parse.urlencode(params).encode()
    try:
        return json.loads(urllib.request.urlopen(urllib.request.Request(url, data=data, method=method), timeout=60).read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{e.code} {e.read()[:300].decode('utf-8', 'ignore')}")


def refresh_if_needed():
    """마지막 연장 후 7일 지났으면 연장 (토큰은 최소 24시간 지나야 연장 가능)."""
    _, meta = token()
    if meta and time.time() - meta.get("refreshed", 0) < 7 * 86400:
        return
    tok, _ = token()
    try:
        r = json.loads(urllib.request.urlopen(
            "https://graph.instagram.com/refresh_access_token?grant_type=ig_refresh_token&access_token="
            + urllib.parse.quote(tok), timeout=30).read())
        save_token(r["access_token"])
        print(f"토큰 연장 완료 (남은 기간 {r.get('expires_in', 0) // 86400}일)")
    except Exception as e:
        print(f"  ! 토큰 연장 실패: {e}")


# ---------- 준비: 기사 고르기 + 이미지 ----------
# 이름만으로 클릭되는 대형 IP (정규화한 영문/한글 일부)
BIG_IP = ["롤드컵", "worlds", "t1", "페이커", "faker", "젠지", "geng", "한화생명", "디플러스", "lck", "gta", "grandtheftauto", "그랜드테프트오토", "callofduty", "콜오브듀티", "zelda", "젤다", "pokemon", "포켓몬",
          "mario", "마리오", "eldenring", "엘든링", "fromsoftware", "marvel", "마블", "starwars", "스타워즈", "battlefield",
          "배틀필드", "assassinscreed", "어쌔신크리드", "residentevil", "레지던트이블", "바이오하자드", "monsterhunter",
          "몬스터헌터", "finalfantasy", "파이널판타지", "cyberpunk", "사이버펑크", "witcher", "위쳐", "halo", "헤일로",
          "godofwar", "갓오브워", "spiderman", "스파이더맨", "minecraft", "마인크래프트", "fortnite", "포트나이트",
          "valorant", "발로란트", "leagueoflegends", "리그오브레전드", "overwatch", "오버워치", "diablo", "디아블로",
          "starcraft", "스타크래프트", "pubg", "배틀그라운드", "lostark", "로스트아크", "streetfighter", "스트리트파이터",
          "tekken", "철권", "silenthill", "사일런트힐", "metalgear", "메탈기어", "nintendo", "닌텐도", "switch2", "스위치2",
          "playstation", "플레이스테이션", "ps6", "xbox", "steamdeck", "스팀덱", "valve", "밸브", "halflife", "하프라이프"]
_TOP_PLAYED = None


def top_played():
    """Steam 동시접속 상위 100 appid (한 번만 조회)."""
    global _TOP_PLAYED
    if _TOP_PLAYED is None:
        try:
            r = json.loads(urllib.request.urlopen(
                "https://api.steampowered.com/ISteamChartsService/GetMostPlayedGames/v1/", timeout=20).read())
            _TOP_PLAYED = {x["appid"] for x in r["response"]["ranks"][:100]}
        except Exception:
            _TOP_PLAYED = set()
    return _TOP_PLAYED


VIDEO_KW = re.compile(r"업데이트|패치|시즌|확장팩|DLC|신규|트레일러|티저|게임플레이|공개|출시|쇼케이스|모드|영웅|캐릭터|지역|맵")
VIDEO_NO = re.compile(r"판매|예약|매출|동접|기록|돌파|실적|인수|해고|폐업|파산|소송|할인|최저가|가격|리뷰")


def video_news(a):
    """영상이 어울리는 소식: 게임 화면이 바뀌거나 보여지는 발표 (숫자·업계·할인 소식 제외)."""
    t = a.get("title", "")
    return bool(VIDEO_KW.search(t)) and not VIDEO_NO.search(t)


PLAYABLE = re.compile(r"무료|출시|배포|업데이트|패치|시즌 \d|확장팩|DLC|할인|얼리 액세스|베타|데모|체험판|지금 바로|오늘")


_STOPT = set("롤드컵 공개 출시 발표 확정 기록 신규 대규모 이번 게임 소식 업데이트 공식 전격 역대 최대 규모 기대 화제 논란 "
              "2026 라운드 스위스 스테이지".split())
_ALIAS = {"gen.g": "geng", "젠지": "geng", "한화생명": "hle", "hanwha": "hle", "디플러스": "dk", "dplus": "dk", "kia": "dk"}


def title_tokens(t):
    t = (t or "").lower()
    for k, v in _ALIAS.items():
        t = t.replace(k, f" {v} ")
    w = set(re.findall(r"[a-z0-9.%]+|[가-힣]{2,}", t))
    w = {x[:-1] if len(x) > 2 and x.endswith(("은", "는", "이", "가", "을", "를", "의", "에", "와", "과", "로")) else x for x in w}
    return {x for x in w if x not in _STOPT and len(x) > 1}


def same_story(t1, t2):
    """제목 두 개가 같은 사건인가: 핵심어 2개 이상 겹치고, 짧은 쪽 핵심어의 절반 이상이 겹치면 같은 소식."""
    a, b = title_tokens(t1), title_tokens(t2)
    s = a & b
    return len(s) >= 2 and len(s) / max(1, min(len(a), len(b))) >= 0.5


def recent_titles(posted, arts_by_id, hours=72):
    return [arts_by_id[i]["title"] for i, p in posted.items()
            if i in arts_by_id and time.time() - p.get("ts", 0) < hours * 3600]


def is_big(a):
    import re as _re
    text = _re.sub(r"[^0-9a-z가-힣]", "", " ".join([a["title"]] + (a.get("games_en") or []) + (a.get("games") or [])).lower())
    return any(k in text for k in BIG_IP)


WORLDS_UNTIL = "2026-11-16"  # 롤드컵 2026 결승 직후까지
WORLDS_KW = ("롤드컵", "worlds", "월드챔피언십", "lck", "t1", "페이커", "faker", "젠지", "geng", "한화생명", "hanwha",
             "디플러스", "dplus", "kt롤스터", "ktrolster")
# 지금 가장 뜨거운 것 (2026-11-04 사용자 판단): GTA·젤다가 최상위, 그다음 몬헌 아웃랜더스 같은 신작 화제작.
# 한물간 IP(소닉 등)는 하루 1건 자리에 올리지 않는다 — 감점이 커서 다른 후보가 있으면 밀린다.
TOP_KW = ("zelda", "젤다")
HOT_KW = ("monsterhunteroutlanders", "몬스터헌터아웃랜더스", "몬헌아웃랜더스", "outlanders", "아웃랜더스")
COLD_KW = ("sonic", "소닉")
# 공유되는 소식: 연기·판매 기록·이변·논란 해명 (2026-11-04 주간 분석: 도달 3~11배, 공유 대부분이 여기서 나옴)
SURPRISE_KW = ("연기", "만장", "돌파", "격파", "이변", "취소", "폐쇄", "해고", "논란", "아냐", "아니다")
GTA_KW = ("gta6", "gtavi", "grandtheftautovi", "grandtheftauto6", "gta 6", "그랜드테프트오토6", "그랜드테프트오토vi")


def priority(a):
    """게시 우선순위 단계: 0 = 롤드컵(대회 기간), 1 = GTA 6·젤다, 2 = 나머지."""
    import re as _re
    text = _re.sub(r"[^0-9a-z가-힣]", "", " ".join([a.get("title", "")] + (a.get("games_en") or []) + (a.get("games") or [])).lower())
    wtext = text.replace("crossworlds", "").replace("크로스월드", "").replace("worldsbeyond", "")  # '소닉 레이싱 크로스월드'가 롤드컵(worlds)으로 잡히던 것
    if datetime.now().strftime("%Y-%m-%d") <= WORLDS_UNTIL and (a.get("esports") or any(k in wtext for k in WORLDS_KW)):
        return 0
    if any(k.replace(" ", "") in text for k in GTA_KW) or any(k in text for k in TOP_KW):
        return 1
    return 2


def popularity(a):
    import re as _re
    text = _re.sub(r"[^0-9a-z가-힣]", "", " ".join([a["title"]] + (a.get("games_en") or []) + (a.get("games") or [])).lower())
    s_ = 3 * len(a.get("sources", []))
    s_ += {0: 100, 1: 50}.get(priority(a), 0)  # 롤드컵 기간엔 롤드컵, 그다음 GTA 6
    s_ += 5 if a.get("appid") in top_played() else 0
    s_ += 5 if any(k in text for k in BIG_IP) else 0
    s_ += 30 if any(k in text for k in HOT_KW) else 0
    # 롤드컵 뒤 스토브리그(T1·페이커 재계약, LCK 이적): 롤드컵 릴스 2건이 도달 1,269·1,555, 공유 21·41로 다른 릴스(~110)의 12배
    if datetime.now().strftime("%Y-%m-%d") > WORLDS_UNTIL and (a.get("esports") or any(k in text for k in WORLDS_KW)):
        s_ += 30
    s_ -= 60 if any(k in text for k in COLD_KW) else 0
    s_ += 12 if any(k in text for k in SURPRISE_KW) else 0  # 2주 상위 5개(연기 1,222·400만 장 592·이변 329 등)가 모두 이 유형, 정례 소식의 3~10배 → 6에서 12로
    s_ += 2 if a.get("trust") == "공식" else 0
    s_ += 2 if a.get("category") == "신작" or "트레일러" in a["title"] or "공개" in a["title"] else 0
    s_ += 2 if a.get("video") else 0
    s_ += 4 if PLAYABLE.search(a["title"]) else 0
    s_ -= (time.time() - a.get("written", a["ts"])) / 3600 * 0.3  # 오래될수록 감점
    # 인사이트 학습값: 반응 좋았던 카테고리·게임은 가점, 약했던 건 감점 (insights.py)
    lr = learned()
    s_ += 3 * (lr.get("category") or {}).get(a.get("category"), 0)
    from webzine import game_key  # 'GTA 6'·'Grand Theft Auto VI' 를 같은 게임으로 (insights.learn 과 같은 키)
    s_ += 3 * max([(lr.get("game") or {}).get(game_key(g_), 0) for g_ in (a.get("games_en") or [])] or [0])
    return s_


_LEARN = None


def learned():
    global _LEARN
    if _LEARN is None:
        _LEARN = load(DATA / "ig_learn.json", {})
    return _LEARN


SOMBER = re.compile(r"참사|추모|유가족|유족|희생자|사망자")


def somber(a):
    """인명 피해를 다루는 소식: 배경음·트레일러·팔로우 유도 문구를 붙이지 않는다."""
    return bool(SOMBER.search(" ".join([a.get("title", "")] + a.get("tldr", []))))


def pick(arts, posted, n, queued_ids=(), cap=True, by_pop=False):
    today = datetime.now().strftime("%Y-%m-%d")
    done_today = sum(1 for p in posted.values() if p.get("date") == today and p.get("kind", "news") == "news"
                     and not p.get("forced"))
    room = min(n, int(os.environ.get("IG_DAILY", 3)) - done_today) if cap else n
    prio_only = room <= 0
    if prio_only:  # 하루 한도가 차도 롤드컵·GTA 6 소식은 하루 2건까지 더
        total_today = sum(1 for p in posted.values() if p.get("date") == today and p.get("kind") != "story"
                          and not p.get("forced"))
        if total_today >= int(os.environ.get("IG_DAILY", 1)) + int(os.environ.get("IG_REELS_DAILY", 3)) + 2:
            return []  # 하루 전체 게시량 상한 (기본 6건)
        room = 1
    cand = [a for a in arts if a.get("status", "published") == "published" and a.get("img") and not a.get("noig")
            and a["id"] not in posted and a.get("trust") != "루머"
            and time.time() - a.get("written", a["ts"]) < 24 * 3600 and len(a.get("body", [])) >= 2
            and time.time() - a["ts"] < 48 * 3600]  # 원문(가장 최근 출처) 발행 48시간 이내 소식만 인스타에
    # 화제성: 출처 수 > 공식 발표 > 최신
    # 화제성 높은 기사만 (출처 1곳짜리 소소한 소식·마이너 게임은 제외)
    min_pop = float(os.environ.get("IG_MIN_POP", 8))
    cand = [a for a in cand if popularity(a) >= min_pop and (not prio_only or priority(a) <= 1)]
    cand.sort(key=lambda a: -popularity(a))
    # 이틀 안에 올렸거나 대기 중인 게임과 겹치면 건너뜀 (같은 소식을 매체별로 따로 쓴 기사 중복 방지)
    byid = {a["id"]: a for a in arts}
    recent = [byid[i] for i, p in posted.items() if i in byid and time.time() - p.get("ts", 0) < 2 * 86400]
    recent += [byid[i] for i in queued_ids if i in byid]
    used = {g.lower() for a in recent for g in (a.get("games_en") or [])}
    seen_t = [a["title"] for a in recent] + recent_titles(posted, byid)
    out = []
    for a in cand:
        if any(same_story(a["title"], t) for t in seen_t):  # 이미 올렸거나 대기 중인 같은 소식
            continue
        gs = {g.lower() for g in (a.get("games_en") or [])}
        if gs & used and not is_big(a):  # 대형 프랜차이즈는 소식이 많아 같은 게임이어도 올린다
            continue
        out.append(a)
        used |= gs
        seen_t.append(a["title"])
        if len(out) >= room:
            break
    return out


# ---------- 할인 게시물: 주간 최저가 · 대형 세일 특집 · 오늘의 딜 ----------
MAJOR_SALE = [("summer", "여름 세일"), ("autumn", "가을 세일"), ("fall", "가을 세일"), ("winter", "겨울 세일"),
              ("spring", "봄 세일"), ("lunar", "설날 세일"), ("halloween", "핼러윈 세일")]


def sale_end_kst(d):
    """세일 마감 시각: 스팀 특가 목록이 같은 마감 시각을 공유하면 그것이 시즌 세일 마감이다 → KST datetime 또는 None."""
    from collections import Counter
    from datetime import timezone
    ends = Counter(i["discount_expiration"] for i in (d.get("specials") or {}).get("items", []) if i.get("discount_expiration"))
    if not ends:
        return None
    ts, n = ends.most_common(1)[0]
    if n < 6:
        return None
    return datetime.fromtimestamp(ts, timezone(timedelta(hours=9))).replace(tzinfo=None)


def sale_end_text(end):
    """2027-01-05 03:00 → '1월 5일(화) 새벽 3시까지'. 쇼츠 할인 영상 제목이 '18일 새벽에 끝나는'처럼 마감을 못박는 데서 (2026-12-19)."""
    h = end.hour
    when = "새벽" if h < 6 else "오전" if h < 12 else "오후" if h < 18 else "저녁"
    hh = h if h <= 12 else h - 12
    return f"{end.month}월 {end.day}일({WD[end.weekday()]}) {when} {hh}시까지"


def sale_key(k):
    """겨울 세일은 해를 넘긴다(12월 중순~1월 초): 1월에 다시 돌아도 같은 키여야 특집이 두 번 나가지 않는다."""
    now = datetime.now()
    return f"{k}-{now.year - 1 if k == 'winter' and now.month == 1 else now.year}"


def detect_major_sale():
    """대형 시즌 세일을 찾는다 → (키, 한국어 이름, 마감 KST datetime 또는 None) 또는 None.
    2026-12-19: featuredcategories 에서 Spotlights 묶음이 사라져 겨울 세일(12/18 시작)을 못 잡았다.
    → 스토어 첫 화면의 'Winter Sale is on now' 같은 문구를 먼저 보고, 옛 Spotlights 는 예비로 둔다."""
    try:
        d = json.loads(urllib.request.urlopen(urllib.request.Request(
            "https://store.steampowered.com/api/featuredcategories?cc=kr&l=english",
            headers={"User-Agent": "Mozilla/5.0"}), timeout=20).read())
    except Exception:
        return None
    end = sale_end_kst(d)
    try:
        home = urllib.request.urlopen(urllib.request.Request(
            "https://store.steampowered.com/?cc=kr&l=english",
            headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en"}), timeout=20).read().decode("utf-8", "ignore").lower()
    except Exception:
        home = ""
    for k, ko in MAJOR_SALE:
        if re.search(rf"{k} sale (is on now|is live|is here|has begun|is now live)", home):  # '곧 시작' 배너는 제외
            return sale_key(k), ko, end
    for v in d.values():
        if not isinstance(v, dict) or v.get("name") != "Spotlights":
            continue
        for it in v.get("items", []):
            text = f"{it.get('name', '')} {it.get('url', '')}".lower()
            if "/sale/" not in text and "sale" not in text:
                continue
            for k, ko in MAJOR_SALE:
                if k in text:
                    return sale_key(k), ko, end
    return None


def save_slides(key, slides):
    (SITE / IGDIR / key).mkdir(parents=True, exist_ok=True)
    names = []
    for i, im in enumerate(slides[:10], 1):
        im.convert("RGB").save(SITE / IGDIR / key / f"{i:02d}.jpg", quality=88)
        names.append(f"{i:02d}.jpg")
    return names


def featured_recent(posted, days=7):
    return {a for p in posted.values() if time.time() - p.get("ts", 0) < days * 86400 for a in p.get("appids", [])}


WD = "월화수목금토일"
DATE_RE = re.compile(r"(?:(\d{4})년 )?(\d{1,2})월 (\d{1,2})일(?!\s*\()")


def with_weekday(text, now=None):
    """'11월 30일까지' → '11월 30일(월)까지'. 독자가 달력을 다시 열지 않게 요일을 붙인다.
    연도가 없으면 기준일에서 가까운 쪽(지난 두 달 ~ 앞으로 열 달)으로 보고, 그 밖의 날짜는 그대로 둔다."""
    now = now or datetime.now()

    def add(m):
        years = [int(m[1])] if m[1] else [now.year, now.year + 1, now.year - 1]
        for y in years:
            try:
                day = datetime(y, int(m[2]), int(m[3]))
            except ValueError:
                continue
            if -60 <= (day - now).days <= 300:
                return f"{m[0]}({WD[day.weekday()]})"
        return m[0]
    return DATE_RE.sub(add, text)


def deal_reason(x):
    """할인 한 줄 옆에 붙는 '살 이유'. 데이터에 있는 것만: 역대 최저가, 메타 점수, 한국어 지원, 마감일."""
    why = []
    if x.get("record"):
        why.append("역대 최저가")
    if x.get("meta"):
        why.append(f"메타 {x['meta']}")
    if x.get("ko"):
        why.append("한국어 " + ("자막·음성" if x.get("ko_voice") else "자막"))
    if x.get("expiry"):
        end = datetime.strptime(x["expiry"][:10], "%Y-%m-%d")
        why.append(f"{end.month}월 {end.day}일({WD[end.weekday()]})까지")
    return " · ".join(why)


def deal_caption(deals, head):
    """할인 캡션: 맨 위에 '하나만 산다면' 한 개를 먼저 집고(목록의 첫 게임 = 점수 1위), 나머지는 이유와 함께 나열."""
    def name(x):
        return x["name"].replace("™", "").replace("®", "")

    def line(x):
        why = deal_reason(x)
        return f"▪ {name(x)} -{x['discount']}% ₩{x['final']:,}" + (f" ({why})" if why else "")

    lines = [head, ""]
    rest = deals
    if len(deals) >= 3 and deals[0].get("initial"):
        pick, rest = deals[0], deals[1:]
        lines += [f"📌 하나만 산다면: {name(pick)}",
                  " · ".join(x for x in (f"₩{pick['initial']:,} → ₩{pick['final']:,} (-{pick['discount']}%)", deal_reason(pick)) if x),
                  "", f"함께 볼 만한 {len(rest)}개"]
    lines += [line(x) for x in rest]
    lines += ["", "할인은 게임별 마감일까지 진행됩니다. 가격은 게시 시점 Steam 한국 가격 기준입니다.", "",
              "이번에 장바구니에 담을 게임은?", "",
              "#스팀할인 #스팀세일 #게임할인 #역대최저가 #PC게임 #게임추천 #알트탭 #steamsale #steamdeals #pcgaming #gamedeals #steam #game #games #videogame #gamer #게임 #게이머"]
    return "\n".join(lines)


def price_hook(deals, fallback):
    """할인 릴스 첫 화면: 개수("역대 최저가 5") 대신 가장 많이 깎인 게임 하나의 실제 가격을 앞세운다.
    → (훅, 보조 한 줄, 그 게임을 맨 앞으로 옮긴 목록). 2026-12-12 조사: 같은 주 할인 영상 중
    가격·할인율을 제목 맨 앞에 쓴 쪽이 '게임 N가지' 쪽보다 훨씬 많이 봤다. 숫자는 전부 Steam 가격 그대로."""
    priced = [x for x in deals if x.get("initial") and x.get("final") and x["initial"] > x["final"]]
    if not priced:
        return fallback, None, deals
    top = max(priced, key=lambda x: x["initial"] - x["final"])  # 깎인 금액이 가장 큰 게임
    hook = f"{top['initial']:,}원 게임이 {top['final']:,}원"
    return hook, fallback, [top] + [x for x in deals if x is not top]


def free_hook(items, fallback):
    """공짜 게임 릴스 첫 화면. → (훅, 보조 한 줄, 그 게임을 맨 앞으로 옮긴 목록).
    ① 이틀 안에 끝나는 배포작이 있으면 게임 이름과 마감 시각 ("Sea of Stars 26일 새벽 1시까지 공짜").
       에픽 연말 배포는 24시간짜리인데 "이번 주 공짜 게임 1개"로 나가 마감이 안 보였다 (12/25, 평균 시청 2.2초).
       '오늘·내일'은 게시가 밀리면 틀린 말이 되므로 날짜로 쓴다.
    ② 정가가 확인된 배포작이 있으면 그 정가 ("33,000원 게임이 이번 주 공짜").
    ③ 둘 다 아니면 무슨 게임인지 ("은행 터는 협동 FPS 공짜" / "PAYDAY 3 · 8일(금) 새벽 1시까지 · 스팀 30,400원").
       에픽이 정가를 0으로 주는 주에는 ②가 안 걸려 1/1에도 "이번 주 공짜 게임 1개"로 나갔다 (평균 시청 2.5초).
       같은 주 같은 게임을 다룬 유튜브 영상은 게임을 한 문장으로 설명한 제목이 2.2만~5.3만, "오늘 무료 게임 정보, 게임 이름"이 95~136회였다
       (채널 크기 차이도 있으니 참고치, 2027-01-02).
    PS 플러스는 구독자 조건부라 대상에서 뺀다."""
    now = time.time()
    ending = [x for x in items if x.get("chip") == "무료" and 0 < (x.get("until") or 0) - now <= 48 * 3600]
    if ending:
        top = min(ending, key=lambda x: x["until"])
        end = datetime.fromtimestamp(top["until"], timezone(timedelta(hours=9)))
        name = re.sub(r":?\s+\w+ Edition$", "", top["name"])
        # 스팀 가격은 판이 다를 수 있어 큰 글씨로 쓰지 않고 '스팀'이라고 밝힌다
        sub = "에픽게임즈 무료 배포" + (f" · 스팀 {top['steam_price']}원" if top.get("steam_price") else "")
        when = sale_end_text(end).split(" ", 1)[1]  # '12월 26일(토) 새벽 1시까지' → '26일(토) 새벽 1시까지'
        return f"{name} {when} 공짜", sub, [top] + [x for x in items if x is not top]
    paid = [x for x in items if x.get("chip") == "무료" and (x.get("orig") or 0) >= 10000]
    if not paid:
        told = [x for x in items if x.get("chip") == "무료" and x.get("until")]
        if not told:
            return fallback, None, items
        top = next((x for x in told if x.get("short")), told[0])
        end = datetime.fromtimestamp(top["until"], timezone(timedelta(hours=9)))
        when = sale_end_text(end).split(" ", 1)[1]
        name = re.sub(r":?\s+\w+ Edition$", "", top["name"])
        price = f" · 스팀 {top['steam_price']}원" if top.get("steam_price") else ""
        rest = [top] + [x for x in items if x is not top]
        if top.get("short"):
            sub = f"{name} · {when}"  # 보조 줄은 한 줄로만 그려지므로 길면 가격을 뺀다 (36자면 화면 끝에 닿는다)
            return f"{top['short']} 공짜", sub + (price if len(sub + price) <= 32 else ""), rest
        return f"{name} {when} 공짜", "에픽게임즈 무료 배포" + price, rest
    top = max(paid, key=lambda x: x["orig"])
    return f"{top['orig']:,}원 게임이 이번 주 공짜", fallback, [top] + [x for x in items if x is not top]


def chk_hook(items, fallback):
    """'놓치면 손해' 릴스 첫 화면: 가장 먼저 오는 날짜의 항목을 앞세운다 ("디아블로 4 시즌 / 12/23 시작").
    일반 문구('이번 주 놓치면 손해')는 4회 평균 시청 3.3초로 뉴스 릴스 중앙값 4.2초보다 짧았다 (2026-12-20 주간 점검).
    → (훅, 보조 한 줄, 그 항목을 맨 앞으로 옮긴 목록)."""
    def first_date(x):
        m = re.match(r"(\d{1,2})/(\d{1,2})", x.get("chip", ""))
        return (int(m.group(1)), int(m.group(2))) if m else None
    dated = [x for x in items if first_date(x)]
    if not dated:
        return fallback, None, items
    today = datetime.now()
    # 12월에 1/3 같은 날짜는 해를 넘긴 것: 월이 오늘보다 작으면 뒤로 보낸다
    top = min(dated, key=lambda x: (first_date(x)[0] < today.month, first_date(x)))
    name, word = top["name"], top["chip"].split()[-1]
    if name.endswith(" " + word):  # '아이온 2 업데이트 12/23 업데이트'처럼 같은 말이 두 번 나오던 것 (12/24)
        name = name[:-len(word)].rstrip()
    return f"{name} {top['chip']}", f"{fallback} {len(items)}개", [top] + [x for x in items if x is not top]


def rebuild_deal(q):
    import deals_carousel as dc
    if q.get("hl") == "release":
        r = next((r for r in load(DATA / "calendar.json", {}).get("releases", []) if str(r.get("appid") or r["title"]) == q.get("key")), None)
        if r:
            save_slides(q["id"], [dc.release_story(r)])
        return
    pool = {x["appid"]: x for x in dc.pick_deals(200)}
    deals = [pool[a] for a in q.get("appids", []) if a in pool]
    if not deals:
        return
    if q["kind"] == "story":
        save_slides(q["id"], [dc.story(deals[0])])
    elif q["kind"] == "reel":
        from reels import render_deals
        (SITE / IGDIR / q["id"]).mkdir(parents=True, exist_ok=True)
        render_deals(deals, SITE / IGDIR / q["id"] / "reel.mp4", q.get("hook") or "이번 주 역대 최저가", key=q["id"],
                     hook_sub=q.get("hook_sub"), end_text=q.get("end_text"))
    else:
        total = len(deals) + 2
        cover = q.get("cover") or {}
        slides = [dc.slide_cover(deals, total, **cover)] + [dc.slide_deal(x, i + 2, total) for i, x in enumerate(deals)]             + [dc.slide_end(deals, total)]
        save_slides(q["id"], slides)


# 스팀에 없는 게임의 설명 대신 쓰는 장르 (위키 출시 목록의 영어 표기 → 한국어). 없는 표기는 그냥 뺀다
GENRE_KO = {"RPG": "RPG", "Action RPG": "액션 RPG", "Tactical RPG": "전술 RPG", "MMORPG": "MMORPG", "Adventure": "어드벤처",
            "Action-adventure": "액션 어드벤처", "Narrative adventure": "스토리 어드벤처", "Action": "액션", "Platformer": "플랫포머",
            "Simulation": "시뮬레이션", "Life sim": "생활 시뮬레이션", "Farming": "농장 경영", "CMS": "경영 시뮬레이션",
            "Roguelike": "로그라이크", "Roguelite": "로그라이트", "Horror": "공포", "Survival horror": "서바이벌 호러",
            "Survival": "생존", "Visual novel": "비주얼 노벨", "TPS": "3인칭 슈팅", "FPS": "FPS", "Metroidvania": "메트로배니아",
            "Cozy": "힐링", "Shoot 'em up": "슈팅", "Puzzle": "퍼즐", "Racing": "레이싱", "Rhythm": "리듬", "Fighting": "대전 격투",
            "Strategy": "전략", "RTS": "실시간 전략", "Stealth": "잠입", "Hack and slash": "핵 앤드 슬래시", "Soulslike": "소울라이크",
            "Sports": "스포츠", "Sandbox": "샌드박스", "Tower defense": "타워 디펜스", "Deck building": "덱빌딩"}


def weekly_releases(now, n=6):
    """이번 주(월~일) 출시 게임 중 화제성 높은 순: 최근 기사 언급 > 대형 IP > 플랫폼 수."""
    import re as _re
    from webzine import norm
    cal = load(DATA / "calendar.json", {}).get("releases", [])
    mon = (now - timedelta(days=now.weekday())).strftime("%Y-%m-%d")
    sun = (now + timedelta(days=6 - now.weekday())).strftime("%Y-%m-%d")
    names = load(DATA / "names.json", {})
    recent = [a for a in load(DATA / "articles.json", []) if time.time() - a.get("written", a["ts"]) < 60 * 86400]
    talk = " ".join(norm(g) for a in recent for g in (a.get("games_en") or []))
    # 우리 기사에서 쓴 한글 이름 (names.json 에 없는 게임용: Danganronpa 2×2 → 단간론파 2×2)
    plain = lambda t: norm(t.replace("×", "x"))
    said = {plain(en): ko for a in recent if len(a.get("games") or []) == len(a.get("games_en") or [])
            for ko, en in zip(a.get("games") or [], a.get("games_en") or [])}
    out = []
    for r in cal:
        if not (mon <= r.get("date", "") <= sun) or not r.get("title"):
            continue
        if not r.get("img") and not r.get("appid"):  # 보여 줄 그림이 없으면 빈 검은 장면이 된다
            continue
        # 이식·재출시판(… Edition, Remaster)은 기사에서 다룬 게 아니면 제외 — 새 게임 위주로
        if _re.search(r"(edition|remaster(ed)?|port)\s*$", r["title"], _re.I) and norm(r["title"]) not in talk:
            continue
        k = norm(r["title"])
        sc = 6 * talk.count(k) if len(k) >= 4 else 0
        sc += 8 if any(b in _re.sub(r"[^0-9a-z]", "", r["title"].lower()) for b in BIG_IP) else 0
        sc += len(r.get("platforms") or [])
        ko = (names.get(k) or {}).get("ko") or said.get(plain(r["title"]))
        if not ko and r.get("appid"):  # 스팀 한국어 공식 이름
            try:
                j = json.loads(urllib.request.urlopen(
                    f"https://store.steampowered.com/api/appdetails?appids={r['appid']}&l=koreana&cc=kr&filters=basic",
                    timeout=10).read())
                ko = j[str(r["appid"])]["data"]["name"]
            except Exception:
                pass
        ko = (ko or r["title"]).replace("™", "").replace("®", "")
        out.append({**r, "name": ko, "score": sc})
    out.sort(key=lambda r: -r["score"])
    out = [r for r in out if r["score"] >= 3][:n]
    for r in out:
        r["img_hd"] = r.get("img")
        if r.get("appid"):
            try:
                from deals_carousel import key_art
                r["img_hd"] = key_art(r["appid"], r.get("img"))
            except Exception:
                pass
    return sorted(out, key=lambda r: r["date"])


def steam_price(appid):
    """스팀 한국 가격 ('₩ 64,800', 할인 중이면 '₩ 51,840 (20% 할인)'). 무료·미정·실패면 None."""
    if not appid:
        return None
    try:
        j = json.loads(urllib.request.urlopen(
            f"https://store.steampowered.com/api/appdetails?appids={appid}&cc=kr&l=koreana&filters=price_overview",
            timeout=10).read())[str(appid)]
        po = (j.get("data") or {}).get("price_overview") if j.get("success") else None
        if not po:
            return None
        return po["final_formatted"] + (f" ({po['discount_percent']}% 할인)" if po.get("discount_percent") else "")
    except Exception:
        return None


def sale_covered(posted, days=10):
    """시즌 세일 릴스가 최근 나갔나. 세일 중의 '주간 최저가'와 세일 카드는 같은 게임·같은 가격이라 반복이 된다
    (12/26 세일 릴스 5개와 대기 중이던 주간 할인 릴스 5개 중 2개가 같은 게임)."""
    return any(k.startswith("sale-") and time.time() - v.get("ts", 0) < days * 86400 for k, v in posted.items())


def prepare_deals(queue, posted):
    if not (DATA / "deals.json").exists():
        return
    import deals_carousel as dc
    now = datetime.now()
    keys = set(posted) | {q["id"] for q in queue}
    skip = featured_recent(posted)
    # ① 대형 세일 특집 (세일당 한 번)
    sale = detect_major_sale()
    if sale and f"sale-{sale[0]}" not in keys:
        until = sale_end_text(sale[2]) if sale[2] else None  # 마감을 못박는다: '1월 5일(화) 새벽 3시까지'
        cover = dict(line1=f"스팀 {sale[1]}", line2="지금 살 게임",
                     sub=f"{until} · 한국어 지원 위주" if until else "역대 최저가 · 한국어 지원 위주로 골랐습니다")
        slides, deals = dc.build(10, **cover)
        key = f"sale-{sale[0]}"
        ends = {"until": sale[2].replace(tzinfo=timezone(timedelta(hours=9))).timestamp()} if sale[2] else {}  # 마감 뒤 게시 방지
        def head(n):
            return f"🔥 스팀 {sale[1]}, 지금 사야 할 게임 {n}" + (f"\n⏰ {until} (한국 시간)" if until else "")
        # 세일 마감을 시각까지 적었으면 게임별 날짜는 뺀다 (원본이 해외 날짜라 '1월 4일까지'로 하루 어긋나 보였다)
        cap_deals = [{**x, "expiry": ""} for x in deals] if until else deals
        queue.append({"id": key, "kind": "deal", **ends, "cover": cover, "files": save_slides(key, slides), "appids": [x["appid"] for x in deals],
                      "caption": deal_caption(cap_deals, head(len(deals)))})
        # 같은 세일을 릴스로도: 사진 카드는 도달 4~6, 릴스는 100 이상 (12/6 성장 보고). 첫 화면은 가격, 끝 화면은 마감 시각
        from reels import render_deals
        rk = key + "-reel"
        hook, sub, order = price_hook(deals[:5], f"스팀 {sale[1]} " + (until or "지금 살 게임"))
        end_text = (until.replace("까지", " 종료"), "저장해두세요") if until else None
        (SITE / IGDIR / rk).mkdir(parents=True, exist_ok=True)
        render_deals(order, SITE / IGDIR / rk / "reel.mp4", hook, key=rk, hook_sub=sub, end_text=end_text)
        queue.append({"id": rk, "kind": "reel", **ends, "files": ["reel.mp4"], "appids": [x["appid"] for x in order],
                      "hook": hook, "hook_sub": sub, "end_text": end_text, "caption": deal_caption(cap_deals[:5], head(len(deals[:5])))})
        print(f"인스타 준비: 대형 세일 특집 {sale[1]} (카드 + 릴스)")
    # ② 주간 역대 최저가 (금요일 17시 이후, 주 1회)
    wk = f"deals-{now.isocalendar()[0]}-{now.isocalendar()[1]:02d}"
    force = os.environ.get("IG_FORCE") == "1"  # 수동 즉시 게시 (요일·시간 조건 무시)
    if (force or (now.weekday() == 4 and now.hour >= 17)) and wk not in keys and not sale_covered(posted):
        slides, deals = dc.build(7, skip=skip)
        queue.append({"id": wk, "kind": "deal", "files": save_slides(wk, slides), "appids": [x["appid"] for x in deals],
                      "caption": deal_caption(deals, f"[알트탭 주간 할인] 이번 주 Steam 역대 최저가 {len(deals)}")})
        print("인스타 준비: 주간 할인")
        # 같은 날 할인 릴스도 (도달용)
        from reels import render_deals
        rk = wk + "-reel"
        (SITE / IGDIR / rk).mkdir(parents=True, exist_ok=True)
        count = f"이번 주 역대 최저가 {min(5, len(deals))}"
        hook, sub, order = price_hook(deals[:5], count)  # 영상은 가격 훅의 게임부터, 캡션은 점수순 그대로
        render_deals(order, SITE / IGDIR / rk / "reel.mp4", hook, key=rk, hook_sub=sub)
        queue.append({"id": rk, "kind": "reel", "files": ["reel.mp4"], "appids": [x["appid"] for x in order],
                      "hook": hook, "hook_sub": sub, "caption": deal_caption(deals[:5], f"💸 {count}")})
    # ④ 일요일: 이번 주 게임 뉴스 TOP5 (일요일 9시 이후, 주 1회)
    #    사진 카드였을 땐 8번 모두 도달 4~6 (같은 기간 릴스 106~2,460) → 2026-12-06부터 꿀팁 릴스 틀로 만든다
    tk = f"top-{now.isocalendar()[0]}-{now.isocalendar()[1]:02d}"
    if (force or (now.weekday() == 6 and now.hour >= 9)) and tk not in keys:
        import tips as _tips
        from reels import render_tips as _rt
        arts = [a for a in load(DATA / "articles.json", []) if a.get("img") and a.get("trust") != "루머"
                and time.time() - a.get("written", a["ts"]) < 7 * 86400]
        from webzine import game_key
        top, used = [], set()
        for a in sorted(arts, key=lambda a: -popularity(a)):
            # 'GTA 6'와 'Grand Theft Auto VI'를 다른 게임으로 봐서 12/27 TOP5에 GTA가 두 번 들어갔다
            gs = {game_key(g) for g in (a.get("games_en") or []) + (a.get("games") or [])} or {a["id"]}
            if gs & used:
                continue
            top.append(a)
            used |= gs
            if len(top) == 5:
                break
        if len(top) >= 3:
            # 항목마다 무슨 일인지(제목) + 핵심 숫자·날짜 한 줄. 이름만 나열하면 겉핥기
            items = [{"name": a.get("subject") or (a.get("games") or [a["title"]])[0], "img": a.get("img_hd") or a["img"],
                      "chip": f"TOP {i}", "appid": a.get("appid"), "art": a["id"], "id": a["id"],
                      "lines": [a["title"]] + _tips.news_line(a)}
                     for i, a in enumerate(top, 1)]
            hook = f"이번 주 게임 뉴스 TOP{len(items)}"
            (SITE / IGDIR / tk).mkdir(parents=True, exist_ok=True)
            end_text = ("이번 주 게임 뉴스", "여기까지")  # '놓치기 전에 저장'은 뉴스 정리에 맞지 않는 말이었다
            _rt(items, SITE / IGDIR / tk / "reel.mp4", hook, key=tk, end_text=end_text)
            queue.append({"id": tk, "kind": "reel", "files": ["reel.mp4"], "hook": hook, "tips": items, "made": time.time(),
                          "end_text": end_text,
                          "caption": _tips.caption(f"[알트탭 주간 TOP{len(items)}] {hook}", items,
                                                   ["게임뉴스", "주간게임뉴스", "알트탭", "gamingnews", "gaming"], closing="")})
            print("인스타 준비: 주간 TOP5 릴스")
    # ⑥ 실전 꿀팁 릴스 (저장 유도): 금요일 9시 '이번 주 공짜 게임'
    #    수요일 '놓치면 손해'(chk)는 2027-01-01 중단: 평균 시청 4.6 → 2.1 → 1.8 → 1.4초로 내려갔고, 12/20·12/27 에
    #    첫 화면을 고쳐도 오르지 않았다. 그 자리는 뉴스 릴스에 준다. 되살리려면 아래 목록에
    #    ("chk", 2, 9, "이번 주 놓치면 손해", lambda: tips.weekly_checklist(load(DATA / "articles.json", []), popularity)) 을 넣는다
    import tips
    from reels import render_tips
    tag_tip = ["게임꿀팁", "게임정보", "게임뉴스", "알트탭", "무료게임", "gaming", "gamingnews", "videogames", "game", "gamer", "ps5", "pcgaming", "게임", "게이머"]
    for tkey, day, hour, title, build in (
            ("free", 4, 9, None, lambda: tips.free_games(load(DATA / "articles.json", []))),):
        k_ = f"{tkey}-{now.isocalendar()[0]}-{now.isocalendar()[1]:02d}"
        if not (force or (now.weekday() == day and now.hour >= hour)) or k_ in keys:
            continue
        try:
            items = build()
        except Exception as e:
            print(f"  ! 꿀팁 {tkey} 실패: {e}")
            continue
        if len(items) < (1 if tkey == "free" else 2):  # 에픽 무료 배포는 한 주에 1개일 때가 많다
            continue
        n_free = sum(1 for x in items if x.get("chip") != "PS 플러스")  # PS 플러스는 구독자 조건부라 '공짜'로 묶지 않는다
        hook = title or (f"이번 주 공짜 게임 {len(items)}개" if n_free == len(items)
                         else f"PS 플러스 이번 달 게임 {len(items)}개" if not n_free
                         else f"이번 주 받을 수 있는 게임 {len(items)}개")
        (SITE / IGDIR / k_).mkdir(parents=True, exist_ok=True)
        tags_ = tag_tip if "공짜" in hook else [t for t in tag_tip if t != "무료게임"]  # PS 플러스·놓치면 손해에 #무료게임은 오해
        cap = tips.caption(f"[알트탭 꿀팁] {hook}", items, tags_)  # 캡션 제목·순서는 그대로
        sub = None
        if tkey == "free":
            hook, sub, items = free_hook(items, hook)
        elif tkey == "chk":
            hook, sub, items = chk_hook(items, hook)
        render_tips(items, SITE / IGDIR / k_ / "reel.mp4", hook, key=k_, hook_sub=sub)
        queue.append({"id": k_, "kind": "reel", "files": ["reel.mp4"], "hook": hook, "hook_sub": sub, "tips": items, "made": time.time(),
                      "caption": cap})
        print(f"인스타 준비: 꿀팁 릴스 {hook}")
    # ⑤ 월요일: 이번 주 출시 게임 (월요일 9시 이후, 주 1회) — 저장 유도형
    #    사진 카드 3번 모두 도달 4~6 → 2026-12-06부터 릴스. 무엇을(이름)·언제(칩)·어디서(플랫폼)·얼마에(스팀 가격)
    rk_ = f"rel-{now.isocalendar()[0]}-{now.isocalendar()[1]:02d}"
    if (force or (now.weekday() == 0 and now.hour >= 9)) and rk_ not in keys:
        games = weekly_releases(now)
        if len(games) >= 3:
            import tips as _tips
            from reels import render_tips as _rt
            items = []
            for g in games:
                d_ = datetime.strptime(g["date"], "%Y-%m-%d")
                # 화면에는 두 줄까지만 나온다: ① 무슨 게임인지 ② 어디서·얼마에.
                # 플랫폼·가격만 있으면 모르는 게임은 이름을 봐도 알 수 없다 (2027-01-02)
                lines = []
                if g.get("appid"):
                    try:
                        lines.append(_tips.steam_info(g["name"], app=g["appid"])["desc"])
                    except Exception as e:
                        print(f"  ! 게임 설명 실패 {g['name']}: {e}")
                if not lines:
                    lines.append(" · ".join(GENRE_KO[x.strip()] for x in (g.get("genre") or "").split(",") if x.strip() in GENRE_KO))
                pr = steam_price(g.get("appid"))
                where = " · ".join(filter(None, [", ".join(g.get("platforms") or []), f"스팀 {pr}" if pr else ""]))
                if where:
                    lines.append(where)
                lines = [x for x in lines if x]
                items.append({"name": g["name"], "img": g.get("img_hd") or g.get("img"), "chip": f"{d_.month}/{d_.day} 출시",
                              "appid": g.get("appid"), "lines": lines or [f"{d_.month}월 {d_.day}일 출시"], "id": g.get("appid") or g["name"]})
            hook = f"이번 주 출시 게임 {len(items)}개"
            (SITE / IGDIR / rk_).mkdir(parents=True, exist_ok=True)
            _rt(items, SITE / IGDIR / rk_ / "reel.mp4", hook, key=rk_)
            queue.append({"id": rk_, "kind": "reel", "files": ["reel.mp4"], "hook": hook, "tips": items, "made": time.time(),
                          "caption": _tips.caption(f"[알트탭 주간 출시] {hook}", items,
                                                   ["신작게임", "출시예정", "게임추천", "알트탭", "newgames"],
                                                   closing="저장해 두면 출시일에 맞춰 다시 꺼내 볼 수 있어요.")})
            print(f"인스타 준비: 이번 주 출시 게임 릴스 {len(games)}")
    # ③ 스토리 (매일 9시 이후): 하이라이트 '할인중'·'출시예정'용으로 게임 하나당 한 장씩, 끝나는 날(end)을 기록.
    #    하이라이트 넣고 빼기는 API 가 없어 평일 학습 작업이 크롬으로 한다 (data/ig_posted.json 의 hl·end 를 보고).
    if force or now.hour >= 9:
        today = now.strftime("%Y-%m-%d")
        storied = {(p.get("hl"), str(p.get("key"))) for p in posted.values() if p.get("hl")} |                   {(q.get("hl"), str(q.get("key"))) for q in queue if q.get("hl")}
        done = [p.get("hl") for p in posted.values() if p.get("hl") and p.get("date") == today] +                [q.get("hl") for q in queue if q.get("hl")]  # 하루 상한은 실행마다가 아니라 날짜 기준
        # 할인: 마감일을 아는 것만 (끝나면 내려야 하므로), 하루 3장까지
        n = done.count("deal")
        for x in dc.pick_deals(30):
            if n >= 3:
                break
            if not x.get("expiry") or x["expiry"][:10] <= today or ("deal", str(x["appid"])) in storied:  # 오늘 끝나는 건 제외
                continue
            sk = f"story-deal-{x['appid']}-{today}"
            queue.append({"id": sk, "kind": "story", "hl": "deal", "key": str(x["appid"]), "end": x["expiry"][:10],
                          "files": save_slides(sk, [dc.story(x)]), "appids": [x["appid"]]})
            n += 1
            print(f"인스타 준비: 할인 스토리 {x['name']} (~{x['expiry'][:10]})")
        # 출시 예정: 앞으로 21일 안에 나오는 게임, 하루 2장까지 (이미지 있는 것)
        cal = load(DATA / "calendar.json", {}).get("releases", [])
        covered = {re.sub(r"[^a-z0-9]", "", g.lower()) for a in load(DATA / "articles.json", []) for g in a.get("games_en") or []}
        def notable(r):  # 우리 기사에서 다룬 게임 > 3개 이상 플랫폼 동시 출시 (무명작 제외)
            return 2 if re.sub(r"[^a-z0-9]", "", r["title"].lower()) in covered else 1 if len(r.get("platforms") or []) >= 3 else 0
        soon = sorted([r for r in cal if today < r["date"] <= (now + timedelta(days=21)).strftime("%Y-%m-%d") and r.get("img") and notable(r)],
                      key=lambda r: (-notable(r), r["date"]))
        n = done.count("release")
        for r in soon:
            if n >= 2:
                break
            key = str(r.get("appid") or r["title"])
            if ("release", key) in storied:
                continue
            sk = f"story-rel-{re.sub(r'[^a-z0-9]+', '-', key.lower())[:40]}-{today}"
            queue.append({"id": sk, "kind": "story", "hl": "release", "key": key, "end": r["date"],
                          "files": save_slides(sk, [dc.release_story(r)]), "appids": [r["appid"]] if r.get("appid") else []})
            n += 1
            print(f"인스타 준비: 출시 예정 스토리 {r['title']} ({r['date']})")


PROOF_PROMPT = """너는 한국 게임 매체의 교열 기자다. 아래 기사가 인스타그램에 나가기 전 마지막 검수를 한다.
반드시 확인하고 고쳐라:
1. 게임·회사·캐릭터 이름: 국내 게이머와 게임 매체(인벤, 루리웹, 디스이즈게임)에서 실제로 쓰는 한글 표기.
   예: Deadlock=데드락, MARVEL Tōkon=마블 투혼, Ocarina of Time=시간의 오카리나. 아래 '표기 사전'에 있으면 그것을 따른다.
2. 맞춤법·띄어쓰기·오탈자
3. 어색하거나 끊긴 문장 (주어·서술어 호응)
4. 출처 제목과 숫자·날짜·플랫폼이 다르면 출처에 맞게
5. 요약(tldr) 줄끼리 같은 사실(날짜·숫자·내용)을 반복하면 반복된 줄을 빼라 (2줄이 되어도 된다)
6. 출처에 없는 평가·수식 문장("이전 시리즈를 뛰어넘는" 등)은 빼라
의미를 바꾸지 말고 틀린 부분만 고친다. 고칠 게 없으면 그대로 돌려준다.

표기 사전: {names}

입력(JSON): {art}

JSON 하나만 출력: {{"title": ..., "tldr": [...], "why": ..., "hook": ..., "games": [...], "fixes": ["무엇을 왜 고쳤는지"]}}"""


IG_COPY = """너는 인스타그램 매거진(예: @etc_zine)의 에디터다. 아래 게임 기사로 인스타 게시물을 만든다.
사진 위에는 짧게, 설명은 본문(캡션)에 충실하게.
"ig_head": 표지 제목 두 줄 [윗줄, 아랫줄] 각 6~14자. 윗줄은 대상, 아랫줄은 결론·숫자 (결론을 뒤로 숨기지 말 것). 예: ["GTA 6 맵 크기", "GTA 5의 두 배"], ["팬텀 블레이드 제로", "첫날 29만 명 접속"]
  게이머에게 직접 생기는 일(보안·용량·가격·마감·일정 변경·계정)이 있으면 아랫줄은 '내게 무슨 일인지·무엇을 해야 하는지'로. 예: ["GTA 6 프리로드", "212GB 비워 두세요"], ["니케 켰을 뿐인데", "PC 해킹 정황"]
  핵심이 누군가의 발언이면 윗줄에 짧은 따옴표 인용을 써도 된다. 예: ["“기부 아닙니다”", "번지, 마라톤 해명"]. 기사에 없는 위험·숫자로 겁주기 금지.
  모두가 아는 큰 소식(만점 리뷰·기록 경신·대작 출시)은 기사에 '유일한 예외·딱 하나 아쉬운 점·몇 년 만의 처음'이 있으면 그걸 아랫줄로. 예: ["메타크리틱 99점", "유일하게 80점 준 곳"], ["만점 리뷰 쏟아진 GTA 6", "딱 하나 지적된 30프레임"]. 기사에 없는 예외를 지어내지 말 것.
  추정·전망·유출 수치는 표지에도 '추정'·'전망'을 붙인다 (예: "예약 771만 장 추정"). 단정형 '돌파' 금지.
"ig_title": 캡션 맨 윗줄 제목 한 줄 18~34자. 표지 두 줄을 자연스러운 한 문장으로 잇되, 궁금증이 남게. 예: "메타크리틱 99점 GTA 6에 유일하게 80점 준 곳은?"
"ig_sub": 표지 한 줄 부제 20~34자, 핵심 숫자·날짜. 예: "11월 19일 출시, PS5 용량 약 210GB"
"ig_save": 독자가 날짜에 맞춰 할 일이 있을 때만(무료 배포·할인 마감·프리로드·예약·점검·보안 조치) 저장해 둘 이유를 쓴 한 문장, 해요체 25~45자. 대상 독자를 콕 집는다. 예: "GTA 6 기다리는 분이라면 저장해 두고 10일 프리로드 때 확인하세요." 할 일이 없으면 "" (억지로 만들지 말 것, 팔로우 권유 금지).
"ig_body": 캡션 본문 문단 5~7개 (해요체 '~했습니다/~인데요/~예정입니다'). 첫 문단은 한 문장 리드: 무엇이 달라지는지와 게이머에게 왜 중요한지를 함께.
  기사·체크 포인트에 있는 구체적 사실(이름, 날짜, 가격, 수치, 조건, 발언)을 빠짐없이 풀어 쓴다. 겉핥기 금지 — 독자가 '그래서 무엇을·언제·얼마에'를 알게.
  배경 맥락 한 문단 포함. 셋째 문단쯤 '이 소식이 특히 주목받는 이유는' 같은 말로 여는 문단 하나(이전 기록·경쟁작·작년과의 비교 등 기사 속 근거로, 여는 말은 매번 조금씩 바꿀 것). 무료·할인·예약·마감처럼 독자가 할 일이 있으면 마지막 문단에 언제까지·어디서·무엇을 하면 되는지 쓰고, 없으면 정리 한 문장. 감탄·과장·이모지·질문 유도 금지. 출처에 없는 사실 금지.
JSON 하나만: {{"ig_head": [..,..], "ig_title": "..", "ig_sub": "..", "ig_save": "..", "ig_body": ["..", ".."]}}

기사: {art}"""


def ig_copy(a):
    """etc_zine 식: 표지엔 짧은 두 줄 제목, 본문은 캡션에 해요체로 충실하게."""
    if a.get("ig_body"):
        return a
    try:
        import webzine
        art = {k: a.get(k) for k in ("title", "why", "tldr", "body", "check", "takeaway", "platforms")}
        r = webzine.llm(IG_COPY.format(art=json.dumps(art, ensure_ascii=False))) or {}
        head = r.get("ig_head")
        if isinstance(head, list) and len(head) == 2 and all(isinstance(x, str) and x.strip() for x in head):
            a["ig_head"] = "\n".join(x.strip() for x in head)
        if isinstance(r.get("ig_sub"), str):
            a["ig_sub"] = r["ig_sub"].strip()
        title_ = r.get("ig_title")
        if isinstance(title_, str) and 8 <= len(title_.strip()) <= 40:
            a["ig_title"] = title_.strip().strip("[]")
        save_ = r.get("ig_save")
        # 날짜·용량·가격 같은 숫자가 없는 '추후 공지 확인' 류는 저장할 이유가 약하므로 버린다
        if isinstance(save_, str) and 10 <= len(save_.strip()) <= 70 and "팔로우" not in save_ and re.search(r"\d", save_):
            a["ig_save"] = save_.strip()
        body = [x.strip() for x in r.get("ig_body") or [] if isinstance(x, str) and x.strip()]
        if len(body) >= 3:
            a["ig_body"] = body
        arts = load(DATA / "articles.json", [])
        for x in arts:
            if x["id"] == a["id"]:
                for k in ("ig_head", "ig_title", "ig_sub", "ig_save", "ig_body"):
                    if k in a:
                        x[k] = a[k]
        save(DATA / "articles.json", arts)
    except Exception as e:
        print(f"  ! 인스타 본문 작성 실패 (기존 요약으로): {e}")
    return a


def proofread(a):
    """인스타 게시 직전 교열: 게임명 표기·맞춤법·어색한 문장·숫자. 고친 내용은 기사에도 반영."""
    if a.get("proofread"):
        return a
    try:
        import webzine
        webzine.load_env()
        names = {v["en"]: v["ko"] for v in load(DATA / "names.json", {}).values() if v.get("ko")}
        art = {k: a.get(k) for k in ("title", "tldr", "why", "hook", "games", "games_en")}
        art["sources"] = [s_["title"] for s_ in a.get("sources", [])][:4]
        r = webzine.llm(PROOF_PROMPT.format(names=json.dumps(names, ensure_ascii=False)[:3000],
                                            art=json.dumps(art, ensure_ascii=False))) or {}
        changed = []
        for k in ("title", "why", "hook"):
            if isinstance(r.get(k), str) and r[k].strip() and r[k] != a.get(k):
                a[k] = r[k].strip(); changed.append(k)
        for k in ("tldr", "games"):
            if isinstance(r.get(k), list) and r[k] and all(isinstance(x, str) for x in r[k]) and r[k] != a.get(k):
                a[k] = r[k]; changed.append(k)
        a["proofread"] = time.time()
        if r.get("fixes"):
            a.setdefault("fixes", []).extend(f"[교열] {f}" for f in r["fixes"] if isinstance(f, str))
        # 기사 원본에도 반영 (사이트 기사도 같이 고쳐지게)
        arts = load(DATA / "articles.json", [])
        for x in arts:
            if x["id"] == a["id"]:
                for k in changed + ["proofread", "fixes"]:
                    if k in a:
                        x[k] = a[k]
                if changed:
                    x["edited"] = time.time()
        save(DATA / "articles.json", arts)
        if changed:
            print(f"  교열: {a['title'][:30]} ({', '.join(changed)})")
    except Exception as e:
        print(f"  ! 교열 실패: {e}")
    return a


def ensure_hook(a, lang="ko"):
    """릴스 첫 화면 훅 문구가 없으면 AI 로 짧게 만든다 (가벼운 모델 1회)."""
    k = "hook" if lang == "ko" else "hook_en"
    if a.get(k):
        return
    try:
        import webzine
        webzine.load_env()
        if lang == "ko":
            q = ("다음 게임 기사로 인스타 릴스 첫 화면에 크게 띄울 훅 문구를 8~16자로 만들어라. "
                 '궁금증·숫자·반전을 살리고 과장·낚시는 금지. JSON: {"hook": "..."}\n제목: ' + a["title"])
        else:
            q = ('Write a 3-6 word Instagram Reel hook for this game news. No clickbait lies. JSON: {"hook": "..."}\n'
                 "Title: " + (a.get("title_en") or a["title"]))
        r = webzine.llm(q, prefer_lite=True) or {}
        if isinstance(r.get("hook"), str) and r["hook"].strip():
            a[k] = r["hook"].strip()
    except Exception as e:
        print(f"  ! 훅 생성 실패: {e}")


def regen_one(q, arts):
    from carousel import build_carousel
    kind = q.get("kind", "news")
    folder = SITE / IGDIR / q["id"]
    if q.get("prebuilt"):  # 특집: 미리 만들어 저장소에 넣어 둔 파일을 그대로 쓴다
        folder.mkdir(parents=True, exist_ok=True)
        for f in q["files"]:
            shutil.copy(ROOT / q["prebuilt"] / f, folder / f)
        return
    a = next((x for x in arts if x["id"] == q["id"]), None)
    if kind == "reel":
        if (folder / "reel.mp4").exists():
            return
        folder.mkdir(parents=True, exist_ok=True)
        if q.get("quiet"):
            import bgm
            bgm.QUIET.add(q["id"])
        if a and q.get("trailer"):
            try:
                from trailer_reel import build as build_trailer
                build_trailer(a, folder / "reel.mp4")
                return
            except Exception as e:
                print(f"  ! 트레일러 재생성 실패, 일반 릴스로: {e}")
        if a:
            from reels import render
            a = {**a, "hook": a.get("hook") or q.get("hook"), "hook_en": a.get("hook_en") or q.get("hook_en")}
            render(a, folder / "reel.mp4", lang=PROFILE, handle=HANDLE_P)
        elif q.get("tips"):  # 꿀팁 릴스
            from reels import render_tips
            render_tips(q["tips"], folder / "reel.mp4", q["hook"], key=q["id"], hook_sub=q.get("hook_sub"),
                        **({"end_text": q["end_text"]} if q.get("end_text") else {}))
        elif q.get("appids"):  # 할인 릴스
            rebuild_deal(q)
    elif kind == "series":
        if not folder.exists() and q.get("arts"):
            from carousel import build_weekly_top
            top = [x for i in q["arts"] for x in arts if x["id"] == i]
            if top:
                save_slides(q["id"], build_weekly_top(top))
        elif not folder.exists() and q.get("rel"):
            from carousel import build_weekly_releases
            save_slides(q["id"], build_weekly_releases(q["rel"]))
    elif kind in ("deal", "story"):
        if not folder.exists():
            rebuild_deal(q)
    elif not folder.exists() and a and q.get("vtexts"):
        from video_carousel import build as build_vcar
        build_vcar(a, folder, q["vtexts"])
    elif not folder.exists() and a:
        for i, im in enumerate(build_carousel(a, lang=PROFILE, handle=HANDLE_P)[:10], 1):
            folder.mkdir(parents=True, exist_ok=True)
            im.convert("RGB").save(folder / f"{i:02d}.jpg", quality=88)


def prepare():
    # 인스타 준비 단계의 LLM(문구·교열) 호출은 합쳐서 4분, 한 번에 90초까지만 — 넘기면 교열 없이 준비를 마친다
    os.environ.setdefault("LLM_DEADLINE", str(time.time() + 240))
    os.environ.setdefault("LLM_TIMEOUT", "90")
    from carousel import build_carousel
    arts = load(DATA / "articles.json", [])
    if PROFILE == "en":  # 영문 계정: 영문 제목·요약이 있는 기사만
        arts = [a for a in arts if a.get("title_en") and a.get("tldr_en")]
    posted = load(POSTED, {})
    queue = [q for q in load(QUEUE, []) if q["id"] not in posted]
    queued = {q["id"] for q in queue}
    today = datetime.now().strftime("%Y-%m-%d")
    reels_today = sum(1 for p in posted.values() if p.get("kind") == "reel" and p.get("date") == today and not p.get("forced"))         + sum(1 for q in queue if q.get("kind") == "reel" and q.get("not_before", "") <= today)
    # 릴스는 캐러셀 한도와 별도로 하루 IG_REELS_DAILY 건
    want_reel = reels_today < int(os.environ.get("IG_REELS_DAILY", 3))
    # 속보: 6시간 안에 쓴 초대형 소식(화제성 IG_BREAK_POP 이상)은 하루 한도와 상관없이 바로 릴스로
    brk_pop = float(os.environ.get("IG_BREAK_POP", 16))
    breaking = [a for a in pick([a for a in arts if a["id"] not in queued], posted, 3, queued, cap=False, by_pop=True)
                if popularity(a) - {0: 100, 1: 50}.get(priority(a), 0) >= brk_pop  # 우선순위 가점은 속보 판정에서 뺀다
                and time.time() - a.get("written", a["ts"]) < 6 * 3600][:1]
    cands = breaking[:]
    # 릴스 제작도 하루 1개 (2026-11-03 지시): 게시가 하루 1건이라 남는 영상은 버려질 뿐이다.
    # 11시 빌드부터 그날 가장 화제인 기사로 1개 만들고, 이미 대기 중이거나 오늘 게시했으면 더 만들지 않는다.
    # 속보는 오늘 아직 아무것도 안 올렸을 때만 추가로 만든다 (우선 게시되고 남은 1개는 30시간 뒤 정리됨)
    fed_today = any(p.get("date") == today and p.get("kind") != "story" for p in posted.values())
    made = reels_today >= 1 or fed_today or datetime.now().hour < int(os.environ.get("IG_MAKE_FROM", 11))
    if made:
        cands = [] if fed_today else cands
        want_reel = False
    cands += [a for a in (pick([a for a in arts if a["id"] not in queued], posted, 1, queued, cap=False, by_pop=True)
                          if want_reel else []) if a["id"] not in {b["id"] for b in cands}]
    # 카드뉴스는 사진·표가 핵심인 기사만 (선수 사진·결과표·공식 이미지) — 나머지 소식은 릴스로만
    visual = lambda a: a.get("esports") or a.get("img_src") == "Riot Games" or a.get("gallery")
    reels_cap = int(os.environ.get("IG_REELS_DAILY", 3)) + int(os.environ.get("IG_DAILY", 1))
    if reels_today < reels_cap and not made:
        cands += [a for a in pick([a for a in arts if a["id"] not in queued and visual(a)], posted,
                                  int(os.environ.get("IG_PER_RUN", 1)), queued)
                  if a["id"] not in {c["id"] for c in cands}]
    for a in cands:
        if PROFILE == "ko":
            proofread(a)  # 게시 전 교열 (게임명·맞춤법·어색한 문장)
            ig_copy(a)    # 표지 두 줄 제목 + 해요체 캡션 본문
        is_brk = a in breaking
        if is_brk or visual(a) or (want_reel and reels_today < int(os.environ.get("IG_REELS_DAILY", 3))):
            try:  # 릴스: 도달이 가장 넓은 형식 → 하루 상위 기사 몇 건은 영상으로
                from reels import render
                ensure_hook(a, PROFILE)
                (SITE / IGDIR / a["id"]).mkdir(parents=True, exist_ok=True)
                trailer = None
                if somber(a):
                    import bgm
                    bgm.QUIET.add(a["id"])
                if PROFILE == "ko" and a.get("appid") and video_news(a) and not somber(a):
                    try:  # 기사와 맞는 공식 트레일러가 있으면 소리 그대로 세로 편집해서 올린다
                        from trailer_reel import build as build_trailer
                        trailer = build_trailer(a, SITE / IGDIR / a["id"] / "reel.mp4")
                    except Exception as e:
                        print(f"  ! 트레일러 릴스 안 됨, 일반 릴스로: {e}")
                if not trailer:
                    render(a, SITE / IGDIR / a["id"] / "reel.mp4", lang=PROFILE, handle=HANDLE_P)
                cap_ = caption(a) if PROFILE == "ko" else caption_en(a)
                if trailer:
                    cap_ = cap_.replace("\n출처:", f"\n영상: {trailer} (게임사 공식)\n출처:", 1)
                if is_brk:
                    cap_ = ("[속보] " if PROFILE == "ko" else "BREAKING: ") + cap_
                queue.append({"id": a["id"], "kind": "reel", "files": ["reel.mp4"], "caption": cap_, "trailer": bool(trailer),
                              "hook": a.get("hook"), "hook_en": a.get("hook_en"), "breaking": is_brk,
                              **({"quiet": True} if somber(a) else {})})
                reels_today += 0 if is_brk else 1
                print(f"인스타 준비({'속보 ' if is_brk else ''}릴스): {a['title']}")
                continue
            except Exception as e:
                print(f"  ! 릴스 생성 실패, 캐러셀로: {e}")
        if PROFILE == "ko" and a.get("appid") and video_news(a):
            try:  # 영상 캐러셀: 위쪽에 스팀 공식 트레일러, 아래 소제목·설명
                from video_carousel import build as build_vcar
                files, texts = build_vcar(a, SITE / IGDIR / a["id"])
                queue.append({"id": a["id"], "files": files, "caption": caption(a), "vtexts": texts})
                print(f"인스타 준비(영상 캐러셀): {a['title']}")
                continue
            except Exception as e:
                print(f"  ! 영상 캐러셀 실패, 일반 카드로: {e}")
        try:
            slides = build_carousel(a, lang=PROFILE, handle=HANDLE_P)[:10]  # 캐러셀 최대 10장
        except Exception as e:
            print(f"  ! 캐러셀 생성 실패 {a['id']}: {e}")
            continue
        names = []
        for i, im in enumerate(slides, 1):
            name = f"{i:02d}.jpg"
            (SITE / IGDIR / a["id"]).mkdir(parents=True, exist_ok=True)
            im.convert("RGB").save(SITE / IGDIR / a["id"] / name, quality=88)
            names.append(name)
        queue.append({"id": a["id"], "files": names, "caption": caption(a) if PROFILE == "ko" else caption_en(a)})
        print(f"인스타 준비: {a['title']} ({len(names)}장)")
    try:
        if PROFILE == "ko":  # 할인·시리즈는 한국어 계정만 (원화 가격)
            prepare_deals(queue, posted)
    except Exception as e:
        import traceback
        print(f"  ! 할인 게시물 준비 실패: {e}")
        st = load(DATA / "state.json", {})
        st["ig_deals_err"] = traceback.format_exc()[-600:]
        save(DATA / "state.json", st)
    # 이미 대기 중인 게시물의 이미지·영상도 다시 만들어 배포본에 포함 (사이트는 매번 새로 빌드되므로)
    for q in queue:
        try:
            regen_one(q, arts)
        except Exception as e:  # 하나가 실패해도 나머지는 준비
            print(f"  ! 재생성 실패 {q['id']}: {e}")
    save(QUEUE, queue)


ENDINGS = [("됨", "됐다"), ("함", "했다"), ("임", "이다"), ("짐", "졌다"), ("음", "었다"), ("냄", "냈다"), ("둠", "뒀다"),
           ("줌", "줬다"), ("봄", "봤다"), ("옴", "왔다"), ("감", "갔다"), ("섬", "섰다")]


# 대상이 주어인 경우가 많은 명사는 '~됐다', 상태는 '~한다'
NOUN_END = {"출시": "됐다", "공개": "됐다", "탑재": "됐다", "추가": "됐다", "적용": "됐다", "연기": "됐다", "확정": "됐다",
            "인하": "됐다", "인상": "됐다", "종료": "됐다", "개시": "됐다", "도입": "됐다", "유출": "됐다", "지원": "한다", "제공": "된다"}
NOUN_IS = ("예정", "계획", "방침", "전망", "상황", "상태", "중", "가능성", "목표", "방향", "수준", "규모", "전략")


def to_news_tone(t):
    """'~시작됨', '~출시' 같은 개조식 끝맺음을 기사체('~시작됐다.', '~출시했다.')로."""
    t = t.strip().rstrip(".")
    if t.endswith("다"):
        return t + "."
    for a_, b_ in ENDINGS:
        if t.endswith(a_):
            return t[: -len(a_)] + b_ + "."
    if t.endswith(NOUN_IS):
        return t + "이다."
    for n_, e_ in NOUN_END.items():
        if t.endswith(n_):
            return t + e_ + "."
    if t and "가" <= t[-1] <= "힣":
        return t + "했다."
    return t + "."


# 이미지 속 문장은 개조식: '출시됐다.' → '출시', '이어졌다.' → '이어짐'
CARD_CUT = ["하였습니다", "되었습니다", "했습니다", "됐습니다", "합니다", "됩니다", "입니다", "하였다", "되었다",
            "했다", "됐다", "한다", "된다", "이다", "됨", "함", "임"]
CARD_MAP = [("졌다", "짐"), ("났다", "남"), ("왔다", "옴"), ("섰다", "섬"), ("냈다", "냄"), ("줬다", "줌"), ("봤다", "봄"),
            ("갔다", "감"), ("놨다", "놓음"), ("뒀다", "둠"), ("었다", "음"), ("았다", "음"), ("였다", "임"), ("있다", "있음"), ("없다", "없음"),
            ("는다", "음"), ("렸다", "림"), ("켰다", "킴"), ("췄다", "춤"), ("웠다", "움"), ("겼다", "김"), ("쳤다", "침")]


def to_card_tone(t):
    """기사체 → 개조식. '공개했다'→'공개', '전했다'→'전함', '중심이 됐다'→'중심이 됨', '이어졌다'→'이어짐'."""
    t = t.strip().rstrip(".").strip()
    head, _, last = t.rpartition(" ")
    pre = (head + " ") if head else ""
    rules = [  # (어미, 명사 뒤면 떼고, 짧은 동사면 붙일 말)
        (("하였습니다", "했습니다", "합니다", "하였다", "했다", "한다"), "함"),
        (("되었습니다", "됐습니다", "됩니다", "되었다", "됐다", "된다"), "됨"),
        (("입니다", "이다"), "임"),
    ]
    for ends, short in rules:
        for e in ends:
            if last.endswith(e):
                stem = last[: -len(e)]
                if not stem:            # '중심이 됐다' 처럼 띄어 쓴 경우
                    return pre + short
                if len(stem) >= 2:      # '공개했다' → '공개', '출시됐다' → '출시'
                    return pre + stem
                return pre + stem + short  # '전했다' → '전함'
    for a_, b_ in CARD_MAP:
        if last.endswith(a_):
            return pre + last[: -len(a_)] + b_
    return t


QUESTIONS = {"신작": ["출시되면 바로 해볼 생각 있으신가요?", "이 게임 기대되시나요?"],
             "업데이트": ["이번 업데이트 어떻게 보시나요?", "가장 반가운 변화는 무엇인가요?"],
             "업계": ["이 소식 어떻게 보시나요?", "업계에 어떤 영향이 있을까요?"],
             "하드웨어": ["구매 의향 있으신가요?", "이 가격 어떻게 보시나요?"],
             "할인·이벤트": ["이번에 장바구니에 담을 게임은?"], "e스포츠": ["누가 이길 것 같나요?"]}


def question(a):
    qs = QUESTIONS.get(a.get("category"), ["이 소식 어떻게 보시나요?"])
    return qs[int(hashlib.md5(a["id"].encode()).hexdigest(), 16) % len(qs)]


FOLLOW_LINE = "게임 소식에 공짜·할인·마감일까지 매일 챙겨 드려요. [알트탭] 팔로우."
MAX_TAGS = 5  # 캡션에 직접 넣을 때 한도 (2025년 12월 공지 기준)
FEED_GAP = 2.5 * 3600  # 피드 게시 사이 최소 간격 (초)
COMMENT_TAGS = 25  # 첫 댓글 해시태그 수: 사용자 지시로 많이 단다 (2026-11-15). 댓글이 막히면 5개로 다시 시도

# 게시물마다 붙이는 공통 태그 (한국어 검색 + 영어 검색)
BASE_TAGS = ["게임", "게임뉴스", "게임소식", "게이머", "게임스타그램", "겜스타그램", "게임추천", "알트탭",
             "gaming", "gamer", "videogames", "gamingnews", "gamenews", "instagaming"]
PLATFORM_TAGS = {"PC": ["PC게임", "스팀"], "PS5": ["PS5", "플스5", "playstation5"], "Xbox": ["엑스박스", "xbox"],
                 "Switch 2": ["닌텐도스위치2", "nintendoswitch2"], "Switch": ["닌텐도스위치", "nintendoswitch"],
                 "Mobile": ["모바일게임"]}
ESPORTS_TAGS = ["롤", "리그오브레전드", "LoL", "leagueoflegends", "e스포츠", "이스포츠", "esports", "롤드컵", "worlds2026", "LCK"]


def more_tags(a):
    """게임명·기종·분야로 넓힌 해시태그 (중복은 caption 에서 걸러진다)."""
    tags = ["".join(ch for ch in g if ch.isalnum()).lower() for g in (a.get("games_en") or [])[:2]]
    if a.get("esports") or a.get("category") == "e스포츠":
        tags += ESPORTS_TAGS  # e스포츠는 기종 태그(스팀 등) 대신 대회 태그
    else:
        for p_ in a.get("platforms") or []:
            tags += PLATFORM_TAGS.get(p_, [])
    return tags + BASE_TAGS


def check_icon(k, v):
    """정보 블록 앞 이모지: 가격 💰, 날짜 📅, 기기 🎮, 그 외 📌."""
    if re.search(r"가격|비용|₩|\d원|\$", k + v):
        return "💰"
    if re.search(r"출시|발매|기간|시작|마감|프리로드|배포|일정|\d월 \d", k + v):
        return "📅"
    if re.search(r"플랫폼|PC|PS5|Xbox|스위치|용량", k):
        return "🎮"
    return "📌"


def caption(a):
    tags = ["".join(ch for ch in g if ch.isalnum()) for g in (a.get("games") or [])[:2]]
    if a.get("esports") or a.get("category") == "e스포츠":  # 롤드컵 등: 언급된 한국팀 태그
        txt = " ".join([a["title"]] + a.get("tldr", []) + a.get("body", []))
        tags = ["롤드컵", "LCK"]
        for k, ts in (("T1", ["T1", "페이커"]), ("Gen.G", ["젠지", "GenG"]), ("젠지", ["젠지", "GenG"]),
                      ("Hanwha", ["한화생명e스포츠", "HLE"]), ("한화생명", ["한화생명e스포츠", "HLE"]),
                      ("Dplus", ["디플러스기아", "DplusKIA"]), ("디플러스", ["디플러스기아", "DplusKIA"]),
                      ("KT Rolster", ["kt롤스터"]), ("Nongshim", ["농심레드포스"])):
            if k in txt:
                tags += ts[:1]
    tags += [HASHTAG[a["category"]]] if a.get("category") in HASHTAG else []
    tags += ["게임뉴스", "알트탭"] + more_tags(a)
    srcs = [s_["name"] for s_ in a.get("sources", [])]
    if a.get("ig_body"):  # 인스타 매거진식: [제목] → 리드 → 본문 → 정보 블록
        # @traiangle_club 식: 피드 미리보기 첫 줄에 대괄호 제목 (없으면 표지 두 줄을 이어 씀)
        head_ = a.get("ig_title") or " ".join((a.get("ig_head") or "").split("\n")).strip()
        lines = [f"[{head_}]", ""] if head_ else []
        for p_ in a["ig_body"]:
            lines += [p_, ""]
        lines = lines[:-1]
    else:
        lines = [a["title"], ""] + [to_news_tone(t) for t in a.get("tldr", [])[:3]]
    if a.get("check"):  # 저장하고 다시 볼 실용 정보
        wrote = datetime.fromtimestamp(a.get("written") or a.get("ts") or time.time())  # 요일 계산 기준일
        lines += [""] + [f"{check_icon(c['k'], c['v'])} {c['k']}: {with_weekday(c['v'], wrote)}" for c in a["check"][:6]]
    if a.get("ig_save"):  # etc_zine 식: 할 일이 있는 소식에만, 대상 독자를 집어 저장 이유 한 줄
        lines += ["", "🔖 " + with_weekday(a["ig_save"], datetime.fromtimestamp(a.get("written") or a.get("ts") or time.time()))]
    if a.get("takeaway") and not a.get("ig_body"):
        lines += ["", a["takeaway"]]
    if srcs:
        lines += ["", "출처: " + srcs[0] + (f" 외 {len(srcs) - 1}곳" if len(srcs) > 1 else "")]
    uniq = {}
    for t in tags:  # 대소문자만 다른 태그는 하나로 (#LeagueOfLegends / #LeagueofLegends)
        if t and t.lower() not in uniq:
            uniq[t.lower()] = t
    lines += ["", " ".join("#" + t for t in list(uniq.values())[:COMMENT_TAGS])]  # 질문 문구 없이 기사체로
    return "\n".join(lines)[:2100]


TAG_EN = {"신작": "newgame", "업데이트": "gameupdate", "업계": "gamingindustry", "하드웨어": "gaminghardware",
          "할인·이벤트": "gamedeals", "e스포츠": "esports"}


def caption_en(a):
    tags = ["gamingnews", "gamenews", "gaming", "videogames", "alttab"]
    tags += [TAG_EN[a["category"]]] if a.get("category") in TAG_EN else []
    tags += [p.replace(" ", "").lower() for p in a.get("platforms", [])]
    tags += ["".join(ch for ch in g if ch.isalnum()).lower() for g in (a.get("games_en") or [])[:2]]
    srcs = [s_["name"] for s_ in a.get("sources", [])]
    lines = [a.get("title_en") or a["title"], ""] + [f"▪ {t.rstrip('.')}." for t in (a.get("tldr_en") or [])[:3]]
    if srcs:
        lines += ["", "Source: " + srcs[0] + (f" +{len(srcs) - 1} more" if len(srcs) > 1 else "")]
    lines += ["", "Which game are you watching? 👇", "", " ".join("#" + t for t in dict.fromkeys(t for t in tags if t))]
    return "\n".join(lines)[:2100]


# ---------- 게시 ----------
def site_url():
    return (os.environ.get("SITE_URL") or "https://khb950404-creator.github.io/gamewebzine/").rstrip("/") + "/"


def wait_url(url, tries=24):
    """배포 직후엔 CDN 에 아직 없을 수 있다 → 이미지가 실제로 열릴 때까지 대기 (최대 약 4분)."""
    for _ in range(tries):
        try:
            r = urllib.request.urlopen(urllib.request.Request(url + f"?v={int(time.time())}", method="HEAD"), timeout=15)
            if r.status == 200 and any(k in r.headers.get("Content-Type", "") for k in ("image", "video")):
                return True
        except Exception:
            pass
        time.sleep(10)
    return False


def split_tags(caption):
    """캡션 = 본문 + 맨 끝 해시태그 줄 → (본문, 해시태그). 본문은 깔끔하게, 해시태그는 첫 댓글로 단다."""
    lines = caption.rstrip().split("\n")
    tags = []
    while lines and lines[-1].strip().startswith("#"):
        tags.insert(0, lines.pop().strip())
    return "\n".join(lines).rstrip(), " ".join(" ".join(tags).split()[:COMMENT_TAGS])


def clean_caption(caption):
    """댓글 방식이 막혀 있으면(권한 없음) 해시태그를 캡션에 그대로 둔다."""
    body, tags = split_tags(caption)
    if load(DATA / "state.json", {}).get("ig_comment_tags") is False:
        tags = " ".join(tags.split()[:MAX_TAGS])  # 캡션에는 5개까지만
        return f"{body}\n\n{tags}" if tags else body
    return body


def comment_tags(mid, caption):
    """게시 직후 첫 댓글로 해시태그. 권한이 없으면 다음부터는 캡션에 넣도록 기록."""
    body, tags = split_tags(caption)
    if not tags or load(DATA / "state.json", {}).get("ig_comment_tags") is False:
        return
    try:
        try:
            api("POST", f"{mid}/comments", message=tags)
        except Exception as e:  # 태그가 많아서 막혔을 수 있다 → 5개로 한 번 더
            print(f"  ! 해시태그 {len(tags.split())}개 댓글 실패, 5개로 재시도: {e}")
            api("POST", f"{mid}/comments", message=" ".join(tags.split()[:MAX_TAGS]))
        st = load(DATA / "state.json", {})
        st["ig_comment_tags"] = True
        save(DATA / "state.json", st)
    except Exception as e:
        print(f"  ! 해시태그 댓글 실패 (다음부터 캡션에 넣음): {e}")
        st = load(DATA / "state.json", {})
        st["ig_comment_tags"] = False
        save(DATA / "state.json", st)


def wait_ready(cid, tries=30):
    for _ in range(tries):
        st = api("GET", cid, fields="status_code").get("status_code")
        if st == "FINISHED":
            return
        if st in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"컨테이너 {cid} 상태 {st}")
        time.sleep(8)  # 너무 자주 확인하면 API 호출 한도에 걸린다
    raise RuntimeError("컨테이너 준비 시간 초과")


def publish():
    if os.environ.get(ENABLED_ENV) != "1" or not os.environ.get(UID_ENV):
        print(f"{ENABLED_ENV} 가 1이 아니거나 계정 정보가 없어 게시하지 않음 ({PROFILE})")
        return
    # 동시에 두 번 실행돼 같은 게시물이 중복으로 올라가는 것을 막는 잠금 (20분 지나면 무효)
    lock = DATA / f".ig_publish{SUF}.lock"
    if lock.exists() and time.time() - lock.stat().st_mtime < 20 * 60:
        print("다른 게시 작업이 진행 중이라 건너뜀")
        return
    lock.write_text(str(os.getpid()))
    try:
        _publish()
    finally:
        lock.unlink(missing_ok=True)


def _publish():
    # 게시 시간대 (한국 시간): 기본 10~23시.
    # 2026-12-13: 12시 시작이던 것을 10시로. GitHub 예약 실행이 하루 2~3번, 아무 시각에나 돌아서 12/9(11:43)·12/13(10:17)
    # 실행이 창 밖이라 그날 피드가 비었다. 이 PC의 10:40 실행(codex_issue.py)도 창 안에 들어온다
    # 매시간 예약은 GitHub 가 대부분 건너뛴다 → ig.yml 이 이 시간대에 4번 따로 깨워 빈 날을 막는다 (매일 피드 1·스토리 1)
    lo, hi = (int(x) for x in os.environ.get("IG_HOURS", "10-23").split("-"))
    if not (lo <= datetime.now().hour < hi) and os.environ.get("IG_FORCE") != "1":
        print(f"게시 시간대({lo}~{hi}시)가 아니라 건너뜀")
        return
    refresh_if_needed()
    refresh_threads()
    uid = os.environ[UID_ENV]
    queue, posted = load(QUEUE, []), load(POSTED, {})
    # 오래된 대기열 정리: 뉴스·릴스는 기사 작성 후 30시간, 스토리는 그날만
    arts = {a["id"]: a for a in load(DATA / "articles.json", [])}
    today = datetime.now().strftime("%Y-%m-%d")
    def fresh(q):
        # 마감이 있는 게시물(세일 특집·무료 배포): 끝났거나 3시간도 안 남았으면 올리지 않는다
        ends = [q["until"]] if q.get("until") else [x["until"] for x in q.get("tips") or [] if x.get("until")]
        if ends and min(ends) - time.time() < 3 * 3600:
            return False
        if q["id"].startswith(("deals-", "sale-")) and sale_covered(posted):
            return False
        # Codex 뉴스: 고른 지 사흘이 지나면 새 소식이 아니다 (12/23에 고른 디플러스 기아 기사가 12/27에 나갔다)
        if q.get("codex") and time.time() - q.get("made", time.time()) > 72 * 3600:
            return False
        if q.get("feature"):
            return True
        if q.get("tips"):  # 꿀팁 릴스는 만든 주 안에서만 (3일 지나면 날짜가 틀어진다)
            return time.time() - q.get("made", time.time()) < 3 * 86400
        if q.get("kind") == "story":
            return q["id"].endswith(today) or q["id"].endswith(today.replace("-", ""))
        # 주간 시리즈(deals-2026-46 등): 그 주가 지나면 '이번 주'가 틀린 말이 된다. 기사가 없는 항목이라 아래 30시간
        # 규칙에 안 걸려 4주 전 할인 카드가 대기열에 남아 있었다 (2026-12-13). 다음 주 월요일까지만 둔다
        wk = re.search(r"-(\d{4})-(\d{2})(?:-reel)?$", q["id"])
        if wk:
            week_start = datetime.strptime(f"{wk[1]}-{wk[2]}-1", "%G-%V-%u")
            return datetime.now() - week_start < timedelta(days=8)
        a = arts.get(q["id"])
        return a is None or time.time() - a.get("written", a["ts"]) < 30 * 3600
    dropped = [q["id"] for q in queue if not fresh(q)]
    queue = [q for q in queue if fresh(q)]
    if dropped:
        print(f"오래된 대기 {len(dropped)}건 정리")
    order = {"reel": 0, "series": 1, "deal": 2, "news": 3}
    # 꿀팁 릴스(수·금)는 2주 연속 특집(젤다·프래그먼터리 오더)에 밀려 한 번도 못 올라갔다 (11-04 chk 3일 대기 후 폐기)
    # → 특집과 같은 첫 단계로 올리고, 만든 지 20시간이 지나면 같은 단계(GTA·젤다) 특집보다 먼저. 롤드컵(0단계)은 그대로 위
    # 시즌 세일 특집 릴스(세일당 한 번)도 첫 단계로: Codex 지정 기사가 하루 3건을 다 채워 겨울 세일 릴스가
    # 12/19부터 일주일 동안 한 번도 못 나갔다 (2026-12-26)
    def sale_reel(q):
        return q.get("kind") == "reel" and q["id"].startswith("sale-")
    # 하루 넘게 기다린 Codex 뉴스는 맨 앞: 새 GTA 소식이 계속 앞질러 다른 이슈가 나흘 밀렸다
    def waited(q):
        return bool(q.get("codex")) and time.time() - q.get("made", time.time()) > 24 * 3600
    queue.sort(key=lambda q: (not waited(q), not (q.get("feature") or q.get("tips") or sale_reel(q)), not q.get("breaking"),
                              min(1, priority(arts.get(q["id"]) or {"title": q.get("caption", "")[:80]})) if q.get("tips") or sale_reel(q)
                              else priority(arts.get(q["id"]) or {"title": q.get("caption", "")[:80]}),
                              not (sale_reel(q) or (q.get("tips") and time.time() - q.get("made", time.time()) > 20 * 3600)),
                              order.get(q.get("kind", "news"), 4)))  # 속보 > 롤드컵 > GTA 6 > 나머지
    budget = int(os.environ.get("IG_PUBLISH_MAX", 99))  # 시간대 실행에서는 2건씩
    # 인사이트 학습: 반응 좋은 시간대엔 1건 더, 약한 시간대엔 1건 덜 (강제 게시 땐 그대로)
    hr = (learned().get("hour") or {}).get(str(datetime.now().hour))
    if hr is not None and os.environ.get("IG_FORCE") != "1" and budget < 50:
        budget = budget + 1 if hr > 0.3 else max(1, budget - 1) if hr < -0.3 else budget
    # 하루 총량 상한: "들어갈 때마다 뜬다"는 피드백 (2026-11-03) → 피드(릴스 포함)·스토리 각 하루 딱 1건
    # 2026-12-07 노선 변경(docs/intent/알트탭-노선.md): 피드 하루 3건, 대신 2시간 30분 이상 간격
    feed_max, story_max = int(os.environ.get("IG_FEED_MAX", 3)), int(os.environ.get("IG_STORY_MAX", 1))
    last_feed = max([v.get("ts", 0) for v in posted.values() if v.get("kind") != "story"] or [0])
    feed_today = sum(1 for v in posted.values() if v.get("date") == today and v.get("kind") != "story")
    story_today = sum(1 for v in posted.values() if v.get("date") == today and v.get("kind") == "story")
    if os.environ.get("IG_FORCE") != "1":
        budget = min(budget, feed_max - feed_today)
        # 피드 자리 비워두기 (data/ig_hold.json {"날짜": 시}): 리뷰 엠바고처럼 언제 뜰지 모르는 소식용. 그 시각까지 피드 게시 보류
        hold = load(DATA / "ig_hold.json", {}).get(today)
        if hold and datetime.now().hour < int(hold):
            print(f"오늘 피드는 {hold}시까지 비워 둠 (예약 소식 대기)")
            budget = 0
    for q in list(queue):
        if q.get("kind") != "story" and budget <= 0:
            continue
        if q.get("kind") == "story" and story_today >= story_max and os.environ.get("IG_FORCE") != "1":
            continue
        if q["id"] in posted:
            queue.remove(q)
            continue
        if q.get("not_before", "") > today:  # 날짜를 정해 둔 예약 게시물 (출시일 등)
            continue
        # 피드끼리는 2시간 30분 이상 띄운다: 하루 3건이 한꺼번에 뜨면 스팸처럼 보인다
        if q.get("kind") != "story" and time.time() - last_feed < FEED_GAP and os.environ.get("IG_FORCE") != "1":
            continue
        # 사진 카드(시리즈·뉴스 카드)는 21시까지 피드 자리를 릴스에 양보: 하루 1건뿐인데 11-10·11-12 시리즈가
        # 그 자리를 먹었다 (도달 5·4 vs 같은 주 릴스 106~1,555). 21시까지 릴스가 없으면 그때 카드를 올린다
        if q.get("kind", "news") in ("series", "news", "deal") and not q.get("breaking") and datetime.now().hour < 21 and os.environ.get("IG_FORCE") != "1":
            continue
        qt = (arts.get(q["id"]) or {}).get("title")
        if qt and q.get("kind") not in ("story", "series", "deal") and any(
                same_story(qt, t) for t in recent_titles(posted, arts, 72)):
            print(f"  같은 소식 이미 게시 — 건너뜀: {qt}")
            queue.remove(q)
            continue
        try:
            kind = q.get("kind", "news")
            if not wait_url(f"{site_url()}{IGDIR}/{q['id']}/{q['files'][0]}", tries=6):
                print(f"  ! 사이트에 아직 파일 없음, 다음 기회에: {q['id']}")  # 오래 기다리지 않음 (시간 초과 방지)
                if q.get("feature") and kind != "story":
                    budget = 0  # 지정 게시물이 준비 안 됐으면 다른 게시물로 그날 자리를 채우지 않는다 (11-04 소닉 대체 게시 사고)
                continue
            if kind == "reel":
                cap = q["caption"]
                if not q.get("trailer") and not q.get("quiet"):  # 배경음 곡 표기 (CC BY 조건)
                    from bgm import credit
                    if credit(q["id"]) and "음악:" not in cap:
                        body, tg = split_tags(cap)  # 해시태그 줄은 맨 끝에 남겨야 첫 댓글로 분리된다
                        cap = body + "\n" + credit(q["id"]) + ("\n\n" + tg if tg else "")
                c = api("POST", f"{uid}/media", media_type="REELS", video_url=f"{site_url()}{IGDIR}/{q['id']}/reel.mp4",
                        caption=clean_caption(cap), share_to_feed="true", thumb_offset="800")["id"]  # 훅 문구가 꽉 찬 순간을 썸네일로
                wait_ready(c, tries=30)  # 영상 처리는 1~3분 걸림
                mid = api("POST", f"{uid}/media_publish", creation_id=c)["id"]
                comment_tags(mid, q["caption"])
                posted[q["id"]] = {"media": mid, "kind": kind, "date": datetime.now().strftime("%Y-%m-%d"), "ts": time.time(),
                                   "forced": os.environ.get("IG_FORCE") == "1"}
                queue.remove(q)
                budget -= 1
                last_feed = time.time()
                print(f"인스타 릴스 게시: {q['id']}")
                post_threads(q)
                continue
            if kind == "story":
                c = api("POST", f"{uid}/media", image_url=f"{site_url()}{IGDIR}/{q['id']}/{q['files'][0]}", media_type="STORIES")["id"]
                wait_ready(c)
                mid = api("POST", f"{uid}/media_publish", creation_id=c)["id"]
                posted[q["id"]] = {"media": mid, "kind": kind, "appids": q.get("appids", []),
                                   "date": datetime.now().strftime("%Y-%m-%d"), "ts": time.time(),
                                   "forced": os.environ.get("IG_FORCE") == "1",
                                   **{k: q[k] for k in ("hl", "key", "end") if k in q}}
                queue.remove(q)
                story_today += 1
                print(f"인스타 스토리 게시: {q['id']}")
                continue
            if len(q["files"]) == 1:  # 한 장뿐이면 캐러셀이 아니라 단일 이미지로 (캐러셀은 2장 이상만 허용)
                c = api("POST", f"{uid}/media", image_url=f"{site_url()}{IGDIR}/{q['id']}/{q['files'][0]}",
                        caption=clean_caption(q["caption"]))["id"]
                wait_ready(c)
                mid = api("POST", f"{uid}/media_publish", creation_id=c)["id"]
                comment_tags(mid, q["caption"])
                posted[q["id"]] = {"media": mid, "kind": q.get("kind", "news"), "appids": q.get("appids", []),
                                   "date": datetime.now().strftime("%Y-%m-%d"), "ts": time.time(),
                                   "forced": os.environ.get("IG_FORCE") == "1"}
                queue.remove(q)
                budget -= 1
                last_feed = time.time()
                print(f"인스타 게시 완료: {q['id']} → {mid}")
                post_threads(q)
                continue
            children = []
            for f in q["files"]:
                url = f"{site_url()}{IGDIR}/{q['id']}/{f}"
                if f.endswith(".mp4"):  # 영상 장 (처리에 1~2분)
                    c = api("POST", f"{uid}/media", media_type="VIDEO", video_url=url, is_carousel_item="true")["id"]
                    wait_ready(c, tries=30)
                else:
                    c = api("POST", f"{uid}/media", image_url=url, is_carousel_item="true")["id"]
                    wait_ready(c)
                children.append(c)
            parent = api("POST", f"{uid}/media", media_type="CAROUSEL", children=",".join(children),
                         caption=clean_caption(q["caption"]))["id"]
            wait_ready(parent)
            mid = api("POST", f"{uid}/media_publish", creation_id=parent)["id"]
            comment_tags(mid, q["caption"])
            posted[q["id"]] = {"media": mid, "kind": q.get("kind", "news"), "appids": q.get("appids", []),
                               "date": datetime.now().strftime("%Y-%m-%d"), "ts": time.time(),
                                   "forced": os.environ.get("IG_FORCE") == "1"}
            queue.remove(q)
            budget -= 1
            last_feed = time.time()
            print(f"인스타 게시 완료: {q['id']} → {mid}")
            post_threads(q)
        except Exception as e:
            print(f"  ! 인스타 게시 실패 {q['id']}: {e}")
            q["fail"] = q.get("fail", 0) + 1
            q["err"] = str(e)[:300]
            if q["fail"] >= 3:  # 세 번 실패하면 포기
                queue.remove(q)
        time.sleep(5)
    save(QUEUE, queue)
    save(POSTED, posted)


# ---------- 스레드 (Threads API) ----------
TH_API = "https://graph.threads.net/v1.0"


def th_api(method, path, **params):
    params["access_token"] = os.environ["THREADS_ACCESS_TOKEN"]
    url = f"{TH_API}/{path}"
    data = None
    if method == "GET":
        url += "?" + urllib.parse.urlencode(params)
    else:
        data = urllib.parse.urlencode(params).encode()
    try:
        return json.loads(urllib.request.urlopen(urllib.request.Request(url, data=data, method=method), timeout=60).read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"threads {e.code} {e.read()[:300].decode('utf-8', 'ignore')}")


def th_wait(cid, tries=40):
    for _ in range(tries):
        st = th_api("GET", cid, fields="status").get("status")
        if st == "FINISHED":
            return
        if st in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"threads 컨테이너 {st}")
        time.sleep(4)


def post_threads(q):
    """인스타에 올린 것과 같은 내용을 스레드에도 (한국어 계정만, 500자 제한)."""
    if PROFILE != "ko" or not (os.environ.get("THREADS_ACCESS_TOKEN") and os.environ.get("THREADS_USER_ID")):
        return
    done = load(DATA / "threads_posted.json", {})
    if q["id"] in done:
        return
    uid = os.environ["THREADS_USER_ID"]
    text = q.get("caption", "")
    if len(text) > 500:  # 해시태그를 줄여 500자 안으로
        body, _, tags = text.rpartition("\n\n")
        text = (body[:480] + "…") if len(body) > 480 else body
    base = f"{site_url()}{IGDIR}/{q['id']}/"
    try:
        if q.get("kind") == "reel":
            c = th_api("POST", f"{uid}/threads", media_type="VIDEO", video_url=base + "reel.mp4", text=text)["id"]
        else:
            kids = [th_api("POST", f"{uid}/threads", is_carousel_item="true",
                           **({"media_type": "VIDEO", "video_url": base + f} if f.endswith(".mp4")
                              else {"media_type": "IMAGE", "image_url": base + f}))["id"]
                    for f in q["files"][:20]]
            for k in kids:
                th_wait(k)
            c = th_api("POST", f"{uid}/threads", media_type="CAROUSEL", children=",".join(kids), text=text)["id"]
        th_wait(c)
        mid = th_api("POST", f"{uid}/threads_publish", creation_id=c)["id"]
        done[q["id"]] = {"media": mid, "ts": time.time()}
        save(DATA / "threads_posted.json", done)
        print(f"스레드 게시: {q['id']}")
    except Exception as e:
        print(f"  ! 스레드 게시 실패 {q['id']}: {e}")


def refresh_threads():
    """스레드 토큰도 60일 → 주 1회 연장 (연장된 토큰은 같은 값이 유지되는 경우가 많아 기록만)."""
    if not os.environ.get("THREADS_ACCESS_TOKEN"):
        return
    st = load(DATA / "state.json", {})
    if time.time() - st.get("threads_refreshed", 0) < 7 * 86400:
        return
    try:
        urllib.request.urlopen("https://graph.threads.net/refresh_access_token?grant_type=th_refresh_token&access_token="
                               + urllib.parse.quote(os.environ["THREADS_ACCESS_TOKEN"]), timeout=30).read()
        st["threads_refreshed"] = time.time()
        save(DATA / "state.json", st)
    except Exception as e:
        print(f"  ! 스레드 토큰 연장 실패: {e}")


def check():
    state = load(DATA / "state.json", {})
    try:
        me = api("GET", "me", fields="user_id,username,account_type,media_count")
        state["ig" + SUF] = f"ok @{me.get('username')} ({me.get('account_type')}, 게시물 {me.get('media_count')})"
        state["ig_user_id_match"] = str(me.get("user_id")) == os.environ.get(UID_ENV, "")
    except Exception as e:
        state["ig" + SUF] = f"오류: {e}"
    save(DATA / "state.json", state)
    print("인스타:", state["ig" + SUF])


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        {"prepare": prepare, "publish": publish, "check": check}[sys.argv[1]]()
    except Exception:  # GitHub 로그 없이도 원인을 볼 수 있게 기록
        import traceback
        st = load(DATA / "state.json", {})
        st[f"ig_{sys.argv[1]}_error{SUF}"] = traceback.format_exc()[-1500:]
        save(DATA / "state.json", st)
        raise
