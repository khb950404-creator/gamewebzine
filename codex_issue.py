"""Codex CLI 로 '편이 갈리는 게임 이슈'를 골라 인스타 피드용으로 다듬는다 (이 PC 전용).

노선: docs/intent/알트탭-노선.md — 인스타 안의 펨코 같은 게임 계정.
소재가 논쟁을 만들고, 우리는 기사투로 사실만 전한다.

하는 일
  1. 최근 72시간 기사 + 펨코 인기글 제목(신호로만)을 모은다.
  2. Codex CLI(ChatGPT 요금제 로그인)가 웹 검색으로 최근 72시간 굵직한 이슈를 직접 찾고,
     사실 확인·기사투 문안을 쓴다. 우리 기사에 없는 이슈면 사이트 기사를 새로 만든다.
  3. 고른 기사를 고쳐 쓰고(제목·요약·훅·인스타 본문·출처), 인스타 대기열 맨 앞에 릴스로 넣는다.
  4. 저장소에 push 한다. 릴스 렌더링과 게시는 GitHub Actions(webzine.yml, ig.yml)가 한다.

실행
  python codex_issue.py          # 오늘 피드 자리가 남은 만큼(최대 3건) 고른다
  python codex_issue.py --dry    # 고르기만 하고 저장·push 하지 않는다

Windows 예약 작업(AltTab-Codex)이 하루 세 번 부른다. PC가 꺼져 있으면 기존 Gemini 자동 게시가 자리를 채운다.
ChatGPT 로그인 정보(~/.codex)는 이 PC 밖으로 내보내지 않는다.
"""
import hashlib
import json
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).parent
DATA = ROOT / "data"
ARTICLES = DATA / "articles.json"
QUEUE = DATA / "ig_queue.json"
POSTED = DATA / "ig_posted.json"
LOG_DIR = ROOT / "reports" / "codex"

FEED_PER_DAY = 3          # 하루 피드 수 (ig_post.py IG_FEED_MAX 와 맞춘다)
CANDIDATE_HOURS = 72      # 후보 기사 범위
CODEX_TIMEOUT = 15 * 60   # Codex 한 번에 최대 15분


