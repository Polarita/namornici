"""Slug generation, handle validation, URL validation, and SSRF-safe webhook checks."""
import ipaddress
import re
import socket
import unicodedata
from typing import Optional
from urllib.parse import urlparse

from sqlalchemy import func

RESERVED_HANDLES = frozenset({
    "www", "denik", "fotky", "filmy", "api", "admin", "login", "register",
    "map", "routes", "help", "settings", "public", "mail", "status", "auth",
    "app", "vessels", "logbook", "crew", "weather", "anchoring", "cashbox",
    "gallery", "studio", "u", "cesty", "kapitani", "static", "cdn", "ns1", "ns2",
})

_HANDLE_RE = re.compile(r"^[a-z0-9][a-z0-9-]*[a-z0-9]$")
_CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")


def slugify_ascii(text: str, max_len: int = 40) -> str:
    """Normalize text to a lowercase ASCII hyphenated slug."""
    normalized = unicodedata.normalize("NFKD", str(text or ""))
    ascii_only = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_only).strip("-")
    if max_len > 0 and len(slug) > max_len:
        slug = slug[:max_len].rstrip("-")
    return slug


def validate_handle(raw: str) -> str:
    """Validate a public creator handle (3..32 chars, ASCII slug, non-reserved)."""
    val = (raw or "").strip().lower()
    if len(val) < 3 or len(val) > 32:
        raise ValueError("Handle musí mít 3 až 32 znaků.")
    if not _HANDLE_RE.fullmatch(val):
        raise ValueError("Handle může obsahovat pouze malá písmena bez diakritiky, číslice a pomlčky (nesmí začínat ani končit pomlčkou).")
    if val in RESERVED_HANDLES:
        raise ValueError("Tento handle je rezervovaný systémem.")
    return val


def validate_http_url(url: str) -> str:
    """Validate an http(s) URL without whitespace/control characters (max 500 chars)."""
    val = (url or "").strip()
    if not val:
        raise ValueError("URL nesmí být prázdná.")
    if len(val) > 500:
        raise ValueError("URL je příliš dlouhá (max 500 znaků).")
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in val):
        raise ValueError("URL nesmí obsahovat mezery ani řídicí znaky.")
    parsed = urlparse(val)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise ValueError("URL musí začínat na http:// nebo https://.")
    return val


def _is_public_ip(ip_obj) -> bool:
    """Return True only for globally routable public IPs (blocks private, loopback, CGNAT/Tailscale, etc.)."""
    if getattr(ip_obj, "ipv4_mapped", None) is not None:
        ip_obj = ip_obj.ipv4_mapped
    if (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    ):
        return False
    if ip_obj.version == 4 and ip_obj in _CGNAT_NETWORK:
        return False
    return True


def is_safe_public_webhook_url(url: str) -> bool:
    """SSRF-safe validation for outbound webhook targets: HTTPS only, no userinfo, public DNS IPs only."""
    if not isinstance(url, str):
        return False
    val = url.strip()
    if not val or len(val) > 500:
        return False
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in val):
        return False
    parsed = urlparse(val)
    if parsed.scheme.lower() != "https":
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return False
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        return False

    try:
        ip_literal = ipaddress.ip_address(host)
    except ValueError:
        ip_literal = None

    if ip_literal is not None:
        return _is_public_ip(ip_literal)

    port = parsed.port or 443
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return False

    if not infos:
        return False

    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            return False
        ip_str = sockaddr[0]
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError:
            return False
        if not _is_public_ip(ip_obj):
            return False
    return True


def ensure_unique_handle(db, base_text: str, exclude_user_id: Optional[str] = None) -> str:
    """Generate a unique valid non-reserved ASCII handle for a User."""
    from app.models import User

    base = slugify_ascii(base_text, max_len=28)
    if not base:
        base = "kapitan"
    elif len(base) < 3 or base in RESERVED_HANDLES:
        base = slugify_ascii(f"kapitan-{base}", max_len=28)
        if len(base) < 3 or base in RESERVED_HANDLES:
            base = "kapitan"

    def _taken(candidate: str) -> bool:
        if candidate in RESERVED_HANDLES:
            return True
        q = db.query(User.id).filter(func.lower(User.handle) == candidate.lower())
        if exclude_user_id is not None:
            q = q.filter(User.id != str(exclude_user_id))
        return q.first() is not None

    if not _taken(base):
        return base

    idx = 2
    while True:
        suffix = f"-{idx}"
        candidate = f"{base[:32 - len(suffix)].rstrip('-')}{suffix}"
        if not _taken(candidate):
            return candidate
        idx += 1


def ensure_unique_logbook_slug(
    db,
    owner_id: Optional[str],
    title: str,
    exclude_logbook_id: Optional[str] = None,
) -> str:
    """Generate a unique ASCII slug for a Logbook scoped to the vessel owner."""
    from app.models import Logbook, Vessel

    base = slugify_ascii(title, max_len=80) or "plavba"

    q = db.query(Logbook.slug)
    if owner_id is not None:
        q = q.join(Vessel, Logbook.vessel_id == Vessel.id).filter(Vessel.owner_id == str(owner_id))
    if exclude_logbook_id is not None:
        q = q.filter(Logbook.id != str(exclude_logbook_id))
    existing = {str(row[0]).lower() for row in q.all() if row[0]}

    if base not in existing:
        return base

    idx = 2
    while True:
        suffix = f"-{idx}"
        candidate = f"{base[:100 - len(suffix)].rstrip('-')}{suffix}"
        if candidate not in existing:
            return candidate
        idx += 1
