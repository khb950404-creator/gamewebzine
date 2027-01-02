"""실전 꿀팁 시리즈 — 저장하게 만드는 '바로 써먹는 정보' 릴스.

  free_games()          이번 주 무료로 받을 수 있는 게임 (에픽 무료 배포 + PS 플러스 기사)
  weekly_checklist()    이번 주 게이머 체크리스트 (기사 체크 포인트·정리 중 '언제까지 무엇을' 있는 것)

  python tips.py        # out/tips/ 에 두 릴스 샘플
"""
import json, re, sys, time, urllib.request
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
WD = "월화수목금토일"


def kst(iso):
    t = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(KST)
    ap = "오전" if t.hour < 12 else "오후"
    h = t.hour % 12 or 12
    return f"{t.month}월 {t.day}일({WD[t.weekday()]}) {ap} {h}시"


# 에픽 무료 배포 목록 주소. 예전 주소(.ak 없는 것)는 존재하지 않는 도메인이라 조회가 매번 실패했고,
# 금요일 릴스에 에픽 무료 게임이 한 번도 들어가지 못했다 (2026-12-13 확인). 첫 주소가 안 되면 둘째로 넘어간다
EPIC_HOSTS = ("store-site-backend-static.ak.epicgames.com", "store-site-backend-static-ipv4.ak.epicgames.com")
EDITION = r"\s+(Deluxe|Standard|Gold|Ultimate|Complete|Definitive|Premium|Game of the Year)\s+Edition$"


def epic_json():
    last = None
    for host in EPIC_HOSTS:
        url = f"https://{host}/freeGamesPromotions?locale=ko&country=KR&allowCountries=KR"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            return json.loads(urllib.request.urlopen(req, timeout=20).read())
        except Exception as e:
            last = e
    raise last


def epic_free():
    j = epic_json()
    out = []
    for e in j["data"]["Catalog"]["searchStore"]["elements"]:
        offers = [o for g in ((e.get("promotions") or {}).get("promotionalOffers") or []) for o in g.get("promotionalOffers", [])]
        free = [o for o in offers if (o.get("discountSetting") or {}).get("discountPercentage") == 0]
        if not free or e["price"]["totalPrice"]["discountPrice"] != 0:
            continue
        imgs = {i["type"]: i["url"] for i in e.get("keyImages", [])}
        img = imgs.get("OfferImageTall") or imgs.get("DieselStoreFrontTall") or imgs.get("OfferImageWide") or imgs.get("Thumbnail")
        if not img:
            continue
        orig = e["price"]["totalPrice"].get("originalPrice") or 0
        # 이름만 있으면 겉핥기다 → 스팀에서 '무슨 게임인지' 한 줄을 가져온다 (스팀에 없으면 생략)
        base = re.sub(EDITION, "", e["title"])
        info = None
        try:
            info = steam_info(base)
        except Exception as ex:
            print(f"  ! 스팀 정보 실패 {base}: {ex}")
        lines = [info["desc"]] if info and info["desc"] else []
        lines.append(f"에픽게임즈 스토어 · {kst(free[0]['endDate'])}까지")
        if orig:
            lines.append(f"정가 ₩{orig:,} → 0원, 받으면 영구 소장")
        elif info and info["price"]:
            # 에픽이 정가를 0으로 줄 때가 있다. 스팀 가격은 판이 다를 수 있어 '스팀 기준'이라고 밝히고 훅 숫자로는 쓰지 않는다
            lines.append(f"받으면 영구 소장 · 스팀 기준 {info['price'].replace('₩ ', '₩')}")
        else:
            lines.append("받으면 영구 소장")
        out.append({"name": e["title"], "img": img, "chip": "무료", "orig": orig,
                    "until": datetime.fromisoformat(free[0]["endDate"].replace("Z", "+00:00")).timestamp(),
                    "steam_price": re.sub(r"[^0-9,]", "", (info or {}).get("price") or ""),
                    "short": (info or {}).get("short") or "",
                    "appid": (info or {}).get("appid"), "lines": lines})
    return out


