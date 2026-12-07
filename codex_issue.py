"""Codex CLI 로 '편이 갈리는 게임 이슈'를 골라 인스타 피드용으로 다듬는다 (이 PC 전용).

노선: docs/intent/알트탭-노선.md — 인스타 안의 펨코 같은 게임 계정.
소재가 논쟁을 만들고, 우리는 기사투로 사실만 전한다.

하는 일
  1. 최근 72시간 기사 + 펨코 인기글 제목(신호로만)을 모은다.
  2. Codex CLI(ChatGPT 요금제 로그인)에 소재 선정·웹 검색 사실 확인·기사투 문안을 맡긴다.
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

## 계정 노선 (반드시 지킨다)
- 인스타 안의 펨코 같은 게임 계정. **소재가 논쟁을 만들고, 우리는 기사투로 사실만 전한다.**
- 고르는 소재: 게임·e스포츠·IT 안에서 이미 불붙었거나 사람들 편이 갈리는 이슈.
  예) 경기 결과·이적, 가격 인상, 출시 연기, 개발사 논란, 판매량·흥행 대결, 리뷰 점수 논쟁, 플랫폼 독점, 업계 갈등.
- 고르지 않는 소재: 평범한 패치·공지·이벤트 안내, 게임 밖 연예·사회 이슈, 한물간 IP(소닉 등), 최근 게시물과 같은 각도.
- 화제성 우선순위: GTA 6·젤다·롤(LCK·T1·페이커) 같은 지금 뜨거운 IP가 가장 위.
- 한국 게이머 다수가 이름을 아는 게임·회사·선수가 아니면 고르지 않는다. 자리가 남아도 약한 소재로 채우지 않는다.

## 문체 규칙
- 기사투. 반말·밈·커뮤니티 말투 금지. 우리 의견·편들기 금지. "여러분 생각은?" 같은 질문·팔로우 유도 문구 금지.
- 제목(title)은 신문 헤드라인처럼 명사형·쉼표로 끝낸다. "~했다"로 끝내지 않는다. 예) "BLG, T1·젠지 연파하고 창단 첫 롤드컵 제패… LCK 4연패 마침표"
- 훅(hook)은 릴스 첫 화면에 크게 뜰 8~16자 헤드라인. 예) "BLG, T1·젠지 연파"
- 인스타 본문(ig_body)은 3~5문단, 각 문단 1~2문장, "~습니다" 체. 편이 갈리는 지점(양쪽 주장, 숫자)을 사실로 보여 준다.
- 요약(tldr)은 3문장, "~다" 체.
- 날짜는 한국 시간, 가격은 원화가 있으면 원화.

## 사실 확인 (가장 중요)
- 각 기사는 웹 검색으로 **서로 다른 언론·공식 출처 2곳 이상**에서 확인한 사실만 쓴다. 출처(sources)에 그 URL을 넣는다.
- 확인이 안 되는 숫자·인용·주장은 빼거나, 그 기사를 고르지 않는다. 지어내면 안 된다.
- 커뮤니티 인기글 제목은 '무엇이 화제인지' 알아보는 신호로만 쓴다. 커뮤니티 글 내용을 사실로 옮기지 않는다.

## 재료
오늘: {today}
후보 기사 (id 는 반드시 이 중에서 고른다. has_image 가 false 면 되도록 고르지 않는다):
{cands}

펨코 PC/콘솔 인기글 제목 (화제 신호):
{hot}

최근 7일 인스타에 올린 제목 (같은 게임을 같은 각도로 반복하지 않는다):
{recent}

고를 만한 게 없으면 picks 를 빈 배열로 둔다. 억지로 채우지 않는다.
"""

SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["picks"],
    "properties": {"picks": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["id", "why", "title", "hook", "tldr", "ig_body", "sources"],
        "properties": {
            "id": {"type": "string"},
            "why": {"type": "string", "description": "편이 갈리는 지점 한 줄 (내부 기록용)"},
            "title": {"type": "string"},
            "hook": {"type": "string"},
            "tldr": {"type": "array", "items": {"type": "string"}},
            "ig_body": {"type": "array", "items": {"type": "string"}},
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
    if pick["id"] not in by_id:
        return "후보에 없는 id"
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


def apply(pick, arts, queue):
    """기사를 Codex 문안으로 고쳐 쓰고, 대기열 맨 앞에 릴스로 넣는다."""
    import ig_post  # 캡션(본문·출처·해시태그) 형식은 기존 것을 그대로 쓴다
    a = next(x for x in arts if x["id"] == pick["id"])
    a["title"], a["hook"] = pick["title"].strip(), pick["hook"].strip()
    a["tldr"], a["ig_body"] = [t.strip() for t in pick["tldr"]][:3], [p.strip() for p in pick["ig_body"]]
    have = {s.get("link") for s in a.get("sources", [])}
    a.setdefault("sources", [])
    a["sources"] += [{**s, "official": False} for s in pick["sources"] if s["link"] not in have]
    # 기존 기사의 정보 블록·저장 문구는 Codex 가 확인한 내용이 아니라서 인스타 캡션에서 뺀다
    a.pop("check", None)
    a.pop("ig_save", None)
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
    if n == 0:
        note("오늘 피드 자리가 다 찼음 — 건너뜀")
        return
    cands = candidates(arts, posted, queue)
    if not cands:
        note("후보 기사 없음 — 건너뜀")
        return
    try:
        import community
        hot = [h["title"] for h in community.fm_hot()][:40]
    except Exception as e:
        note(f"펨코 인기글 못 읽음 (계속 진행): {e}")
        hot = []
    prompt = PROMPT.format(n=n, today=today, cands=json.dumps(cands, ensure_ascii=False, indent=0),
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
        done.append(a["id"])
        note(f"  선정: {a['hook']} | {a['title']}  ({pick['why']})")
    if dry:
        return
    if not done:
        note("고른 기사 없음")
        return
    save(ARTICLES, arts)
    save(QUEUE, queue)
    git("add", "data/articles.json", "data/ig_queue.json", str(log_path.relative_to(ROOT)))
    msg = f"Codex 이슈 선정 {len(done)}건 ({stamp})\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
    git("commit", "-q", "-m", msg)
    for _ in range(3):  # 자동 커밋과 겹치면 받아서 다시
        git("pull", "--no-rebase", "-q")
        if git("push", "-q").returncode == 0:
            note(f"push 완료: {', '.join(done)}")
            return
        time.sleep(10)
    note("push 실패 — 다음 실행 때 다시 시도")


if __name__ == "__main__":
    main(dry="--dry" in sys.argv)
