"""Read-only + Drafts-only Email Triage adapter (IMAP & Gmail REST, disabled by default)."""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Callable
from email import message_from_bytes
from email.header import decode_header
from email.message import EmailMessage
from email.utils import parseaddr
import html
import imaplib
import re
from typing import Any

import httpx

from bridge.audit import get_audit_logger, redact_text
from bridge.orchestrator.secrets import (
    EMAIL_GMAIL_OAUTH_TOKEN_USERNAME,
    EMAIL_IMAP_PASSWORD_USERNAME,
    get_secret,
)
from bridge.policy import (
    ALLOWLISTED_SERVICES,
    BridgeConfig,
    PolicyViolationError,
    utc_now_iso,
    validate_imap_host,
)
from bridge.settings_store import SettingsStore, UserSettings, default_settings_path

ADAPTER_METADATA = {
    "service_id": "email-triage",
    "owner": ALLOWLISTED_SERVICES["email-triage"].owner,
    "permission_scope": ALLOWLISTED_SERVICES["email-triage"].permission_scope,
    "read_only": True,
    "disabled_by_default": True,
}

_GMAIL_BASE_URL = "https://gmail.googleapis.com/gmail/v1/users/me"
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_THREAD_ID_RE = re.compile(r"^[a-zA-Z0-9_.:@<>-]{1,128}$")


def _sanitize_text(raw: Any, *, max_chars: int = 400) -> str:
    text = str(raw or "")
    text = html.unescape(_HTML_TAG_RE.sub(" ", text))
    text = _CTRL_RE.sub("", text)
    collapsed = " ".join(text.split()).strip()
    return redact_text(collapsed[:max_chars])


def _decode_mime_header(raw_val: Any) -> str:
    if raw_val is None:
        return ""
    parts: list[str] = []
    for chunk, charset in decode_header(str(raw_val)):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            parts.append(str(chunk))
    return _sanitize_text("".join(parts), max_chars=240)


def _extract_email_body(msg: Any, *, max_chars: int = 2000) -> str:
    if msg.is_multipart():
        plain_parts: list[str] = []
        html_parts: list[str] = []
        for part in msg.walk():
            ctype = str(part.get_content_type() or "").lower()
            disp = str(part.get("Content-Disposition") or "").lower()
            if "attachment" in disp:
                continue
            payload = part.get_payload(decode=True)
            if not isinstance(payload, bytes):
                continue
            charset = part.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if ctype == "text/plain":
                plain_parts.append(decoded)
            elif ctype == "text/html":
                html_parts.append(decoded)
        raw = "\n".join(plain_parts) if plain_parts else "\n".join(html_parts)
        return _sanitize_text(raw, max_chars=max_chars)
    payload = msg.get_payload(decode=True)
    if isinstance(payload, bytes):
        charset = msg.get_content_charset() or "utf-8"
        return _sanitize_text(payload.decode(charset, errors="replace"), max_chars=max_chars)
    return _sanitize_text(msg.get_payload(), max_chars=max_chars)


def _classify_urgency(subject: str, snippet: str) -> str:
    combined = f"{subject} {snippet}".lower()
    if any(k in combined for k in ("urgent", "asap", "action required", "invoice overdue", "security alert", "deadline")):
        return "high"
    if any(k in combined for k in ("reminder", "meeting", "schedule", "follow up", "review")):
        return "normal"
    return "low"


