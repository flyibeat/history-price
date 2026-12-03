import os
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent

def data_dir():
    return Path(os.environ.get('PRICEBOOK_DATA_DIR') or BASE / '.local').expanduser().resolve()
