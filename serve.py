"""Production WSGI server: traffic from other devices goes through the local proxy."""
import os
from waitress.server import create_server
from pricebook.wsgi import application

if __name__ == '__main__':
    port = int(os.environ.get('PRICEBOOK_PORT','8765'))
    if not 1 <= port <= 65535:raise SystemExit('无效的监听端口。')
    options = dict(host='127.0.0.1', port=port, threads=4, channel_timeout=40,
                   max_request_body_size=128*1024, expose_tracebacks=False)
    if os.environ.get('PRICEBOOK_PUBLIC_ORIGIN'):
        options.update(trusted_proxy='127.0.0.1',trusted_proxy_headers={'x-forwarded-proto'})
    server = create_server(application, **options)
    print(f'Listening on http://127.0.0.1:{port}', flush=True)
    try:
        server.run()
    finally:
        server.close()
