"""抓包引擎：本机 HTTPS 中间人代理，把小程序发出去的请求记下来。

只做三件事：
  1. 现场签发证书 + 装进「当前用户」的根证书库
  2. 把系统代理指到自己，抓 CONNECT 隧道里的请求响应
  3. 把「像人数/像数值」的字段挑出来，供界面一键填配置

界面不在这个文件里，这里只管抓。
"""

from __future__ import annotations

import datetime
import json
import re
import socket
import ssl
import subprocess
import threading
import time
import zlib
from pathlib import Path
from urllib.parse import parse_qsl, urlparse

INTERESTING_KEY = re.compile(r"(count|people|person|current|online|num|total|live|inuse|used|remain)", re.I)
NOISE_KEY = re.compile(r"(price|amount|money|fee|time|date|id|code|status|type|size|len|width|height)", re.I)


# ------------------------------------------------------------------ 证书


def _backend():
    try:
        from cryptography.hazmat.backends import default_backend

        return default_backend()
    except Exception:  # noqa: BLE001
        return None


def _gen_key():
    from cryptography.hazmat.primitives.asymmetric import rsa

    backend = _backend()
    if backend is not None:
        try:
            return rsa.generate_private_key(public_exponent=65537, key_size=2048, backend=backend)
        except TypeError:
            pass
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _load_cert(data):
    from cryptography import x509

    backend = _backend()
    if backend is not None:
        try:
            return x509.load_pem_x509_certificate(data, backend)
        except TypeError:
            pass
    return x509.load_pem_x509_certificate(data)


def _load_key(data):
    from cryptography.hazmat.primitives import serialization

    backend = _backend()
    if backend is not None:
        try:
            return serialization.load_pem_private_key(data, password=None, backend=backend)
        except TypeError:
            pass
    return serialization.load_pem_private_key(data, password=None)


def _sign(builder, key):
    from cryptography.hazmat.primitives import hashes

    backend = _backend()
    if backend is not None:
        try:
            return builder.sign(key, hashes.SHA256(), backend)
        except TypeError:
            pass
    return builder.sign(key, hashes.SHA256())


def _now():
    return datetime.datetime.utcnow()


