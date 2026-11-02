#!/usr/bin/env python3
"""Build browser-only section videos for a platform-qa report.

Frames come from screenshots (or GIF recordings) of the browser tab itself, so
nothing else on the tester's screen can ever appear in a video.

Two ways to tell it which screenshots belong to which section:

  1. Manifest (preferred) - list each section's screenshot files explicitly:
       python make_videos.py build --out <qa-folder> --manifest manifest.json
     manifest.json:
       {"sections": [
          {"id": "dashboard", "shots": ["C:/.../shot1.jpg", "C:/.../shot2.jpg"]},
          {"id": "agent-support-bot", "gif": "C:/.../support-bot.gif"}
       ]}

  2. Time markers - mark the start of each section while testing, then let the
     script group every screenshot in a folder by file time:
       python make_videos.py mark  --out <qa-folder> dashboard
       python make_videos.py build --out <qa-folder> --shots-dir <screenshot folder>

Videos play like a screen recording by default (--style motion, 25 fps): a
cursor glides to each click, the clicked button is outlined, a ripple marks the
click, the view pushes in slightly and screens cross-fade. For that, give each
shot its action in the manifest (coordinates in the screenshot's own pixels):
       {"path": "C:/.../shot3.jpg", "click": [729, 101],
        "box": [686, 87, 772, 116], "caption": "Add channels"}
Shots without "click" are shown with the cursor resting. --style slides holds
each screenshot still for --seconds instead.

Output (report.html sits in <qa-folder> and links these):
  <qa-folder>/videos/NN-<id>.mp4          web-ready: faststart, keyframe every 1 s
  <qa-folder>/videos/posters/NN-<id>.jpg  poster for click-to-play

After the report is written, make a single-file copy to hand to people:
       python make_videos.py embed --out <qa-folder>
  -> <qa-folder>/report-standalone.html with every video and poster inlined, so
     it opens correctly on its own (email, chat attachment, file preview) without
     the videos/ folder next to it.

Needs ffmpeg: on PATH, in C:/Tools/ffmpeg, or via `pip install imageio-ffmpeg`.
"""
import argparse
import base64
import datetime as dt
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

FRAME_W, FRAME_H = 800, 836          # matches the report's aspect-ratio box
FPS = 12
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp")


def find_ffmpeg():
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    for pattern in ("C:/Tools/ffmpeg/**/ffmpeg.exe", "C:/ffmpeg/**/ffmpeg.exe",
                    os.path.expandvars("%LOCALAPPDATA%/Microsoft/WinGet/Packages/**/ffmpeg.exe"),
                    "/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"):
        hits = glob.glob(pattern, recursive=True)
        if hits:
            return hits[0]
    try:
        import imageio_ffmpeg  # pip install imageio-ffmpeg (bundles an ffmpeg binary)
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        sys.exit("ffmpeg not found. Install it (winget install Gyan.FFmpeg / brew install ffmpeg / "
                 "apt install ffmpeg) or run: pip install imageio-ffmpeg")


def slug(text):
    return re.sub(r"[^\w\-]+", "-", text).strip("-").lower() or "section"


def run(cmd):
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if res.returncode != 0:
        raise RuntimeError(res.stderr.strip().splitlines()[-1] if res.stderr.strip() else "ffmpeg failed")


SCALE = (f"scale={FRAME_W}:{FRAME_H}:force_original_aspect_ratio=decrease,"
         f"pad={FRAME_W}:{FRAME_H}:(ow-iw)/2:(oh-ih)/2:color=white,format=yuv420p")
ENCODE = ["-r", str(FPS), "-c:v", "libx264", "-preset", "medium", "-crf", "23",
          "-g", str(FPS), "-keyint_min", str(FPS), "-movflags", "+faststart", "-an"]


def video_from_images(ff, shots, out, seconds):
    """Normalise every screenshot to the same JPEG frame size first: the concat
    demuxer can't mix jpg/png or different sizes."""
    with tempfile.TemporaryDirectory() as tmp:
        frames = []
        for i, shot in enumerate(shots):
            frame = os.path.join(tmp, f"f{i:04d}.jpg")
            try:
                run([ff, "-hide_banner", "-loglevel", "error", "-y", "-i", shot, "-vf", SCALE, "-q:v", "2", frame])
                frames.append(frame)
            except RuntimeError as err:
                print(f"  skipped unreadable frame {os.path.basename(shot)}: {err}")
        if not frames:
            return 0
        listfile = os.path.join(tmp, "list.txt")
        with open(listfile, "w", encoding="utf-8") as fh:
            for frame in frames:
                fh.write(f"file '{frame.replace(os.sep, '/')}'\nduration {seconds}\n")
            fh.write(f"file '{frames[-1].replace(os.sep, '/')}'\n")
        run([ff, "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", listfile,
             "-vf", "format=yuv420p", "-tune", "stillimage", *ENCODE, out])
        return len(frames)


