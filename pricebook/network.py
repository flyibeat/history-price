"""WSGI boundary for explicit LAN HTTP plus named HTTPS sites on trusted proxies.

Waitress must pass the original socket peer and must not interpret proxy headers
before this boundary. In this mode the front proxy owns the HTTPS hostname routes.
"""
from ipaddress import ip_address
import re

from django.conf import settings
from django.core.handlers.wsgi import WSGIHandler, WSGIRequest
from django.http.request import split_domain_port


_AUTHORITY = 'pricebook.checked_authority'
_HTTPS = 'pricebook.trusted_https'
_LABEL = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z')


def _trusted_peer(value, networks):
    try:
        peer = ip_address(value)
    except ValueError:
        return False
    mapped = getattr(peer, 'ipv4_mapped', None)
    return any(peer in net or (mapped is not None and mapped in net) for net in networks)


def _authority(raw, secure):
    if not isinstance(raw, str) or not raw.isascii() or len(raw) > 260:
        raise ValueError('invalid Host')
    domain, port = split_domain_port(raw)
    if not domain or len(port) > 5:
        raise ValueError('invalid Host')
    number = int(port) if port else (443 if secure else 80)
    if not 1 <= number <= 65535:
        raise ValueError('invalid port')
    raw_name = (raw.rsplit(':', 1)[0] if port else raw).lower()
    if domain.startswith('['):
        if ip_address(domain[1:-1]).version != 6:
            raise ValueError('invalid IPv6 Host')
        literal = True
    else:
        if len(domain) > 253 or not all(_LABEL.fullmatch(s) for s in domain.split('.')):
            raise ValueError('invalid hostname')
        try:
            ip_address(domain)
            literal = True
        except ValueError:
            literal = False
    if not secure and not literal and domain != 'localhost':
        # No client IP filtering: this checks the HTTP *destination*, not the peer.
        raise ValueError('direct requests must address an IP or localhost')
    # Keep a terminal DNS dot distinct; omit only a scheme-default port, as browsers do.
    authority = raw_name if number == (443 if secure else 80) else f'{raw_name}:{number}'
    return authority, str(number)


def _cookie_names():
    for name in (settings.SESSION_COOKIE_NAME, settings.CSRF_COOKIE_NAME):
        yield name, '__Host-pricebook-' + name


class _MixedRequest(WSGIRequest):
    def __init__(self, environ):
        super().__init__(environ)
        self._checked_host = environ[_AUTHORITY]
        if environ[_HTTPS]:
            # Django middleware sees its normal names, but only values from the
            # secure, host-only namespace. Do not accept direct-HTTP cookies here.
            jar = self.COOKIES
            for normal, protected in _cookie_names():
                jar.pop(normal, None)
                if protected in jar:
                    jar[normal] = jar.pop(protected)

    def get_host(self):
        # The outer handler validated this before every view/middleware. No global
        # ALLOWED_HOSTS wildcard and no per-request mutations of Django settings.
        return self._checked_host


class _MixedHandler(WSGIHandler):
    request_class = _MixedRequest

    def __init__(self, networks):
        self.networks = tuple(networks)
        super().__init__()

    def __call__(self, environ, start_response):
        peer_ok = _trusted_peer(environ.get('REMOTE_ADDR', ''), self.networks)
        proto = environ.get('HTTP_X_FORWARDED_PROTO') if peer_ok else None
        for key in tuple(environ):
            if key in ('HTTP_FORWARDED', 'HTTP_X_REAL_IP') or key.startswith('HTTP_X_FORWARDED_'):
                del environ[key]
        try:
            if proto is not None and proto.strip().lower() != 'https':
                raise ValueError('proxy must specify one HTTPS scheme')
            secure = proto is not None
            authority, port = _authority(environ.get('HTTP_HOST', ''), secure)
        except ValueError:
            body = b'Invalid host or proxy scheme.'
            start_response('400 Bad Request', [('Content-Type', 'text/plain; charset=utf-8'),
                           ('Content-Length', str(len(body))), ('Cache-Control', 'no-store')])
            return [body]
        environ[_AUTHORITY] = environ['HTTP_HOST'] = authority
        environ[_HTTPS] = secure
        environ['wsgi.url_scheme'] = 'https' if secure else 'http'
        environ['SERVER_PORT'] = port
        return super().__call__(environ, start_response)

    def get_response(self, request):
        response = super().get_response(request)
        if request.META[_HTTPS]:
            for normal, protected in _cookie_names():
                if normal not in response.cookies:
                    continue
                old = response.cookies.pop(normal)
                response.cookies[protected] = old.value
                cookie = response.cookies[protected]
                cookie.update(old)  # also preserve expiry/max-age on logout
                cookie.update({'secure': True, 'httponly': True, 'path': '/', 'domain': ''})
        return response


def mixed_application(trusted_proxies):
    """Used only for the opt-in mixed transport, after normal Django setup."""
    if settings.ORIGIN or settings.SECURE_PROXY_SSL_HEADER:
        raise ValueError('Mixed transport cannot be combined with legacy proxy settings.')
    return _MixedHandler(trusted_proxies)
