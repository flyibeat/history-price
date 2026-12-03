import os
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

def data_dir():
    if getattr(sys, 'frozen', False):
        # The executable's parent is durable; the one-file resource root is not.
        return Path(sys.executable).resolve().parent / 'data'
    return Path(os.environ.get('PRICEBOOK_DATA_DIR') or BASE / '.local').expanduser().resolve()
