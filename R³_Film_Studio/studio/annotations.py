"""Timestamped editorial notes on a project-bound source or cut."""
import math
import re
import time


class AnnotationConflict(ValueError):
    pass


class Annotations:
    def __init__(self,store):
        self.db=store.db
        with self.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS annotations (
                id TEXT PRIMARY KEY, project TEXT NOT NULL, media TEXT NOT NULL, at REAL NOT NULL,
                body TEXT NOT NULL, resolved INTEGER NOT NULL DEFAULT 0, rev INTEGER NOT NULL DEFAULT 1,
                created REAL NOT NULL, updated REAL NOT NULL)""")
            db.execute('CREATE INDEX IF NOT EXISTS annotation_film ON annotations(project,media,at)')

    @staticmethod
    def row(row):
        keys=('id','media','at','body','resolved','rev','created','updated')
        data=dict(zip(keys,row))
        data['resolved']=bool(data['resolved'])
        return data

    def list(self,project,media):
        with self.db() as db:
            rows=db.execute('SELECT id,media,at,body,resolved,rev,created,updated FROM annotations WHERE project=? AND media=? ORDER BY at,created',(project,media))
            return [self.row(row) for row in rows]

    def save(self,project,media,body):
        text=body.get('body')
        if not isinstance(text,str) or not 1<=len(text.strip())<=2000:
            raise ValueError('批注需要 1–2,000 个字')
        at=body.get('at')
        if type(at) not in (float,int) or not math.isfinite(at) or not 0<=at<=86400:
            raise ValueError('批注时间无效')
        request=body.get('request_id')
        if not isinstance(request,str) or not re.fullmatch('[0-9a-f-]{32,36}',request):
            raise ValueError('批注提交编号无效')
        text=text.strip();at=round(at,3);now=time.time()
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            prev=db.execute('SELECT project,media,at,body FROM annotations WHERE id=?',(request,)).fetchone()
            if prev is not None and prev!=(project,media,at,text):
                raise AnnotationConflict('该提交编号已经用于另一条批注')
            if prev is None:
                db.execute('INSERT INTO annotations(id,project,media,at,body,created,updated) VALUES(?,?,?,?,?,?,?)',(request,project,media,at,text,now,now))
        return {'items':self.list(project,media)}

    def resolve(self,project,media,body):
        ident=body.get('id');rev=body.get('rev');status=body.get('resolved')
        if not isinstance(ident,str) or type(rev) is not int or type(status) is not bool:
            raise ValueError('批注更新无效')
        with self.db() as db:
            cur=db.execute('UPDATE annotations SET resolved=?,rev=rev+1,updated=? WHERE id=? AND project=? AND media=? AND rev=?',(int(status),time.time(),ident,project,media,rev))
            if cur.rowcount!=1:
                raise AnnotationConflict('批注已经更新，请刷新后重试')
        return {'items':self.list(project,media)}
