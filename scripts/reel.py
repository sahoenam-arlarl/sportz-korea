"""python3 scripts/reel.py <폴더> [출력.mp4]: reel.json으로 세로 릴스(1080x1920, 30fps, 소리 포함)를 만든다.

python3 scripts/reel.py <폴더> 확인.jpg     영상 대신 장면별 대표 화면을 한 장에 모아 본다.
배경음은 이 스크립트가 직접 합성하므로 음원 저작권이 없다.
"""
import json
import re
import subprocess
import sys
import tempfile
import wave
import zlib
from functools import lru_cache
from multiprocessing import get_context
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
W, H, FPS, BEAT, RATE = 1080, 1920, 30, 0.5, 44100
LEFT, WIDTH, BOTTOM = 84, 850, 1500  # 인스타그램 버튼과 글이 덮지 않는 자리
WIPE = 5  # 장면이 바뀔 때 색 띠가 화면을 덮는 데 걸리는 프레임
# 배경, 강조색, 글자색. 종목 색은 계정 주인이 정했다(2026-12-26). 카드(render.py)와 같은 조합
THEMES = {
    "해외 야구": ("#0b1f45", "#ff4b55", "#ffffff"), "국내 야구": ("#0a1a3d", "#ff4b55", "#ffffff"),
    "해외 축구": ("#0b5a33", "#ffd92e", "#ffffff"), "국내 축구": ("#074a28", "#ffd92e", "#ffffff"),
    "해외 농구": ("#1440a8", "#ffd21f", "#ffffff"), "국내 농구": ("#101d6b", "#ffc919", "#ffffff"),
    "스포츠 이슈": ("#1b1b1f", "#45e0c8", "#ffffff"),
}


@lru_cache(None)
def font(size, weight):
    f = ImageFont.truetype(str(ROOT / "assets/PretendardVariable.woff2"), size)
    f.set_variation_by_axes([weight])
    return f


def ease(t):
    t = min(max(t, 0), 1)
    return 1 - (1 - t) ** 4


def line_image(text, size, weight, color, track=-0.035):
    """자간을 좁힌 한 줄을 투명 이미지로 그린다."""
    f, x = font(size, weight), 0
    im = Image.new("RGBA", (int(f.getlength(text)) + size, int(size * 1.26)))
    d = ImageDraw.Draw(im)
    for i, ch in enumerate(text):
        d.text((x, 0), ch, font=f, fill=color)
        x += f.getlength(text[i:i + 2]) - f.getlength(text[i + 1:i + 2]) + size * track
    return im.crop((0, 0, max(1, int(x + size * 0.06)), im.height))


def fitted(text, size, weight, color, smallest):
    while True:
        im = line_image(text, size, weight, color)
        if im.width <= WIDTH:
            return im
        size -= 4
        if size < smallest:
            sys.exit(f"글이 화면을 넘칩니다. 줄이거나 나누세요: {text}")


def load(folder):
    spec = json.loads((folder / "reel.json").read_text(encoding="utf-8"))
    bad = []
    if spec["category"] not in THEMES:
        bad.append(f"category는 다음 중 하나여야 합니다: {', '.join(THEMES)}")
    if not 3 <= len(spec["scenes"]) <= 9:
        bad.append("장면은 3~9개여야 합니다")
    if not 8 <= sum(s["seconds"] for s in spec["scenes"]) <= 40:
        bad.append("전체 길이는 8~40초여야 합니다")
    if not any(s.get("clip") for s in spec["scenes"]):
        bad.append("움직이는 영상(clip) 장면이 하나는 있어야 합니다")
    for i, s in enumerate(spec["scenes"], 1):
        if s.get("category", spec["category"]) not in THEMES:
            bad.append(f"{i}번 장면: category는 다음 중 하나여야 합니다: {', '.join(THEMES)}")
        if s["seconds"] < 1.5 or s["seconds"] % BEAT:
            bad.append(f"{i}번 장면: 길이는 1.5초 이상, 0.5초 단위여야 합니다")
        media = s.get("clip") or s.get("image")
        s["path"] = next((p for p in (folder / str(media), ROOT / str(media)) if media and p.is_file()), None)
        if not s["path"]:
            bad.append(f"{i}번 장면: 사진이나 영상 파일이 없습니다: {media}")
        if not (s.get("credit") and s.get("photo_page")):
            bad.append(f"{i}번 장면: credit과 photo_page가 필요합니다")
        if s.get("stat") and not s.get("source"):
            bad.append(f"{i}번 장면: 숫자에는 source가 필요합니다")
    if not spec.get("sources"):
        bad.append("sources에 열어 본 주소가 없습니다")
    if len(re.findall(r"#\S+", spec["caption"])) > 5 or len(spec["caption"]) > 2200:
        bad.append("본문은 2,200자, 해시태그는 5개까지입니다")
    cards = folder / "caption.txt"
    if cards.exists() and cards.read_text(encoding="utf-8").strip() == spec["caption"].strip():
        bad.append("릴스 본문은 카드 본문과 달라야 합니다")
    if bad:
        sys.exit("\n".join(bad))
    return spec


