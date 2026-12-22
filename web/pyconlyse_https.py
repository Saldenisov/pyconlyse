"""Everest TLS listeners for the existing Web process. Run once to provision the leaf."""
import hashlib
import ipaddress
import os
import secrets
import ssl
import threading
from contextlib import contextmanager, ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path

PORT = 5443
REDIRECT_PORT = 5000
LAB = ipaddress.ip_network("10.20.30.0/24")
ADDRESSES = {"127.0.0.1": ("127.0.0.1", "localhost"), "10.20.30.202": ("10.20.30.202", "everest")}
ORIGINS = [f"https://{address}:{PORT}" for address in ADDRESSES]
PUBLIC = "Pyconlyse-Everest.cer"


def directory(env):
    return Path(env.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Pyconlyse" / "https"


def provision(folder):
    """No CA or unprotected key. Only the public .cer is for other clients."""
    import win32crypt
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization as ser
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    folder.mkdir(parents=True, exist_ok=True)
    if any((folder / f).exists() for f in (PUBLIC, "server.pem", "key.pem", "password.dpapi")):
        raise FileExistsError("Certificate files already exist. Refusing to replace them.")
    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Pyconlyse Everest")])
    now = datetime.now(timezone.utc)
    names = [x509.IPAddress(ipaddress.ip_address(ip)) for ip in ADDRESSES]
    names.extend(x509.DNSName(host) for _, host in ADDRESSES.values())
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=365))
            .add_extension(x509.SubjectAlternativeName(names), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False,
                                         key_encipherment=True, data_encipherment=False, key_agreement=False,
                                         key_cert_sign=False, crl_sign=False, encipher_only=False,
                                         decipher_only=False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(key, hashes.SHA256()))
    password = secrets.token_hex(32).encode("ascii")
    protected = win32crypt.CryptProtectData(password, "Pyconlyse Web TLS", None, None, None, 1)
    for filename, data in (
        ("password.dpapi", protected),
        ("key.pem", key.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.BestAvailableEncryption(password))),
        ("server.pem", cert.public_bytes(ser.Encoding.PEM)),
        (PUBLIC, cert.public_bytes(ser.Encoding.DER)),
    ):
        with (folder / filename).open("xb") as target:
            target.write(data)


def context(folder):
    import win32crypt
    password = win32crypt.CryptUnprotectData((folder / "password.dpapi").read_bytes(), None, None, None, 1)[1]
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(folder / "server.pem", folder / "key.pem", password)
    return ctx


def _permitted_peer(environ, address):
    try:
        peer = ipaddress.ip_address(environ.get("REMOTE_ADDR", ""))
    except ValueError:
        return False
    return peer.is_loopback if address == "127.0.0.1" else peer in LAB


def _upgrade(environ, start_response, address):
    from werkzeug.wrappers import Request, Response
    request = Request(environ)
    if request.method not in ("GET", "HEAD") or request.headers.get("Upgrade"):
        return Response("Use HTTPS directly.", status=403)(environ, start_response)
    # Never build Location from Host, a forwarded header or an absolute request URI.
    from urllib.parse import quote
    path = quote(request.path, safe="/:@!$&'()*+,;=-._~")
    url = f"https://{address}:{PORT}/" + path.lstrip("/")
    if request.query_string:
        url += "?" + quote(request.query_string, safe="%/:?@!$&'()*+,;=-._~")
    return Response(status=302, headers={"Location": url, "Cache-Control": "no-store",
                                         "Referrer-Policy": "no-referrer"})(environ, start_response)


def redirect_site(address):
    """Port 5000 never enters Flask, Socket.IO, login or device handlers."""
    hosts = {f"{host}:{REDIRECT_PORT}" for host in ADDRESSES[address]}

    def serve(environ, start_response):
        from werkzeug.wrappers import Response
        if not _permitted_peer(environ, address) or environ.get("HTTP_HOST", "").lower() not in hosts:
            return Response("Invalid client or host", status=403)(environ, start_response)
        return _upgrade(environ, start_response, address)
    return serve


def secure_site(app, address):
    """Keep the original peer and the existing HTTPS-only cookie namespace."""
    hosts = {f"{host}:{PORT}" for host in ADDRESSES[address]}
    prefix = "__Host-pyconlyse-"

    def serve(environ, start_response):
        from werkzeug.wrappers import Response
        allowed = _permitted_peer(environ, address) and environ.get("wsgi.url_scheme") == "https"
        host = environ.get("HTTP_HOST", "").lower()
        origin = environ.get("HTTP_ORIGIN")
        if not allowed or host not in hosts or (origin is not None and origin != "https://" + host):
            return Response("Invalid HTTPS client or origin", status=403)(environ, start_response)
        if host != f"{address}:{PORT}":
            return _upgrade(environ, start_response, address)
        cookies = (c.strip() for c in environ.get("HTTP_COOKIE", "").split(";"))
        environ["HTTP_COOKIE"] = "; ".join(c[len(prefix):] for c in cookies if c.startswith(prefix))

        def respond(status, headers, exc_info=None):
            secured = []
            for name, value in headers:
                if name.lower() == "set-cookie":
                    value = prefix + value
                    if "secure" not in (part.strip().lower() for part in value.split(";")[1:]):
                        value += "; Secure"
                secured.append((name, value))
            secured.append(("Permissions-Policy", "microphone=(self)"))
            return start_response(status, secured, exc_info)
        return app(environ, respond)
    return serve


@contextmanager
def listeners(app, folder):
    from werkzeug.serving import make_server
    if not folder:
        raise RuntimeError("Everest HTTPS certificate required. HTTP fallback is disabled.")
    tls = context(Path(folder))
    with ExitStack() as stack:
        for port, factory in ((PORT, secure_site), (REDIRECT_PORT, None)):
            for address in ADDRESSES:
                handler = factory(app, address) if factory else redirect_site(address)
                server = make_server(address, port, handler, threaded=True, ssl_context=tls if factory else None)
                stack.callback(server.server_close)
                threading.Thread(target=server.serve_forever, name=f"web-{address}:{port}", daemon=True).start()
                stack.callback(server.shutdown)
                if factory:
                    print(f"HTTPS: https://{address}:{PORT}")
        yield


if __name__ == "__main__":
    path = directory(os.environ)
    provision(path)
    context(path)
    print(path / PUBLIC)
    print("SHA256", hashlib.sha256((path / PUBLIC).read_bytes()).hexdigest())
