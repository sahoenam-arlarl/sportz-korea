"""Pexels 무료 영상에서 필요한 부분만 잘라 릴스용 세로 영상(1080x1920, 소리 없음)으로 저장한다.

python3 scripts/clip.py <영상 번호> <시작 초> <길이 초> assets/clips/<종목>-<장면>.mp4 [가로 위치 0~100]
python3 scripts/clip.py sheet <영상 번호> 미리보기.jpg      장면을 1초 간격으로 모아 본다 (받은 영상에서 고를 때)
"""
import json
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path


def fetch(number, folder):
    out = Path(folder) / f"pexels-{number}.mp4"
    if not out.exists():
        req = urllib.request.Request(f"https://www.pexels.com/download/video/{number}/", headers={"User-Agent": "cardnews-bot/1.0"})
        with urllib.request.urlopen(req, timeout=100) as res:
            if not res.headers.get_content_type().startswith("video/"):
                sys.exit("영상이 아닙니다.")
            out.write_bytes(res.read())
    return out


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True, timeout=300)


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "sheet":
        ffmpeg("-i", fetch(sys.argv[2], tempfile.gettempdir()), "-vf", "fps=1,scale=200:-2,tile=8x2", "-frames:v", "1", sys.argv[3])
        return
    if len(sys.argv) not in (5, 6):
        sys.exit(__doc__)
    number, start, length, out = sys.argv[1:5]
    x = float(sys.argv[5]) / 100 if len(sys.argv) == 6 else 0.5
    fit = f"scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:1920:(iw-1080)*{x}:(ih-1920)/2,fps=30"
    ffmpeg("-ss", start, "-i", fetch(number, tempfile.gettempdir()), "-t", length, "-an", "-vf", fit,
           "-c:v", "libx264", "-crf", "23", "-preset", "slow", "-pix_fmt", "yuv420p", "-movflags", "+faststart", out)
    print(json.dumps({"clip": out, "credit": "Pexels", "photo_page": f"https://www.pexels.com/video/{number}/"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