class Scene:
    """장면 하나. draw(k)는 k번째 프레임을 돌려준다."""

    def __init__(self, spec, s, index, tmp):
        self.category = s.get("category", spec["category"])  # 종합 릴스는 장면마다 종목 색을 쓴다
        self.bg, self.ac, self.fg = THEMES[self.category]
        self.s, self.index, self.n = s, index, round(s["seconds"] * FPS)
        if s.get("clip"):
            raw = Path(tmp) / f"{index}.rgb"
            fit = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS}"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(s.get("start", 0)), "-i", str(s["path"]), "-frames:v", str(self.n),
                            "-vf", fit, "-f", "rawvideo", "-pix_fmt", "rgb24", str(raw)], check=True, timeout=120)
            self.frames = np.memmap(raw, np.uint8, "r").reshape(-1, H, W, 3)
            self.photo = None
        else:
            self.photo = Image.open(s["path"]).convert("RGB")
            pw, ph = self.photo.size
            k = min(pw / W, ph / H)
            fx, fy = (float(v.strip("% ")) / 100 for v in s.get("focus", "50% 50%").split())
            x, y = (pw - W * k) * fx, (ph - H * k) * fy
            self.photo = self.photo.crop((round(x), round(y), round(x + W * k), round(y + H * k))).resize((W, H), Image.LANCZOS)
        shade = np.zeros(H)
        shade[:420] = np.linspace(0.45, 0, 420)
        shade[760:1240] = np.linspace(0, 0.8, 480) ** 1.25
        shade[1240:] = np.interp(np.arange(H - 1240), [0, 400], [0.8 ** 1.25, 0.95])
        self.shade = Image.fromarray(np.repeat((shade * 255).astype(np.uint8)[:, None], W, 1))
        self.layout(spec)

    def layout(self, spec):
        """아래에서 위로 쌓는다: 출처, 설명, 제목, 숫자."""
        s, self.items, y = self.s, [], BOTTOM
        note = " · ".join(x for x in (s.get("source") and f"자료 {s['source']}", f"{'참고 ' if s['credit'] == 'Pexels' else ''}{'영상' if s.get('clip') else '사진'} {s['credit']}") if x)
        im = fitted(note, 25, 500, self.fg, 18)
        y -= im.height
        self.items.append((im, y, 10))
        y -= 22
        for text in reversed(s.get("line", "").split("\n") if s.get("line") else []):
            im = fitted(text, 50, 620, self.fg, 40)
            y -= im.height + 4
            self.items.append((im, y, 8))
        y -= 14
        title = s["title"].split("\n")
        for i, text in reversed(list(enumerate(title))):
            im = fitted(text, s.get("size", 128 if self.index == 0 else 104), 860, self.fg, 72)
            y -= int(im.height * 0.95)
            self.items.append((im, y, i * 3))
        self.stat = s.get("stat")
        if self.stat:
            size = 330
            while line_image(self.stat["value"], size, 900, self.ac, -0.05).width > WIDTH:
                size -= 6
            self.stat_size, self.stat_y = size, y - int(size * 1.14)
            y = self.stat_y
            if self.stat.get("label"):
                im = self.chip(fitted(self.stat["label"], 42, 700, self.fg, 34), self.bg)
                y -= im.height - 20
                self.items.append((im, y, 4))
        self.tag = self.chip(line_image(self.category, 40, 800, self.bg), self.ac)
        self.name = self.chip(line_image("@sportz.korea", 40, 700, self.fg), self.bg)
        self.tag_y = y - self.tag.height - 14  # 얼굴을 가리지 않게 위쪽은 비워 둔다
        if self.tag_y < 560:
            sys.exit(f"{self.index + 1}번 장면: 글이 너무 많습니다.")

    @staticmethod
    def chip(text, color):
        """사진 위에서도 읽히게 글 뒤에 색을 깐다."""
        box = Image.new("RGBA", (text.width + 36, text.height + 16), color)
        box.alpha_composite(text, (18, 9))
        return box

    def background(self, k):
        t = k / self.n
        punch = 0.16 * (1 - ease(k / 14))  # 박자에 맞춰 확 들어왔다가 멈춘다
        if self.photo is None:
            im = Image.fromarray(np.asarray(self.frames[min(k, len(self.frames) - 1)]))
            zoom, dx = 1 + punch / 2, 0
        else:
            im = self.photo
            zoom, dx = 1.03 + 0.09 * t + punch, (t - 0.5) * 0.03 * (-1) ** self.index
        if zoom == 1:
            return im
        w, h = W / zoom, H / zoom
        x, y = (W - w) * min(max(0.5 + dx * 12, 0), 1), (H - h) * 0.32
        return im.resize((W, H), Image.BILINEAR, box=(x, y, x + w, y + h))

    def draw(self, k):
        im = self.background(k).copy()
        im.paste(self.bg, (0, 0, W, H), self.shade)
        im.paste(self.tag, (LEFT, self.tag_y))
        im.paste(self.name, (LEFT + self.tag.width, self.tag_y))
        base = k + 4 if self.index == 0 else k - WIPE + 2  # 첫 장면은 멈춘 화면에서도 글이 보이게 빨리 시작한다
        for layer, y, delay in self.items:  # 줄 단위로 아래에서 밀려 올라온다
            p = ease((base - delay) / 11)
            if p > 0:
                shift = int(layer.height * (1 - p))
                part = layer.crop((0, 0, layer.width, layer.height - shift))
                if part.height:
                    im.paste(part, (LEFT, y + shift), part)
        if self.stat and base > 0:
            self.draw_stat(im, base)
        return im

    def draw_stat(self, im, k):
        p = ease(k / 24)
        value = self.stat["value"]
        if p < 1 and not self.stat.get("still"):
            value = re.sub(r"\d+(\.\d+)?", lambda m: f"{float(m[0]) * p:.{len(m[1] or '.') - 1}f}", value)
        layer = line_image(value, self.stat_size, 900, self.ac, -0.05)
        grow = 1 + 0.12 * (1 - ease(k / 10))
        if grow > 1.002:
            layer = layer.resize((int(layer.width * grow), int(layer.height * grow)), Image.BILINEAR)
        im.paste(layer, (LEFT - 6, self.stat_y + int(self.stat_size * 1.26) - layer.height), layer)


