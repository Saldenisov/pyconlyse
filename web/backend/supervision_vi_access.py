"""Short-lived operator access for the SuperVision console."""

import hashlib
import hmac
import json
from ipaddress import IPv4Address, IPv4Network
import secrets
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit


COOKIE = 'supervision_control'
REMOTE_COOKIE = '__Host-supervision_control'
LAB_COOKIE = 'supervision_lab_control'
TTL_SECONDS = 15 * 60
LOOPBACK = frozenset(('127.0.0.1', '::1'))
PRIVATE_NETWORKS = tuple(map(IPv4Network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))


def remote_origin_scope(request, origin, *, lab_network=None, allow_loopback_proxy=False, read_only=False):
    """Recognize one configured HTTPS origin or explicitly scoped lab console."""
    if not origin:
        return None
    try:
        if not isinstance(origin, str):
            raise ValueError()
        parsed = urlsplit(origin)
        host, port = parsed.hostname, parsed.port
        if not host or host in LOOPBACK or host == 'localhost' or (port is not None and not 1 <= port <= 65535):
            raise ValueError()
        authority = f'[{host}]' if ':' in host else host
        if port is not None:
            authority += f':{port}'
        if parsed.scheme not in ('http', 'https') or origin != parsed.scheme + '://' + authority or any(c.isspace() for c in origin):
            raise ValueError()
        network = None
        if parsed.scheme == 'http':
            network = IPv4Network(lab_network)
            if IPv4Address(host) not in network or not any(network.subnet_of(private) for private in PRIVATE_NETWORKS):
                raise ValueError()
    except (TypeError, ValueError):
        raise AccessError(503, 'SUPERVISION_REMOTE_ORIGIN_INVALID') from None
    if request.headers.get('Host') != parsed.netloc:
        return None
    if network is not None:
        try:
            allowed = not request.is_secure and IPv4Address(request.remote_addr) in network
        except (TypeError, ValueError):
            allowed = False
    else:
        allowed = request.is_secure or (allow_loopback_proxy and request.remote_addr in LOOPBACK
                                       and request.headers.get('X-Forwarded-Proto') == 'https')
    supplied = request.headers.get('Origin')
    if not allowed or (supplied != origin and (not read_only or supplied is not None)):
        raise AccessError(403, 'SUPERVISION_LAB_ORIGIN_REQUIRED' if network else 'SUPERVISION_HTTPS_ORIGIN_REQUIRED')
    return origin


def remote_subject(session_scope):
    """Bind each approval to a verified browser session and its console scope."""
    return 'supervision-remote:' + hashlib.sha256(session_scope.encode('ascii')).hexdigest()


def password_digest(password, salt):
    return hashlib.scrypt(password.encode('utf-8'), salt=salt, n=2**15, r=8, p=1,
                          maxmem=64 * 1024 * 1024)


class AccessError(Exception):
    def __init__(self, status, code):
        self.status = status
        self.code = code


class SupervisionAccess:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.tokens = {}
        self.throttle = {}

    def unlock(self, password, verifier, previous, *, audience=None):
        if type(password) is not str or not 1 <= len(password) <= 256:
            raise AccessError(400, 'INVALID_PASSWORD_FORMAT')
        lane = 'local' if audience in ('local', None) else 'remote'
        with self.lock:
            now = self.clock()
            deadline, failures = self.throttle.get(lane, (0, 0))
            if now < deadline:
                raise AccessError(429, 'WAIT_BEFORE_TRYING_AGAIN')
            self.throttle[lane] = (now + 1, failures)
        try:
            path = Path(verifier or '')
            if not path.is_absolute():
                raise ValueError()
            with path.open('rb') as source:
                record = json.loads(source.read(1025))
            salt, expected = bytes.fromhex(record['salt']), bytes.fromhex(record['digest'])
            if len(salt) != 16 or len(expected) != 64:
                raise ValueError()
        except (OSError, ValueError, TypeError, KeyError):
            raise AccessError(503, 'SUPERVISION_PASSWORD_UNAVAILABLE') from None
        accepted = hmac.compare_digest(password_digest(password, salt), expected)
        with self.lock:
            now = self.clock()
            if not accepted:
                failures = min(failures + 1, 6)
                self.throttle[lane] = (now + 2 ** failures, failures)
                raise AccessError(403, 'INCORRECT_SUPERVISION_PASSWORD')
            self.throttle[lane] = (now + 1, 0)
            self.tokens = {token: entry for token, entry in self.tokens.items() if entry[0] > now}
            if self.tokens and (previous not in self.tokens or self.tokens[previous][1] != audience):
                raise AccessError(409, 'SUPERVISION_SESSION_IN_USE')
            self.tokens.pop(previous, None)
            token = secrets.token_urlsafe(32)
            self.tokens[token] = (now + TTL_SECONDS, audience)
            return token

    def unlocked(self, token, *, audience=None):
        with self.lock:
            deadline, scope = self.tokens.get(token, (0, None))
            return scope == audience and deadline > self.clock()

    def revoke(self, token):
        with self.lock:
            self.tokens.pop(token, None)
