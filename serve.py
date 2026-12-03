"""Production WSGI server: traffic from other devices goes through the local proxy."""
import os
from waitress.server import create_server


def run(port=None):
    from pricebook.wsgi import application
    from django.conf import settings
    if port is None:
        port = int(os.environ.get('PRICEBOOK_PORT', '8765'))
    if not 1 <= port <= 65535:raise SystemExit('无效的监听端口。')
    options = dict(host='127.0.0.1', port=port, threads=4, channel_timeout=40,
                   max_request_body_size=128*1024, expose_tracebacks=False)
    if settings.ORIGIN:
        options.update(trusted_proxy='127.0.0.1',trusted_proxy_headers={'x-forwarded-proto'})
    server = create_server(application, **options)
    print(f'Listening on http://127.0.0.1:{port}', flush=True)
    if settings.WEB_SETUP:
        print('买价簿已就绪，请打开 '+(settings.ORIGIN or f'http://127.0.0.1:{port}')+'/ 。保持本窗口运行，关闭即停止。', flush=True)
    try:
        server.run()
    finally:
        server.close()


if __name__ == '__main__':
    run()
