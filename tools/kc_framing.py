"""Choose one stable crop per camera shot and reuse it across subtitle pieces."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from statistics import median
import subprocess
import sys
import tempfile

MODEL = Path(__file__).with_name("assets") / "yunet" / "face_detection_yunet_2023mar.onnx"
CUT = 0.14


@dataclass(frozen=True)
class Shot:
    start: float
    center: float = 0.5
    right: float | None = None


def compose(start, frames, visible_width):
    """Frames contain horizontal face centers and widths as fractions of frame width."""
    pairs, singles = [], []
    for faces in frames:
        if not faces:
            continue
        largest = max(w for _, w in faces)
        people = sorted((x, w) for x, w in faces if w >= largest * 0.46)
        if len(people) == 2:
            pairs.append(people)
        else:
            singles.append(max(people, key=lambda face: face[1]))
    if pairs and len(pairs) * 2 >= len(singles):
        left, right = (median(pair[i][0] for pair in pairs) for i in (0, 1))
        margin = median(sum(w for _, w in pair) for pair in pairs) * 0.85
        if right - left + margin > visible_width and right - left > visible_width / 2:
            # Leave some space in the direction of the other speaker.
            room = min(visible_width * 0.018, (right - left - visible_width / 2) / 2)
            return Shot(start, left + room, right - room)
        return Shot(start, (left + right) / 2)
    if not singles:
        return Shot(start)
    x = median(face[0] for face in singles)
    # A small speaker at the side of a wide shot often faces an object or
    # another guest. Retain the space opposite them without cutting their head.
    width = median(face[1] for face in singles)
    room = max(0.0, visible_width * 0.5 - 1.8 * width) if width < 0.07 else 0.035
    return Shot(start, x + max(-room, min(room, 0.5 - x)))


def samples(source, start, end, directory):
    # Score every frame before subsampling so a cut uses its actual timestamp.
    # Only the first frame, cuts and periodic observations reach the detector.
    graph = ("setpts=PTS-STARTPTS,scale=512:-2:flags=fast_bilinear,"
             f"select='isnan(prev_selected_t)+gte(t-prev_selected_t,1.5)+gt(scene,{CUT})',"
             "metadata=print:key=lavfi.scene_score:file=frames.txt")
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-threads", "1", "-filter_threads", "1",
                    "-ss", f"{start:.3f}", "-t", f"{end-start:.3f}", "-i", str(Path(source).resolve()),
                    "-an", "-vf", graph, "-fps_mode", "vfr", "-threads", "1", "-q:v", "3", "%06d.jpg"],
                   cwd=directory, check=True, timeout=max(90, int(end-start) * 2))
    lines = (directory / "frames.txt").read_text().splitlines()
    if not lines or len(lines) % 2:
        raise ValueError("Missing shot timestamps")
    for i in range(0, len(lines), 2):
        stamp = float(re.search(r"pts_time:(\S+)", lines[i])[1])
        score = float(lines[i+1].split("=")[1])
        yield stamp, score >= CUT, directory / f"{i//2+1:06d}.jpg"


def framing_mode():
    try:
        import cv2
    except ImportError:
        return "center"
    return "yunet" if MODEL.is_file() and hasattr(cv2, "FaceDetectorYN") else "center"


def analyse(source: Path, start: float, end: float, *, aspect=1080/768, retained_height=0.68,
            face_times: list[float] | None = None) -> tuple[Shot, ...]:
    if framing_mode() == "center":
        print("Warning: OpenCV or YuNet unavailable, using a full-bleed center crop", file=sys.stderr)
        return (Shot(0),)
    import cv2
    cv2.setNumThreads(1)
    detector = cv2.FaceDetectorYN.create(str(MODEL), "", (512, 288), 0.78, 0.3, 50)
    shots, frames = [], []
    shot_start = 0.0
    with tempfile.TemporaryDirectory(prefix="kc-framing-") as tmp:
        for stamp, cut, path in samples(source, start, end, Path(tmp)):
            if cut and frames:
                shots.append(compose(shot_start, frames, visible))
                shot_start, frames = stamp, []
            image = cv2.imread(str(path))
            if image is None:
                raise ValueError("Missing shot sample")
            h, w = image.shape[:2]
            visible = min(1.0, aspect * (retained_height if w/h >= 1.6 else 0.75) * h / w)
            detector.setInputSize((w, h))
            faces = detector.detect(image)[1]
            frames.append([] if faces is None else [
                (float((x + width/2) / w), float(width / w)) for x, y, width, height, *_ in faces
                if height >= h * 0.075 and y + height/2 < h * 0.78
            ])
            if face_times is not None and frames[-1] and not cut:
                face_times.append(stamp)
    shots.append(compose(shot_start, frames, visible))
    # Ignore tiny changes across flashes, graphics updates and near-identical cuts.
    stable = []
    for shot in shots:
        if stable:
            prev = stable[-1]
            if (abs(shot.center - prev.center) < 0.035 and
                    ((shot.right is None and prev.right is None) or
                     (shot.right is not None and prev.right is not None and abs(shot.right - prev.right) < 0.035))):
                continue
        stable.append(shot)
    return tuple(stable)


def framing_filter(shots, width, height, *, offset=0.0, duration=None, prefix="kc"):
    """FFmpeg chain after removing source graphics. Times are relative to clip start."""
    active = [Shot(0)]
    for shot in shots:
        if shot.start <= offset:
            active = [shot]
        elif duration is None or shot.start < offset + duration:
            active.append(shot)
    # Scale uniformly using display aspect, including non-square input pixels.
    scale = (f"scale=w='max({width},2*ceil({height}*dar/2))':"
             f"h='max({height},2*ceil({width}/dar/2))',setsar=1")
    split = any(shot.right is not None for shot in active)
    panel = width // 2 if split else width

    def crop(side):
        # FFmpeg serializes scene timestamps to microseconds. Include the
        # boundary frame even when its timestamp was rounded slightly upward.
        terms = []
        for i, shot in enumerate(active):
            if shot.right is None:
                x = f"clip(iw*{shot.center:.6f}-{width//2},0,iw-{width})+{side*panel}"
            else:
                center = shot.right if side else shot.center
                x = f"clip(iw*{center:.6f}-{panel//2},0,iw-{panel})"
            # Flat terms avoid FFmpeg's expression recursion limit on long shows.
            term = f"({x})"
            if i:
                term += f"*gte(t,{shot.start-offset-0.000001:.6f})"
            if i+1 < len(active):
                term += f"*lt(t,{active[i+1].start-offset-0.000001:.6f})"
            terms.append(term)
        return f"crop={panel}:{height}:x='2*floor(({'+'.join(terms)})/2)':y=(ih-oh)/2"

    if not split:
        return f"{scale},{crop(0)}"
    return (f"{scale},split=2[{prefix}left][{prefix}right];[{prefix}left]{crop(0)}[{prefix}a];"
            f"[{prefix}right]{crop(1)}[{prefix}b];[{prefix}a][{prefix}b]hstack=inputs=2")