def load(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")


def slots_left(queue, posted, today):
    """오늘 남은 피드 자리 = 하루 수 - 오늘 올린 피드 - 이미 대기 중인 Codex 게시물."""
    fed = sum(1 for v in posted.values() if v.get("date") == today and v.get("kind") != "story")
    waiting = sum(1 for q in queue if q.get("codex") and q["id"] not in posted)
    return max(0, FEED_PER_DAY - fed - waiting)


def candidates(arts, posted, queue):
    """최근 기사 중 아직 인스타에 안 올렸고 대기열에도 없는 것."""
    taken = set(posted) | {q["id"] for q in queue}
    cutoff = time.time() - CANDIDATE_HOURS * 3600
    out = []
    for a in arts:
        if a.get("status") != "published" or a["id"] in taken or a.get("ts", 0) < cutoff:
            continue
        out.append({"id": a["id"], "title": a["title"], "summary": (a.get("tldr") or [""])[0],
                    "category": a.get("category", ""), "games": a.get("games") or [],
                    "sources": [s.get("link", "") for s in a.get("sources", [])][:3],
                    "has_image": bool(a.get("img"))})
    return out


def recent_posts(arts, posted, days=7):
    """최근 인스타에 올린 제목 (같은 각도 반복을 피하려고 Codex 에 보여 준다)."""
    by_id = {a["id"]: a for a in arts}
    cutoff = time.time() - days * 86400
    return [by_id[k]["title"] for k, v in posted.items()
            if v.get("ts", 0) > cutoff and v.get("kind") != "story" and k in by_id]


PROMPT = """너는 한국 게임 매체 '알트탭'의 인스타그램 편집자다. 오늘 인스타 피드에 올릴 기사를 최대 {n}건 고르고 문안을 쓴다.

## 먼저 할 일: 굵직한 이슈 찾기
- 아래 후보 기사 목록만 보지 말고, **웹 검색으로 최근 72시간 한국 게이머 사이에서 가장 크게 화제가 된 게임·e스포츠·IT 이슈**를 먼저 찾는다.
  국내 게임 매체(인벤·게임메카·디스이즈게임·포모스 등)와 종합지 게임 기사, 해외 주요 매체를 본다.
- 먼저 머릿속으로 화제 순위 상위 8개를 매기고, **반드시 1위부터 차례로** 고른다. 상위 이슈를 건너뛰고 아래 것을 고르려면
  (이미 최근 7일에 같은 각도로 올렸거나, 공식 이미지가 정말 없을 때만) 그 이유를 why 에 적는다.
- 그중 가장 굵직한 것부터 고른다. 후보 목록에 같은 이슈가 있으면 그 id 를 쓰고, 없으면 id 를 "new" 로 하고 기사를 새로 쓴다.
- 판단 기준: 한국 게이머 다수가 아는 이름인가, 반응이 폭발했거나 편이 갈렸는가, 72시간 안에 새 전개가 있었는가.

## 계정 노선 (반드시 지킨다)
- 인스타 안의 펨코 같은 게임 계정. **소재가 논쟁을 만들고, 우리는 기사투로 사실만 전한다.**
- 고르는 소재: 게임·e스포츠·IT 안에서 이미 불붙었거나 사람들 편이 갈리는 이슈.
  예) 경기 결과·이적, 가격 인상, 출시 연기, 개발사 논란, 판매량·흥행 대결, 리뷰 점수 논쟁, 플랫폼 독점, 업계 갈등.
- 고르지 않는 소재: 평범한 패치·공지·이벤트 안내, 게임 밖 연예·사회 이슈, 한물간 IP(소닉 등), 최근 게시물과 같은 각도.
- 화제성 우선순위: GTA 6·젤다·롤(LCK·T1·페이커) 같은 지금 뜨거운 IP가 가장 위.
- 화제성이 비슷하면 우리 계정에서 오래 본 유형을 먼저 고른다 (최근 7주 평균 시청 시간):
  길었던 것(6~10초) = 회사와 직원·이용자·판매처가 부딪힌 사건 (AI 사용 의무화, 판매 중단과 환불, 저작권 신고로 개발 종료, 협박 피해).
  짧았던 것(2~4초) = 신작·트레일러 공개, 수상 소식, 영상화 발표. 이런 소식은 반응이 갈린 지점이 있을 때만 고른다.
- 한국 게이머 다수가 이름을 아는 게임·회사·선수가 아니면 고르지 않는다. 자리가 남아도 약한 소재로 채우지 않는다.

## 문체 규칙
- 기사투. 반말·밈·커뮤니티 말투 금지. 우리 의견·편들기 금지. "여러분 생각은?" 같은 질문·팔로우 유도 문구 금지.
- 제목(title)은 신문 헤드라인처럼 명사형·쉼표로 끝낸다. "~했다"로 끝내지 않는다. 예) "BLG, T1·젠지 연파하고 창단 첫 롤드컵 제패… LCK 4연패 마침표"
- 훅(hook)은 릴스 첫 화면에 크게 뜰 8~16자 헤드라인. 예) "BLG, T1·젠지 연파"
- 인스타 본문(ig_body)은 3~5문단, 각 문단 1~2문장, "~습니다" 체. 편이 갈리는 지점(양쪽 주장, 숫자)을 사실로 보여 준다.
- 요약(tldr)은 3문장, "~다" 체.
- 새 기사(id "new")는 body 에 사이트 기사 본문 4~6문단("~다" 체, 문단마다 2~3문장)을 쓴다. 기존 기사를 고르면 body 는 빈 배열.
- 날짜는 한국 시간, 가격은 원화가 있으면 원화.
- 체크 포인트(check)는 독자가 '그래서 무엇이·언제·얼마에·몇 개'를 한눈에 보는 표 2~6줄 [{{"k": 항목, "v": 값}}].
  출처에서 확인한 구체적 값만 (수상 부문 목록, 판매량·매출 숫자, 날짜, 플랫폼, 가격, 당사자 입장). 예) {{"k": "수상 부문", "v": "올해의 게임, 게임 디렉션, 각본 등 8개"}}
  광고 문구·추측·'미정'만 있는 줄은 넣지 않는다. 쓸 값이 없으면 빈 배열.
- 정리 한 줄(takeaway)은 독자에게 남는 결론 한 문장("~다" 체). 없으면 "".

## 사실 확인 (가장 중요)
- 각 기사는 웹 검색으로 **서로 다른 언론·공식 출처 2곳 이상**에서 확인한 사실만 쓴다. 출처(sources)에 그 URL을 넣는다.
- 확인이 안 되는 숫자·인용·주장은 빼거나, 그 기사를 고르지 않는다. 지어내면 안 된다.
- 커뮤니티 인기글 제목은 '무엇이 화제인지' 알아보는 신호로만 쓴다. 커뮤니티 글 내용을 사실로 옮기지 않는다.

## 재료
오늘: {today}
{topics}
우리 사이트의 최근 기사 (같은 이슈가 있으면 이 id 를 쓴다):
{cands}

펨코 PC/콘솔 인기글 제목 (화제 신호):
{hot}

최근 7일 인스타에 올린 제목 (같은 게임을 같은 각도로 반복하지 않는다):
{recent}

## 이미지 (새 기사만)
- steam_appid: 이슈의 중심 게임이 스팀에 있으면 그 앱 번호, 없으면 0.
- image_url: 스팀에 없으면 게임·회사·팀의 **공식** 이미지 직접 주소(공식 사이트, 공식 보도자료, 공식 SNS 이미지). 언론사가 찍은 사진·커뮤니티 이미지는 쓰지 않는다. 없으면 "".
- 둘 다 없으면 그 이슈는 고르지 않는다. 기존 기사를 고르면 0 과 "".

## 분류 (새 기사만)
- category: 신작, 업데이트, 업계, 하드웨어, 할인·이벤트, e스포츠 중 하나. games: 한국어 게임명, games_en: 영문 게임명 (없으면 빈 배열).

고를 만한 게 없으면 picks 를 빈 배열로 둔다. 억지로 채우지 않는다.
"""

SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["picks"],
    "properties": {"picks": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["id", "why", "title", "hook", "tldr", "ig_body", "body", "sources",
                     "category", "games", "games_en", "steam_appid", "image_url", "check", "takeaway"],
        "properties": {
            "id": {"type": "string"},
            "why": {"type": "string", "description": "편이 갈리는 지점 한 줄 (내부 기록용)"},
            "title": {"type": "string"},
            "hook": {"type": "string"},
            "tldr": {"type": "array", "items": {"type": "string"}},
            "ig_body": {"type": "array", "items": {"type": "string"}},
            "body": {"type": "array", "items": {"type": "string"}},
            "category": {"type": "string"},
            "games": {"type": "array", "items": {"type": "string"}},
            "games_en": {"type": "array", "items": {"type": "string"}},
            "check": {"type": "array", "items": {
                "type": "object", "additionalProperties": False, "required": ["k", "v"],
                "properties": {"k": {"type": "string"}, "v": {"type": "string"}}}},
            "takeaway": {"type": "string"},
            "steam_appid": {"type": "integer"},
            "image_url": {"type": "string"},
            "sources": {"type": "array", "items": {
                "type": "object", "additionalProperties": False, "required": ["name", "title", "link"],
                "properties": {"name": {"type": "string"}, "title": {"type": "string"}, "link": {"type": "string"}}}},
        }}}},
}


