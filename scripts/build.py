#!/usr/bin/env python3
"""news.json 검사 + rss.xml 생성.

사용법:
  python3 scripts/build.py              검사 + rss.xml·sitemap.xml·n/*.html·index.html 미리보기 목록 생성
  python3 scripts/build.py --brief      news.json 전체를 읽지 않고 중복 확인용 요약만 출력
  python3 scripts/build.py --add FILE   FILE(새 항목 배열)을 id 붙여 news.json 맨 앞에 넣고 빌드
- news.json 형식을 검사하고, 문제가 있으면 목록을 출력한 뒤 실패(exit 1)합니다.
  (--add는 검사를 통과할 때만 news.json에 저장합니다.)
"""
import json
import re
from urllib.parse import urlsplit
import os
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from xml.sax.saxutils import escape

from pages import build_pages

ROOT = Path(__file__).resolve().parent.parent
SITE_URL = "https://news.ainsonic.com"
RSS_LIMIT = 40
TYPES = {"신제품", "업데이트", "행사"}
# 분류와 목표 비율 (프로오디오 60 : 컨슈머오디오 10 : 레코딩소프트웨어 20 : 기타 10)
CATEGORY_RATIO = {"프로오디오": 60, "컨슈머오디오": 10, "레코딩소프트웨어": 20, "기타": 10}
REQUIRED = ["id", "date", "company", "brand", "type", "summary", "link", "category"]

BRAND_ALIASES = {
    "야마하뮤직코리아": "Yamaha",
    "야마하": "Yamaha",
    "yamaha music korea": "Yamaha",
    "telefunken": "TELEFUNKEN",
    "telefunken elektroakustik": "TELEFUNKEN",
    "q-sys (qsc)": "Q-SYS",
    "qsc": "Q-SYS",
    "ssl": "Solid State Logic",
    "solid state logic": "Solid State Logic"
}

def normalize_brand(brand):
    if not brand:
        return ""
    b = brand.strip()
    return BRAND_ALIASES.get(b.lower(), b)


def validate(items):
    errors = []
    seen = set()
    for n, it in enumerate(items):
        tag = it.get("id", f"#{n}")
        for k in REQUIRED:
            if not str(it.get(k, "")).strip():
                errors.append(f"{tag}: '{k}' 값이 비어 있음")
        if tag in seen:
            errors.append(f"{tag}: id 중복")
        seen.add(tag)
        try:
            datetime.strptime(it.get("date", ""), "%Y-%m-%d")
        except ValueError:
            errors.append(f"{tag}: date 형식 오류 ({it.get('date')!r}) — YYYY-MM-DD 필요")
        if it.get("type") not in TYPES:
            errors.append(f"{tag}: type은 {sorted(TYPES)} 중 하나여야 함 ({it.get('type')!r})")
        if it.get("category") not in CATEGORY_RATIO:
            errors.append(f"{tag}: category는 {list(CATEGORY_RATIO)} 중 하나여야 함 ({it.get('category')!r})")
        if not str(it.get("link", "")).startswith("http"):
            errors.append(f"{tag}: link가 URL이 아님")
        if len(str(it.get("summary", ""))) > 400:
            errors.append(f"{tag}: summary가 너무 김 ({len(it['summary'])}자, 최대 280자 권장)")
        # 칸 밀림 감지: 회사/브랜드 칸에 문장·URL·구분값이 들어간 경우
        for k in ("company", "brand"):
            v = str(it.get(k, ""))
            if len(v) > 60 or v.startswith("http") or v in TYPES:
                errors.append(f"{tag}: '{k}' 값이 이상함 (칸 밀림 의심): {v[:50]!r}")
    return errors


