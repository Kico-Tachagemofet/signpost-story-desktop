"""Vertex OAuth using a saved service account or explicitly selected local ADC."""

import base64
import hashlib
import json
import os
from pathlib import Path
import threading
import time

import httpx

TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/cloud-platform"
_SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")
_RSA_OID = bytes.fromhex("2a864886f70d010101")
_tokens = {}
_token_lock = threading.Lock()


class GoogleAuthError(ValueError):
    def __init__(self, detail, kind="auth"):
        super().__init__(detail)
        self.kind = kind


class _DER:
    def __init__(self, data):
        self.data, self.pos = data, 0

    def take(self, tag):
        start = self.pos
        if start + 2 > len(self.data) or self.data[start] != tag:
            raise ValueError("invalid DER tag")
        length = self.data[start + 1]
        start += 2
        if length & 0x80:
            count = length & 0x7f
            if not 1 <= count <= 4 or start + count > len(self.data):
                raise ValueError("invalid DER length")
            length = int.from_bytes(self.data[start:start + count], "big")
            start += count
        end = start + length
        if end > len(self.data):
            raise ValueError("truncated DER value")
        self.pos = end
        return self.data[start:end]

    def sequence(self):
        return _DER(self.take(0x30))

    def integer(self):
        raw = self.take(0x02)
        if not raw or raw[0] & 0x80:
            raise ValueError("invalid RSA integer")
        return int.from_bytes(raw, "big")


def rsa_private_numbers(pem):
    """Read n, e, d from an unencrypted RSA PKCS#8 or PKCS#1 PEM."""
    try:
        head, *lines, tail = pem.strip().splitlines()
        pkcs8 = head == "-----BEGIN PRIVATE KEY-----"
        if (not pkcs8 and head != "-----BEGIN RSA PRIVATE KEY-----"
                or tail != head.replace("BEGIN", "END", 1)):
            raise ValueError()
        key = _DER(base64.b64decode("".join(lines), validate=True)).sequence()
        version = key.integer()
        if pkcs8:
            if version not in (0, 1) or key.sequence().take(0x06) != _RSA_OID:
                raise ValueError()
            key = _DER(key.take(0x04)).sequence()
            version = key.integer()
        n, e, d = key.integer(), key.integer(), key.integer()
        if version not in (0, 1) or not (1 < e < n and 1 < d < n):
            raise ValueError()
        return n, e, d
    except (AttributeError, TypeError, ValueError):
        raise GoogleAuthError("服务账号 JSON 需要有效的 RSA 私钥。") from None


def service_account(secret):
    try:
        value = json.loads(secret.lstrip("\ufeff"))
        if not isinstance(value, dict) or value.get("type", "service_account") != "service_account":
            raise ValueError()
        _required(value, "client_email", "private_key")
        return value
    except (AttributeError, TypeError, ValueError):
        raise GoogleAuthError("请在软件密钥库中保存完整的服务账号 JSON。") from None


def adc_path():
    if os.name == "nt":
        root = os.environ.get("APPDATA")
        return Path(root) / "gcloud" / "application_default_credentials.json" if root else None
    return Path.home() / ".config" / "gcloud" / "application_default_credentials.json"


def adc_present():
    path = adc_path()
    try:
        return path is not None and path.is_file()
    except OSError:
        return False


def load_adc():
    path = adc_path()
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig")) if path else None
    except (OSError, ValueError):
        value = None
    if not isinstance(value, dict) or value.get("type") not in ("authorized_user", "service_account"):
        raise GoogleAuthError("未读到可用的本机 gcloud ADC；请检查登录和凭据类型。")
    return value


def _required(credential, *fields):
    values = [credential.get(name) for name in fields]
    if not all(isinstance(v, str) and v.strip() for v in values):
        raise GoogleAuthError("Google 凭据缺少必要字段，请重新保存或登录。")
    return values


