"""Production WSGI server. Loopback is always available; LAN access is opt-in."""
import os
from waitress.server import create_server


def listener_endpoints(listen_host, port):
    addresses = ['127.0.0.1']
    if listen_host != '127.0.0.1':
        addresses.append(listen_host)
    return [f'[{host}]:{port}' if ':' in host else f'{host}:{port}' for host in addresses]


def run(port=None, *, listen_host='127.0.0.1', trusted_proxies=()):
    from pricebook.wsgi import application
    from django.conf import settings
    if port is None:
        port = int(os.environ.get('PRICEBOOK_PORT', '8765'))
    if not 1 <= port <= 65535:
        raise SystemExit('无效的监听端口。')
    endpoints = listener_endpoints(listen_host, port)
    options = dict(listen=' '.join(endpoints), threads=4, channel_timeout=40,
                   max_request_body_size=128*1024, expose_tracebacks=False)
    if trusted_proxies or listen_host != '127.0.0.1':
        if settings.ORIGIN:
            raise ValueError('内网直连和可信反代模式不能同时设置 public_origin。')
        from pricebook.network import mixed_application
        application = mixed_application(trusted_proxies)
        # Our outer WSGI boundary needs the original peer and raw protocol header.
        # No Waitress proxy is trusted; that boundary validates, consumes and strips headers.
        options['clear_untrusted_proxy_headers'] = False
    elif settings.ORIGIN:
        options.update(trusted_proxy='127.0.0.1', trusted_proxy_headers={'x-forwarded-proto'})
    server = create_server(application, **options)
    try:
        print(f'Listening on http://{endpoints[0]}', flush=True)
        for endpoint in endpoints[1:]:
            print(f'内网直连：http://{endpoint}/（HTTP 仅限可信网络）', flush=True)
        if settings.WEB_SETUP:
            if trusted_proxies:
                print('HTTPS 入口：使用 Lucky 已配置的域名；保持本窗口运行，关闭即停止。', flush=True)
            else:
                print('买价簿已就绪，请打开 '+(settings.ORIGIN or f'http://{endpoints[0]}')+'/ 。保持本窗口运行，关闭即停止。', flush=True)
        server.run()
    finally:
        server.close()


if __name__ == '__main__':
    run()