def ratio_report(items, days=7):
    """최근 N일(게시일 기준) 분류 비율. 목표보다 많은 분류를 표시."""
    today = datetime.now(timezone.utc).date()
    recent = [i for i in items if i.get("status") != "hidden" and
              0 <= (today - datetime.strptime(i["date"], "%Y-%m-%d").date()).days < days]
    lines = []
    for label, group in ((f"최근 {days}일", recent), ("전체", [i for i in items if i.get("status") != "hidden"])):
        n = len(group) or 1
        parts = []
        for cat, goal in CATEGORY_RATIO.items():
            k = sum(1 for i in group if i.get("category") == cat)
            pct = round(k * 100 / n)
            mark = " ▲초과" if cat != "프로오디오" and pct > goal else (" ▼부족" if cat == "프로오디오" and pct < goal else "")
            parts.append(f"{cat} {k}건 {pct}%(목표 {goal}%){mark}")
        lines.append(f"{label} {len(group)}건: " + " · ".join(parts))
    return lines


def compute_stats(items):
    """홈 화면 '이번 주 동향' 위젯용 통계. 새 소식이 없는 날도 최근 7일/30일
    창(window)이 하루씩 밀리면서 값이 달라지므로 매일 stats.json이 바뀐다."""
    today = datetime.now(timezone.utc).date()

    def in_window(i, days):
        try:
            d = datetime.strptime(i["date"], "%Y-%m-%d").date()
        except (KeyError, ValueError):
            return False
        return 0 <= (today - d).days < days

    published = [i for i in items if i.get("status") != "hidden"]
    week = [i for i in published if in_window(i, 7)]
    month = [i for i in published if in_window(i, 30)]

    brand_counts = Counter(normalize_brand(i.get("brand")) for i in week if i.get("brand"))
    top_brands = [{"brand": b, "count": c} for b, c in brand_counts.most_common(5)]

    def cat_ratio(group):
        n = len(group) or 1
        out = []
        for cat in CATEGORY_RATIO:
            k = sum(1 for i in group if i.get("category") == cat)
            out.append({"category": cat, "count": k, "pct": round(k * 100 / n)})
        return out

    # 수집 지연(원문 발표일 → 수집일)과 소스 건강도. "느려졌다"를 숫자로 보기 위한 지표.
    lat_hours = []
    for i in month:
        try:
            src = datetime.strptime(i["sourceDate"], "%Y-%m-%d")
            add = datetime.strptime(i["addedDate"], "%Y-%m-%d")
        except (KeyError, ValueError):
            continue
        h = (add - src).total_seconds() / 3600
        if 0 <= h <= 24 * 30:
            lat_hours.append(h)
    lat_hours.sort()

    def pct(vals, q):
        if not vals:
            return None
        idx = min(len(vals) - 1, max(0, int(round((len(vals) - 1) * q))))
        return round(vals[idx], 1)

    host_counts = Counter()
    host_last = {}
    for i in published:
        link = str(i.get("link", ""))
        host = link.split("//")[-1].split("/")[0].lower().removeprefix("www.")
        if not host:
            continue
        host_counts[host] += 1
        d = i.get("date", "")
        if d > host_last.get(host, ""):
            host_last[host] = d
    source_health = [
        {"host": h, "items": c, "last": host_last.get(h, "")}
        for h, c in host_counts.most_common(12)
    ]

    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "window_days": {"week": 7, "month": 30},
        "counts": {"week": len(week), "month": len(month), "total": len(published)},
        "top_brands_week": top_brands,
        "category_ratio_week": cat_ratio(week),
        "category_ratio_month": cat_ratio(month),
        "latency_hours_month": {
            "median": pct(lat_hours, 0.5),
            "p90": pct(lat_hours, 0.9),
            "sample": len(lat_hours),
        },
        "source_health": source_health,
    }


TODAY = datetime.now(timezone.utc).strftime("%Y-%m-%d")


def pub(i):
    """게시일. 행사 날짜가 게시일로 들어온 미래 날짜는 오늘로 취급."""
    return min(i["date"], TODAY)


def rfc822(day):
    return format_datetime(datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc), usegmt=True)