class CertStore:
    """本地根证书 + 按域名现签的站点证书。"""

    def __init__(self, base: Path) -> None:
        self.base = base
        self.base.mkdir(parents=True, exist_ok=True)
        self.ca_pem = base / "ca.pem"
        self.ca_key = base / "ca.key"
        self.ca_cer = base / "ca.cer"

    def ensure(self) -> None:
        if self.ca_pem.exists() and self.ca_key.exists():
            return
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization
        from cryptography.x509.oid import NameOID

        key = _gen_key()
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, u"GymFlow Capture CA")])
        builder = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(_now() - datetime.timedelta(days=1))
            .not_valid_after(_now() + datetime.timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        )
        cert = _sign(builder, key)
        self.ca_pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        self.ca_key.write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.TraditionalOpenSSL,
                serialization.NoEncryption(),
            )
        )
        self.ca_cer.write_bytes(cert.public_bytes(serialization.Encoding.DER))

    def for_host(self, host: str) -> tuple[str, str]:
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization
        from cryptography.x509.oid import NameOID

        self.ensure()
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", host) or "host"
        cert_path = self.base / "certs" / (safe + ".pem")
        key_path = self.base / "certs" / (safe + ".key")
        if cert_path.exists() and key_path.exists():
            return str(cert_path), str(key_path)

        (self.base / "certs").mkdir(parents=True, exist_ok=True)
        ca_cert = _load_cert(self.ca_pem.read_bytes())
        ca_key = _load_key(self.ca_key.read_bytes())

        key = _gen_key()
        builder = (
            x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)]))
            .issuer_name(ca_cert.subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(_now() - datetime.timedelta(days=1))
            .not_valid_after(_now() + datetime.timedelta(days=365))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        )
        try:
            if re.match(r"^\d+\.\d+\.\d+\.\d+$", host):
                import ipaddress

                san = x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(host))])
            else:
                san = x509.SubjectAlternativeName([x509.DNSName(host)])
            builder = builder.add_extension(san, critical=False)
        except Exception:  # noqa: BLE001
            pass

        cert = _sign(builder, ca_key)
        cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        key_path.write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.TraditionalOpenSSL,
                serialization.NoEncryption(),
            )
        )
        return str(cert_path), str(key_path)

    def install(self) -> bool:
        self.ensure()
        try:
            proc = subprocess.run(
                ["certutil", "-user", "-addstore", "-f", "Root", str(self.ca_cer)],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
        except Exception:  # noqa: BLE001
            return False
        return proc.returncode == 0

    def installed(self) -> bool:
        try:
            proc = subprocess.run(
                ["certutil", "-user", "-store", "Root"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
            return b"GymFlow Capture CA" in proc.stdout
        except Exception:  # noqa: BLE001
            return False

    def uninstall(self) -> None:
        subprocess.run(
            ["certutil", "-user", "-delstore", "Root", "GymFlow Capture CA"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


# ------------------------------------------------------------------ 系统代理


def _reg(name: str, value=None):
    import winreg

    path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
    if value is None:
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_READ)
        except OSError:
            return None
        try:
            return winreg.QueryValueEx(key, name)[0]
        except OSError:
            return None
        finally:
            winreg.CloseKey(key)

    key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE)
    try:
        kind = winreg.REG_DWORD if isinstance(value, int) else winreg.REG_SZ
        winreg.SetValueEx(key, name, 0, kind, value)
    finally:
        winreg.CloseKey(key)


def _notify():
    try:
        import ctypes

        wininet = ctypes.windll.wininet
        wininet.InternetSetOptionW(0, 39, 0, 0)
        wininet.InternetSetOptionW(0, 37, 0, 0)
    except Exception:  # noqa: BLE001
        pass


class SystemProxy:
    """临时把系统代理指到本机，退出时还原。"""

    def __init__(self, base: Path, port: int) -> None:
        self.backup = base / "proxy-backup.json"
        self.port = port

    def on(self) -> None:
        self.backup.parent.mkdir(parents=True, exist_ok=True)
        if not self.backup.exists():
            self.backup.write_text(
                json.dumps(
                    {
                        "ProxyEnable": _reg("ProxyEnable"),
                        "ProxyServer": _reg("ProxyServer"),
                        "ProxyOverride": _reg("ProxyOverride"),
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        _reg("ProxyEnable", 1)
        _reg("ProxyServer", "127.0.0.1:%d" % self.port)
        _reg("ProxyOverride", "<local>")
        _notify()

    def off(self) -> None:
        if not self.backup.exists():
            return
        try:
            data = json.loads(self.backup.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return
        _reg("ProxyEnable", int(data.get("ProxyEnable") or 0))
        if data.get("ProxyServer"):
            _reg("ProxyServer", data["ProxyServer"])
        if data.get("ProxyOverride") is not None:
            _reg("ProxyOverride", data["ProxyOverride"])
        _notify()
        try:
            self.backup.unlink()
        except OSError:
            pass


def port_busy(port: int) -> bool:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.bind(("127.0.0.1", port))
        return False
    except OSError:
        return True
    finally:
        probe.close()


# ------------------------------------------------------------------ HTTP 拆解


def _read_head(sock):
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(65536)
        if not chunk:
            return data, b""
        data += chunk
        if len(data) > 8 * 1024 * 1024:
            break
    head, _, rest = data.partition(b"\r\n\r\n")
    return head, rest


def _parse_head(head):
    text = head.decode("iso-8859-1", "replace")
    lines = text.split("\r\n")
    first = lines[0] if lines else ""
    headers = []
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers.append((k.strip(), v.strip()))
    return first, headers


def _dechunk(body: bytes) -> bytes:
    out = b""
    while True:
        line, _, body = body.partition(b"\r\n")
        if not line:
            break
        try:
            size = int(line.split(b";")[0], 16)
        except ValueError:
            break
        if size == 0:
            break
        out += body[:size]
        body = body[size + 2:]
    return out


def _decode(body: bytes, headers) -> bytes:
    enc = ""
    for k, v in headers:
        if k.lower() == "content-encoding":
            enc = v.lower()
    try:
        if "gzip" in enc:
            return zlib.decompress(body, 16 + zlib.MAX_WBITS)
        if "deflate" in enc:
            return zlib.decompress(body)
    except Exception:  # noqa: BLE001
        pass
    return body


def numeric_leaves(obj, prefix=""):
    out = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            out.extend(numeric_leaves(value, prefix + ("." if prefix else "") + str(key)))
    elif isinstance(obj, list):
        for i, value in enumerate(obj):
            out.extend(numeric_leaves(value, prefix + "[" + str(i) + "]"))
    elif isinstance(obj, bool):
        pass
    elif isinstance(obj, (int, float)):
        out.append((prefix, obj))
    return out


def candidates(text: str) -> list:
    """从响应里挑出「像是个数字指标」的字段，按可疑程度排序。"""
    try:
        payload = json.loads(text)
    except Exception:  # noqa: BLE001
        return []
    scored = []
    for path, value in numeric_leaves(payload):
        leaf = path.split(".")[-1]
        score = 0
        if 0 <= value <= 800:
            score += 2
        if INTERESTING_KEY.search(leaf):
            score += 6
        if NOISE_KEY.search(leaf):
            score -= 4
        if isinstance(value, float) and value != int(value):
            score -= 2
        scored.append((score, path, value))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [{"path": p, "value": v, "score": s} for s, p, v in scored if s > 0][:8]


# ------------------------------------------------------------------ 代理


class CaptureProxy(threading.Thread):
    def __init__(self, certs: CertStore, port: int = 8899, on_record=None):
        threading.Thread.__init__(self)
        self.daemon = True
        self.certs = certs
        self.port = port
        self.on_record = on_record
        self.flows: list = []
        self._lock = threading.Lock()
        self._counter = 0
        self._srv = None

    def run(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", self.port))
        srv.listen(100)
        self._srv = srv
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def stop(self):
        try:
            if self._srv:
                self._srv.close()
        except Exception:  # noqa: BLE001
            pass

    def _handle(self, conn):
        try:
            head, rest = _read_head(conn)
            if not head:
                conn.close()
                return
            first, headers = _parse_head(head)
            parts = first.split(" ")
            if len(parts) < 3:
                conn.close()
                return
            method, target = parts[0], parts[1]

            if method.upper() == "CONNECT":
                host, _, port = target.partition(":")
                port = int(port or 443)
                conn.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                cert, key = self.certs.for_host(host)
                ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                ctx.load_cert_chain(cert, key)
                try:
                    tls = ctx.wrap_socket(conn, server_side=True)
                except Exception:  # noqa: BLE001
                    conn.close()
                    return
                self._tunnel(tls, host, port, True, rest)
            else:
                host = ""
                for k, v in headers:
                    if k.lower() == "host":
                        host = v
                name, _, port = host.partition(":")
                self._tunnel(conn, name, int(port or 80), False, head + b"\r\n\r\n" + rest)
        except Exception:  # noqa: BLE001
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass

    def _tunnel(self, sock, host, port, is_tls, pending):
        data = pending
        client_ctx = ssl.create_default_context()
        try:
            while b"\r\n\r\n" not in data:
                chunk = sock.recv(65536)
                if not chunk:
                    return
                data += chunk
            head, _, data = data.partition(b"\r\n\r\n")
            first, headers = _parse_head(head)
            parts = first.split(" ")
            if len(parts) < 2:
                return
            method, path = parts[0], parts[1]

            length = 0
            for k, v in headers:
                if k.lower() == "content-length":
                    try:
                        length = int(v)
                    except ValueError:
                        length = 0
            while len(data) < length:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                data += chunk
            self._relay(sock, client_ctx, host, port, is_tls, method, path, headers, data[:length])
        finally:
            try:
                sock.close()
            except Exception:  # noqa: BLE001
                pass

    def _relay(self, client, client_ctx, host, port, is_tls, method, path, headers, body):
        out = [method + " " + path + " HTTP/1.1"]
        for k, v in headers:
            if k.lower() in ("proxy-connection", "connection", "accept-encoding", "content-length"):
                continue
            out.append(k + ": " + v)
        out.append("Connection: close")
        out.append("Accept-Encoding: identity")
        if body:
            out.append("Content-Length: " + str(len(body)))
        raw_req = ("\r\n".join(out) + "\r\n\r\n").encode("iso-8859-1") + body

        t0 = time.time()
        try:
            upstream = socket.create_connection((host, port), timeout=20)
            if is_tls:
                upstream = client_ctx.wrap_socket(upstream, server_hostname=host)
            upstream.sendall(raw_req)
            chunks = []
            while True:
                piece = upstream.recv(65536)
                if not piece:
                    break
                chunks.append(piece)
            upstream.close()
            raw_resp = b"".join(chunks)
        except Exception as exc:  # noqa: BLE001
            self._record(host, method, path, headers, body, 0, [], b"", "上游错误: %s" % exc, time.time() - t0)
            try:
                client.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
            except Exception:  # noqa: BLE001
                pass
            return

        try:
            client.sendall(raw_resp)
        except Exception:  # noqa: BLE001
            pass

        head, _, resp_body = raw_resp.partition(b"\r\n\r\n")
        status, resp_headers = 0, []
        if head:
            first, resp_headers = _parse_head(head)
            bits = first.split(" ")
            if len(bits) >= 2 and bits[1].isdigit():
                status = int(bits[1])
        if any(k.lower() == "transfer-encoding" and "chunked" in v.lower() for k, v in resp_headers):
            resp_body = _dechunk(resp_body)
        resp_body = _decode(resp_body, resp_headers)
        self._record(host, method, path, headers, body, status, resp_headers, resp_body, "", time.time() - t0)

    def _record(self, host, method, path, req_headers, req_body, status, resp_headers, resp_body, error, cost):
        text = resp_body.decode("utf-8", "replace")
        item = {
            "id": 0,
            "at": datetime.datetime.now().strftime("%H:%M:%S"),
            "method": method,
            "host": host,
            "path": path,
            "url": "https://" + host + path,
            "status": status,
            "req_headers": dict(req_headers),
            "req_body": req_body.decode("utf-8", "replace")[:4000],
            "resp_text": text[:20000],
            "candidates": candidates(text),
            "cost_ms": int(cost * 1000),
            "error": error,
        }
        with self._lock:
            self._counter += 1
            item["id"] = self._counter
            self.flows.insert(0, item)
            if len(self.flows) > 300:
                self.flows.pop()
        if self.on_record:
            try:
                self.on_record(item)
            except Exception:  # noqa: BLE001
                pass


# ------------------------------------------------------------------ 对外封装


class CaptureSession:
    """把证书、系统代理、代理线程打包成「开始 / 停止」两个动作。"""

    def __init__(self, base: Path, port: int = 8899) -> None:
        self.certs = CertStore(base)
        self.proxy = SystemProxy(base, port)
        self.port = port
        self.engine: CaptureProxy | None = None
        self.error = ""

    # 返回 (是否可以开始, 提示语)
    def preflight(self) -> tuple[bool, str]:
        self.certs.ensure()
        if not self.certs.installed():
            if not self.certs.install() or not self.certs.installed():
                return False, (
                    "装根证书失败。手动装一次：双击 data\\capture\\ca.cer → 安装证书 → "
                    "当前用户 → 受信任的根证书颁发机构"
                )
        if port_busy(self.port):
            return False, "代理端口 %d 被占用，多半是上次没关干净，重启一下程序再试" % self.port
        return True, ""

    def start(self) -> tuple[bool, str]:
        ok, msg = self.preflight()
        if not ok:
            return False, msg
        try:
            self.proxy.on()
        except Exception as exc:  # noqa: BLE001
            return False, "改系统代理失败：%s（可手动在 Windows 设置里填 127.0.0.1:%d）" % (exc, self.port)
        self.engine = CaptureProxy(self.certs, self.port)
        self.engine.start()
        return True, ""

    def stop(self) -> None:
        if self.engine:
            self.engine.stop()
            self.engine = None
        self.proxy.off()
        self.certs.uninstall()

    @property
    def flows(self) -> list:
        return self.engine.flows if self.engine else []


def build_config_from_flow(flow: dict, path: str, root: Path) -> str:
    """把一条抓到的请求翻译成 config.toml，返回写入的 url。"""
    from gymflow.config import load_config
    from gymflow.writer import build_config_toml, save_config

    parsed = urlparse(flow["url"])
    base = "%s://%s%s" % (parsed.scheme, parsed.netloc, parsed.path)
    params = {}
    for k, v in parse_qsl(parsed.query, keep_blank_values=True):
        params[k] = v

    drop = {
        "host", "content-length", "connection", "accept-encoding",
        "proxy-connection", "transfer-encoding",
    }
    headers = {k: v for k, v in flow["req_headers"].items() if k.lower() not in drop}
    headers.setdefault("User-Agent", "Mozilla/5.0")

    store_name, store_id = u"我的数据", "store-001"
    interval, night, ns, ne = 10, 60, 1, 7
    try:
        old = load_config(root / "config.toml")
        store_name = old.store.name
        store_id = old.store.id
        interval = old.interval_minutes
        night = old.night_interval_minutes
        ns, ne = old.night_start_hour, old.night_end_hour
    except Exception:  # noqa: BLE001
        pass

    text = build_config_toml(
        store_name=store_name,
        store_id=store_id,
        interval_minutes=interval,
        night_interval_minutes=night,
        night_start_hour=ns,
        night_end_hour=ne,
        url=base,
        method=flow["method"],
        headers=headers,
        params=params,
        body=flow.get("req_body") or "",
        parse_mode="json_path",
        parse_path=path,
    )
    save_config(root / "config.toml", text)
    return base
