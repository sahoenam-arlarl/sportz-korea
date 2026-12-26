"""posts/<YYYY-MM-DD-HHMM>/ 카드를 폴더 이름의 시각(한국시간)에 발행한다.

시각 전에 올라온 폴더는 이미지를 미리 등록해 두고 기다렸다가 발행한다. 3시간 넘게 지난 폴더는 발행하지 않는다.
posted.json이 있거나 같은 문구가 이미 계정에 올라가 있으면 다시 발행하지 않는다.
"""
import csv
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ig import ApiError, call, find_account

KST = timezone(timedelta(hours=9))
EARLY, LATE = timedelta(minutes=50), timedelta(hours=3)


def slot(folder):
    try:
        return datetime.strptime(folder.name, "%Y-%m-%d-%H%M").replace(tzinfo=KST)
    except ValueError:
        return None


def waiting(now, source="caption.txt", record="posted.json"):
    """지금 발행하거나 곧 발행할 폴더를 시각 순서로 돌려준다."""
    found = []
    for path in Path("posts").glob(f"*/{source}"):
        folder, at = path.parent, slot(path.parent)
        if at and not (folder / record).exists() and now - LATE <= at <= now + EARLY:
            found.append((at, folder))
    return sorted(found)


def ready(base, container):
    for _ in range(30):
        status = call(base, f"{container}?fields=status_code")["status_code"]
        if status == "FINISHED":
            return
        if status in ("ERROR", "EXPIRED"):
            raise ApiError(f"이미지 처리 실패: {container} {status}")
        time.sleep(10)
    raise ApiError(f"이미지 처리 시간 초과: {container}")


def register(base, uid, image):
    """이미지 하나를 인스타그램에 등록한다. 아직 게시되지 않으므로 실패하면 다시 해도 중복되지 않는다.

    인스타그램이 이미지 주소를 가끔 읽지 못해서 두 주소를 번갈아 쓴다.
    """
    repo, sha = os.environ["GITHUB_REPOSITORY"], subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    hosts = (f"https://raw.githubusercontent.com/{repo}/{sha}", f"https://cdn.jsdelivr.net/gh/{repo}@{sha}")
    for n, pause in enumerate((10, 20, 40, 60, 90, 0)):
        try:
            item = call(base, f"{uid}/media", image_url=f"{hosts[n % 2]}/{image.as_posix()}", is_carousel_item="true")["id"]
            ready(base, item)
            return item
        except ApiError as e:
            print(f"{image}: {n + 1}번째 등록 실패: {e}", flush=True)
            last = e
            time.sleep(pause)
    raise last


def already_posted(folder, base, uid, caption, record="posted.json"):
    for m in call(base, f"{uid}/media?fields=id,caption,permalink&limit=20").get("data", []):
        if m.get("caption", "").strip() == caption:
            (folder / record).write_text(json.dumps({"id": m["id"], "permalink": m.get("permalink", "")}))
            print("이미 올라가 있어 기록만 남깁니다:", folder)
            return True
    return False


def publish(folder, at, base, uid):
    caption = (folder / "caption.txt").read_text(encoding="utf-8").strip()
    if already_posted(folder, base, uid, caption):
        return
    images = sorted(folder.glob("[0-9][0-9].jpg"))
    if not 2 <= len(images) <= 10:
        sys.exit(f"{folder}: 이미지는 2~10장이어야 합니다 (현재 {len(images)}장)")
    children = [register(base, uid, p) for p in images]
    parent = call(base, f"{uid}/media", media_type="CAROUSEL", children=",".join(children), caption=caption)["id"]
    ready(base, parent)
    release(folder, at, base, uid, parent)


def release(folder, at, base, uid, parent, record="posted.json"):
    """시각까지 기다렸다가 게시하고 기록한다."""
    wait = (at - datetime.now(KST)).total_seconds()
    if wait > 0:
        print(f"{folder}: 준비를 마쳤습니다. {int(wait // 60)}분 뒤 발행합니다.", flush=True)
        time.sleep(wait)
    done = folder / record
    posted = {"id": call(base, f"{uid}/media_publish", creation_id=parent)["id"]}  # 중복을 막기 위해 이 요청은 다시 보내지 않는다
    done.write_text(json.dumps(posted))
    try:
        posted["permalink"] = call(base, f"{posted['id']}?fields=permalink")["permalink"]
        done.write_text(json.dumps(posted))
    except (ApiError, KeyError) as e:
        print("게시물 주소 확인 실패:", e)
    print("발행 완료:", folder, posted)


def write_history():
    rows = []
    for done in sorted(Path("posts").glob("*/posted*.json")):
        kind = {"posted-reel.json": "릴스", "posted-youtube.json": "쇼츠"}.get(done.name, "카드")
        source = "cards.json" if kind == "카드" else "reel.json"
        posted = json.loads(done.read_text())
        spec = json.loads((done.parent / source).read_text(encoding="utf-8"))
        rows.append([done.parent.name, spec["category"], spec["topic"], posted["id"], posted.get("permalink", ""), kind])
    Path("data").mkdir(exist_ok=True)
    with open("data/history.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["slot", "category", "topic", "media_id", "permalink", "kind"])
        w.writerows(rows)


def report(finished):
    write_history()
    if os.environ.get("GITHUB_OUTPUT"):  # 텔레그램 알림이 읽는다
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"posted={' '.join(finished)}\n")


def main():
    todo = waiting(datetime.now(KST))
    if not todo:
        print("발행할 것이 없습니다.")
        return
    base, uid = find_account()
    finished = []
    try:
        for at, folder in todo:
            publish(folder, at, base, uid)
            finished.append(folder.as_posix())
    except ApiError as e:
        sys.exit(str(e))
    finally:
        if finished:
            report(finished)


if __name__ == "__main__":
    main()
