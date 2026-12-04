"""In-process checks of the HTTP/proxy boundary; no live network or instance."""
from http.cookies import SimpleCookie
from ipaddress import ip_network
import json

from django.conf import settings
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.test import RequestFactory, TestCase, override_settings
from django.urls import path
from pricebook.network import mixed_application


def probe(request):
    previous = request.session.get('visits', 0)
    request.session['visits'] = previous + 1
    result = JsonResponse(dict(host=request.get_host(), port=request.get_port(), secure=request.is_secure(),
                               peer=request.META['REMOTE_ADDR'], visits=previous + 1, csrf=get_token(request),
                               forwarded=any(k.startswith('HTTP_X_FORWARDED_') or k=='HTTP_FORWARDED' for k in request.META)))
    return result


def end_visit(request):
    request.session.flush()
    return JsonResponse({'ended': True})


urlpatterns = [path('probe/', probe), path('end/', end_visit)]


@override_settings(ROOT_URLCONF=__name__, ORIGIN='', SECURE_PROXY_SSL_HEADER=None,
                   SECURE_SSL_REDIRECT=False, CSRF_TRUSTED_ORIGINS=[], CSRF_COOKIE_SECURE=False,
                   SESSION_COOKIE_SECURE=False)
class MixedTransport(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.app = mixed_application(tuple(ip_network(s) for s in ('192.0.2.5', '2001:db8:10::/64')))

    def call(self, host, peer='198.51.100.7', proto=None, origin=None, token=None, jar=None, path='/probe/', extra=None):
        args = dict(HTTP_HOST=host, REMOTE_ADDR=peer)
        if proto is not None: args['HTTP_X_FORWARDED_PROTO'] = proto
        if origin is not None: args['HTTP_ORIGIN'] = origin
        if token is not None: args['HTTP_X_CSRFTOKEN'] = token
        if jar: args['HTTP_COOKIE'] = '; '.join(f'{k}={v.value}' for k, v in jar.items())
        if extra: args.update(extra)
        request = self.factory.post(path, {'visit':'test'}, **args) if token is not None else self.factory.get(path, **args)
        status_headers=[]
        response = self.app(request.environ, lambda status, headers: status_headers.extend((status,headers)))
        try: raw=b''.join(response)
        finally:
            if hasattr(response,'close'): response.close()
        status, headers=status_headers; code=int(status[:3]); cookies=SimpleCookie()
        for k,v in headers:
            if k.lower()=='set-cookie': cookies.load(v)
        return code, json.loads(raw) if code==200 else {}, cookies

    def test_direct_source_is_unrestricted_and_forwarding_metadata_is_not_used(self):
        for peer in ('198.51.100.33','203.0.113.9','2001:db8:40::b'):
            with self.subTest(peer=peer):
                code,r,c=self.call('192.0.2.10:8765',peer,'https',extra={'HTTP_X_FORWARDED_FOR':'192.0.2.5','HTTP_X_FORWARDED_HOST':'other.example.invalid','HTTP_FORWARDED':'proto=https'})
                self.assertEqual(code,200);self.assertFalse(r['secure']);self.assertFalse(r['forwarded'])
                self.assertEqual(r['host'],'192.0.2.10:8765');self.assertEqual(r['peer'],peer)
                self.assertIn(settings.SESSION_COOKIE_NAME,c);self.assertFalse(c[settings.SESSION_COOKIE_NAME]['secure'])
        self.assertEqual(self.call('[2001:db8:20::1]:8765')[0],200)
        self.assertEqual(self.call('localhost:8765')[0],200)
        self.assertEqual(self.call('not-a-direct-ip.example.invalid')[0],400)

    def test_trust_uses_real_peer_and_preserves_each_external_authority(self):
        for host,peer,expected,port in [('first.example.invalid:443','192.0.2.5','first.example.invalid','443'),
                                        ('second.example.invalid:9443','2001:db8:10::8','second.example.invalid:9443','9443'),
                                        ('first.example.invalid:8443','::ffff:192.0.2.5','first.example.invalid:8443','8443')]:
            with self.subTest(host=host,peer=peer):
                code,r,c=self.call(host,peer,'https',extra={'HTTP_X_FORWARDED_HOST':'ignored.example.invalid','HTTP_X_FORWARDED_FOR':'203.0.113.11'})
                self.assertEqual(code,200);self.assertTrue(r['secure']);self.assertEqual((r['host'],r['port'],r['peer'],r['forwarded']),(expected,port,peer,False))
                self.assertEqual(set(c),{'__Host-pricebook-'+settings.SESSION_COOKIE_NAME,'__Host-pricebook-'+settings.CSRF_COOKIE_NAME})
                for morsel in c.values():
                    self.assertTrue(morsel['secure'] and morsel['httponly']);self.assertEqual(morsel['domain'],'');self.assertEqual(morsel['path'],'/')
        self.assertEqual(self.call('first.example.invalid','192.0.2.6','https')[0],400)
        self.assertEqual(self.call('first.example.invalid','2001:db8:11::1','https')[0],400)
        self.assertFalse(self.call('127.0.0.1','192.0.2.5')[1]['secure'])

    def test_rejects_ambiguous_protocol_and_invalid_host_before_serving(self):
        for host,proto in [('bad host','https'),('example.invalid:99999','https'),('::1:8765','https'),
                           ('[bad::bad::bad]','https'),('first.example.invalid','https,http'),('first.example.invalid','http')]:
            with self.subTest(host=host,proto=proto): self.assertEqual(self.call(host,'192.0.2.5',proto)[0],400)

    def test_each_domain_and_port_keeps_its_own_csrf_origin(self):
        for host in ('one.example.invalid:8443','two.example.invalid:9443'):
            code,r,jar=self.call(host,'192.0.2.5','https');self.assertEqual(code,200)
            kwargs=dict(host=host,peer='192.0.2.5',proto='https',token=r['csrf'],jar=jar)
            self.assertEqual(self.call(**kwargs,origin='https://'+host)[0],200)
            self.assertEqual(self.call(**kwargs,origin='https://'+host.split(':')[0]+':9444')[0],403)
            self.assertEqual(self.call(**kwargs,origin='https://outside.example.invalid')[0],403)
        code,r,jar=self.call('192.0.2.10:8765');self.assertEqual(code,200)
        self.assertEqual(self.call('192.0.2.10:8765',token=r['csrf'],jar=jar,origin='http://192.0.2.10:8765')[0],200)

    def test_cookie_namespaces_and_logout_are_per_transport(self):
        host='192.0.2.10:8765'; proxy=dict(peer='192.0.2.5',proto='https')
        code,direct,plain=self.call(host);self.assertEqual((code,direct['visits']),(200,1))
        code,proxied,protected=self.call(host,jar=plain,**proxy);self.assertEqual((code,proxied['visits']),(200,1))
        self.assertEqual(self.call(host,jar=plain)[1]['visits'],2)
        self.assertEqual(self.call(host,jar=protected,**proxy)[1]['visits'],2)
        self.assertEqual(self.call(host,jar=protected)[1]['visits'],1)
        # Ordinary logout must expire the same secure, host-only cookie that was issued.
        status,_,expired=self.call(host,jar=protected,token=proxied['csrf'],origin='https://'+host,path='/end/',**proxy)
        sid=expired['__Host-pricebook-'+settings.SESSION_COOKIE_NAME]
        self.assertEqual(status,200);self.assertEqual(str(sid['max-age']),'0');self.assertTrue(sid['secure']);self.assertEqual(sid['path'],'/')