def _b64url(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _jwt_part(value):
    return _b64url(json.dumps(value, separators=(",", ":")).encode("utf-8"))


def service_account_jwt(credential, token_url=TOKEN_URL, *, now=None):
    email, pem = _required(credential, "client_email", "private_key")
    n, _, d = rsa_private_numbers(pem)
    iat = int(time.time() if now is None else now)
    header = _jwt_part({"alg": "RS256", "typ": "JWT"})
    claims = _jwt_part({"iss": email, "scope": SCOPE, "aud": token_url, "iat": iat, "exp": iat + 3600})
    signed = f"{header}.{claims}".encode("ascii")
    digest = _SHA256_DIGEST_INFO + hashlib.sha256(signed).digest()
    size = (n.bit_length() + 7) // 8
    pad = size - len(digest) - 3
    if pad < 8:
        raise GoogleAuthError("服务账号 RSA 私钥太短，无法生成 RS256 签名。")
    encoded = b"\x00\x01" + b"\xff" * pad + b"\x00" + digest
    signature = pow(int.from_bytes(encoded, "big"), d, n).to_bytes(size, "big")
    return f"{header}.{claims}.{_b64url(signature)}"


def access_token(credential, *, client_factory=None):
    """Exchange only on cache miss. No credentials or provider bodies in errors."""
    kind = credential.get("type", "service_account")
    if kind == "service_account":
        token_url = credential.get("token_uri") or TOKEN_URL
        fields = _required(credential, "client_email", "private_key")
    elif kind == "authorized_user":
        token_url = TOKEN_URL
        fields = _required(credential, "client_id", "client_secret", "refresh_token")
    else:
        raise GoogleAuthError("不支持此 Google 凭据类型。")
    try:
        url = httpx.URL(token_url)
        if url.scheme != "https" or not url.host or url.userinfo or url.fragment:
            raise ValueError()
    except (ValueError, TypeError, httpx.InvalidURL):
        raise GoogleAuthError("服务账号 JSON 的 token_uri 需要有效的 HTTPS 地址。") from None

    fingerprint = hashlib.sha256(json.dumps([kind, token_url, *fields]).encode("utf-8")).digest()
    now = time.time()
    with _token_lock:
        if fingerprint in _tokens and _tokens[fingerprint][1] > now:
            return _tokens[fingerprint][0]
        # A token inside its safety window should no longer remain reusable.
        _tokens.pop(fingerprint, None)
    if kind == "service_account":
        form = {"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": service_account_jwt(credential, token_url, now=now)}
    else:
        form = dict(zip(("client_id", "client_secret", "refresh_token"), fields))
        form["grant_type"] = "refresh_token"
    try:
        with (client_factory or (lambda: httpx.Client(timeout=20)))() as client:
            response = client.post(token_url, data=form)
            status = response.status_code
            if status != 200:
                raise GoogleAuthError(f"Google 未签发访问令牌（HTTP {status}）。",
                                      "transport" if status >= 500 else "auth")
            data = response.json()
        if not isinstance(data, dict):
            raise ValueError()
        token = data.get("access_token")
        lifetime = int(data.get("expires_in", 3600))
        if not isinstance(token, str) or not token.strip() or lifetime <= 0:
            raise ValueError()
    except GoogleAuthError:
        raise
    except httpx.TimeoutException:
        raise GoogleAuthError("获取 Google 访问令牌超时。", "timeout") from None
    except (httpx.HTTPError, ImportError):
        raise GoogleAuthError("暂时无法连接 Google 令牌服务。", "transport") from None
    except (ValueError, TypeError, AttributeError, OverflowError):
        raise GoogleAuthError("Google 令牌响应缺少有效的访问令牌。") from None
    with _token_lock:
        now = time.time()
        for old in [key for key, (_, until) in _tokens.items() if until <= now]:
            del _tokens[old]
        if lifetime > 300:
            _tokens[fingerprint] = (token, now + lifetime - 300)
    return token
