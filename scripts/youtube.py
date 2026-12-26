"""릴스로 만든 영상을 유튜브 @sportz_korea에 쇼츠로 올린다. 비밀값은 절대 출력하지 않는다.

python3 scripts/youtube.py         올릴 회차를 찾아 올린다. 유튜브 시크릿이 없으면 조용히 넘어간다
python3 scripts/youtube.py check   연결된 채널만 확인한다. 아무것도 올리지 않는다
"""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

from publish import KST, waiting, write_history

HANDLE = "@sportz_korea"  # 이 채널이 아니면 올리지 않는다
API = "https://www.googleapis.com/youtube/v3"
UPLOAD = "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status"
RECORD = "posted-youtube.json"
NAMES = ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN")
SECRETS = {n: os.environ.get(n, "").strip() for n in NAMES}


def send(url, data=None, token=None, timeout=60, **headers):
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=timeout) as res:
            body = res.read()
            return (json.loads(body) if body else {}), res.headers
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        for secret in filter(None, (*SECRETS.values(), token)):
            body = body.replace(secret, "***")
        hint = ""
        if "invalid_grant" in body:
            hint = "\n갱신 토큰이 만료됐거나 취소됐습니다. Google Cloud의 앱이 '프로덕션' 상태인지 보고 토큰을 다시 만드세요."
        elif "invalid_client" in body or "unauthorized_client" in body:
            hint = "\n클라이언트 ID나 보안 비밀번호가 토큰을 만들 때와 다릅니다."
        sys.exit(f"유튜브 응답 {e.code}: {body[:400]}{hint}")


def connect():
    """접근 토큰과 채널의 업로드 목록 ID를 돌려준다."""
    form = urllib.parse.urlencode({"client_id": SECRETS[NAMES[0]], "client_secret": SECRETS[NAMES[1]],
                                   "refresh_token": SECRETS[NAMES[2]], "grant_type": "refresh_token"}).encode()
    answer = send("https://oauth2.googleapis.com/token", form)[0]
    token, left = answer["access_token"], answer.get("refresh_token_expires_in")
    print(f"갱신 토큰 만료: {f'{left / 86400:.1f}일 뒤' if left else '정해진 만료 없음'}")
    found = send(f"{API}/channels?part=snippet,contentDetails&mine=true", token=token)[0].get("items", [])
    seen = [c["snippet"].get("customUrl", c["snippet"]["title"]) for c in found]
    for c, name in zip(found, seen):
        if name.lower() == HANDLE:
            return token, c["contentDetails"]["relatedPlaylists"]["uploads"]
    sys.exit(f"이 토큰은 {HANDLE} 채널의 것이 아닙니다. 연결된 채널: {seen or '없음'}. 토큰을 만들 때 채널을 다시 골라 주세요.")


def already_there(token, uploads, description):
    items = send(f"{API}/playlistItems?part=snippet&maxResults=30&playlistId={uploads}", token=token)[0].get("items", [])
    return next((i["snippet"]["resourceId"]["videoId"] for i in items if i["snippet"]["description"].strip() == description), None)


def text(spec):
    clean = str.maketrans("<>", "〈〉")  # 유튜브는 제목과 설명에 꺾쇠를 받지 않는다
    title = (spec.get("youtube_title") or spec["topic"]).translate(clean)
    return title[:91] + " #Shorts", spec["caption"].strip().translate(clean)


def upload(token, video, title, description):
    data = video.read_bytes()
    meta = {"snippet": {"title": title, "description": description, "categoryId": "17", "defaultLanguage": "ko", "defaultAudioLanguage": "ko"},
            "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False}}
    _, headers = send(UPLOAD, json.dumps(meta).encode(), token, **{"Content-Type": "application/json; charset=UTF-8",
                      "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(len(data))})
    return send(headers["Location"], data, token, timeout=600, **{"Content-Type": "video/mp4"})[0]  # 중복을 막기 위해 다시 보내지 않는다


def main():
    missing = [n for n in NAMES if not SECRETS[n]]
    if sys.argv[1:] == ["check"]:
        if missing:
            sys.exit("시크릿이 없습니다: " + ", ".join(missing))
        connect()
        return print(f"{HANDLE} 채널에 연결됐습니다. 아무것도 올리지 않았습니다.")
    if missing:
        return print("유튜브 시크릿이 없어 건너뜁니다:", ", ".join(missing))
    todo = waiting(datetime.now(KST), "reel.json", RECORD)
    if not todo:
        return print("올릴 쇼츠가 없습니다.")
    for at, folder in todo:
        title, description = text(json.loads((folder / "reel.json").read_text(encoding="utf-8")))
        video = Path("out") / f"{folder.name}.mp4"
        if not video.exists():
            video.parent.mkdir(exist_ok=True)
            subprocess.run([sys.executable, "scripts/reel.py", str(folder), str(video)], check=True)
        time.sleep(max(0, (at - datetime.now(KST)).total_seconds()))
        token, uploads = connect()  # 접근 토큰은 1시간짜리라 올리기 직전에 받는다
        done = already_there(token, uploads, description)
        result = {"id": done} if done else upload(token, video, title, description)
        record = {"id": result["id"], "permalink": f"https://www.youtube.com/shorts/{result['id']}"}
        (folder / RECORD).write_text(json.dumps(record))
        write_history()
        print("쇼츠 업로드 완료:", folder, record)
        if result.get("status", {}).get("privacyStatus", "public") != "public":
            sys.exit(f"영상이 공개로 올라가지 않았습니다: {result['status']}")


if __name__ == "__main__":
    main()