def slab(im, color, p):
    """비스듬한 색 띠. p가 0~1이면 화면을 덮고 1~2면 걷힌다."""
    lean = 260
    lo, hi = ((p - 1) * (W + lean) if p > 1 else 0), min(p, 1) * (W + lean)
    if hi > lo:
        ImageDraw.Draw(im).polygon([(lo, 0), (hi, 0), (hi - lean, H), (lo - lean if p > 1 else -lean, H)], fill=color)


def frame(k):
    start = 0
    for scene in SCENES:
        if k < start + scene.n:
            break
        start += scene.n
    i = k - start
    im = scene.draw(i)
    left = scene.n - i
    if scene.index < len(SCENES) - 1 and left <= WIPE:
        slab(im, scene.ac, 1 - (left - 1) / WIPE)
    if scene.index and i < WIPE:
        slab(im, scene.ac, 1 + (i + 1) / WIPE)
    return im


def music(cuts, seconds, seed):
    """킥, 박수, 하이햇, 베이스와 장면 전환음을 합성한다. 전환은 모두 박자 위에 있다."""
    rng = np.random.default_rng(seed)
    n = int(seconds * RATE)
    out = np.zeros(n + RATE * 2)

    def add(at, sound, gain):
        i = int(at * RATE)
        if 0 <= i < n:
            out[i:i + len(sound)] += sound[:len(out) - i] * gain

    def env(length, decay):
        t = np.arange(int(length * RATE)) / RATE
        return t, np.exp(-t * decay)

    t, e = env(0.35, 11)
    kick = np.sin(2 * np.pi * (48 * t + 7.5 * (1 - np.exp(-t * 28)))) * e
    t, e = env(0.22, 24)
    clap = np.diff(rng.normal(size=len(t) + 1)) * e * (1 + 0.6 * np.sin(2 * np.pi * 85 * t))
    t, e = env(0.06, 70)
    hat = np.diff(rng.normal(size=len(t) + 2), 2) * e
    t = np.arange(int(0.45 * RATE)) / RATE
    noise = np.convolve(rng.normal(size=len(t)), np.ones(9) / 9, "same")
    whoosh = noise * (t / t[-1]) ** 2.5
    t, e = env(1.2, 4)
    hit = np.sin(2 * np.pi * (38 * t + 9 * (1 - np.exp(-t * 14)))) * e + 0.25 * rng.normal(size=len(t)) * np.exp(-t * 16)
    root = 41.2 * 2 ** (rng.integers(0, 6) / 12)
    walk = [[0, 0, 3, 0, 5, 0, 3, -2], [0, 0, 7, 5, 0, 3, 0, -2], [0, 3, 0, 5, 7, 5, 3, 0]][rng.integers(0, 3)]
    steps = int(seconds / (BEAT / 2))
    for q in range(steps):  # 8분음표
        at, beat = q * BEAT / 2, q // 2
        if q % 8 in (0, 3, 6) or (q % 2 == 0 and at > seconds * 0.5):
            add(at, kick, 0.95)
        if q % 4 == 2:
            add(at, clap, 0.2)
        add(at, hat, 0.11 if q % 2 else 0.06)
        t, e = env(0.24, 7)
        f = root * 2 * 2 ** (walk[q % 8] / 12)
        add(at, np.tanh(2.2 * np.sin(2 * np.pi * f * t)) * e * np.minimum(t * 200, 1), 0.3)
        if q % 2 and beat % 4 != 3:
            f *= 4
            add(at, sum(np.sin(2 * np.pi * f * m * t) / m for m in (1, 2, 3)) * np.exp(-t * 14), 0.07)
    add(0, hit, 0.8)
    for c in cuts:
        add(c - 0.45, whoosh, 0.5)
        add(c, hit, 0.6)
    out = np.tanh(out[:n] * 0.9)
    fade = int(0.35 * RATE)
    out[-fade:] *= np.linspace(1, 0, fade)
    return (out / np.abs(out).max() * 0.89 * 32767).astype("<i2")


