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
    if sys.argv[1:] == ['--version']:
        print(f'PriceBook v{__version__}', flush=True)
        raise SystemExit(0)
    from pricebook.portable import main
    home = Path(sys.executable).resolve().parent if getattr(sys,'frozen',False) else Path(__file__).resolve().parent
    try:
        main(home)
    except Exception as error:
        print('买价簿未能继续运行：'+str(error),file=sys.stderr,flush=True)
        raise SystemExit(1) from None
