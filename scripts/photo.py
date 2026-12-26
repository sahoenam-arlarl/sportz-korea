"""자유 라이선스 사진을 받아 저장하고 카드에 넣을 credit을 알려준다.

python3 scripts/photo.py commons "File:이름.jpg" posts/<회차>/photos/이름.jpg
python3 scripts/photo.py pexels 32369040 posts/<회차>/photos/이름.jpg
python3 scripts/photo.py find "선수 영문 이름"      Commons에서 파일 이름 찾기

상업적 이용과 변경이 허용된 라이선스만 저장한다. 차단되면 우회하지 말고 다른 사진을 쓴다.
"""
import html
import io
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from PIL import Image, ImageOps

COMMONS = "https://commons.wikimedia.org/wiki/"
ALLOWED = re.compile(r"^(CC0|Public domain|PDM|CC BY(-SA)? \d)", re.I)


def get(url, again=True):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "cardnews-bot/1.0"}), timeout=40) as res:
            return res.read(), res.headers.get_content_type()
    except urllib.error.URLError as e:
        if not isinstance(e, urllib.error.HTTPError):
            sys.exit(f"연결 실패: {url}\n{e.reason}")
        if e.code == 429 and again:  # 서버가 알려준 만큼 기다렸다가 한 번만 다시 받는다
            wait = e.headers.get("Retry-After", "")
            time.sleep(min(int(wait) if wait.isdigit() else 20, 60))
            return get(url, again=False)
        sys.exit(f"{e.code} 응답: {url}\n잠시 뒤 다시 하거나 다른 사진을 쓰세요.")


def text(fragment):
    fragment = re.sub(r"<style.*?</style>", "", fragment, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def find(words):
    q = urllib.parse.urlencode({"title": "Special:Search", "ns6": 1, "limit": 40, "search": words})
    page = get(f"https://commons.wikimedia.org/w/index.php?{q}")[0].decode()
    names = {html.unescape(n) for n in re.findall(r'href="/wiki/(File:[^"?#]+)"', page)}
    print("\n".join(sorted(map(urllib.parse.unquote, names))) or "찾지 못했습니다.")


def commons(name):
    quoted = urllib.parse.quote(name.replace(" ", "_"), safe=":(),")
    page = get(COMMONS + quoted)[0].decode().replace("&#95;", "_")
    licenses = [text(x) for x in re.findall(r'class="licensetpl_short"[^>]*>(.*?)</span>', page, re.S)]
    good = [x for x in licenses if ALLOWED.match(x)]
    if not good:
        sys.exit(f"쓸 수 있는 라이선스를 확인하지 못했습니다: {licenses or '없음'}")
    author = re.search(r'id="fileinfotpl_aut".*?</td>\s*<td[^>]*>(.*?)</td>', page, re.S)
    author = text(author[1])[:60] if author else "Wikimedia Commons"
    date = re.search(r'id="fileinfotpl_date".*?</td>\s*<td[^>]*>(.*?)</td>', page, re.S)
    print("촬영일:", text(date[1])[:60] if date else "모름")
    url = f"{COMMONS}Special:FilePath/{quoted.split(':', 1)[1] if ':' in quoted else quoted}?width=1280"
    return url, f"{author}, {good[0]}", COMMONS + quoted


def pexels(number):
    return (f"https://images.pexels.com/photos/{number}/pexels-photo-{number}.jpeg?auto=compress&cs=tinysrgb&w=1600",
            "Pexels", f"https://www.pexels.com/photo/{number}/")


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "find":
        return find(sys.argv[2])
    if len(sys.argv) != 4 or sys.argv[1] not in ("commons", "pexels"):
        sys.exit(__doc__)
    url, credit, page = (commons if sys.argv[1] == "commons" else pexels)(sys.argv[2])
    data, kind = get(url)
    if not kind.startswith("image/"):
        sys.exit(f"사진이 아닙니다: {kind}")
    out = Path(sys.argv[3])
    out.parent.mkdir(parents=True, exist_ok=True)
    photo = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    photo.thumbnail((1600, 1600))
    photo.save(out, "JPEG", quality=90)
    print(json.dumps({"image": f"photos/{out.name}", "credit": credit, "page": page}, ensure_ascii=False))


if __name__ == "__main__":
    main()
