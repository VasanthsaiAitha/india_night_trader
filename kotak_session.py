"""Process-local, supervised Kotak sessions. Only health metadata is persisted."""

import base64
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from threading import RLock

from kotak_live import KotakGateway, LiveCheckError
from live_execution import stamp, utc_now


AUTH_DENIAL_CODES = {"401", "403", "1003", "1037", "100008"}


class SessionExpired(LiveCheckError):
    """The current broker session can no longer be used."""


def token_expiry(token):
    """Use the broker's JWT expiry as a local stop hint, never as authorization."""
    if not isinstance(token, str) or len(token) > 16384 or token.count(".") != 2:
        return None
    try:
        payload = token.split(".")[1]
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        expiry = data.get("exp") if isinstance(data, dict) else None
        return datetime.fromtimestamp(expiry, timezone.utc) if type(expiry) is int and expiry > 0 else None
    except (ValueError, OSError, OverflowError):
        return None


def session_denied(value):
    if str(getattr(value, "status", "")) in AUTH_DENIAL_CODES:
        return True
    if isinstance(value, dict):
        return (
            any(str(value.get(key, "")) in AUTH_DENIAL_CODES
                for key in ("stCode", "statusCode", "StatusCode", "code"))
            or any(session_denied(value.get(key)) for key in
                   ("error", "Error", "Error Message", "emsg", "errMsg", "message"))
            or (isinstance(value.get("data"), dict) and session_denied(value["data"]))
        )
    if isinstance(value, list):
        return any(session_denied(item) for item in value if isinstance(item, (dict, str)))
    return isinstance(value, str) and any(
        marker in value.casefold() for marker in
        ("invalid session", "expired session", "session expired", "session has expired",
         "session ip doesnt match", "complete the 2fa process", "invalid trade token", "invalid session token")
    )


def response_ok(value):
    if isinstance(value, list):
        return bool(value)
    if not isinstance(value, dict) or any(key in value for key in ("error", "Error", "Error Message")):
        return False
    nested = value.get("data")
    if isinstance(nested, dict):
        return response_ok(nested)
    status = str(value.get("stat", value.get("status", ""))).casefold()
    code = str(value.get("stCode", ""))
    return ((status in {"ok", "success"} and code in {"", "200", "1000"})
            or (code == "5203" and value.get("errMsg") == "No Data")
            or (not status and not code and isinstance(nested, list)))


class KotakSession:
    def __init__(self, journal, policy, authenticate, *, now=utc_now):
        self.journal, self.policy, self.authenticate, self.now = journal, policy, authenticate, now
        self._guard = RLock()
        self._gateway = None
        self._sdk = None
        self._generation = None
        self._expiry = None
        self._successful_requests = 0
        self._lease = None
        self._denied_http = False

    def __enter__(self):
        path = self.journal.session_lock_path
        path.parent.mkdir(parents=True, exist_ok=True)
        lease = sqlite3.connect(path, timeout=0, check_same_thread=False)
        try:
            lease.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as exc:
            lease.close()
            raise LiveCheckError("Another local Kotak session owns the terminal. Use it or close it first.") from exc
        self._lease = lease
        return self

    def __exit__(self, *_):
        try:
            with self._guard:
                self._close_client()
                with self.journal.connect() as db:
                    previous = self.journal.setting(db, "kotak_session", {})
                if previous.get("state") == "ACTIVE":
                    self._record("CLOSED")
        finally:
            self._lease.close()
            self._lease = None

    def _record(self, state, *, successful=False, reconciliation_required=None):
        with self.journal.connect() as db:
            previous = self.journal.setting(db, "kotak_session", {})
            previous.update(state=state, updated_at=stamp(self.now()))
            if successful:
                self._successful_requests += 1
                previous["last_successful_request_at"] = previous["updated_at"]
                previous["expires_at"] = stamp(self._expiry) if self._expiry is not None else None
                previous["successful_requests"] = self._successful_requests
            if reconciliation_required is not None:
                previous["reconciliation_required"] = reconciliation_required
            self.journal.save(db, "kotak_session", previous)

    def _close_client(self):
        sdk, self._sdk = self._sdk, None
        self._gateway = None
        self._generation = None
        self._expiry = None
        if sdk is not None:
            sdk.api_client.rest_client.session.close()

    def _observe_http(self, response):
        self._denied_http |= response.status_code in {401, 403}

    def connect(self, *, auth=None, prompt=True):
        with self._guard:
            if self._lease is None:
                raise LiveCheckError("Open the local session manager before authenticating.")
            if self._gateway is not None:
                if self._expiry is None or self.now() < self._expiry:
                    return self._gateway
                try:
                    self._expire()
                except SessionExpired:
                    if auth is None:
                        raise
            if auth is None and not prompt:
                raise SessionExpired("Sign in to Kotak before continuing.")
            self._successful_requests = 0
            self._record("AUTHENTICATING")
            try:
                authenticated, account = (auth or self.authenticate)()
                self._sdk = authenticated.client
                self._expiry = token_expiry(self._sdk.configuration.edit_token)
                self._sdk.api_client.rest_client.session.event_hooks["response"].append(self._observe_http)
                generation = self._generation = object()

                def request(method, *args, **kwargs):
                    return self._request(generation, method, *args, **kwargs)

                gateway = KotakGateway(self._sdk, request=request)
                if gateway.public_ip() != self.policy.static_ip:
                    raise LiveCheckError("Kotak's observed IPv4 differs from the reviewed address.")
                self.journal.bind(account, self.policy)
                self._gateway = gateway
            except SessionExpired:
                raise
            except BaseException:
                self._close_client()
                self._record("AUTH_FAILED")
                raise
            return gateway

    def require_reconciled_session(self):
        with self.journal.connect(read_only=True) as db:
            status = self.journal.setting(db, "kotak_session", {})
        if status.get("reconciliation_required"):
            raise LiveCheckError("Order submission is paused after session expiry. Run sync before continuing.")

    def mark_reconciled(self):
        with self._guard:
            if self._gateway is not None:
                self._record("ACTIVE", reconciliation_required=False)

    def _request(self, generation, method, *args, **kwargs):
        with self._guard:
            if self._sdk is None or generation is not self._generation:
                raise SessionExpired("Kotak session unavailable. Reconnect explicitly before continuing.")
            if self._expiry is not None and self.now() >= self._expiry:
                self._expire()
            if method in {"place_order", "modify_order"}:
                self.require_reconciled_session()
            self._denied_http = False
            try:
                result = getattr(self._sdk, method)(*args, **kwargs)
            except Exception as error:
                if self._denied_http or session_denied(error):
                    self._expire()
                raise
            if self._denied_http or session_denied(result):
                self._expire()
            if response_ok(result):
                self._record("ACTIVE", successful=True)
            return result

    def _expire(self):
        self._close_client()
        self._record("EXPIRED", reconciliation_required=True)
        raise SessionExpired(
            "Kotak rejected the session. New orders are paused. Reconnect and reconcile before continuing."
        )


def session_process_alive(path):
    """Use the OS-backed SQLite lock to detect a vanished terminal."""
    if not path.is_file():
        return False
    with closing(sqlite3.connect(path, timeout=0)) as probe:
        try:
            probe.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            return getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_BUSY
    return False