class EmailTriageAdapter:
    """Strictly read-only triage + Drafts-only staging adapter (disabled by default)."""

    service_id = "email-triage"

    def __init__(
        self,
        config: BridgeConfig,
        *,
        settings_getter: Callable[[], UserSettings] | None = None,
        imap_factory: Callable[[str, int, bool], Any] | None = None,
        http_client_factory: Callable[[], httpx.AsyncClient] | None = None,
    ) -> None:
        self._config = config
        self._settings_getter = settings_getter
        self._imap_factory = imap_factory
        self._http_client_factory = http_client_factory
        self._audit = get_audit_logger()

    def _load_settings(self) -> UserSettings:
        if self._settings_getter is not None:
            return self._settings_getter()
        try:
            return SettingsStore(default_settings_path()).load()
        except Exception:
            return UserSettings()

    def _disabled_payload(self, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        return {
            "service_id": self.service_id,
            "status": "disabled",
            "simulated": self._config.mode == "simulated",
            "source": "disabled",
            "latency_ms": 0.0,
            "error": None,
            "enabled": False,
            "observed_at": utc_now_iso(),
            "untrusted_data": True,
            **(extra or {}),
        }

    def _open_imap(self, settings: UserSettings) -> Any:
        host = validate_imap_host(settings.email_imap_host)
        password, _src = get_secret(EMAIL_IMAP_PASSWORD_USERNAME)
        if not settings.email_imap_username or not password:
            raise PolicyViolationError(
                "IMAP username or OS keyring password (email_imap_password) is not configured"
            )
        if self._imap_factory is not None:
            client = self._imap_factory(host, settings.email_imap_port, settings.email_imap_use_ssl)
        elif settings.email_imap_use_ssl:
            client = imaplib.IMAP4_SSL(host, settings.email_imap_port, timeout=8.0)
        else:
            client = imaplib.IMAP4(host, settings.email_imap_port, timeout=8.0)
        client.login(settings.email_imap_username, password)
        return client

    def _gmail_headers(self) -> dict[str, str]:
        token, _src = get_secret(EMAIL_GMAIL_OAUTH_TOKEN_USERNAME)
        if not token:
            raise PolicyViolationError(
                "Gmail OAuth token (email_gmail_oauth_token) is not configured in OS keyring"
            )
        return {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        }

    def _build_http_client(self) -> httpx.AsyncClient:
        if self._http_client_factory is not None:
            return self._http_client_factory()
        return httpx.AsyncClient(
            follow_redirects=False,
            verify=True,
            timeout=httpx.Timeout(8.0),
        )

    async def check_health(self) -> dict[str, Any]:
        """Check email triage configuration & live reachability without modifying state."""
        settings = self._load_settings()
        if not settings.email_triage_enabled:
            return self._disabled_payload()

        observed_at = utc_now_iso()
        sim = self._config.mode == "simulated"
        if settings.email_triage_provider == "imap":
            if not settings.email_imap_host or not settings.email_imap_username:
                return {
                    "service_id": self.service_id,
                    "provider": "imap",
                    "source": "imap",
                    "simulated": sim,
                    "latency_ms": 0.0,
                    "enabled": True,
                    "status": "unconfigured",
                    "error": "IMAP host and username must be configured",
                    "observed_at": observed_at,
                    "untrusted_data": True,
                }
            pwd, _ = get_secret(EMAIL_IMAP_PASSWORD_USERNAME)
            if not pwd:
                return {
                    "service_id": self.service_id,
                    "provider": "imap",
                    "source": "imap",
                    "simulated": sim,
                    "latency_ms": 0.0,
                    "enabled": True,
                    "status": "unconfigured",
                    "error": "IMAP password missing in OS keyring",
                    "observed_at": observed_at,
                    "untrusted_data": True,
                }

            def _ping() -> int:
                client = self._open_imap(settings)
                try:
                    status, data = client.select("INBOX", readonly=True)
                    if status != "OK":
                        raise PolicyViolationError("Failed selecting INBOX")
                    return int((data[0] or b"0").decode("ascii", errors="ignore") or 0)
                finally:
                    try:
                        client.logout()
                    except Exception:
                        pass

            try:
                mailbox_count = await asyncio.to_thread(_ping)
                return {
                    "service_id": self.service_id,
                    "provider": "imap",
                    "source": "imap",
                    "simulated": sim,
                    "latency_ms": 0.0,
                    "enabled": True,
                    "status": "healthy",
                    "error": None,
                    "mailbox_messages": mailbox_count,
                    "observed_at": observed_at,
                    "untrusted_data": True,
                }
            except Exception as exc:
                return {
                    "service_id": self.service_id,
                    "provider": "imap",
                    "source": "imap",
                    "simulated": sim,
                    "latency_ms": 0.0,
                    "enabled": True,
                    "status": "unavailable",
                    "error": redact_text(str(exc)),
                    "observed_at": observed_at,
                    "untrusted_data": True,
                }

        # Gmail provider
        try:
            headers = self._gmail_headers()
            async with self._build_http_client() as client:
                resp = await client.get(f"{_GMAIL_BASE_URL}/profile", headers=headers)
                if resp.status_code != 200:
                    return {
                        "service_id": self.service_id,
                        "provider": "gmail",
                        "source": "gmail",
                        "simulated": sim,
                        "latency_ms": 0.0,
                        "enabled": True,
                        "status": "unavailable",
                        "error": f"Gmail API returned HTTP {resp.status_code}",
                        "observed_at": observed_at,
                        "untrusted_data": True,
                    }
                prof = resp.json() if isinstance(resp.json(), dict) else {}
                return {
                    "service_id": self.service_id,
                    "provider": "gmail",
                    "source": "gmail",
                    "simulated": sim,
                    "latency_ms": 0.0,
                    "enabled": True,
                    "status": "healthy",
                    "error": None,
                    "address": _sanitize_text(prof.get("emailAddress", settings.email_gmail_address), max_chars=120),
                    "messages_total": prof.get("messagesTotal"),
                    "observed_at": observed_at,
                    "untrusted_data": True,
                }
        except Exception as exc:
            return {
                "service_id": self.service_id,
                "provider": "gmail",
                "source": "gmail",
                "simulated": sim,
                "latency_ms": 0.0,
                "enabled": True,
                "status": "unavailable",
                "error": redact_text(str(exc)),
                "observed_at": observed_at,
                "untrusted_data": True,
            }

    def _imap_fetch_ids(self, settings: UserSettings, criteria: str, limit: int) -> list[dict[str, Any]]:
        client = self._open_imap(settings)
        try:
            st, _ = client.select("INBOX", readonly=True)
            if st != "OK":
                return []
            st, data = client.search(None, criteria)
            if st != "OK" or not data or not data[0]:
                return []
            uids = [u for u in data[0].split() if u][-limit:]
            out: list[dict[str, Any]] = []
            for uid in reversed(uids):
                fst, msg_data = client.fetch(
                    uid,
                    "(BODY.PEEK[HEADER.FIELDS (SUBJECT FROM DATE MESSAGE-ID)] BODY.PEEK[TEXT]<0.8192>)",
                )
                if fst != "OK" or not msg_data:
                    continue
                chunks = [
                    bytes(part[1])
                    for part in msg_data
                    if isinstance(part, tuple)
                    and len(part) >= 2
                    and isinstance(part[1], (bytes, bytearray))
                ]
                if not chunks:
                    continue
                if len(chunks) == 1:
                    raw_bytes = chunks[0][:16384]
                else:
                    sep = b"" if chunks[0].endswith((b"\r\n\r\n", b"\n\n")) else b"\r\n\r\n"
                    raw_bytes = (chunks[0] + sep + b"".join(chunks[1:]))[:16384]
                parsed = message_from_bytes(raw_bytes)
                subject = _decode_mime_header(parsed.get("Subject")) or "(no subject)"
                sender_name, sender_addr = parseaddr(_decode_mime_header(parsed.get("From")))
                sender = _sanitize_text(sender_name or sender_addr or "unknown", max_chars=120)
                snippet = _extract_email_body(parsed, max_chars=360)
                msg_id = _sanitize_text(
                    parsed.get("Message-ID") or uid.decode("ascii", errors="ignore"),
                    max_chars=120,
                )
                out.append(
                    {
                        "id": uid.decode("ascii", errors="ignore"),
                        "thread_id": msg_id,
                        "subject": subject,
                        "from": sender,
                        "date": _sanitize_text(parsed.get("Date"), max_chars=64),
                        "snippet": snippet,
                        "urgency": _classify_urgency(subject, snippet),
                        "untrusted_data": True,
                    }
                )
            return out
        finally:
            try:
                client.logout()
            except Exception:
                pass

    async def _gmail_list_messages(
        self, query: str, limit: int
    ) -> list[dict[str, Any]]:
        headers = self._gmail_headers()
        async with self._build_http_client() as client:
            resp = await client.get(
                f"{_GMAIL_BASE_URL}/messages",
                params={"q": query, "maxResults": limit},
                headers=headers,
            )
            if resp.status_code != 200:
                raise PolicyViolationError(f"Gmail list HTTP {resp.status_code}")
            listing = resp.json()
            refs = listing.get("messages") if isinstance(listing, dict) else []
            out: list[dict[str, Any]] = []
            for ref in (refs or [])[:limit]:
                mid = str(ref.get("id", "")).strip()
                if not mid:
                    continue
                mresp = await client.get(
                    f"{_GMAIL_BASE_URL}/messages/{mid}",
                    params={"format": "metadata", "metadataHeaders": ["Subject", "From", "Date"]},
                    headers=headers,
                )
                if mresp.status_code != 200:
                    continue
                mdata = mresp.json()
                hdrs = {
                    str(h.get("name", "")).lower(): str(h.get("value", ""))
                    for h in ((mdata.get("payload") or {}).get("headers") or [])
                    if isinstance(h, dict)
                }
                subject = _sanitize_text(hdrs.get("subject", "(no subject)"), max_chars=240)
                snippet = _sanitize_text(mdata.get("snippet", ""), max_chars=360)
                out.append(
                    {
                        "id": mid,
                        "thread_id": str(mdata.get("threadId", mid)),
                        "subject": subject,
                        "from": _sanitize_text(hdrs.get("from", "unknown"), max_chars=120),
                        "date": _sanitize_text(hdrs.get("date", ""), max_chars=64),
                        "snippet": snippet,
                        "urgency": _classify_urgency(subject, snippet),
                        "untrusted_data": True,
                    }
                )
            return out

    async def list_unread(self, *, limit: int | None = None) -> dict[str, Any]:
        """Return bounded, sanitized unread emails tagged untrusted_data: true."""
        settings = self._load_settings()
        if not settings.email_triage_enabled:
            return self._disabled_payload({"messages": []})
        bounded = max(1, min(int(limit or settings.email_triage_max_fetch), 50))
        try:
            if settings.email_triage_provider == "imap":
                msgs = await asyncio.to_thread(self._imap_fetch_ids, settings, "UNSEEN", bounded)
            else:
                msgs = await self._gmail_list_messages("is:unread", bounded)
            return {
                "service_id": self.service_id,
                "provider": settings.email_triage_provider,
                "enabled": True,
                "status": "healthy",
                "unread_count": len(msgs),
                "messages": msgs,
                "observed_at": utc_now_iso(),
                "untrusted_data": True,
            }
        except Exception as exc:
            return {
                "service_id": self.service_id,
                "provider": settings.email_triage_provider,
                "enabled": True,
                "status": "unavailable",
                "unread_count": 0,
                "messages": [],
                "error": redact_text(str(exc)),
                "observed_at": utc_now_iso(),
                "untrusted_data": True,
            }

    async def search_messages(self, query: str, *, limit: int = 15) -> dict[str, Any]:
        """Search inbox emails in read-only mode."""
        settings = self._load_settings()
        if not settings.email_triage_enabled:
            return self._disabled_payload({"messages": []})
        clean_q = re.sub(r'["\r\n]', " ", str(query or "")).strip()[:120]
        if not clean_q:
            raise PolicyViolationError("Email search query must not be empty")
        bounded = max(1, min(int(limit), 50))
        try:
            if settings.email_triage_provider == "imap":
                msgs = await asyncio.to_thread(
                    self._imap_fetch_ids, settings, f'TEXT "{clean_q}"', bounded
                )
            else:
                msgs = await self._gmail_list_messages(clean_q, bounded)
            return {
                "service_id": self.service_id,
                "provider": settings.email_triage_provider,
                "enabled": True,
                "status": "healthy",
                "query": clean_q,
                "messages": msgs,
                "observed_at": utc_now_iso(),
                "untrusted_data": True,
            }
        except Exception as exc:
            return {
                "service_id": self.service_id,
                "provider": settings.email_triage_provider,
                "enabled": True,
                "status": "unavailable",
                "query": clean_q,
                "messages": [],
                "error": redact_text(str(exc)),
                "observed_at": utc_now_iso(),
                "untrusted_data": True,
            }

    async def get_thread(self, thread_id: str) -> dict[str, Any]:
        """Fetch sanitized email/thread excerpt by ID (read-only)."""
        settings = self._load_settings()
        if not settings.email_triage_enabled:
            return self._disabled_payload({"thread": []})
        clean_tid = str(thread_id or "").strip()
        if not _THREAD_ID_RE.fullmatch(clean_tid):
            raise PolicyViolationError("Invalid email thread/message identifier")
        try:
            if settings.email_triage_provider == "imap":
                msgs = await asyncio.to_thread(
                    self._imap_fetch_ids, settings, f'HEADER Message-ID "{clean_tid}"', 5
                )
                return {
                    "service_id": self.service_id,
                    "provider": "imap",
                    "enabled": True,
                    "status": "healthy",
                    "thread_id": clean_tid,
                    "messages": msgs,
                    "untrusted_data": True,
                }
            headers = self._gmail_headers()
            async with self._build_http_client() as client:
                resp = await client.get(
                    f"{_GMAIL_BASE_URL}/threads/{clean_tid}",
                    params={"format": "metadata", "metadataHeaders": ["Subject", "From", "Date"]},
                    headers=headers,
                )
                if resp.status_code != 200:
                    raise PolicyViolationError(f"Gmail thread HTTP {resp.status_code}")
                data = resp.json()
                msgs_out: list[dict[str, Any]] = []
                for msg in (data.get("messages") or [])[:10]:
                    hdrs = {
                        str(h.get("name", "")).lower(): str(h.get("value", ""))
                        for h in ((msg.get("payload") or {}).get("headers") or [])
                        if isinstance(h, dict)
                    }
                    msgs_out.append(
                        {
                            "id": str(msg.get("id", "")),
                            "subject": _sanitize_text(hdrs.get("subject", ""), max_chars=240),
                            "from": _sanitize_text(hdrs.get("from", ""), max_chars=120),
                            "date": _sanitize_text(hdrs.get("date", ""), max_chars=64),
                            "snippet": _sanitize_text(msg.get("snippet", ""), max_chars=1200),
                            "untrusted_data": True,
                        }
                    )
                return {
                    "service_id": self.service_id,
                    "provider": "gmail",
                    "enabled": True,
                    "status": "healthy",
                    "thread_id": clean_tid,
                    "messages": msgs_out,
                    "untrusted_data": True,
                }
        except Exception as exc:
            return {
                "service_id": self.service_id,
                "provider": settings.email_triage_provider,
                "enabled": True,
                "status": "unavailable",
                "thread_id": clean_tid,
                "messages": [],
                "error": redact_text(str(exc)),
                "untrusted_data": True,
            }

    async def triage_summary(self, *, limit: int = 10) -> dict[str, Any]:
        """Build a read-only unread triage summary prioritized by urgency."""
        unread = await self.list_unread(limit=limit)
        msgs = list(unread.get("messages") or [])
        rank = {"high": 0, "normal": 1, "low": 2}
        msgs.sort(key=lambda m: rank.get(str(m.get("urgency", "low")), 2))
        high_count = sum(1 for m in msgs if m.get("urgency") == "high")
        return {
            **unread,
            "high_priority_count": high_count,
            "items": msgs[:limit],
        }

    async def create_draft(
        self,
        *,
        to: str,
        subject: str,
        body: str,
        in_reply_to: str | None = None,
    ) -> dict[str, Any]:
        """Create a draft ONLY in the Drafts folder (zero send path)."""
        settings = self._load_settings()
        if not settings.email_triage_enabled:
            raise PolicyViolationError("Email Triage adapter is disabled")

        mime = EmailMessage()
        mime["To"] = to
        mime["Subject"] = subject
        if in_reply_to:
            mime["In-Reply-To"] = in_reply_to
        mime.set_content(body)

        if settings.email_triage_provider == "imap":
            sender = settings.email_imap_username or "me@localhost"
            mime["From"] = sender

            def _append_draft() -> str:
                client = self._open_imap(settings)
                try:
                    st, _ = client.append("Drafts", r"(\Draft)", None, mime.as_bytes())
                    if st != "OK":
                        raise PolicyViolationError("IMAP APPEND to Drafts folder failed")
                    return "Drafts"
                finally:
                    try:
                        client.logout()
                    except Exception:
                        pass

            mailbox = await asyncio.to_thread(_append_draft)
            self._audit.record(
                "email.draft.created",
                outcome="drafted",
                actor="operator",
                details={"provider": "imap", "mailbox": mailbox},
            )
            return {
                "provider": "imap",
                "draft_only": True,
                "sent": False,
                "mailbox": mailbox,
                "to": to,
                "subject": subject,
            }

        # Gmail REST API Drafts endpoint ONLY (never /messages/send)
        raw_b64 = base64.urlsafe_b64encode(mime.as_bytes()).decode("ascii")
        headers = {**self._gmail_headers(), "Content-Type": "application/json"}
        async with self._build_http_client() as client:
            resp = await client.post(
                f"{_GMAIL_BASE_URL}/drafts",
                json={"message": {"raw": raw_b64}},
                headers=headers,
            )
            if resp.status_code not in {200, 201}:
                raise PolicyViolationError(f"Gmail create draft failed: HTTP {resp.status_code}")
            payload = resp.json() if isinstance(resp.json(), dict) else {}
        self._audit.record(
            "email.draft.created",
            outcome="drafted",
            actor="operator",
            details={"provider": "gmail", "draft_id": str(payload.get("id", ""))},
        )
        return {
            "provider": "gmail",
            "draft_only": True,
            "sent": False,
            "draft_id": str(payload.get("id", "")),
            "to": to,
            "subject": subject,
        }
