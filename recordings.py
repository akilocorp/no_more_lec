"""Download HKUST course recordings with the user's signed-in Chrome session."""
import asyncio
from dataclasses import dataclass
from functools import lru_cache
from http.cookiejar import Cookie
from pathlib import Path
from queue import SimpleQueue
import re
import shutil
import subprocess
import tempfile
from threading import Event, Thread
from urllib.parse import parse_qs, urlencode, urlsplit

from playwright.async_api import Error as BrowserError, async_playwright

RVC = "rvcmedia.ust.hk"
OUTPUT = Path.home() / "Downloads" / "RVC Transcripts"


def player_url(url):
    parts = urlsplit(url)
    if parts.scheme == "https" and parts.netloc.lower() == RVC:
        path = parse_qs(parts.query).get("path", [""])[0]
        if path:
            return f"https://{RVC}/media/?" + urlencode({"path": path})
    return None


def recording_links(text):
    links = list(dict.fromkeys(line.strip() for line in text.splitlines() if line.strip()))
    if not links:
        raise ValueError("Paste a recording link to start.")
    for number, link in enumerate(links, 1):
        try:
            parts = urlsplit(link)
            canvas = (parts.scheme == "https" and parts.netloc.lower() == "canvas.ust.hk"
                      and re.fullmatch(r"/courses/\d+/pages/[^/]+/?", parts.path))
            if canvas or player_url(link):
                continue
        except ValueError:
            pass
        raise ValueError(f"Link {number} needs an HKUST Canvas recording page or RVC player URL.")
    return links


def recording_name(link):
    parts = urlsplit(link)
    source = parse_qs(parts.query).get("path", [""])[0] if parts.hostname == RVC else parts.path
    return re.sub(r"[^\w.-]+", "-", Path(source).name).strip(".-")[:100] or "Recording"


async def find_player(page, timeout=20):
    """Find delayed Canvas embeds, including players inside nested frames."""
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        for frame in page.frames:
            urls = [frame.url]
            try:
                urls.extend(await frame.evaluate("""() => Array.from(
                    document.querySelectorAll('iframe[src], a[href]'), el => el.src || el.href
                ).filter(url => url && url.includes('rvcmedia.ust.hk'))"""))
            except BrowserError:
                if page.is_closed():
                    raise
            for url in urls:
                if src := player_url(url):
                    return src
        if asyncio.get_running_loop().time() >= deadline:
            raise ValueError("The RVC player was not visible. Check course access and use the recording page link.")
        await asyncio.sleep(0.5)


def timestamp(seconds):
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


@lru_cache(maxsize=1)
def speech_model():
    from faster_whisper import WhisperModel
    from huggingface_hub.errors import LocalEntryNotFoundError
    try:
        return WhisperModel("base", device="cpu", compute_type="int8", local_files_only=True)
    except LocalEntryNotFoundError:
        return WhisperModel("base", device="cpu", compute_type="int8")


def convert_and_transcribe(video, notify):
    import numpy as np
    audio = video.with_suffix(".opus")
    transcript = video.with_suffix(".txt")
    with tempfile.TemporaryDirectory(dir=video.parent) as folder:
        draft = Path(folder)
        # Decode once to make both the downloadable audio and Whisper's mono input.
        pcm = draft / "speech.f32"
        notify("Extracting audio")
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(video),
                        "-vn", "-ac", "1", "-c:a", "libopus", "-b:a", "32k", str(draft / audio.name),
                        "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", str(pcm)],
                       capture_output=True, check=True)
        (draft / audio.name).replace(audio)
        if not pcm.stat().st_size:
            raise ValueError("The recording has no audio samples.")
        notify("Transcribing speech")
        samples = np.memmap(pcm, dtype="<f4", mode="r")
        segments, _ = speech_model().transcribe(samples, vad_filter=True)
        with (draft / transcript.name).open("w", encoding="utf-8") as out:
            for segment in segments:
                if line := segment.text.strip():
                    out.write(f"[{timestamp(segment.start)} – {timestamp(segment.end)}] {line}\n")
            if not out.tell():
                out.write("No speech detected.\n")
        (draft / transcript.name).replace(transcript)
    return audio, transcript


