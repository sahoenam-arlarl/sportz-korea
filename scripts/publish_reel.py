"""posts/<YYYY-MM-DD-HHMM>/reel.json을 영상으로 만들어 폴더 이름의 시각(한국시간)에 릴스로 발행한다.

python3 scripts/publish_reel.py                발행할 회차를 찾아 발행한다
python3 scripts/publish_reel.py test <폴더>     영상을 만들어 인스타그램에 등록만 해 본다. 게시하지 않는다

영상은 저장소가 커지지 않게 main이 아니라 media 가지에 하나만 두고 매번 덮어쓴다.
"""
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from ig import ApiError, call, find_account
from publish import KST, already_posted, ready, release, report, waiting

RECORD = "posted-reel.json"


def upload(video):
    """영상 하나만 든 새 커밋을 media 가지에 올리고 공개 주소들을 돌려준다."""
    env = {**os.environ, **{f"GIT_{who}_{k}": v for who in ("AUTHOR", "COMMITTER")
                            for k, v in (("NAME", "github-actions"), ("EMAIL", "github-actions@users.noreply.github.com"))}}

    def git(*args, **kw):
        return subprocess.run(["git", *args], check=True, stdout=subprocess.PIPE, text=True, env=env, **kw).stdout.strip()

    blob = git("hash-object", "-w", str(video))
    tree = git("mktree", input=f"100644 blob {blob}\treel.mp4\n")
    sha = git("commit-tree", tree, "-m", "Reel video")
    git("push", "--force", "origin", f"{sha}:refs/heads/media")
    repo = os.environ["GITHUB_REPOSITORY"]
    return f"https://raw.githubusercontent.com/{repo}/{sha}/reel.mp4", f"https://cdn.jsdelivr.net/gh/{repo}@{sha}/reel.mp4"


def register(base, uid, urls, caption):
    """등록만으로는 게시되지 않으므로 실패하면 다시 해도 중복되지 않는다."""
    for n, pause in enumerate((15, 30, 60, 0)):
        try:
            item = call(base, f"{uid}/media", media_type="REELS", video_url=urls[n % 2], caption=caption,
                        share_to_feed="true", thumb_offset="1500")["id"]
            ready(base, item)
            return item
        except ApiError as e:
            print(f"{n + 1}번째 영상 등록 실패: {e}", flush=True)
            last = e
            time.sleep(pause)
    raise last


def prepare(folder, base, uid):
    video = Path("out") / f"{folder.name}.mp4"  # 유튜브 쇼츠 단계가 이 파일을 그대로 쓴다
    video.parent.mkdir(exist_ok=True)
    subprocess.run([sys.executable, "scripts/reel.py", str(folder), str(video)], check=True)
    urls = upload(video)
    caption = json.loads((folder / "reel.json").read_text(encoding="utf-8"))["caption"].strip()
    return register(base, uid, urls, caption)


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "test":
        base, uid = find_account()
        try:
            print("등록 성공, 게시하지 않았습니다:", prepare(Path(sys.argv[2]), base, uid))
        except ApiError as e:
            sys.exit(str(e))
        return
    todo = waiting(datetime.now(KST), "reel.json", RECORD)
    if not todo:
        print("발행할 릴스가 없습니다.")
        return
    base, uid = find_account()
    finished = []
    try:
        for at, folder in todo:
            caption = json.loads((folder / "reel.json").read_text(encoding="utf-8"))["caption"].strip()
            if not already_posted(folder, base, uid, caption, RECORD):
                release(folder, at, base, uid, prepare(folder, base, uid), RECORD)
            finished.append(folder.as_posix())
    except ApiError as e:
        sys.exit(str(e))
    finally:
        if finished:
            report(finished)


if __name__ == "__main__":
    main()