def ask_codex(prompt):
    """Codex CLI 를 읽기 전용·웹 검색 켜고 돌려 JSON 답을 받는다."""
    with tempfile.TemporaryDirectory() as tmp:
        schema, out = Path(tmp) / "schema.json", Path(tmp) / "out.json"
        schema.write_text(json.dumps(SCHEMA), encoding="utf-8")
        cmd = ["codex", "exec", "--skip-git-repo-check", "--ephemeral", "-s", "read-only",
               "-c", 'web_search="live"', "--output-schema", str(schema), "-o", str(out), "-"]
        # 프롬프트는 표준 입력으로 넘긴다: 명령줄로 넘기면 Windows 길이 한도(8천 자)에 걸린다
        r = subprocess.run(cmd, cwd=tmp, input=prompt, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=CODEX_TIMEOUT, shell=sys.platform == "win32")
        log = r.stdout[-6000:] + r.stderr[-2000:]
        if not out.exists():
            raise RuntimeError(f"Codex 응답 없음 (종료 코드 {r.returncode})\n{log[-1500:]}")
        return json.loads(out.read_text(encoding="utf-8")), log


def valid(pick, by_id):
    """노선·사실 확인 최소 조건을 코드로 한 번 더 거른다."""
    if pick["id"] != "new" and pick["id"] not in by_id:
        return "후보에 없는 id"
    if pick["id"] == "new" and len(pick["body"]) < 3:
        return "새 기사 본문 부족"
    links = {s["link"] for s in pick["sources"] if s.get("link", "").startswith("http")}
    if len(links) < 2:
        return "출처 2곳 미만"
    if not (4 <= len(pick["hook"]) <= 20):
        return "훅 길이"
    if not (2 <= len(pick["ig_body"]) <= 6) or len(pick["tldr"]) < 2:
        return "본문·요약 분량"
    if pick["title"].rstrip(" .").endswith("했다"):
        return "제목이 '~했다'로 끝남"
    return None


