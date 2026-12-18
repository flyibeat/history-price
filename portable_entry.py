"""No-argument portable executable entry. No service registration or system install."""
from multiprocessing import freeze_support
from pathlib import Path
import sys

if __name__=='__main__':
    freeze_support()
    # Redirected Windows streams can default to an ANSI code page without Chinese.
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and not stream.isatty():
            stream.reconfigure(encoding='utf-8', errors='backslashreplace')
    import signal
    if hasattr(signal, 'SIGBREAK'):
        signal.signal(signal.SIGBREAK, signal.default_int_handler)
    from pricebook import __version__
    args = sys.argv[1:]
    if args not in ([], ['--version'], ['--reset-owner-password']):
        # Never fall through to main(): a typo must not silently start a server.
        print('未知或多余的命令行参数。', file=sys.stderr, flush=True)
        print('买价簿不带参数启动；只支持单独使用 --version 或 --reset-owner-password。', file=sys.stderr, flush=True)
        print('重置管理员密码请运行 PriceBook.exe --reset-owner-password（不要加其他参数）。', file=sys.stderr, flush=True)
        raise SystemExit(1)
    if args == ['--version']:
        print(f'PriceBook v{__version__}', flush=True)
        raise SystemExit(0)
    if args == ['--reset-owner-password']:
        # Console-only recovery for this instance. Never starts the web server.
        from pricebook.portable import reset_owner_password
        home = Path(sys.executable).resolve().parent if getattr(sys,'frozen',False) else Path(__file__).resolve().parent
        try:
            code = reset_owner_password(home)
        except KeyboardInterrupt:
            print('已取消，密码未修改。', file=sys.stderr, flush=True)
            raise SystemExit(1) from None
        except Exception as error:
            print('买价簿未能重置管理员密码：'+str(error), file=sys.stderr, flush=True)
            raise SystemExit(1) from None
        raise SystemExit(code)
    from pricebook.portable import main
    home = Path(sys.executable).resolve().parent if getattr(sys,'frozen',False) else Path(__file__).resolve().parent
    try:
        main(home)
    except Exception as error:
        print('买价簿未能继续运行：'+str(error),file=sys.stderr,flush=True)
        raise SystemExit(1) from None