TAG_PROMPT = """게임 '{name}'이 무슨 게임인지 한국어 한 줄(18~32자)로. 광고 문구·감탄 금지, 장르와 핵심 플레이만 사실대로.
short 는 같은 내용을 릴스 첫 화면에 크게 쓸 명사구(8~16자)로: 무엇을 하는 게임인지가 먼저, 장르가 끝. 게임 이름·평가·감탄 금지, 소개에 없는 사실 금지.
플레이어가 직접 하는 행동을 구체적인 동사로 쓴다. '범죄 저지르는·모험하는·즐기는'처럼 뭉뚱그리지 말 것 (강도 게임이면 '은행 터는').
short 예: "열차 지키는 덱빌딩", "쓰레기 껍데기를 쓴 소울라이크", "하루를 반복하는 암살 FPS"
예: "LA 배경 1인칭 좀비 액션 RPG", "열차를 지키는 로그라이크 덱빌딩", "툼 레이더 4·5·6편 합본 리마스터"
스팀 소개: {desc}
장르: {genres}
JSON: {{"line": "...", "short": "..."}}"""


def steam_info(name, app=None):
    """스팀에서 게임 정보: 무슨 게임인지 한 줄 + 정가 + 세로 키아트. 앱 번호(app)를 알면 이름 검색을 건너뛴다."""
    import urllib.parse
    q = [{"id": app}] if app else json.loads(urllib.request.urlopen("https://store.steampowered.com/api/storesearch/?cc=kr&l=korean&term="
                                          + urllib.parse.quote(name), timeout=20).read()).get("items") or []
    if not q:
        return None
    app = q[0]["id"]
    d = json.loads(urllib.request.urlopen(f"https://store.steampowered.com/api/appdetails?appids={app}&cc=kr&l=koreana",
                                          timeout=20).read())[str(app)].get("data") or {}
    desc = re.split(r"(?<=[.!?다])\s", re.sub(r"<[^>]+>", "", d.get("short_description") or ""))[0].strip()
    pr = d.get("price_overview") or {}
    cats = {c["description"] for c in d.get("categories", [])}
    mode = "협동 지원" if any("협동" in c for c in cats) else ("멀티플레이" if any("멀티" in c for c in cats) else "싱글 플레이")
    genres = [g["description"] for g in d.get("genres", []) if g["description"] not in ("인디", "앞서 해보기")][:2]
    fact = " · ".join(filter(None, [", ".join(genres), mode, "한국어 지원" if "한국어" in (d.get("supported_languages") or "") else ""]))
    short = ""
    try:  # 광고 문구 대신 '무슨 게임인지' 한 줄 (실패하면 장르·모드 사실만)
        import webzine
        r = webzine.llm(TAG_PROMPT.format(name=name, desc=d.get("short_description", ""), genres=", ".join(genres)), prefer_lite=True) or {}
        desc = (r.get("line") or "").strip() or fact
        short = r["short"].strip().rstrip(".") if isinstance(r.get("short"), str) else ""
        # 첫 화면에 크게 나가므로 길이를 지키고, 숫자는 스팀 소개에 있는 것만 통과시킨다 ('4인'을 지어내는 것 방지)
        said = re.sub(r"<[^>]+>", " ", d.get("short_description", "") + " " + d.get("about_the_game", ""))
        if not 6 <= len(short) <= 18 or any(n not in re.findall(r"\d+", said) for n in re.findall(r"\d+", short)):
            short = ""
    except Exception:
        desc = fact
    return {"appid": app, "desc": desc[:60], "short": short, "fact": fact, "price": pr.get("initial_formatted") or pr.get("final_formatted") or "",
            "genres": [g["description"] for g in d.get("genres", [])][:2],
            "img": f"https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{app}/library_600x900_2x.jpg",
            "img2": d.get("header_image")}


def ps_plus(arts):
    """최근 PS 플러스 월간 게임 기사 → 게임마다 한 장면 (이름·무슨 게임·정가·기간)."""
    for a in sorted(arts, key=lambda a: -a.get("written", a["ts"])):
        # 월간 라인업은 기사가 나온 주의 금요일 릴스에만 넣는다. 20일로 뒀더니 같은 3개가 12/4·12/12 두 번 나갔고
        # 두 번째는 도달 4였다 (첫 번째 120)
        if time.time() - a.get("written", a["ts"]) > 7 * 86400:
            break
        c = {x["k"]: x["v"] for x in a.get("check") or []}
        if "PS 플러스" not in a["title"] or not c.get("라인업") or not c.get("기간"):
            continue
        out = []
        for g in [x.strip() for x in c["라인업"].split(",") if x.strip()]:
            info = None
            en = dict(zip(a.get("games") or [], a.get("games_en") or [])).get(g, g)  # 스팀 검색은 영문명으로
            try:
                info = steam_info(en) or steam_info(re.sub(r"4-6", "IV-VI", en))
            except Exception as e:
                print(f"  ! 스팀 정보 실패 {g}: {e}")
            lines = []
            if info:
                lines.append(info["desc"])
                if info["fact"] and info["fact"] != info["desc"]:
                    lines.append(info["fact"])
            # PS 플러스는 구독자만 받고 구독 중에만 실행된다 → '무료'가 아니라 가입자 조건을 밝히고, 정가는 스팀 기준임을 표시
            lines.append(f"{c['기간'].replace('(화)', '').replace('(월)', '')} 가입자 추가 비용 없이 받기")
            if info and info["price"]:
                lines.append(f"스팀 정가 {info['price'].replace('₩ ', '₩')} · 구독 해지하면 실행 불가")
            out.append({"name": g, "img": (info or {}).get("img") or a.get("img_hd") or a["img"], "img2": (info or {}).get("img2"),
                        "appid": (info or {}).get("appid"),
                        "chip": "PS 플러스", "lines": lines})
        return out
    return []


