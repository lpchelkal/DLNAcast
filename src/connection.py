import configparser
import ipaddress
import re
import socket
import subprocess
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, ProxyHandler
import xml.etree.ElementTree as ET

CONFIG = Path(__file__).resolve().parents[1] / 'config/config.ini'
service = 'urn:schemas-upnp-org:service:AVTransport:1'
group = ('239.255.255.250', 1900)

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None

http = build_opener(ProxyHandler({}), NoRedirect())

def settings(path=CONFIG):
    cfg = configparser.ConfigParser(interpolation=None)
    try:
        with path.open(encoding='utf-8-sig') as f:
            cfg.read_file(f)
        section = cfg['tv']
        target = section['target'].lower().removeprefix('uuid:')
        interface = section.get('interface','')
        if re.fullmatch(r'en[0-9]+', interface):
            result = subprocess.run(['/usr/sbin/ipconfig', 'getifaddr', interface],
                                    capture_output=True, text=True)
            if result.returncode or not result.stdout.strip():
                raise SystemExit(f'У {interface} нет IPv4. Проверь подключение MacBook и interface в {path.name}.')
            interface = result.stdout.strip()
        if interface:
            ipaddress.IPv4Address(interface)
        if re.fullmatch(r'[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}', target):
            return None, target, interface
        return str(ipaddress.IPv4Address(target)), None, interface
    except (OSError, configparser.Error, KeyError, ValueError) as error:
        raise SystemExit(f'Проверь {path.name} — нужен один target с IPv4 или UUID. {error}')

def endpoint(location, host, uid):
    if urlsplit(location).scheme != 'http' or urlsplit(location).hostname != host:
        return
    with http.open(location, timeout=2) as response:
        root = ET.fromstring(response.read(1024*1024))
    for device in root.findall('.//{*}device'):
        if uid and device.findtext('{*}UDN','').strip().lower() != 'uuid:'+uid:
            continue
        for item in device.findall('{*}serviceList/{*}service'):
            if item.findtext('{*}serviceType') != service:
                continue
            control = item.findtext('{*}controlURL')
            if not control:
                continue
            url = urljoin(root.findtext('{*}URLBase') or location, control)
            if urlsplit(url).scheme == 'http' and urlsplit(url).hostname == host:
                return url

def discover(path=CONFIG):
    address, uid, interface = settings(path)
    if not interface:
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as route:
            route.connect((address or group[0],1900))
            interface = route.getsockname()[0]
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.IPPROTO_IP,socket.IP_MULTICAST_IF,socket.inet_aton(interface))
        sock.bind((interface,0))
        for _ in range(2):
            seen = set()
            sock.sendto(b'M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: "ssdp:discover"\r\nMX: 1\r\nST: ssdp:all\r\n\r\n',group)
            until = time.monotonic()+3
            while time.monotonic()<until:
                sock.settimeout(max(.01,until-time.monotonic()))
                try:
                    data,(host,_) = sock.recvfrom(8192)
                except socket.timeout:
                    break
                msg = data.decode('latin1')
                if address and address != host:
                    continue
                if uid and 'uuid:'+uid not in msg.lower():
                    continue
                match = re.search(r'(?im)^location:[ \t]*(\S+)',msg)
                if not match or match[1] in seen:
                    continue
                seen.add(match[1])
                try:
                    control = endpoint(match[1],host,uid)
                except (OSError, ET.ParseError, ValueError):
                    continue
                if control:
                    return interface, host, control
    raise SystemExit(f'Телевизор {address or uid} не найден. Проверь config/config.ini, сеть и поддержку DLNA.')
