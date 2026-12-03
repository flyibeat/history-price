"""Create an installer-free sample archive, without copying any instance data."""
import argparse
import hashlib
from pathlib import Path
import sys
import tomllib
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from pricebook.portable import DEFAULT_CONFIG


def package(exe, target, port):
    exe=exe.resolve(strict=True);target=target.resolve()
    if not 1<=port<=65535:raise ValueError('Invalid port')
    config=DEFAULT_CONFIG.replace('port = 8765',f'port = {port}',1).encode('utf-8')
    if tomllib.loads(config.decode())!={'port':port,'public_origin':''}:raise ValueError('Invalid sample configuration')
    target.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(target,'x',compression=zipfile.ZIP_STORED) as out:
        out.write(exe,'PriceBook.exe');out.writestr('data/config.toml',config)
    with zipfile.ZipFile(target) as check:
        if check.testzip() or check.namelist()!=['PriceBook.exe','data/config.toml'] or check.read('data/config.toml')!=config:raise ValueError('Unexpected archive contents')
        with exe.open('rb') as source, check.open('PriceBook.exe') as payload:
            local=hashlib.file_digest(source,'sha256').hexdigest();packed=hashlib.file_digest(payload,'sha256').hexdigest()
        if packed!=local:raise ValueError('Executable digest mismatch')
    print('SAMPLE',target,'PORT',port,'EXE_SHA256',packed)

if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--exe',type=Path,required=True);a.add_argument('--out',type=Path,required=True);a.add_argument('--port',type=int,default=8765);o=a.parse_args();package(o.exe,o.out,o.port)