def free_games(arts):
    items = []
    try:
        items += epic_free()
    except Exception as e:
        print(f"  ! 에픽 무료 게임 조회 실패: {e}")
    items += ps_plus(arts)
    return items[:6]


def _dates(text):
    """'11월 12일' 들 → 올해(연말이면 내년) datetime 목록."""
    now = datetime.now(KST) if "KST" in globals() else datetime.now()
    out = []
    for mo, d in re.findall(r"(\d{1,2})월 (\d{1,2})일", text):
        try:
            y = now.year + (1 if int(mo) < now.month - 6 else 0)
            out.append(datetime(y, int(mo), int(d)).date())
        except ValueError:
            pass
    return out


def upcoming(a):
    """앞으로 9일 안에 챙길 날짜가 있는 기사만 '놓치면 손해' 대상.
    11-11 릴스에 두 달 뒤 출시(무한대 1/15)·한 달 뒤 출시(PoE2 12/12)가 섞여 '이번 주' 제목과 어긋났다."""
    today = datetime.now().date()
    text = " ".join(c["v"] for c in a.get("check") or []) + " " + a.get("takeaway", "")
    return any(0 <= (d - today).days <= 9 for d in _dates(text))


def chip_of(a):
    """칩: 오늘 이후 가장 먼저 챙길 날짜 + 무엇 (예: '11/12 프리로드', '11/2 마감')."""
    today = datetime.now().date()
    # 업데이트: '12/23까지'로 잘못 나오던 것 (2026-12-20). 종료: 게임패스 '서비스 종료일'이 날짜만 '까지'로 나오던 것
    keys = ("마감", "종료", "프리로드", "시작", "기간", "출시", "발매", "배포", "업데이트")
    hits = []
    for c in a.get("check") or []:
        ds = [d for d in _dates(c["v"]) if d >= today]
        if ds and any(k in c["k"] for k in keys):
            k = next(k for k in keys if k in c["k"])
            if k == "기간":
                # '12/18 ~ 12/21' 처럼 시작일이 이미 지났으면 남은 날짜는 끝나는 날이다 (2026-12-20: 진행 중 체험이 '12/21 시작'으로 나옴)
                k = "마감" if len(ds) < len(_dates(c["v"])) else "시작"
            hits.append((ds[0], k))
    if hits:
        d, k = min(hits)  # 가장 먼저 오는 날 (출시보다 프리로드가 먼저)
        return f"{d.month}/{d.day} {k}"
    ds = [d for d in _dates(a.get("takeaway", "")) if d >= today]
    return f"{ds[0].month}/{ds[0].day}까지" if ds else "체크"


def lines_of(a, n=3):
    """알맹이: 체크 포인트 중 날짜·숫자·고유명사가 있는 행을 '항목 값'으로."""
    today = datetime.now().date()
    # 이미 지난 날짜만 있는 행(예: 끝난 10월 게임 마감)은 '놓치면 손해'에서 뺀다
    rows = [c for c in a.get("check") or [] if "플랫폼" not in c["k"]
            and not (_dates(c["v"]) and all(d < today for d in _dates(c["v"])))]
    rows.sort(key=lambda c: -len(re.findall(r"\d", c["v"])))
    out = [f"{c['k']}  {c['v']}" for c in rows[:n]]
    return out or [a["takeaway"]]


# 기한이 지나면 실제로 잃는 것: 무료 수령, 보상, 할인, 서비스 종료
LOSS = re.compile(r"무료|보상|할인|세일|증정|지급|수령|드롭스|서비스 종료|서버 종료|퇴출|이탈|체험")