def download_video(manifest, referer, cookies, directory, name):
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import DownloadError

    class QuietLog:
        def debug(self, message): pass
        def warning(self, message): pass
        def error(self, message): pass

    with tempfile.TemporaryDirectory(dir=directory) as work:
        options = {"outtmpl": str(Path(work) / "recording.%(ext)s"), "noplaylist": True,
                   "http_headers": {"Referer": referer}, "concurrent_fragment_downloads": 4,
                   "logger": QuietLog(), "quiet": True, "noprogress": True}
        try:
            with YoutubeDL(options) as downloader:
                # Only cookies applicable to the media URL are supplied by Chrome.
                for row in cookies:
                    domain = row["domain"]
                    expires = int(row["expires"]) if row["expires"] > 0 else None
                    downloader.cookiejar.set_cookie(Cookie(
                        0, row["name"], row["value"], None, False, domain, domain.startswith("."),
                        domain.startswith("."), row["path"], True, row["secure"], expires, expires is None,
                        None, None, {}, False))
                info = downloader.extract_info(manifest, download=True)
                downloaded = Path(downloader.prepare_filename(info))
        except DownloadError:
            raise ValueError("The media download failed. Check that the recording plays in Chrome and retry.") from None
        if not downloaded.is_file() or downloaded.stat().st_size == 0:
            raise ValueError("The download finished without a video file.")
        video = directory / (name + downloaded.suffix)
        downloaded.replace(video)
    return video


@dataclass(frozen=True)
class Result:
    name: str
    directory: Path
    video: Path | None = None
    error: str = ""


class Batch:
    """Own the browser and login signal for one Streamlit session."""
    def __init__(self, links):
        self.links = links
        self.events = SimpleQueue()
        self.confirm = Event()
        self.cancel_login = Event()

    def start(self):
        Thread(target=self._run, daemon=True).start()

    def _run(self):
        try:
            asyncio.run(self.process())
        except BrowserError:
            self.events.put(("error", "Chrome closed or could not open. Check that Google Chrome is installed, then retry."))
        except Exception as exc:
            self.events.put(("error", str(exc)))
        finally:
            self.events.put(("done", None))

    async def process(self):
        if not shutil.which("ffmpeg"):
            raise ValueError("FFmpeg is required. On a Mac, run brew install ffmpeg and reopen the app.")
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(channel="chrome", headless=False)
            try:
                context = await browser.new_context()
                page = await context.new_page()
                await page.goto(self.links[0], wait_until="domcontentloaded")
                self.events.put(("login", None))
                deadline = asyncio.get_running_loop().time() + 900
                while not self.confirm.is_set():
                    if self.cancel_login.is_set():
                        return
                    if page.is_closed() or asyncio.get_running_loop().time() >= deadline:
                        raise ValueError("The sign-in window closed or expired. Start another session to retry.")
                    await asyncio.sleep(0.25)
                OUTPUT.mkdir(exist_ok=True, parents=True)
                for index, link in enumerate(self.links, 1):
                    name = recording_name(link)
                    folder = Path(tempfile.mkdtemp(prefix=name + "-", dir=OUTPUT))
                    def notify(text):
                        self.events.put(("status", f"{index} of {len(self.links)} · {name} · {text}"))
                    video = None
                    try:
                        notify("Finding recording")
                        if not (src := player_url(link)):
                            await page.goto(link, wait_until="domcontentloaded")
                            src = await find_player(page)
                        notify("Opening player · press Play in Chrome if prompted")
                        def playlist(response):
                            parts = urlsplit(response.url)
                            return (response.ok and parts.scheme == "https" and
                                    (".m3u8" in parts.path.lower() or
                                     "mpegurl" in response.headers.get("content-type", "").lower()))
                        async with page.expect_response(playlist, timeout=90000) as found:
                            await page.goto(src, wait_until="domcontentloaded")
                        stream = (await found.value).url
                        cookies = await context.cookies([stream])
                        notify("Downloading video")
                        video = await asyncio.to_thread(download_video, stream, src, cookies, folder, name)
                        await asyncio.to_thread(convert_and_transcribe, video, notify)
                        result = Result(name, folder, video)
                    except BrowserError:
                        result = Result(name, folder, video, "Could not load or play the recording within the time limit.")
                    except subprocess.CalledProcessError:
                        result = Result(name, folder, video, "FFmpeg could not read the recording's audio track.")
                    except Exception as exc:
                        result = Result(name, folder, video, str(exc))
                    if not any(folder.iterdir()):
                        folder.rmdir()
                    self.events.put(("result", result))
            finally:
                await browser.close()