def build_rss(items):
    items = sorted((i for i in items if i.get("status") != "hidden"), key=pub, reverse=True)[:RSS_LIMIT]
    # 최신 소식 날짜 기준 → 내용이 같으면 rss.xml도 그대로 (불필요한 커밋 방지)
    now = rfc822(pub(items[0])) if items else rfc822(TODAY)
    out = [
        '<?xml version="1.0" encoding="UTF-8" ?>',
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">',
        "  <channel>",
        "    <title>PRO AUDIO WIRE - 프로오디오 신제품 소식</title>",
        f"    <link>{SITE_URL}/</link>",
        f'    <atom:link href="{SITE_URL}/rss.xml" rel="self" type="application/rss+xml" />',
        "    <description>국내외 프로오디오 신제품, 펌웨어 업데이트, 공식 런칭 실시간 소식 피드</description>",
        "    <language>ko-KR</language>",
        f"    <lastBuildDate>{now}</lastBuildDate>",
    ]
    for it in items:
        name = it.get("productName") or it["brand"]
        title = "[{}] {} - {}".format(it["type"], it["brand"], name)
        out += [
            "",
            "    <item>",
            f"      <title>{escape(title)}</title>",
            f"      <link>{SITE_URL}/n/{escape(it['id'])}.html</link>",
            f"      <description>{escape(it['summary'])}</description>",
            f"      <pubDate>{rfc822(pub(it))}</pubDate>",
            f'      <guid isPermaLink="false">{escape(it["id"])}</guid>',
            f"      <category>{escape(it['type'])}</category>",
            f"      <category>{escape(it.get('category', ''))}</category>",
            "    </item>",
        ]
    out += ["", "  </channel>", "</rss>", ""]
    return "\n".join(out)


def brief(items, days=60):
    """자동 업데이트용 요약: 가장 큰 id, 분류 비율, 최근 소식의 링크·제품 (중복 확인용)."""
    nums = [int(i["id"].split("-")[-1]) for i in items if i["id"].split("-")[-1].isdigit()]
    print(f"전체 {len(items)}건, 가장 큰 id: news-{max(nums, default=0)}")
    for line in ratio_report(items):
        print("분류 비율 —", line)
    today = datetime.now(timezone.utc).date()
    print(f"최근 {days}일 소식 (id | 게시일 | 브랜드 | 제품명 | 원문):")
    for i in items:
        if (today - datetime.strptime(i["date"], "%Y-%m-%d").date()).days < days:
            print(f"{i['id']} | {i['date']} | {i['brand']} | {i.get('productName', '')} | {i['link']}")


# ---------------------------------------------------------------------------
# 새로 들어오는 항목(전체 128건 과거 기록에는 적용하지 않음) 전용 추가 검사.
#
# summary/spec 내용이 사실인지 자체는 정규식으로 판단할 수 없으므로(의미 검증 불가),
# 대신 생산자(수집 에이전트/제보자)에게 "출처 확인 책임"을 명시적으로 지우는 계약으로
# 대체합니다: incoming/new.json의 각 항목은 (1) 원문 link가 https로 시작하는 절대 URL이고(https 미지원 사이트는
# HTTP_ALLOWED_DOMAINS에 있는 도메인만 http 허용),
# (2) productName 또는 evidence(원문 근거·인용) 중 적어도 하나는 비어있지 않아야 하고,
# (3) sourceDate(원문 발표일)를 YYYY-MM-DD로 적어야 하며 그 날짜가 30일 안이어야 함(2026-10-21 추가).
# 조건을 못 맞추는 항목은 명확한 사유와 함께 거부되고(조용히 통과시키지 않음),
# 어떤 과거 기록도 이 기준으로 재검사되거나 무효화되지 않습니다.
# https를 지원하지 않는 사이트만 예외로 http:// 허용 (그 외 도메인은 https만).
HTTP_ALLOWED_DOMAINS = {"ntusys.com", "www.ntusys.com"}

# 원문 발표일(sourceDate)이 이보다 오래된 소식은 "새 소식"으로 받지 않습니다.
# 2026-10-21: Gearspace 스레드처럼 몇 년 전 글을 오늘 날짜로 넣어 "최신 뉴스"가 된 사고가 있었다.
MAX_SOURCE_AGE_DAYS = 30


def _kst_today():
    """한국 날짜(UTC+9). 사이트 표시가 KST 기준이라 addedDate도 KST로 기록한다."""
    return (datetime.now(timezone.utc) + timedelta(hours=9)).date()


