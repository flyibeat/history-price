"""Exercise all book migrations and snapshots using a disposable SQLite database only."""
import os
import sqlite3
import subprocess
from contextlib import closing
import sys
import tempfile
from pathlib import Path

root=Path(__file__).resolve().parents[1]
app=Path(sys.argv[1]).resolve()
scratch=root/'.local'
scratch.mkdir(exist_ok=True)
with tempfile.TemporaryDirectory(dir=scratch) as temp:
    data=Path(temp)/'instance'
    data.mkdir()
    env=dict(os.environ, PRICEBOOK_DATA_DIR=str(data), PRICEBOOK_SECRET_KEY='x'*64,
             PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1')
    def call(*args):
        result=subprocess.run([str(app), '-B', 'manage.py', *args],cwd=root,env=env,
                              capture_output=True,text=True,encoding='utf-8',timeout=60)
        if result.returncode:
            raise RuntimeError(result.stdout+'\n'+result.stderr)
        return result.stdout
    print(call('migrate', 'book', '0001', '--noinput').strip(), flush=True)
    db=data/'ledger.sqlite3'
    with closing(sqlite3.connect(db)) as connection:
        uid=connection.execute("INSERT INTO auth_user(password,last_login,is_superuser,username,first_name,last_name,email,is_staff,is_active,date_joined) VALUES ('x','2025-01-01',0,'old-reader','','','',0,1,'2025-01-01') RETURNING id").fetchone()[0]
        book=connection.execute('INSERT INTO book_notebook(owner_id) VALUES (?) RETURNING id',(uid,)).fetchone()[0]
        samples=[('抽纸','paper',0,'kg',{'packs':24,'sheets':100,'grams':'1200'},2400),
                 ('卷纸','weight',1,'kg',{'grams':'1800','count':18},2520),
                 ('柔顺剂','liquid',0,'mL',{'bottles':1,'per':'500','measure':'mL'},500),
                 ('散装','piece',0,'kg',{'pieces':3},900)]
        import json, uuid
        for name,kind,roll,measure,spec,cents in samples:
            cat=connection.execute('INSERT INTO book_category(book_id,name,name_key,template,roll,measure,archived,version) VALUES (?,?,?,?,?,?,0,1) RETURNING id', (book,name,name,kind,roll,measure)).fetchone()[0]
            connection.execute('INSERT INTO book_purchase(category_id,date,channel,promo,product,entry_key,cents,spec,version) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)',
                               (cat,'2025-01-01','旧店','无活动','',uuid.uuid4().hex,cents,json.dumps(spec,ensure_ascii=False)))
        connection.commit()
        before=connection.execute('SELECT id,category_id,cents,spec FROM book_purchase ORDER BY id').fetchall()
    def snapshot_check(label):
        saved=Path(temp)/(label+'-backup.db'); restored=Path(temp)/(label+'-restored.db')
        call('backup_book',saved);call('restore_book',saved,restored)
        with closing(sqlite3.connect(restored)) as dbcopy:
            assert dbcopy.execute('SELECT id,category_id,cents,spec FROM book_purchase ORDER BY id').fetchall()==before
    snapshot_check("0001")
    print(call('migrate', 'book', '0002', '--noinput').strip(), flush=True)
    snapshot_check("0002")
    print(call('migrate', 'book', '0003', '--noinput').strip(), flush=True)
    with closing(sqlite3.connect(db)) as connection:
        after=connection.execute('SELECT id,category_id,cents,spec,unit,quantity,legacy_quantities FROM book_purchase ORDER BY id').fetchall()
        assert [(row[0],row[1],row[2],row[3]) for row in after]==before
        assert [(row[4],row[5]) for row in after]==[('hundred','24'),('kilo','1.8'),('liter','0.5'),('piece','3')],after
        paper=json.loads(after[0][6]);roll=json.loads(after[1][6]);liquid=json.loads(after[2][6]);piece=json.loads(after[3][6])
        assert paper=={'packs':'24','sheets':'2400','g':'1200'},paper
        assert roll=={'g':'1800','rolls':'18'},roll
        assert liquid=={'bottles':'1','ml':'500'},liquid
        assert piece=={'pieces':'3'},piece
        assert connection.execute('PRAGMA quick_check').fetchall()==[('ok',)]
        assert connection.execute('PRAGMA foreign_key_check').fetchall()==[]
        print('PASS migrated 4 order types: preserved amounts, specs, precise quantities, legacy measurements and DB integrity',flush=True)
    snapshot_check("0003")
    print(call('migrate', 'book', '0004', '--noinput').strip(), flush=True)
    with closing(sqlite3.connect(db)) as connection:
        assert connection.execute('SELECT COUNT(*) FROM book_purchase WHERE deleted_at IS NULL').fetchone()==(4,)
        assert connection.execute('SELECT id,category_id,cents,spec,unit,quantity,legacy_quantities FROM book_purchase ORDER BY id').fetchall()==after
    snapshot_check("0004")
    print("PASS 0001 through 0004: historical orders remain live, snapshots preserve original data",flush=True)
    probe="""
from fractions import Fraction
from book.models import Purchase
from book import pricing as pr
paper=Purchase.objects.select_related('category').get(category__name='抽纸')
roll=Purchase.objects.select_related('category').get(category__name='卷纸')
liquid=Purchase.objects.select_related('category').get(category__name='柔顺剂')
piece=Purchase.objects.select_related('category').get(category__name='散装')
assert pr.rate_for(paper.unit,paper.quantity,paper.cents,'pack',paper.legacy_quantities).value==1
assert pr.rate_for(paper.unit,paper.quantity,paper.cents,'jin',paper.legacy_quantities).value==10
assert pr.rate_for(roll.unit,roll.quantity,roll.cents,'roll',roll.legacy_quantities).value==Fraction(7,5)
assert pr.rate_for(liquid.unit,liquid.quantity,liquid.cents,'kilo',liquid.legacy_quantities).estimated
assert pr.rate_for(piece.unit,piece.quantity,piece.cents,'jin',piece.legacy_quantities) is None
print('PASS historical order comparisons after migration')
"""
    assert 'PASS historical order comparisons after migration' in call('shell','-c',probe)
    print('PASS legacy records remain comparable by recorded old measurements',flush=True)
