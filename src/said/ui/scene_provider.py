"""Download a single authorized gameplay preview via optional local yt-dlp."""
import json
import os
from pathlib import Path
import re
import select
import shutil
import subprocess
import tempfile
import threading
import time
from urllib.parse import parse_qs, urlsplit

LIMIT = 96 * 1024**2
_GATE = threading.BoundedSemaphore(2)
_BASE = ["--ignore-config","--no-plugin-dirs","--no-remote-components","--no-js-runtimes","--no-cache-dir","--socket-timeout","12","--retries","1","--no-progress"]
def _formats(merge):
    # 480p is the short side, including portrait gameplay.
    for side in ("height", "width"):
        if merge:
            yield f"bv[{side}<=480][ext=mp4][vcodec^=avc]+ba[ext~='^(m4a|mp4)$']"
        for ext in ("mp4", "webm"):
            yield f"b[{side}<=480][ext={ext}]"


def canonical(value):
    if not isinstance(value, str) or len(value) > 1024:
        raise ValueError
    url = urlsplit(value)
    if url.scheme != "https" or url.netloc != url.hostname:
        raise ValueError
    host = url.hostname
    if host in ("youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"):
        if host == "youtu.be":
            key = url.path[1:]
        elif url.path == "/watch":
            key, = parse_qs(url.query)["v"]
        elif url.path.startswith(("/shorts/", "/embed/")):
            key = url.path.split("/", 2)[2]
        else:
            raise ValueError
        if re.fullmatch(r"[a-zA-Z0-9_-]{11}", key):
            return "https://www.youtube.com/watch?v=" + key
    if host in ("www.dailymotion.com", "dailymotion.com", "dai.ly"):
        match = re.fullmatch(r"/([a-zA-Z0-9]{4,16})" if host == "dai.ly"
                             else r"/video/([a-zA-Z0-9]{4,16})(?:_[^/]*)?", url.path)
        if match:
            return "https://www.dailymotion.com/video/" + match[1]
    raise ValueError


def _run(args, path, handler, timeout, output):
    binary = shutil.which("yt-dlp")
    if not binary:
        raise FileNotFoundError
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with subprocess.Popen([binary, *_BASE, *args], cwd=path, stdin=subprocess.DEVNULL,
                          stdout=output, stderr=subprocess.DEVNULL, creationflags=flags) as proc:
        deadline = time.monotonic() + timeout
        try:
            while proc.poll() is None:
                if handler.server.retiring.is_set() or select.select([handler.connection], [], [], .15)[0]:
                    raise InterruptedError
                if time.monotonic() >= deadline:
                    raise TimeoutError
                sizes = []
                for file in path.iterdir():
                    try:
                        sizes.append(file.stat().st_size)
                    except FileNotFoundError:
                        continue  # Fragment renamed during the measurement.
                if sum(sizes) > (LIMIT * 2 if output == subprocess.DEVNULL else 1024**2):
                    raise ValueError
            if proc.returncode:
                raise RuntimeError
        finally:
            if proc.poll() is None:
                if os.name == "nt":
                    subprocess.run([str(Path(os.environ["SystemRoot"]) / "System32/taskkill.exe"),
                                    "/PID", str(proc.pid), "/T", "/F"], capture_output=True,
                                   creationflags=flags, timeout=5)
                else:
                    proc.kill()


def search(query, path, handler):
    if not isinstance(query, str) or not query.strip() or len(query) > 240 or not query.isprintable():
        raise ValueError
    with (path / "hits").open("w+b") as output:
        _run(["--flat-playlist", "--dump-json", "ytsearch8:" + query], path, handler, 35, output)
        output.seek(0)
        hits = []
        for line in output:
            item = json.loads(line)
            if not isinstance(item, dict) or not re.fullmatch(r"[\w-]{11}", str(item.get("id","")), re.ASCII):
                continue
            duration = item.get("duration")
            hits.append({"title": str(item.get("title",""))[:180],
                         "url": canonical("https://youtu.be/" + item["id"]),
                         "duration": int(duration) if isinstance(duration, (int, float)) else None})
        return hits[:8]


def download(value, path, handler):
    url = canonical(value)
    ffmpeg = shutil.which("ffmpeg")
    quality = "/".join(_formats(bool(ffmpeg)))
    args = ["--no-playlist", "--max-filesize", str(LIMIT), "--abort-on-unavailable-fragments",
            "--match-filters", "!is_live & duration<=600", "--fragment-retries", "2",
            "-f", quality, "-S", "res:480", "-o", "preview.%(ext)s"]
    if ffmpeg:
        args += ["--ffmpeg-location", ffmpeg, "--merge-output-format", "mp4"]
    _run([*args, "--", url], path, handler, 900, subprocess.DEVNULL)
    for ext in ("mp4", "webm"):
        file = path / ("preview." + ext)
        if file.is_file() and 0 < file.stat().st_size <= LIMIT:
            with file.open("rb") as stream:
                handler.headers_for(200, "video/" + ext, file.stat().st_size)
                shutil.copyfileobj(stream, handler.wfile, 128 * 1024)
            return
    raise ValueError


def handle(handler, data, base, allowed):
    action = data.get("action")
    if action not in ("search", "download") or (action == "download" and not allowed):
        return handler.json({"error":"scene_permission_required"}, 409)
    if not _GATE.acquire(False):
        return handler.json({"error":"scene_busy"}, 429)
    try:
        with tempfile.TemporaryDirectory(dir=base, prefix=".preview-") as directory:
            path = Path(directory)
            if action == "search":
                handler.json({"hits":search(data.get("query"), path, handler)})
            else:
                download(data.get("url"), path, handler)
    except FileNotFoundError:
        handler.json({"error":"scene_downloader_missing"}, 503)
    except (InterruptedError, ConnectionError):
        return
    except (OSError, RuntimeError, KeyError, ValueError, TypeError):
        handler.json({"error":"scene_media_unavailable"}, 422)
    finally:
        _GATE.release()
