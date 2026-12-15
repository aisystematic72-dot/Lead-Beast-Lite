"""SSRF guard: every fetched URL must point at a public internet address (doc 2, section 15)."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit


class UnsafeUrl(ValueError):
    pass


class HostNotFound(UnsafeUrl):
    """The name does not resolve. Not an attack, but there is nothing to fetch."""


ALLOWED_PORTS = {None, 80, 443}


def check_ip(ip: str) -> None:
    addr = ipaddress.ip_address(ip)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    if not addr.is_global or addr.is_multicast or addr.is_reserved or addr.is_loopback or addr.is_link_local:
        raise UnsafeUrl(f"Not a public address: {ip}")


def parse(url: str) -> tuple[str, str, int | None]:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise UnsafeUrl("Only http and https are allowed")
    if not parts.hostname:
        raise UnsafeUrl("No host in URL")
    if parts.username or parts.password:
        raise UnsafeUrl("Credentials in URL are not allowed")
    try:
        port = parts.port
    except ValueError as exc:
        raise UnsafeUrl("Bad port") from exc
    if port not in ALLOWED_PORTS:
        raise UnsafeUrl(f"Port {port} is not allowed")
    return parts.scheme, parts.hostname.lower(), port


async def resolve(host: str) -> list[str]:
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise HostNotFound(f"The name {host} does not resolve") from exc
    return sorted({str(i[4][0]) for i in infos})


async def public_url(url: str) -> str:
    """Return the URL if it is safe to fetch, else raise UnsafeUrl."""
    _, host, _ = parse(url)
    try:
        check_ip(host)  # a literal IP in the URL
        return url
    except ValueError as exc:
        if isinstance(exc, UnsafeUrl):
            raise
    if host in ("localhost",) or host.endswith((".localhost", ".local", ".internal")):
        raise UnsafeUrl(f"Not a public host: {host}")
    addrs = await resolve(host)
    if not addrs:
        raise HostNotFound(f"The name {host} does not resolve")
    for a in addrs:
        check_ip(a)
    return url