def encode(k):
    return frame(k).tobytes()


def main():
    global SCENES
    folder = Path(sys.argv[1]).resolve()
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else folder / "reel.mp4"
    spec = load(folder)
    with tempfile.TemporaryDirectory() as tmp:
        SCENES = [Scene(spec, s, i, tmp) for i, s in enumerate(spec["scenes"])]
        total = sum(s.n for s in SCENES)
        starts = [sum(s.n for s in SCENES[:i]) for i in range(len(SCENES))]
        if out.suffix == ".jpg":
            sheet = Image.new("RGB", (480 * len(SCENES), 854))
            for i, s in enumerate(SCENES):
                sheet.paste(frame(starts[i] + int(s.n * 0.7)).resize((480, 854)), (480 * i, 0))
            sheet.save(out, quality=88)
            return print(f"장면 {len(SCENES)}개, {total / FPS:g}초: {out}")
        sound = Path(tmp) / "a.wav"
        with wave.open(str(sound), "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE)
            w.writeframes(music([s / FPS for s in starts[1:]], total / FPS, zlib.crc32(folder.name.encode())).tobytes())
        cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-i", str(sound),
               "-c:v", "libx264", "-preset", "medium", "-crf", "21", "-maxrate", "9M", "-bufsize", "18M", "-pix_fmt", "yuv420p", "-g", "60",
               "-vf", "scale=out_color_matrix=bt709:out_range=tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
               "-af", "loudnorm=I=-15:TP=-1.5", "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2", "-movflags", "+faststart", str(out)]
        with get_context("fork").Pool() as pool, subprocess.Popen(cmd, stdin=subprocess.PIPE) as ff:  # Pool을 먼저 만들어야 입력이 제대로 닫힌다
            for data in pool.imap(encode, range(total), chunksize=4):
                ff.stdin.write(data)
            ff.stdin.close()
            if ff.wait():
                sys.exit("영상을 만들지 못했습니다.")
    print(f"{total / FPS:g}초, {out.stat().st_size / 1e6:.1f}MB: {out}")


if __name__ == "__main__":
    main()
