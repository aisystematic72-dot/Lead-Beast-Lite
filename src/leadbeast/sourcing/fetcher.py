"""Fetcher: robots.txt, per-host pacing and caps, SSRF guard on every hop, and a page cache."""

from __future__ import annotations

import asyncio
import time
import urllib.robotparser
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from leadbeast.sourcing import safety
from leadbeast.sourcing.policy import check_url

MAX_BYTES = 3_000_000
MAX_REDIRECTS = 5


class FetchError(RuntimeError):
    pass


class RobotsDisallowed(FetchError):
    pass


class HostCapReached(FetchError):
    pass


@dataclass
class Page:
    url: str
    final_url: str
    status: int
    headers: dict[str, str]
    text: str
    elapsed_ms: int

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 400

    def json(self) -> Any:
        import json

        return json.loads(self.text)


@dataclass
class HostState:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    last: float | None = None
    count: int = 0
    robots: urllib.robotparser.RobotFileParser | None = None
    robots_delay: float | None = None


Guard = Callable[[str], Awaitable[str]]


class Fetcher:
    """One fetcher per run. Obeys robots.txt on every fetch, spaces requests per host, caps pages per host."""

    def __init__(
        self,
        user_agent: str,
        *,
        per_host_delay: float = 0.5,
        per_host_cap: int = 12,
        timeout: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
        guard: Guard = safety.public_url,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        self.user_agent = user_agent
        self.per_host_delay = per_host_delay
        self.per_host_cap = per_host_cap
        self._client = httpx.AsyncClient(
            headers={"User-Agent": user_agent, "Accept": "text/html,application/json;q=0.9,*/*;q=0.5"},
            timeout=timeout,
            follow_redirects=False,
            transport=transport,
        )
        self._hosts: dict[str, HostState] = {}
        self._cache: dict[str, Page] = {}
        self._guard = guard
        self._clock = clock
        self._sleep = sleep
        self.log: list[tuple[str, str]] = []  # (url, outcome) for tests and run stats

    async def close(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> Fetcher:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    def _host(self, url: str) -> tuple[str, HostState]:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc.lower()}"
        st = self._hosts.get(origin)
        if st is None:
            st = self._hosts[origin] = HostState()
        return origin, st

    async def _paced_get(self, url: str, st: HostState, count: bool = True) -> httpx.Response:
        async with st.lock:
            delay = max(self.per_host_delay, st.robots_delay or 0.0)
            if st.last is not None:
                wait = st.last + delay - self._clock()
                if wait > 0:
                    await self._sleep(wait)
            if count:
                if st.count >= self.per_host_cap:
                    raise HostCapReached(f"Per-host cap of {self.per_host_cap} pages reached")
                st.count += 1
            try:
                req = self._client.build_request("GET", url)
                resp = await self._client.send(req, stream=True)
                try:
                    body = b""
                    async for chunk in resp.aiter_bytes():
                        body += chunk
                        if len(body) > MAX_BYTES:
                            break
                    resp._content = body
                finally:
                    await resp.aclose()
                return resp
            finally:
                st.last = self._clock()

    async def _robots(self, origin: str, st: HostState) -> urllib.robotparser.RobotFileParser:
        if st.robots is not None:
            return st.robots
        rp = urllib.robotparser.RobotFileParser()
        robots_url = origin + "/robots.txt"
        try:
            await self._guard(robots_url)
            resp = await self._paced_get(robots_url, st, count=False)
            if resp.status_code in (301, 302, 303, 307, 308):
                loc = resp.headers.get("location")
                if loc:
                    nxt = urljoin(robots_url, loc)
                    await self._guard(nxt)
                    resp = await self._paced_get(nxt, st, count=False)
            if resp.status_code >= 500:
                rp.parse(["User-agent: *", "Disallow: /"])  # server error: stay out
            elif resp.status_code >= 400:
                rp.parse([])  # no robots.txt: allowed
            else:
                rp.parse(resp.text.splitlines())
        except (httpx.HTTPError, safety.UnsafeUrl):
            rp.parse(["User-agent: *", "Disallow: /"])  # cannot read robots.txt: stay out
        st.robots = rp
        delay = rp.crawl_delay(self.user_agent) or rp.crawl_delay("*")
        st.robots_delay = float(delay) if delay else None
        return rp

    async def post_json(self, url: str, body: dict[str, Any], headers: dict[str, str]) -> Any:
        """POST to an official API. Same SSRF guard, policy check, robots and pacing as fetch."""
        check_url(url)
        try:
            await self._guard(url)
        except safety.HostNotFound as exc:
            raise FetchError(f"Could not reach the service: {exc}") from exc
        except safety.UnsafeUrl as exc:
            raise FetchError(f"Refused unsafe URL: {exc}") from exc
        origin, st = self._host(url)
        rp = await self._robots(origin, st)
        if not rp.can_fetch(self.user_agent, url):
            raise RobotsDisallowed(f"robots.txt does not allow {url}")
        async with st.lock:
            if st.last is not None:
                wait = st.last + max(self.per_host_delay, st.robots_delay or 0.0) - self._clock()
                if wait > 0:
                    await self._sleep(wait)
            try:
                resp = await self._client.post(url, json=body, headers=headers)
            except httpx.HTTPError as exc:
                raise FetchError(f"Could not reach {origin}: {type(exc).__name__}") from exc
            finally:
                st.last = self._clock()
        self.log.append((url, str(resp.status_code)))
        if resp.status_code >= 400:
            raise FetchError(f"{origin} returned {resp.status_code}")
        return resp.json()

    async def fetch(self, url: str) -> Page:
        if url in self._cache:
            return self._cache[url]
        started = time.monotonic()
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            check_url(current)
            try:
                await self._guard(current)
            except safety.HostNotFound as exc:
                self.log.append((current, "dns"))
                raise FetchError(f"Could not reach the site: {exc}") from exc
            except safety.UnsafeUrl as exc:
                self.log.append((current, "unsafe"))
                raise FetchError(f"Refused unsafe URL: {exc}") from exc
            origin, st = self._host(current)
            rp = await self._robots(origin, st)
            if not rp.can_fetch(self.user_agent, current):
                self.log.append((current, "robots"))
                raise RobotsDisallowed(f"robots.txt does not allow {current}")
            try:
                resp = await self._paced_get(current, st)
            except httpx.HTTPError as exc:
                self.log.append((current, "error"))
                raise FetchError(f"Could not fetch {current}: {type(exc).__name__}") from exc
            self.log.append((current, str(resp.status_code)))
            if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                current = urljoin(current, resp.headers["location"])
                continue
            page = Page(
                url=url,
                final_url=current,
                status=resp.status_code,
                headers={k.lower(): v for k, v in resp.headers.items()},
                text=resp.text,
                elapsed_ms=int((time.monotonic() - started) * 1000),
            )
            self._cache[url] = page
            return page
        raise FetchError("Too many redirects")
