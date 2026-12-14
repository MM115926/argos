"""Use the phone camera from Safari: this PC serves the page over HTTPS and receives the frames."""
import datetime
import ipaddress
import json
import os
import secrets
import socket
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import cv2
import numpy as np

PORT = 8443
MAX_FRAME = 8 * 1024 * 1024
# Outside the project: the private key and the access code live here
STATE = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "panoptes-phone"

PAGE = (Path(__file__).resolve().parent / "phone_page.html").read_text(encoding="utf-8")


def lan_ip():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))  # sends nothing: it only picks the outgoing interface
        except OSError:
            raise SystemExit("This PC is not connected to any network")
        return probe.getsockname()[0]


def access_code():
    path = STATE / "access-code.txt"
    if not path.exists():
        path.write_text(secrets.token_urlsafe(9))
    return path.read_text().strip()


def certificate(ip):
    """Self-signed certificate for the PC's current IP; reused while the IP stays the same."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    cert_path, key_path = STATE / f"{ip}.crt", STATE / f"{ip}.key"
    if not (cert_path.exists() and key_path.exists()):
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, ip)])
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=365))
            .add_extension(x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address(ip))]), critical=False)
            .add_extension(x509.ExtendedKeyUsage(
                [x509.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(key, hashes.SHA256())
        )
        key_path.write_bytes(key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ))
        cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path


class PhoneCamera:
    def __init__(self, ip=None, port=PORT):
        STATE.mkdir(parents=True, exist_ok=True)
        ip = ip or lan_ip()
        path = "/" + access_code()
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(*certificate(ip))
        self.frame = None
        self.results = {"w": 1, "h": 1, "boxes": [], "texts": []}
        self.arrived = threading.Event()
        camera = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            timeout = 30

            def log_message(self, *args):
                pass

            def reply(self, code, body=b"", kind="text/html; charset=utf-8"):
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if secrets.compare_digest(self.path.encode(), path.encode()):
                    self.reply(200, PAGE.encode())
                else:
                    self.reply(404)

            def do_POST(self):
                length = self.headers.get("Content-Length", "")
                valid = secrets.compare_digest(self.path.encode(), (path + "/frame").encode())
                if not valid or not length.isdigit() or not 0 < int(length) <= MAX_FRAME:
                    self.close_connection = True  # an unread body remains
                    return self.reply(400)
                data = np.frombuffer(self.rfile.read(int(length)), np.uint8)
                frame = cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None
                if frame is None:
                    return self.reply(400)
                camera.frame = frame
                camera.arrived.set()
                self.reply(200, json.dumps(camera.results).encode(), "application/json")

        class Server(ThreadingHTTPServer):
            daemon_threads = True
            allow_reuse_address = False

            def get_request(self):
                sock, address = self.socket.accept()
                sock.settimeout(30)
                # The TLS handshake runs in the client thread so it does not block others
                return context.wrap_socket(sock, server_side=True,
                                           do_handshake_on_connect=False), address

            def handle_error(self, request, client_address):
                pass  # Safari drops connections until the certificate is accepted

        try:
            self.server = Server((ip, port), Handler)
        except OSError as error:
            raise SystemExit(f"Cannot open {ip}:{port} (is another detector running?): {error}")
        self.url = f"https://{ip}:{self.server.server_port}{path}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def publish(self, shape, boxes, texts):
        """Detections in 0..1 coordinates so the phone can draw them over its image.

        boxes: (x1, y1, x2, y2, text, BGR color); texts: (corners, text).
        """
        h, w = shape[:2]
        self.results = {
            "w": w,
            "h": h,
            "boxes": [
                [float(x1) / w, float(y1) / h, float(x2) / w, float(y2) / h,
                 label, "#%02x%02x%02x" % color[::-1]]
                for x1, y1, x2, y2, label, color in boxes
            ],
            "texts": [
                [[[float(x) / w, float(y) / h] for x, y in corners], text]
                for corners, text in texts
            ],
        }

    def wait(self):
        self.arrived.wait()

    def read(self):
        """Last received frame; if the phone pauses, repeats the previous one."""
        self.arrived.wait(0.2)
        self.arrived.clear()
        return self.frame
