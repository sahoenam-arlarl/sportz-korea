"""posts/<YYYY-MM-DD-HHMM>/ 카드를 폴더 이름의 시각(한국시간)에 발행한다.

시각 전에 올라온 폴더는 기다렸다가 발행하고, 3시간 넘게 지난 폴더는 발행하지 않는다.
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


def waiting(now):
    """지금 발행하거나 곧 발행할 폴더를 시각 순서로 돌려준다."""
    found = []
    for caption in Path("posts").glob("*/caption.txt"):
        folder, at = caption.parent, slot(caption.parent)
        if at and not (folder / "posted.json").exists() and now - LATE <= at <= now + EARLY:
            found.append((at, folder))
    return sorted(found)


def ready(base, container):
    for _ in range(30):
        status = call(base, f"{container}?fields=status_code")["status_code"]
        if status == "FINISHED":
            return
        if status in ("ERROR", "EXPIRED"):
            sys.exit(f"이미지 처리 실패: {container} {status}")
        time.sleep(10)
    sys.exit(f"이미지 처리 시간 초과: {container}")


def publish(folder, base, uid, raw):
    caption = (folder / "caption.txt").read_text(encoding="utf-8").strip()
    done = folder / "posted.json"
    for m in call(base, f"{uid}/media?fields=id,caption,permalink&limit=20").get("data", []):
        if m.get("caption", "").strip() == caption:
            done.write_text(json.dumps({"id": m["id"], "permalink": m.get("permalink", "")}))
            print("이미 올라가 있어 기록만 남깁니다:", folder)
            return
    images = sorted(folder.glob("[0-9][0-9].jpg"))
    if not 2 <= len(images) <= 10:
        sys.exit(f"{folder}: 이미지는 2~10장이어야 합니다 (현재 {len(images)}장)")
    children = [call(base, f"{uid}/media", image_url=f"{raw}/{p.as_posix()}", is_carousel_item="true")["id"] for p in images]
    for c in children:
        ready(base, c)
    parent = call(base, f"{uid}/media", media_type="CAROUSEL", children=",".join(children), caption=caption)["id"]
    ready(base, parent)
    posted = {"id": call(base, f"{uid}/media_publish", creation_id=parent)["id"]}
    done.write_text(json.dumps(posted))  # 중복 발행을 막기 위해 가장 먼저 기록한다
    try:
        posted["permalink"] = call(base, f"{posted['id']}?fields=permalink")["permalink"]
        done.write_text(json.dumps(posted))
    except (ApiError, KeyError) as e:
        print("게시물 주소 확인 실패:", e)
    print("발행 완료:", folder, posted)


def write_history():
    rows = []
    for done in sorted(Path("posts").glob("*/posted.json")):
        posted = json.loads(done.read_text())
        spec = json.loads((done.parent / "cards.json").read_text(encoding="utf-8"))
        rows.append([done.parent.name, spec["category"], spec["topic"], posted["id"], posted.get("permalink", "")])
    Path("data").mkdir(exist_ok=True)
    with open("data/history.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["slot", "category", "topic", "media_id", "permalink"])
        w.writerows(rows)


def main():
    todo = waiting(datetime.now(KST))
    if not todo:
        print("발행할 것이 없습니다.")
        return
    base, uid = find_account()
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    raw = f"https://raw.githubusercontent.com/{os.environ['GITHUB_REPOSITORY']}/{sha}"
    finished = []
    try:
        for at, folder in todo:
            wait = (at - datetime.now(KST)).total_seconds()
            if wait > 0:
                print(f"{folder}: {int(wait // 60)}분 뒤 발행합니다.", flush=True)
                time.sleep(wait)
            publish(folder, base, uid, raw)
            finished.append(folder.as_posix())
    except ApiError as e:
        sys.exit(str(e))
    finally:
        if finished:
            write_history()
            if os.environ.get("GITHUB_OUTPUT"):  # 텔레그램 알림이 읽는다
                with open(os.environ["GITHUB_OUTPUT"], "a") as f:
                    f.write(f"posted={' '.join(finished)}\n")


if __name__ == "__main__":
    main()
