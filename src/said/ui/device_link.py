"""Short-lived, single-device HTTPS access from a private network."""
import datetime
from http.server import ThreadingHTTPServer
import ipaddress
from pathlib import Path
import secrets
import socket
import ssl
import tempfile
import threading
import time

_LOCK = threading.Lock()
_NETWORKS = tuple(map(ipaddress.ip_network, ("192.168.0.0/16","10.0.0.0/8","172.16.0.0/12")))


def private(host):
    return any(ipaddress.ip_address(host) in network for network in _NETWORKS)


def addresses():
    return sorted({a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
                   if private(a[4][0])}, reverse=True)


def certificate(host):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "SAID")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now-datetime.timedelta(minutes=1))
            .not_valid_after(now+datetime.timedelta(hours=3))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(host))]), False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
            .sign(key, hashes.SHA256()))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    with tempfile.TemporaryDirectory() as folder:
        pem = Path(folder)/"device.pem"
        pem.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()) + cert.public_bytes(serialization.Encoding.PEM))
        ctx.load_cert_chain(pem)
    return ctx, cert.fingerprint(hashes.SHA256()).hex()


class DeviceServer(ThreadingHTTPServer):
    device = True
    allow_reuse_address = False

    def __init__(self, owner, host):
        self.owner = owner
        self.tls, self.fingerprint = certificate(host)
        self.boot = secrets.token_hex(10)
        self.sid = secrets.token_hex(32)
        self.csrf = secrets.token_hex(32)
        self.retiring = threading.Event()
        self.slots = threading.BoundedSemaphore(20)
        self.active = set()
        self.active_lock = threading.Lock()
        self.until = time.monotonic()+180
        super().__init__((host, 0), owner.RequestHandlerClass)
        self.host = f"{host}:{self.server_port}"
        self.url = "https://" + self.host

    def __getattr__(self, name):
        return getattr(self.owner, name)

    def handle_error(self, request, client_address):
        self.owner.handle_error(request, client_address)

    def verify_request(self, request, client_address):
        return private(client_address[0]) and not self.retiring.is_set()

    def process_request(self, request, address):
        if not self.slots.acquire(False):
            self.shutdown_request(request)
            return
        super().process_request(request, address)

    def process_request_thread(self, request, address):
        try:
            self._serve_tls(request, address)
        finally:
            self.slots.release()

    def _serve_tls(self, request, address):
        request.settimeout(8)
        try:
            secure = self.tls.wrap_socket(request, server_side=True)
        except OSError:
            request.close()
            return
        with self.active_lock:
            if self.retiring.is_set():
                secure.close()
                return
            self.active.add(secure)
        try:
            super().process_request_thread(secure, address)
        finally:
            with self.active_lock:
                self.active.discard(secure)

    def revoke(self):
        self.retiring.set()
        with self.active_lock:
            for connection in self.active:
                try:
                    connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def service_actions(self):
        if self.owner.retiring.is_set() or time.monotonic() >= self.until:
            self.revoke()

    def run(self):
        self.timeout = .25
        try:
            while not self.retiring.is_set():
                self.handle_request()
                self.service_actions()
        finally:
            self.server_close()

    def paired(self):
        self.until = time.monotonic()+7200


def handle(handler, data):
    owner = handler.server
    if getattr(owner, "device", False) or owner.retiring.is_set():
        return handler.deny()
    try:
        with _LOCK:
            current = getattr(owner, "device_link", None)
            if current and current.retiring.is_set():
                current = None
            action = data.get("action")
            if action == "stop" and current:
                current.revoke()
                current = None
            hosts = addresses() if not current else []
            if action == "start" and not current:
                if data.get("host") not in hosts:
                    return handler.deny()
                current = DeviceServer(owner, data["host"])
                threading.Thread(target=current.run, daemon=True).start()
            owner.device_link = current
            result = {"hosts":hosts}
            if current:
                result.update(url=current.url, fingerprint=current.fingerprint, code=current.boot,
                              remaining=max(0, int(current.until-time.monotonic())))
            handler.json(result)
    except (ImportError, OSError, ValueError):
        handler.json({"error":"device_unavailable"}, 409)