def _parse_ymd(value):
    try:
        return datetime.strptime(str(value).strip(), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def _link_scheme_ok(link):
    if link.startswith("https://"):
        return True
    if link.startswith("http://"):
        host = urlsplit(link).hostname or ""
        return host.lower() in HTTP_ALLOWED_DOMAINS
    return False


# 게시 금지 패턴(2026-12-01). 발행 주체가 여럿이라 프롬프트 규칙만으로는 자사 PR·라운드업이
# 계속 올라왔다. 누가 올리든 파이프라인에서 막도록 제목·요약 기준으로 검사한다.
BLOCKED_PATTERNS = [
    (r"(뉴스메이커|newsmakers|인사\s*이동|임명)", "인사 라운드업"),
    (r"(top\s*50|탑\s*50|top\s*\d+\s*(systems|integrators))", "업계 순위·목록"),
    (r"(선물|기프트)\s*가이드|gift\s*guide", "선물 가이드"),
    (r"(할인|프로모션|판촉|증정\s*이벤트|쿠폰)", "판촉·할인"),
    (r"(교육\s*(안내|신청|마감|일정)|세미나\s*(안내|신청)|온라인\s*강좌|정기교육)", "자사 교육 안내"),
    (r"(채용|모집\s*공고|구인)", "채용"),
    (r"(견학|교육\s*후기|다녀왔습니다)", "자사 PR·후기"),
    (r"(구매처|판매처)\s*안내", "구매처 안내"),
    (r"(텔레캐스터|telecaster|스트라토캐스터|stratocaster|레스폴|les\s*paul|일렉\s*기타|베이스\s*기타|기타\s*앰프)", "악기(기타·베이스·앰프)"),
    (r"(fuzz|overdrive|distortion\s*pedal|이펙터|기타\s*페달|pedal\s*board)", "악기(이펙터·페달)"),
]


# 제품명에 이 단어가 들어가면 제품 소식이 아니라 교육·행사 안내문이다.
BLOCKED_NAME_PATTERNS = [
    (r"(교육|강좌|세미나|트레이닝|training|workshop)", "자사 교육 안내"),
]


def blocked_reason(item):
    name = str(item.get("productName") or "")
    for pattern, reason in BLOCKED_NAME_PATTERNS:
        if re.search(pattern, name, re.I):
            return reason
    text = " ".join(str(item.get(k) or "") for k in ("productName", "summary", "evidence"))
    for pattern, reason in BLOCKED_PATTERNS:
        if re.search(pattern, text, re.I):
            return reason
    return ""


def validate_incoming(fresh):
    errors = []
    # 2026-10-22: addedDate를 KST로 기록하므로 검증 기준일도 KST여야 함.
    # UTC 기준이면 매일 00:00~09:00 KST(전날 15:00~24:00 UTC) 구간에서
    # addedDate가 "미래 날짜"로 오판되어 08:30 크론이 항상 실패함.
    today = _kst_today()
    for it in fresh:
        tag = it.get("brand", "") + " — " + (it.get("productName") or it.get("link", "(새 항목)"))
        link = str(it.get("link", ""))
        if not _link_scheme_ok(link):
            errors.append(f"{tag}: 새 소식 link는 https:// 절대 URL이어야 함 "
                          f"(http는 {sorted(HTTP_ALLOWED_DOMAINS)}만 허용, 받은 값: {link[:70]!r})")
        reason = blocked_reason(it)
        if reason:
            errors.append(f"{tag}: 게시 금지 유형({reason}) — 자사 PR·라운드업·판촉은 사이트에 올리지 않음")
        evidence = str(it.get("evidence", "")).strip()
        product = str(it.get("productName", "")).strip()
        if not evidence and not product:
            errors.append(f"{tag}: productName 또는 evidence(원문 근거) 중 하나는 있어야 함 — "
                           "자동 요약/스펙마는 검증할 수 없으므로 생산자가 출처를 명시해야 함")

        # 날짜 검사 (2026-10-21). date는 "게시일"이고, 원문 기사가 언제 나왔는지는 sourceDate에 적습니다.
        d = _parse_ymd(it.get("date"))
        if d is None:
            errors.append(f"{tag}: date 형식 오류({it.get('date')!r}) — YYYY-MM-DD 필요")
        elif d > today:
            errors.append(f"{tag}: date가 미래 날짜임({d}) — 오늘({today}) 이후는 받지 않음")

        sd = _parse_ymd(it.get("sourceDate"))
        if sd is None:
            errors.append(f"{tag}: sourceDate(원문 발표일)가 없거나 형식 오류({it.get('sourceDate')!r}) — "
                           "원문 기사의 발표일을 YYYY-MM-DD로 넣어야 함(예전 글을 새 소식으로 올리는 것을 막는 필수 항목)")
        else:
            if sd > today:
                errors.append(f"{tag}: sourceDate가 미래 날짜임({sd})")
            age = (today - sd).days
            if age > MAX_SOURCE_AGE_DAYS:
                errors.append(f"{tag}: 원문 발표일이 {age}일 전({sd}) — {MAX_SOURCE_AGE_DAYS}일이 지난 소식은 새 소식으로 넣지 않음")
            if d is not None and sd > d:
                errors.append(f"{tag}: sourceDate({sd})가 date({d})보다 나중일 수 없음")
            if d is not None and (d - sd).days > 1:
                errors.append(f"{tag}: date({d})와 sourceDate({sd})가 2일 이상 차이 — 게시일은 원문 발표일과 같게")

        # addedDate는 선택(과거 기록에는 없음). 있으면 형식과 미래 여부만 본다.
        if it.get("addedDate"):
            ad = _parse_ymd(it.get("addedDate"))
            if ad is None:
                errors.append(f"{tag}: addedDate 형식 오류({it.get('addedDate')!r}) — YYYY-MM-DD 필요")
            elif ad > today:
                errors.append(f"{tag}: addedDate가 미래 날짜임({ad})")
    return errors


def product_key(item):
    """브랜드+제품명 정규화 키. 같은 제품을 다른 매체가 보도한 중복을 걸러내는 데 씁니다."""
    raw = f"{item.get('brand') or ''} {item.get('productName') or ''}".lower()
    raw = re.sub(r"[^0-9a-z가-힣]+", " ", raw)
    return re.sub(r"\s+", " ", raw).strip()[:48]


def product_tokens(item):
    """브랜드+제품명 토큰 집합. 표기가 조금 달라도 같은 제품을 잡기 위한 보조 키."""
    raw = f"{item.get('productName') or ''}".lower()
    raw = re.sub(r"[^0-9a-z가-힣]+", " ", raw)
    return {w for w in raw.split() if len(w) >= 2}


def add(items, path):
    """새 항목 파일을 id 붙여 맨 앞에 넣음. 이미 있는 원문 링크·같은 제품 기사는 건너뜀."""
    new = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(new, dict):
        new = [new]
    links = {i["link"].rstrip("/") for i in items}
    # 같은 브랜드+제품명이 14일 안에 이미 게시돼 있으면 중복으로 봅니다(발행 주체가 둘일 때
    # 서로의 게시 이력을 몰라 같은 제품을 두 번 올리는 일이 있었다, 2026-11-28).
    recent_keys = {}
    recent_brands = []  # (브랜드, 토큰집합, 날짜) — 표기가 달라도 같은 제품을 잡기 위함
    for i in items:
        if i.get("status") == "hidden":
            continue
        k = product_key(i)
        d = str(i.get("date") or "")
        if k and (k not in recent_keys or d > recent_keys[k]):
            recent_keys[k] = d
        toks = product_tokens(i)
        if toks and i.get("brand"):
            recent_brands.append((str(i["brand"]).strip().lower(), toks, d))
    nums = [int(i["id"].split("-")[-1]) for i in items if i["id"].split("-")[-1].isdigit()]
    n = max(nums, default=0)
    fresh = []
    for it in new:
        if str(it.get("link", "")).rstrip("/") in links:
            print(f"  건너뜀(이미 있는 원문): {it.get('brand')} — {it.get('productName')}")
            continue
        links.add(str(it.get("link", "")).rstrip("/"))
        k = product_key(it)
        prev = recent_keys.get(k)
        if k and prev:
            try:
                gap = abs((_parse_ymd(it.get("date")) - _parse_ymd(prev)).days)
            except (TypeError, AttributeError):
                gap = 99
            if gap <= 14:
                print(f"  건너뜀(같은 제품이 {prev}에 이미 게시됨): {it.get('brand')} — {it.get('productName')}")
                continue
        # 표기만 다른 같은 제품: 같은 브랜드 + 제품명 토큰 2개 이상 겹치면 중복으로 본다.
        toks = product_tokens(it)
        brand_l = str(it.get("brand") or "").strip().lower()
        if toks and brand_l:
            for b_l, b_toks, b_date in recent_brands:
                if b_l != brand_l or not b_date:
                    continue
                try:
                    gap = abs((_parse_ymd(it.get("date")) - _parse_ymd(b_date)).days)
                except (TypeError, AttributeError):
                    continue
                if gap <= 30 and len(toks & b_toks) >= 2:
                    print(f"  건너뜀(같은 제품으로 보임, {b_date} 기사와 토큰 중복): {it.get('brand')} — {it.get('productName')}")
                    toks = set()
                    break
            if not toks:
                continue
        recent_keys[k] = str(it.get("date") or "")
        it.setdefault("status", "published")
        # 수집일(관리용). 2026-10-21부터 date는 "원문 발표일"이므로 수집 시점을 따로 남깁니다.
        it.setdefault("addedDate", _kst_today().isoformat())
        fresh.append(it)
    # 국내 먼저, 그다음 프로오디오, 그다음 최신 날짜
    fresh.sort(key=lambda i: i.get("date", ""), reverse=True)
    fresh.sort(key=lambda i: (not i.get("isDomestic"), i.get("category") != "프로오디오"))
    for k, it in enumerate(fresh):
        it.pop("id", None)
        fresh[k] = {"id": f"news-{n + k + 1}", **it}
    return fresh + items, fresh


def write_gh_output(key, value):
    """GitHub Actions 워크플로에서만 효과 있음(GITHUB_OUTPUT 환경변수가 있을 때). 로컬 실행/테스트에서는 조용히 무시됨."""
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if not gh_out:
        return
    with open(gh_out, "a", encoding="utf-8") as f:
        f.write(f"{key}={value}\n")


def main():
    args = sys.argv[1:]
    path = ROOT / "news.json"
    items = json.loads(path.read_text(encoding="utf-8"))
    if args[:1] == ["--brief"]:
        brief(items)
        return
    fresh = []
    if args[:1] == ["--add"] and len(args) == 2:
        items, fresh = add(items, args[1])
        incoming_errors = validate_incoming(fresh)
        if incoming_errors:
            print(f"새 소식 사전 검사 실패 — 기존 {len(items) - len(fresh)}건은 그대로 두고 이번 들어온 항목만 거부함 ({len(incoming_errors)}건):")
            for e in incoming_errors:
                print("  -", e)
            write_gh_output("added_count", "0")
            sys.exit(1)
    errors = validate(items)
    if errors:
        print(f"news.json 검사 실패 ({len(errors)}건):")
        for e in errors:
            print("  -", e)
        if args[:1] == ["--add"]:
            write_gh_output("added_count", "0")
        sys.exit(1)
    if args[:1] == ["--add"] and len(args) == 2:
        write_gh_output("added_count", str(len(fresh)))
    if fresh:
        path.write_text(json.dumps(items, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"추가 {len(fresh)}건:")
        for it in fresh:
            print(f"  {it['id']} [{it['category']}/{it['type']}] {it['brand']} — {it.get('productName', '')}")
    (ROOT / "rss.xml").write_text(build_rss(items), encoding="utf-8")
    changed = build_pages(ROOT, items, pub)
    stats = compute_stats(items)
    (ROOT / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"OK: {len(items)}건 검사 통과, rss.xml 생성 (최신 {min(len(items), RSS_LIMIT)}건), 검색용 파일 {changed}개 갱신, stats.json 갱신")
    for line in ratio_report(items):
        print("  분류 비율 —", line)


if __name__ == "__main__":
    main()