def losable(a):
    """놓치면 정말 손해인 소식인가: 9일 안에 '끝나는' 날이 있고, 그때 잃는 것(무료·보상·할인·종료)이 있다.
    12/24 릴스는 해외 서버 패치(아이온 2, 중부유럽 시간)가 첫 화면을 차지했고 평균 시청이 1.8초로 5회 중 가장 짧았다."""
    if not chip_of(a).endswith(("마감", "종료", "까지")):
        return False
    text = " ".join([a["title"], a.get("takeaway", "")] + [c["k"] + " " + c["v"] for c in a.get("check") or []])
    return bool(LOSS.search(text)) and "CET" not in text


def chk_lines(a):
    """'놓치면 손해' 두 줄: 언제까지(칩과 같은 날짜) → 무엇을 받거나 잃나.
    숫자 많은 순서로만 고르면 둘째 줄이 '차기 패치 일정' 같은 상관없는 행이 됐다. 내용 행이 없으면 정리 문장을 쓴다."""
    m, d = chip_of(a).split()[0].split("/")
    day = f"{m}월 {d.rstrip('까지')}일"
    rows = lines_of(a, 6)
    when = [r for r in rows if day in r][:1]
    what = [r for r in rows if r not in when and LOSS.search(r)]
    return when + (what[:2] or ([a["takeaway"]] if a["takeaway"] not in when else []))


def weekly_checklist(arts, popularity, n=4):
    """이번 주 놓치면 손해인 것: 정리 문장(takeaway)이 있는 최근 기사 중 인기순, 게임당 하나."""
    cand = [a for a in arts if a.get("takeaway") and a.get("img") and time.time() - a.get("written", a["ts"]) < 10 * 86400
            and a.get("status", "published") == "published" and upcoming(a) and losable(a)]
    items, used = [], set()
    for a in sorted(cand, key=lambda a: -popularity(a)):
        keys = {g.lower() for g in (a.get("games") or []) + (a.get("games_en") or [])} | {str(a.get("appid") or a["id"]), a["img"]}
        if keys & used:
            continue
        used |= keys
        name = a.get("subject") or (a.get("games") or [re.split(r"[,…]", a["title"])[0]])[0]
        items.append({"name": name, "img": a.get("img_hd") or a["img"], "chip": chip_of(a), "appid": a.get("appid"), "art": a["id"],
                      "lines": chk_lines(a), "id": a["id"]})
        if len(items) == n:
            break
    return items


def news_line(a):
    """주간 TOP5 둘째 줄: 요약 세 문장 중 제목과 가장 덜 겹치는 문장.
    체크 포인트에서 숫자가 많은 행을 뽑았더니 제목을 되풀이하거나("저장소 2,441개") 뜻 없는 행("집계 기간")이 나갔다."""
    title = set(re.findall(r"[0-9a-z가-힣]{2,}", a["title"].lower()))

    def overlap(t):
        words = re.findall(r"[0-9a-z가-힣]{2,}", t.lower())
        return sum(any(w.startswith(k) for k in title) for w in words) / max(1, len(words))
    lines = [t for t in a.get("tldr") or [] if len(t) <= 75]
    return [min(lines, key=overlap).rstrip(".")] if lines else []


def caption(title, items, tags, closing="저장해 두면 마감 전에 다시 꺼내 볼 수 있어요."):
    lines = [title, ""]
    for i, x in enumerate(items, 1):
        lines += [f"{i}. {x['name']}"] + [f"   {ln}" for ln in x["lines"]]
    lines += ["", *([closing, ""] if closing else []), " ".join("#" + t for t in tags[:5])]  # 해시태그 5개 한도
    return "\n".join(lines)[:2100]


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    from pathlib import Path
    from reels import render_tips
    from ig_post import popularity
    arts = json.loads(Path("data/articles.json").read_text(encoding="utf-8"))
    out = Path("out/tips")
    out.mkdir(parents=True, exist_ok=True)
    f = free_games(arts)
    print(json.dumps(f, ensure_ascii=False, indent=1))
    if f:
        render_tips(f, out / "free.mp4", f"이번 주 공짜 게임 {len(f)}개", key="free-test")
    c = weekly_checklist(arts, popularity)
    print(json.dumps(c, ensure_ascii=False, indent=1))
    if c:
        render_tips(c, out / "check.mp4", "이번 주 놓치면 손해", key="chk-test")