MEDIA = ROOT / "media" / "codex"
CATEGORIES = {"신작", "업데이트", "업계", "하드웨어", "할인·이벤트", "e스포츠"}


def save_image(pick, aid):
    """새 기사 표지: 스팀 키아트 또는 공식 이미지를 받아 저장소에 둔다 (가로 800px 이상만). 실패하면 None."""
    import io
    import urllib.request
    from PIL import Image
    urls = []
    if pick["steam_appid"] > 0:
        base = f"https://cdn.akamai.steamstatic.com/steam/apps/{pick['steam_appid']}"
        urls += [f"{base}/library_hero.jpg", f"{base}/header.jpg"]
    if pick["image_url"].startswith("http"):
        urls.append(pick["image_url"])
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            im = Image.open(io.BytesIO(urllib.request.urlopen(req, timeout=20).read())).convert("RGB")
        except Exception:
            continue
        if im.width >= 800:
            MEDIA.mkdir(parents=True, exist_ok=True)
            im.save(MEDIA / f"{aid}.jpg", quality=90)
            return f"media/codex/{aid}.jpg", url
    return None


def new_article(pick, arts):
    """웹에서 찾은 이슈로 사이트 기사를 새로 만든다. 표지가 없으면 None."""
    aid = "cx-" + hashlib.md5(pick["title"].encode()).hexdigest()[:10]
    if any(x["id"] == aid for x in arts):
        return None
    img = save_image(pick, aid)
    if not img:
        return None
    now = time.time()
    a = {"id": aid, "title": pick["title"], "tldr": pick["tldr"][:3], "why": pick["why"], "body": pick["body"],
         "category": pick["category"] if pick["category"] in CATEGORIES else "업계",
         "platforms": [], "games": pick["games"], "games_en": pick["games_en"],
         "trust": "보도", "status": "published", "ts": now, "written": now, "sources": [],
         "img": img[0], "img_hd": img[0], "img_src": "Steam" if "steamstatic" in img[1] else "공식 이미지"}
    if pick["steam_appid"] > 0:
        a["appid"] = pick["steam_appid"]
    if a["category"] == "e스포츠":
        a["esports"] = True
    arts.append(a)
    return a


def apply(pick, arts, queue):
    """기사를 Codex 문안으로 고쳐 쓰고(없으면 새로 만들고), 대기열 맨 앞에 릴스로 넣는다."""
    import ig_post  # 캡션(본문·출처·해시태그) 형식은 기존 것을 그대로 쓴다
    if pick["id"] == "new":
        a = new_article(pick, arts)
        if not a:
            return None
    else:
        a = next(x for x in arts if x["id"] == pick["id"])
    a["title"], a["hook"] = pick["title"].strip(), pick["hook"].strip()
    a["tldr"], a["ig_body"] = [t.strip() for t in pick["tldr"]][:3], [p.strip() for p in pick["ig_body"]]
    have = {s.get("link") for s in a.get("sources", [])}
    a.setdefault("sources", [])
    a["sources"] += [{**s, "official": False} for s in pick["sources"] if s["link"] not in have]
    # 기존 기사의 정보 블록·저장 문구는 Codex 가 확인한 내용이 아니라서 인스타 캡션에서 뺀다.
    # 대신 Codex 가 같은 출처로 확인한 체크 포인트를 넣는다 (빼기만 하자 12/14~20 Codex 기사 8건이 체크 포인트 없이 나감)
    a.pop("check", None)
    a.pop("ig_save", None)
    chk = [c for c in pick.get("check") or [] if c.get("k", "").strip() and c.get("v", "").strip()]
    if len(chk) >= 2:
        a["check"] = [{"k": c["k"].strip(), "v": c["v"].strip()} for c in chk[:6]]
    if (pick.get("takeaway") or "").strip():
        a["takeaway"] = pick["takeaway"].strip()
    a["codex"] = time.time()
    a["edited"] = time.time()
    a.setdefault("fixes", []).append(f"[Codex] 인스타 이슈 선정·사실 확인: {pick['why']}")
    queue.insert(0, {"id": a["id"], "kind": "reel", "files": ["reel.mp4"], "caption": ig_post.caption(a),
                     "trailer": False, "hook": a["hook"], "feature": True, "codex": True, "made": time.time()})
    return a


