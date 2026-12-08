"""Polite HTTP fetcher: honors robots.txt and Crawl-delay, rate-limits per
host, identifies itself, and backs off from any host that blocks access.
It never attempts to log in, solve CAPTCHAs, or get around paywalls."""
import logging
import re
import threading
import time
import urllib.robotparser
from urllib.parse import urlparse

import requests

log = logging.getLogger(__name__)

BLOCK_MARKERS = re.compile(r"captcha|are you a robot|verify you are human|access denied|cf-challenge|"
                           r"please log ?in to continue|sign in to view", re.I)


class Blocked(Exception):
    pass


class Control:
    """Pause/stop signals shared between GUI and worker."""
    def __init__(self):
        self.stop_event = threading.Event()
        self.run_event = threading.Event()
        self.run_event.set()

    def pause(self): self.run_event.clear()
    def resume(self): self.run_event.set()
    def stop(self):
        self.stop_event.set(); self.run_event.set()

    @property
    def paused(self): return not self.run_event.is_set()

    def checkpoint(self):
        """Block while paused; return True if a stop was requested."""
        self.run_event.wait()
        return self.stop_event.is_set()

    def sleep(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.checkpoint():
                return True
            time.sleep(min(0.2, max(0, end - time.monotonic())))
        return False


class PoliteFetcher:
    def __init__(self, settings: dict, control: Control | None = None):
        self.ua = settings.get("user_agent")
        self.min_delay = float(settings.get("min_delay_seconds", 3))
        self.timeout = int(settings.get("request_timeout", 30))
        self.control = control or Control()
        self.session = requests.Session()
        self.session.headers["User-Agent"] = self.ua
        self.robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self.last_hit: dict[str, float] = {}
        self.blocked_hosts: dict[str, str] = {}

    def _origin(self, url):
        u = urlparse(url)
        return f"{u.scheme}://{u.netloc}"

    def _robots(self, url):
        origin = self._origin(url)
        if origin not in self.robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                r = self.session.get(origin + "/robots.txt", timeout=self.timeout)
                if r.status_code in (401, 403):
                    rp.disallow_all = True
                elif r.status_code >= 400:
                    rp.allow_all = True
                else:
                    rp.parse(r.text.splitlines())
            except requests.RequestException as e:
                log.warning("robots.txt unreachable for %s (%s); treating site as off-limits", origin, e)
                rp.disallow_all = True
            self.robots[origin] = rp
        return self.robots[origin]

    def allowed(self, url) -> bool:
        return self._robots(url).can_fetch(self.ua, url)

    def _wait_turn(self, url, api=False):
        origin = self._origin(url)
        delay = self.min_delay
        if not api:
            try:
                cd = self._robots(url).crawl_delay(self.ua)
                if cd:
                    delay = max(delay, float(cd))
            except Exception:
                pass
        last = self.last_hit.get(origin, 0)
        wait = last + delay - time.monotonic()
        if wait > 0 and self.control.sleep(wait):
            raise InterruptedError
        self.last_hit[origin] = time.monotonic()

    def get(self, url, stream=False, api=False) -> requests.Response:
        """api=True is for official open-data APIs and published bulk downloads,
        which exist for programmatic use; robots.txt (a rule for web crawlers)
        isn't consulted for those, but rate limiting and block handling still apply."""
        origin = self._origin(url)
        if origin in self.blocked_hosts:
            raise Blocked(f"{origin} previously blocked access: {self.blocked_hosts[origin]}")
        if not api and not self.allowed(url):
            raise Blocked(f"robots.txt disallows {url}")
        if self.control.checkpoint():
            raise InterruptedError
        self._wait_turn(url, api)
        r = self.session.get(url, timeout=self.timeout, stream=stream)
        if r.status_code in (401, 402, 403, 407, 429, 451):
            self.blocked_hosts[origin] = f"HTTP {r.status_code}"
            raise Blocked(f"{url} returned HTTP {r.status_code}; leaving this site alone")
        r.raise_for_status()
        if not stream and "html" in r.headers.get("Content-Type", ""):
            head = r.text[:20000]
            if BLOCK_MARKERS.search(head) and len(re.findall(r"<a\s", head, re.I)) < 15:
                self.blocked_hosts[origin] = "login/CAPTCHA page"
                raise Blocked(f"{url} shows a login or CAPTCHA wall; not bypassing")
        return r

    def download(self, url, dest, progress=None, api=False):
        r = self.get(url, stream=True, api=api)
        total = int(r.headers.get("Content-Length") or 0)
        got = 0
        with open(dest, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                if self.control.checkpoint():
                    raise InterruptedError
                f.write(chunk)
                got += len(chunk)
                if progress:
                    progress(got, total)
        return dest
