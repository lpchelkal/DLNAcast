from ui.i18n import tr
import configparser
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from http.client import HTTPException
import ipaddress
import re
import socket
import subprocess
import time
from pathlib import Path
from paths import PROJECT_ROOT
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler
import xml.etree.ElementTree as ET

CONFIG = PROJECT_ROOT / 'config/config.ini'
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
                raise SystemExit(tr('{} has no IPv4 address. Check your MacBook connection and the interface setting in {}.', interface, path.name))
            interface = result.stdout.strip()
        if interface:
            ipaddress.IPv4Address(interface)
        if re.fullmatch(r'[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}', target):
            return None, target, interface
        return str(ipaddress.IPv4Address(target)), None, interface
    except (OSError, configparser.Error, KeyError, ValueError) as error:
        raise SystemExit(tr('Check {}. Specify one target using an IPv4 address or UUID. {}', path.name, error))

@dataclass(frozen=True)
class Renderer:
    interface: str
    host: str
    uid: str
    name: str
    manufacturer: str
    model: str
    control: str
    manager: str
    actions: str

    @property
    def target(self):
        return self.uid or self.host


class NotFound(Exception):
    pass


manager_service = 'urn:schemas-upnp-org:service:ConnectionManager:1'
NETWORK_ERRORS = (OSError, HTTPException, ET.ParseError, ValueError)


def xml(request):
    with http.open(request, timeout=2) as response:
        return ET.fromstring(response.read(1024 * 1024))


def renderers(location, host, interface, uid=None):
    def safe_url(url):
        parsed = urlsplit(url)
        return (parsed.scheme == 'http' and parsed.hostname == host
                and parsed.username is None and parsed.port != 0)

    if not safe_url(location):
        return
    root = xml(location)
    base = root.findtext('{*}URLBase') or location
    for device in root.findall('.//{*}device'):
        def field(name):
            return ' '.join(device.findtext('{*}' + name, '').split())[:100]

        identifier = field('UDN').lower().removeprefix('uuid:')
        if not re.fullmatch(r'[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}', identifier):
            identifier = ''
        if uid and identifier != uid:
            continue
        control = manager = actions = ''
        for item in device.findall('{*}serviceList/{*}service'):
            def endpoint(name):
                value = item.findtext('{*}' + name, '').strip()
                url = urljoin(base, value)
                return url if value and safe_url(url) else ''

            kind = item.findtext('{*}serviceType', '').rsplit(':', 1)[0]
            if kind == service.rsplit(':', 1)[0]:
                control, actions = endpoint('controlURL'), endpoint('SCPDURL')
            elif kind == manager_service.rsplit(':', 1)[0]:
                manager = endpoint('controlURL')
        if control:
            yield Renderer(interface, host, identifier, field('friendlyName') or host,
                           field('manufacturer'), (field('modelName') + ' ' + field('modelNumber')).strip(),
                           control, manager, actions)


def capabilities(tv):
    sink, actions = '', set()
    if tv.manager:
        body = (f'<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
                f's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
                f'<s:Body><u:GetProtocolInfo xmlns:u="{manager_service}"/></s:Body></s:Envelope>')
        req = Request(tv.manager, body.encode(), {'Content-Type': 'text/xml; charset="utf-8"',
                      'SOAPAction': f'"{manager_service}#GetProtocolInfo"'})
        try:
            sink = xml(req).findtext('.//{*}Sink', '')
        except NETWORK_ERRORS:
            pass
    if tv.actions:
        try:
            actions = {a.text for a in xml(tv.actions).findall('.//{*}action/{*}name') if a.text}
        except NETWORK_ERRORS:
            pass
    return sink, actions


def active_interfaces():
    """Enumerate physical macOS network ports even when a VPN owns the default route."""
    ports = {}
    if Path('/usr/sbin/ipconfig').is_file():
        for _, name in socket.if_nameindex():
            if re.fullmatch(r'en[0-9]+', name):
                result = subprocess.run(['/usr/sbin/ipconfig', 'getifaddr', name],
                                        capture_output=True, text=True)
                if result.returncode == 0 and result.stdout.strip():
                    ports[result.stdout.strip()] = name
    return ports


def scan(address=None, uid=None, interface=''):
    ports = [] if interface else list(active_interfaces())
    if not ports:
        yield from scan_port(address, uid, interface)
    elif len(ports) == 1:
        yield from scan_port(address, uid, ports[0])
    else:
        def search(port):
            try:
                return list(scan_port(address, uid, port))
            except OSError:
                return []
        with ThreadPoolExecutor(max_workers=4) as pool:
            for task in as_completed([pool.submit(search, port) for port in ports]):
                yield from task.result()


def scan_port(address, uid, interface):
    if not interface:
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as route:
            route.connect((address or group[0],1900))
            interface = route.getsockname()[0]
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.IPPROTO_IP,socket.IP_MULTICAST_IF,socket.inet_aton(interface))
        sock.bind((interface,0))
        for _ in range(2 if address or uid else 1):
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
                if not match or (host, match[1]) in seen:
                    continue
                seen.add((host, match[1]))
                try:
                    for renderer in renderers(match[1], host, interface, uid):
                        yield renderer
                        if address or uid:
                            return
                except NETWORK_ERRORS:
                    continue


def discover(path=CONFIG):
    address, uid, interface = settings(path)
    try:
        for tv in scan(address, uid, interface):
            return tv.interface, tv.host, tv.control
    except OSError as exc:
        raise NotFound(str(exc)) from exc
    raise NotFound(tr('TV {} not found.', address or uid))