def main(dry=False):
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    log_path = LOG_DIR / f"{datetime.now():%Y-%m-%d}.log"

    def note(msg):
        print(msg)
        with log_path.open("a", encoding="utf-8") as f:
            f.write(f"[{stamp}] {msg}\n")

    if not dry:
        r = git("pull", "--no-rebase", "-q")
        if r.returncode:
            note(f"git pull 실패, 중단: {r.stderr.strip()[:300]}")
            return
    today = datetime.now().strftime("%Y-%m-%d")
    arts, queue, posted = load(ARTICLES, []), load(QUEUE, []), load(POSTED, {})
    n = slots_left(queue, posted, today)
    if "--n" in sys.argv:  # 사용자 지시로 자리 수를 직접 정할 때
        n = int(sys.argv[sys.argv.index("--n") + 1])
    if n == 0:
        note("오늘 피드 자리가 다 찼음 — 건너뜀")
        return
    cands = candidates(arts, posted, queue)  # 비어 있어도 Codex 가 웹에서 이슈를 찾는다
    try:
        import community
        hot = [h["title"] for h in community.fm_hot()][:40]
    except Exception as e:
        note(f"펨코 인기글 못 읽음 (계속 진행): {e}")
        hot = []
    topics = ""
    if "--topic" in sys.argv:  # 사용자가 지정한 이슈를 먼저 다룬다: --topic "이슈1" --topic "이슈2"
        want = [sys.argv[i + 1] for i, x in enumerate(sys.argv) if x == "--topic" and i + 1 < len(sys.argv)]
        lines = "\n".join(f"- {t}" for t in want)
        topics = f"이번에는 다음 이슈를 이 순서대로 우선 다룬다 (사실 확인이 안 되면 빼고 다음으로):\n{lines}"
    prompt = PROMPT.format(n=n, today=today, topics=topics, cands=json.dumps(cands, ensure_ascii=False, indent=0),
                           hot="\n".join(f"- {t}" for t in hot) or "(없음)",
                           recent="\n".join(f"- {t}" for t in recent_posts(arts, posted)) or "(없음)")
    note(f"Codex 호출: 자리 {n}건, 후보 {len(cands)}건, 인기글 {len(hot)}건")
    try:
        result, log = ask_codex(prompt)
    except Exception as e:
        note(f"Codex 실패, 중단 (Gemini 자동 게시가 자리를 채움): {e}")
        return
    by_id = {a["id"]: a for a in arts}
    done = []
    for pick in result.get("picks", [])[:n]:
        why_not = valid(pick, by_id)
        if why_not:
            note(f"  제외 ({why_not}): {pick.get('title', '')[:60]}")
            continue
        if dry:
            note(f"  [dry] {pick['hook']} | {pick['title']}\n    " + "\n    ".join(pick["ig_body"]))
            continue
        a = apply(pick, arts, queue)
        if not a:
            note(f"  제외 (표지 이미지 없음·중복): {pick['title'][:60]}")
            continue
        done.append(a["id"])
        note(f"  선정: {a['hook']} | {a['title']}  ({pick['why']})")
    if dry:
        return
    if not done:
        note("고른 기사 없음")
        return
    save(ARTICLES, arts)
    save(QUEUE, queue)
    git("add", "data/articles.json", "data/ig_queue.json", str(log_path.relative_to(ROOT)), "media/codex")
    msg = f"Codex 이슈 선정 {len(done)}건 ({stamp})\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
    git("commit", "-q", "-m", msg)
    for _ in range(3):  # 자동 커밋과 겹치면 받아서 다시
        git("pull", "--no-rebase", "-q")
        if git("push", "-q").returncode == 0:
            note(f"push 완료: {', '.join(done)}")
            return True
        time.sleep(10)
    note("push 실패 — 다음 실행 때 다시 시도")


def wake_publisher():
    """GitHub 의 게시 전용 실행(ig.yml)을 직접 깨운다.
    GitHub 예약은 하루 한 번, 새벽에나 돌아서 게시 시간대(10~23시)를 놓친다. 이 PC가 하루 세 번 깨우면
    대기 중인 릴스가 그 시각에 나간다. 하루 상한·2시간 30분 간격은 ig_post.py 가 지키므로 더 올라가지 않는다.
    push 를 했을 때는 부르지 않는다: push 가 webzine.yml 을 돌리고 그 끝에서 게시한다."""
    r = subprocess.run(["gh", "workflow", "run", "ig.yml"], cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", shell=sys.platform == "win32")
    print("게시 실행 깨움" if r.returncode == 0 else f"게시 실행 깨우기 실패: {r.stderr.strip()[:200]}")


if __name__ == "__main__":
    dry = "--dry" in sys.argv
    pushed = main(dry=dry)
    if not dry and not pushed:
        wake_publisher()