# ---- motion style: screenshots played like a screen recording ---------------
#
# A shot in the manifest is either a path, or an object:
#   {"path": "...jpg", "click": [x, y], "box": [x0, y0, x1, y1], "caption": "Open Channels"}
# click/box are in the screenshot's own pixels (the coordinate frame the
# screenshot tool reported). The click is the action taken ON that screen, which
# leads to the next shot: the cursor glides there, the box highlights the button,
# a ripple shows the click, then the video cross-fades to the next screen.

MOTION_FPS = 25
HOLD_S, MOVE_S, CLICK_S, FADE_S = 1.1, 0.7, 0.45, 0.35
ZOOM_MAX = 1.06
ACCENT = (37, 99, 235)


def _font(size):
    from PIL import ImageFont
    for name in ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf", "Helvetica.ttc"):
        for base in ("", "C:/Windows/Fonts/", "/usr/share/fonts/truetype/dejavu/", "/System/Library/Fonts/"):
            try:
                return ImageFont.truetype(base + name, size)
            except OSError:
                continue
    return ImageFont.load_default()


def _ease(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def _load_shot(item, size):
    """Fit one screenshot into the section frame; scale its click/box with it."""
    from PIL import Image
    item = {"path": item} if isinstance(item, str) else dict(item)
    img = Image.open(item["path"]).convert("RGB")
    fw, fh = size
    scale = min(fw / img.width, fh / img.height)
    w, h = round(img.width * scale), round(img.height * scale)
    canvas = Image.new("RGB", size, "white")
    ox, oy = (fw - w) // 2, (fh - h) // 2
    canvas.paste(img.resize((w, h), Image.LANCZOS), (ox, oy))
    fit = lambda x, y: (ox + x * scale, oy + y * scale)
    click = fit(*item["click"]) if item.get("click") else None
    box = (*fit(*item["box"][:2]), *fit(*item["box"][2:])) if item.get("box") else None
    if box and not click:
        click = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
    return canvas, click, box, item.get("caption")


def _zoomed(img, focus, amount):
    """Crop toward the focus point and scale back up: a slow push-in."""
    if amount <= 1.0001:
        return img
    from PIL import Image
    w, h = img.size
    cw, ch = w / amount, h / amount
    fx, fy = focus or (w / 2, h / 2)
    x0 = min(max(fx - cw / 2, 0), w - cw)
    y0 = min(max(fy - ch / 2, 0), h - ch)
    return img.resize((w, h), Image.BICUBIC, box=(x0, y0, x0 + cw, y0 + ch))


def _map(pt, img_size, focus, amount):
    """Where a point lands after _zoomed()."""
    if amount <= 1.0001 or pt is None:
        return pt
    w, h = img_size
    cw, ch = w / amount, h / amount
    fx, fy = focus or (w / 2, h / 2)
    x0 = min(max(fx - cw / 2, 0), w - cw)
    y0 = min(max(fy - ch / 2, 0), h - ch)
    return ((pt[0] - x0) * amount, (pt[1] - y0) * amount)


def _overlay(frame, cursor, box, ripple, caption, font):
    from PIL import Image, ImageDraw
    layer = Image.new("RGBA", frame.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    if box:
        d.rounded_rectangle(box, radius=8, outline=ACCENT + (235,), width=3, fill=ACCENT + (28,))
    if ripple is not None and cursor:
        r = 8 + 26 * ripple
        d.ellipse((cursor[0] - r, cursor[1] - r, cursor[0] + r, cursor[1] + r),
                  outline=ACCENT + (int(220 * (1 - ripple)),), width=4)
    if cursor:
        x, y = cursor
        arrow = [(x, y), (x, y + 22), (x + 6, y + 16), (x + 10, y + 26), (x + 14, y + 24), (x + 10, y + 15), (x + 17, y + 15)]
        d.polygon([(px + 1.5, py + 1.5) for px, py in arrow], fill=(0, 0, 0, 70))
        d.polygon(arrow, fill=(255, 255, 255, 255), outline=(20, 20, 20, 255))
    if caption:
        pad = 10
        tw = d.textlength(caption, font=font)
        th = font.size + 6
        x0 = (frame.width - tw) / 2 - pad
        y0 = frame.height - th - 2 * pad - 8
        d.rounded_rectangle((x0, y0, x0 + tw + 2 * pad, y0 + th + pad), radius=10, fill=(17, 24, 39, 205))
        d.text((x0 + pad, y0 + pad / 2), caption, font=font, fill=(255, 255, 255, 255))
    return Image.alpha_composite(frame.convert("RGBA"), layer).convert("RGB")


def video_motion(ff, shots, out):
    """Render a section as a screen-recording-style video at 25 fps."""
    from PIL import Image
    paths = [s if isinstance(s, str) else s["path"] for s in shots]
    sizes = [Image.open(p).size for p in paths]
    fw = max(w for w, _ in sizes)
    fh = max(h for _, h in sizes)
    fw, fh = fw + fw % 2, fh + fh % 2
    loaded = [_load_shot(s, (fw, fh)) for s in shots]
    font = _font(max(14, fw // 52))
    proc = subprocess.Popen([ff, "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                             "-s", f"{fw}x{fh}", "-r", str(MOTION_FPS), "-i", "-", "-vf", "format=yuv420p",
                             "-r", str(MOTION_FPS), "-c:v", "libx264", "-preset", "medium", "-crf", "20",
                             "-g", str(MOTION_FPS), "-keyint_min", str(MOTION_FPS), "-movflags", "+faststart",
                             "-an", out], stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    n = lambda s: max(1, round(s * MOTION_FPS))
    cursor = (fw * 0.5, fh * 0.55)
    prev_last = None

    def emit(img):
        proc.stdin.write(img.tobytes())

    for i, (img, click, box, caption) in enumerate(loaded):
        has_action = click is not None
        steps = n(HOLD_S) + (n(MOVE_S) + n(CLICK_S) if has_action else 0)
        start = cursor
        for k in range(steps):
            zoom = 1 + (ZOOM_MAX - 1) * _ease(k / max(1, steps - 1)) if has_action else 1 + 0.02 * k / steps
            base = _zoomed(img, click, zoom)
            m_box = None
            if box:
                a, b = _map(box[:2], img.size, click, zoom), _map(box[2:], img.size, click, zoom)
                m_box = (*a, *b)
            ripple = None
            if has_action:
                target = _map(click, img.size, click, zoom)
                t_move = (k - n(HOLD_S) * 0.6) / n(MOVE_S)
                cur = (start[0] + (target[0] - start[0]) * _ease(t_move),
                       start[1] + (target[1] - start[1]) * _ease(t_move))
                t_click = (k - n(HOLD_S) * 0.6 - n(MOVE_S)) / n(CLICK_S)
                if t_click >= 0:
                    ripple = min(1.0, t_click)
                show_box = m_box if t_move > 0.5 else None
            else:
                cur, show_box = _map(start, img.size, None, zoom), m_box
            frame = _overlay(base, cur, show_box, ripple, caption, font)
            if prev_last is not None and k < n(FADE_S):
                frame = Image.blend(prev_last, frame, (k + 1) / n(FADE_S))
            emit(frame)
            last_frame = frame
        if has_action:
            cursor = click
        prev_last = last_frame
    for _ in range(n(0.8)):
        emit(prev_last)
    proc.stdin.close()
    err = proc.stderr.read().decode(errors="replace")
    if proc.wait() != 0:
        raise RuntimeError(err.strip().splitlines()[-1] if err.strip() else "ffmpeg failed")
    return len(loaded)


def video_from_gif(ff, gif, out):
    run([ff, "-hide_banner", "-loglevel", "error", "-y", "-i", gif, "-vf", SCALE, *ENCODE, out])
    return 1


def poster(ff, video, out):
    run([ff, "-hide_banner", "-loglevel", "error", "-y", "-ss", "1", "-i", video,
         "-frames:v", "1", "-q:v", "4", out])


def sections_from_markers(qa_dir, shots_dir):
    csv_path = os.path.join(qa_dir, "sections.csv")
    if not os.path.exists(csv_path):
        sys.exit(f"No {csv_path}: run `make_videos.py mark` at the start of each section, or use --manifest.")
    marks = []
    with open(csv_path, encoding="utf-8-sig") as fh:   # -sig: tolerate a BOM (Windows PowerShell adds one)
        for line in fh:
            if line.strip():
                ts, name = line.strip().split(",", 1)
                marks.append((dt.datetime.fromisoformat(ts).timestamp(), name))
    marks.sort()
    shots = sorted((os.path.getmtime(p), p) for p in glob.glob(os.path.join(shots_dir, "*"))
                   if p.lower().endswith(IMAGE_EXT))
    sections = []
    for i, (start, name) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < len(marks) else float("inf")
        sections.append({"id": name, "shots": [p for t, p in shots if start <= t < end]})
    return sections


def build(args):
    ff = find_ffmpeg()
    qa_dir = os.path.abspath(args.out)
    vid_dir = os.path.join(qa_dir, "videos")
    poster_dir = os.path.join(vid_dir, "posters")
    os.makedirs(poster_dir, exist_ok=True)
    if args.manifest:
        with open(args.manifest, encoding="utf-8-sig") as fh:
            sections = json.load(fh)["sections"]
    elif args.shots_dir:
        sections = sections_from_markers(qa_dir, args.shots_dir)
    else:
        sys.exit("Give --manifest or --shots-dir.")

    results = []
    for n, sec in enumerate(sections, start=1):
        name = f"{n:02d}-{slug(sec['id'])}"
        out = os.path.join(vid_dir, name + ".mp4")
        try:
            if sec.get("gif"):
                used = video_from_gif(ff, sec["gif"], out)
            else:
                shots = [s for s in sec.get("shots", []) if os.path.exists(s if isinstance(s, str) else s["path"])]
                if not shots:
                    used = 0
                elif args.style == "motion":
                    used = video_motion(ff, shots, out)
                else:
                    used = video_from_images(ff, [s if isinstance(s, str) else s["path"] for s in shots], out, args.seconds)
            if not used:
                print(f"SKIP {name}: no frames")
                continue
            poster(ff, out, os.path.join(poster_dir, name + ".jpg"))
            print(f"BUILT videos/{name}.mp4 from {used} frame(s)")
            results.append({"section": sec["id"], "video": f"videos/{name}.mp4", "poster": f"videos/posters/{name}.jpg"})
        except RuntimeError as err:
            print(f"FAILED {name}: {err}")
    with open(os.path.join(qa_dir, "videos.json"), "w", encoding="utf-8") as fh:
        json.dump(results, fh, indent=2)
    print(f"{len(results)} video(s); index written to videos.json")


MEDIA_TYPES = {".mp4": "video/mp4", ".gif": "image/gif", ".jpg": "image/jpeg",
               ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}


def embed(args):
    """Inline every local video/poster/image the report references, so the
    report works as one file (no videos/ folder needed next to it)."""
    qa_dir = os.path.abspath(args.out)
    src = os.path.join(qa_dir, args.report)
    with open(src, encoding="utf-8") as fh:
        html = fh.read()
    count = 0

    def inline(m):
        nonlocal count
        attr, path = m.group(1), m.group(2)
        full = os.path.join(qa_dir, path.replace("/", os.sep))
        mime = MEDIA_TYPES.get(os.path.splitext(path)[1].lower())
        if not mime or not os.path.isfile(full):
            return m.group(0)  # leaves template examples in comments alone
        with open(full, "rb") as fh:
            count += 1
            return f'{attr}="data:{mime};base64,{base64.b64encode(fh.read()).decode()}"'

    html = re.sub(r'\b(src|poster)="(?!data:|https?:|//)([^"]+)"', inline, html)
    out = os.path.join(qa_dir, args.name)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(html)
    print(f"WROTE {args.name}: {count} file(s) inlined, {os.path.getsize(out) / 1e6:.1f} MB")


def mark(args):
    qa_dir = os.path.abspath(args.out)
    os.makedirs(qa_dir, exist_ok=True)
    with open(os.path.join(qa_dir, "sections.csv"), "a", encoding="utf-8") as fh:
        fh.write(f"{dt.datetime.now().isoformat(timespec='seconds')},{slug(args.name)}\n")
    print(f"SECTION -> {slug(args.name)}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="build the section videos")
    b.add_argument("--out", required=True, help="QA output folder (report.html goes here)")
    b.add_argument("--manifest", help="JSON listing each section's screenshots or GIF")
    b.add_argument("--shots-dir", help="folder of screenshots, grouped by sections.csv time markers")
    b.add_argument("--seconds", type=float, default=3.0, help="slides style: seconds each screenshot is shown")
    b.add_argument("--style", choices=["motion", "slides"], default="motion",
                   help="motion (default): cursor, click highlight, zoom and cross-fades at 25 fps; "
                        "slides: each screenshot held still")
    b.set_defaults(func=build)
    e = sub.add_parser("embed", help="write a single-file copy of the report with videos inlined")
    e.add_argument("--out", required=True, help="QA output folder holding report.html and videos/")
    e.add_argument("--report", default="report.html")
    e.add_argument("--name", default="report-standalone.html")
    e.set_defaults(func=embed)
    m = sub.add_parser("mark", help="mark the start of a section now")
    m.add_argument("--out", required=True)
    m.add_argument("name")
    m.set_defaults(func=mark)
    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
