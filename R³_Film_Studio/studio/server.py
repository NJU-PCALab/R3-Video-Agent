"""Loopback HTTP service for the independent R³ Film Studio."""
import argparse
import errno
import hmac
import hashlib
import json
import logging
import mimetypes
import os
import re
import secrets
import socket
import sqlite3
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from static_build import BrowserBuild
from annotations import Annotations, AnnotationConflict
from activity import Activity
from screening import PreviewLibrary
from waveform import Waveforms
from hardware import Hardware
from catalog import Catalog
from editor import Editor, EditConflict
from posters import Posters
from production import Production, server_settings
from staging import StagedProjects

WEB = Path(__file__).resolve().parent / 'web'


class Conflict(ValueError):
    pass


class Store:
    def __init__(self, root):
        self.path = root / 'workspace.sqlite'
        with self.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS favorites (id TEXT PRIMARY KEY)')
            db.execute('CREATE TABLE IF NOT EXISTS notes (id TEXT PRIMARY KEY, body TEXT, rev INTEGER)')

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=5)
        try:
            with db:
                yield db
        finally:
            db.close()

    def favorites(self):
        with self.db() as db:
            return [x[0] for x in db.execute('SELECT id FROM favorites')]

    def favorite(self, key, flag):
        if type(flag) is not bool:
            raise ValueError('收藏状态无效')
        with self.db() as db:
            if flag:
                db.execute('INSERT OR IGNORE INTO favorites VALUES (?)', (key,))
            else:
                db.execute('DELETE FROM favorites WHERE id=?', (key,))
        return {'favorite':flag}

    def note(self, key, update=None):
        with self.db() as db:
            if update is not None:
                db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT body,rev FROM notes WHERE id=?',(key,)).fetchone() or ('',0)
            if update is not None:
                body = update.get('body')
                if not isinstance(body,str) or len(body)>20000:
                    raise ValueError('笔记上限为 20,000 字')
                if update.get('rev')!=row[1]:
                    raise Conflict('笔记已在另一窗口更新，请刷新后合并。')
                row = (body,row[1]+1)
                db.execute('INSERT OR REPLACE INTO notes VALUES (?,?,?)',(key,*row))
            return dict(body=row[0],rev=row[1])


def byte_range(value, size):
    if value is None:
        return (0, size-1)
    m = re.fullmatch(r'bytes=(\d*)-(\d*)',value)
    if not m or not any(m.groups()) or len(value)>80 or size==0:
        raise ValueError()
    first,last = m.groups()
    if not first:
        suffix=int(last)
        if suffix==0:
            raise ValueError()
        return max(0,size-suffix),size-1
    start=int(first)
    end=min(int(last),size-1) if last else size-1
    if start>end:
        raise ValueError()
    return start,end


class Studio:
    def __init__(self, data, base, token, media_bin):
        data.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.token=token
        self.workspace=hashlib.sha256(token.encode()).hexdigest()[:24].encode()
        self.started=time.time()
        self.release = 'studio'
        self.build=BrowserBuild(WEB,data)
        self.catalog=Catalog.from_server(base,data/'jobs')
        self.activity=Activity(self.catalog)
        self.hardware=Hardware()
        self.previews=PreviewLibrary(data)
        self.waveforms=Waveforms(data/"waveforms",str(media_bin/"ffmpeg"),str(media_bin/"ffprobe"))
        self.prod=Production(data,server_settings(base))
        self.staged=StagedProjects(data,self.prod)
        self.store=Store(data)
        self.annotations=Annotations(self.store)
        self.posters=Posters(data/'posters',media_bin=media_bin)
        self.editor=Editor(data/'editing',self.catalog.resolve_for,ffmpeg=str(media_bin/'ffmpeg'),ffprobe=str(media_bin/'ffprobe'))


class Handler(BaseHTTPRequestHandler):
    server_version='FilmStudio'
    protocol_version='HTTP/1.1'

    def version_string(self):
        return self.server_version

    def log_message(self,*args):
        # Capability URLs must never be persisted in HTTP logs.
        pass

    @property
    def app(self):
        return self.server.app

    def headers_for(self, code, mime, count, extra=None):
        self.send_response(code)
        if self.command == 'POST' and code >= 400:
            # The request might have been rejected before its body was read.
            self.close_connection = True
            self.send_header('Connection','close')
        self.send_header('Content-Type',mime)
        self.send_header('Content-Length',str(count))
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        extra=dict(extra or {})
        cache=extra.pop('Cache-Control','private, no-cache' if code<400 else 'no-store')
        self.send_header('Cache-Control',cache)
        self.send_header('Content-Security-Policy',"default-src 'self'; img-src 'self' data:; media-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
        for key,value in (extra or {}).items():
            self.send_header(key,value)
        self.end_headers()

    def reply(self,obj,code=200):
        body=json.dumps(obj,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()
        self.headers_for(code,'application/json; charset=utf-8',len(body))
        if self.command!='HEAD':
            self.wfile.write(body)

    def file(self,path,cache=None,*,preview=False):
        if path is None or not path.is_file():
            raise KeyError()
        with path.open('rb') as stream:
            stat=os.fstat(stream.fileno())
            etag=f'"{stat.st_size:x}-{stat.st_mtime_ns:x}"'
            request=self.headers.get('Range')
            if self.headers.get('If-Range') not in (None,etag):
                request=None
            if not request and self.headers.get('If-None-Match')==etag:
                self.send_response(304)
                self.send_header('ETag',etag)
                if cache:
                    self.send_header('Cache-Control',cache)
                self.end_headers()
                return
            try:
                lo,hi=byte_range(request,stat.st_size)
            except ValueError:
                self.headers_for(416,'text/plain',0,{'Content-Range':f'bytes */{stat.st_size}'})
                return
            # The WebKit playback URL limits speculative buffering on SSH tunnels.
            # Keep suffix probes, ordinary media URLs and HEAD representation metadata intact.
            if (preview and self.command=='GET' and request and not request.startswith('bytes=-')
                    and stat.st_size>=16*1024*1024):
                hi=min(hi,lo+256*1024-1)
            length=hi-lo+1
            extra={'Accept-Ranges':'bytes','ETag':etag}
            if cache:
                extra['Cache-Control']=cache
            if request:
                extra['Content-Range']=f'bytes {lo}-{hi}/{stat.st_size}'
            mime=mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
            self.headers_for(206 if request else 200,mime,length,extra)
            if self.command=='HEAD':
                return
            stream.seek(lo)
            while length:
                block=stream.read(min(length,128*1024))
                if not block:
                    self.close_connection=True
                    break
                self.wfile.write(block)
                length-=len(block)

    def dispatch(self):
        path=urlsplit(self.path).path
        parts=path.split('/')
        if len(parts)<3 or not hmac.compare_digest(parts[1].encode(),self.app.token.encode()):
            raise KeyError()
        route=[unquote(x) for x in parts[2:]]
        if any('/' in x or x in ('.','..') or '\x00' in x for x in route):
            raise KeyError()
        if route[0]=='assets' and len(route)==3 and self.command in ('GET','HEAD'):
            return self.file(self.app.build.file(route[1],route[2]),'private, max-age=31536000, immutable')
        if route[0]!='api':
            name=route[0] or 'index.html'
            if self.command not in ('GET','HEAD') or len(route)!=1 or not re.fullmatch(r'[a-z][a-z0-9.-]*\.(?:html|js|css|woff2|ico)',name):
                raise KeyError()
            if name=='index.html':
                page=self.app.build.index.replace(b'<html ', b'<html data-workspace="' + self.app.workspace + b'" ', 1)
                self.headers_for(200,'text/html; charset=utf-8',len(page))
                if self.command!='HEAD':
                    self.wfile.write(page)
                return
            return self.file(self.app.build.file(self.app.build.id,name))
        args=route[1:]
        if self.command=='POST':
            origin=self.headers.get('Origin')
            if self.headers.get('X-Studio-Request')!='1' or (origin and origin!='http://'+self.headers.get('Host','')):
                self.close_connection=True
                return self.reply({'error':'请求来源校验失败'},403)
            if self.headers.get('Transfer-Encoding') or not self.headers.get('Content-Type','').startswith('application/json'):
                self.close_connection=True
                return self.reply({'error':'需要 JSON 请求'},415)
            size=int(self.headers.get('Content-Length','-1'))
            if not 0 <= size <= 1024*1024:
                self.close_connection=True
                return self.reply({'error':'请求长度无效'},413)
            body=json.loads(self.rfile.read(size))
            if not isinstance(body,dict):
                raise ValueError('请求格式无效')
            return self.reply(self.change(args,body))
        return self.read_api(args)

    def project(self,i):
        if self.app.catalog.get(i) is None:
            raise KeyError()

    def events(self,i):
        self.project(i)
        hub=self.app.activity
        if not hub.open(i):
            return self.reply({'error':'实时连接已满，请稍后重试'},503)
        try:
            self.send_response(200)
            self.send_header('Content-Type','text/event-stream; charset=utf-8')
            self.send_header('Cache-Control','no-store')
            self.send_header('Connection','close')
            self.send_header('X-Accel-Buffering','no')
            self.end_headers()
            self.close_connection=True
            if self.command=='HEAD':
                return
            self.wfile.write(b'retry: 3500\n\n')
            self.wfile.flush()
            previous=None
            until=time.monotonic()+300
            stopping=getattr(self.server,'draining',None)
            while time.monotonic()<until and not (stopping and stopping.is_set()):
                value=hub.next(i,previous)
                packet=b': keepalive\n\n' if value==previous else ('data: '+value+'\n\n').encode()
                self.wfile.write(packet)
                self.wfile.flush()
                previous=value
        finally:
            hub.close(i)

    def read_api(self,a):
        app=self.app
        if a==['health']:
            return self.reply({'ok':True,'started':app.started,'time':time.time(),'build':app.build.id})
        if a==['exports']:
            return self.reply({'items':app.editor.published(app.catalog)})
        if a==['library']:
            rows=[row for row in app.catalog.list()]
            return self.reply({'items':rows,'favorites':app.store.favorites()})
        if a==['library','latest']:
            rows=app.catalog.screening_library()
            app.posters.prewarm(rows[:8],app.catalog)
            return self.reply({'items':rows,'favorites':app.store.favorites()})
        if a==['hardware']:
            return self.reply(app.hardware.snapshot())
        if len(a)==2 and a[0]=='watch':
            return self.events(a[1])
        if a==['options']:
            return self.reply(app.prod.options())
        if a==['jobs']:
            jobs = [job for job in app.prod.list_jobs()]
            return self.reply({'jobs':jobs})
        if a==['staged']:
            return self.reply(app.staged.list())
        if len(a)==2 and a[0]=='staged':
            return self.reply(app.staged.get(a[1]))
        if len(a)==4 and a[0]=='staged' and a[2]=='images':
            return self.file(app.staged.media(a[1],a[3]),'private, max-age=300')
        if len(a)==2:
            k,i=a
            if k=='projects':
                d=app.catalog.detail(i)
                if d is None:
                    raise KeyError()
                if d.get('final') and not d.get('seconds'):
                    d['seconds']=app.posters.duration(i,app.catalog,d['final'])
                return self.reply(d)
            if k=='media':
                return self.file(app.catalog.resolve_media(i))
            if k=='play':
                src=app.catalog.resolve_media(i)
                if src is None or src.suffix.lower() not in {'.mp4','.mov','.webm'}:
                    raise KeyError()
                return self.file(src,preview=True)
            if k=='jobs':
                if i=='archived':
                    return self.reply({'jobs':app.prod.list_jobs(archived=True)})
                return self.reply(app.prod.get(i))
            if k=='edits':
                self.project(i)
                return self.reply(app.editor.status(i))
            if k=='notes':
                self.project(i)
                return self.reply(app.store.note(i))
        if len(a)==3 and a[0]=='markers':
            if not app.catalog.resolve_for(a[1],a[2]):
                raise KeyError()
            return self.reply({'items':app.annotations.list(a[1],a[2])})
        if len(a)==4 and a[0]=='edits' and a[2]=='draft' and re.fullmatch('[1-9][0-9]{0,7}',a[3]):
            self.project(a[1])
            return self.reply(app.editor.draft(a[1],int(a[3])))
        if len(a) in (3,4) and a[0]=='screening':
            src=app.catalog.resolve_for(a[1],a[2])
            if src is None:
                raise KeyError()
            if len(a)==3:
                info=app.previews.info(a[1],a[2],src)
                return self.reply({'available':bool(info),**(info or {})})
            if a[3]=='play':
                return self.file(app.previews.file(a[1],a[2],src))
            raise KeyError()
        if len(a)==3 and a[0]=='waveform':
            src=app.catalog.resolve_for(a[1],a[2])
            if src is None or src.suffix.lower() not in {'.mp4','.mov','.webm','.wav','.m4a','.mp3','.ogg','.flac'}:
                raise KeyError()
            return self.reply(app.waveforms.get(src))
        if len(a)==3 and a[0]=='still':
            return self.file(app.posters.thumbnail(a[1],app.catalog,384,a[2]),'private, max-age=300')
        if len(a)==3 and a[0]=='poster' and a[2] in ('640','1280'):
            return self.file(app.posters.thumbnail(a[1],app.catalog,int(a[2])),'private, max-age=60')
        if len(a)==4 and a[0]=='evidence':
            if not re.fullmatch(r'[1-9][0-9]{0,3}',a[3]):
                raise KeyError()
            doc=app.catalog.evidence(a[1],a[2],int(a[3]))
            if not doc:
                raise KeyError()
            return self.reply(doc)
        if len(a)==5 and a[0]=='jobs' and a[2]=='takes' and re.fullmatch(r'[1-9][0-9]?',a[4]):
            from take_review import preview
            return self.file(preview(app.prod.folder(a[1]),app.prod.runs/a[1],a[3],int(a[4])))
        if len(a)==4 and a[0]=='edits' and a[2] in ('media','play'):
            self.project(a[1])
            return self.file(app.editor.media(a[1],a[3]),preview=a[2]=='play')
        raise KeyError()

    def change(self,a,b):
        app=self.app
        if a==['providers']:
            import llm_settings
            host=self.headers.get('Host','')
            if not re.fullmatch(r'(?:localhost|127[.]0[.]0[.]1|\[::1\])(?::[0-9]{1,5})?',host) or self.headers.get('Origin')!='http://'+host:
                raise ValueError('请在本机工作台管理密钥。')
            return llm_settings.update(app.prod.data,b)
        if a==['jobs']:
            return app.prod.create(b)
        if a==['staged']:
            return app.staged.create(b)
        if len(a)==3 and a[0]=='staged' and a[2]=='video':
            return app.staged.change(a[1],None,'video',b)
        if len(a)==4 and a[0]=='staged' and a[3] in ('prompt','generate','edit','approve','review'):
            return app.staged.change(a[1],a[2],a[3],b)
        if len(a)==4 and a[0]=='markers' and a[3] in ('add','resolve'):
            if not app.catalog.resolve_for(a[1],a[2]):
                raise KeyError()
            operation=app.annotations.save if a[3]=='add' else app.annotations.resolve
            return operation(a[1],a[2],b)
        if len(a)==2 and a[0] in ('favorites','notes'):
            self.project(a[1])
            if a[0]=='favorites':
                return app.store.favorite(a[1],b.get('favorite'))
            return app.store.note(a[1],b)
        if len(a)==3:
            k,i,action=a
            if k=='jobs' and action in ('start','select','pick','pause','resume','update','archive','restore'):
                return app.prod.action(i,action,b)
            if k=='edits':
                self.project(i)
                if action=='submit':
                    return app.editor.submit(i,b.get('clips'),base=b.get('base'),request_id=b.get('request_id'),title=b.get('title',''),style=b.get('style','original'))
                if action=='checkout':
                    return app.editor.checkout(i,b.get('version'),b.get('base'))
                if action=='draft':
                    return app.editor.save_draft(i,b)
                if action=='archive':
                    return app.editor.archive(i,b.get('version'),b.get('archived'))
                if action=='cancel':
                    return app.editor.cancel(i,b.get('job_id'))
        raise KeyError()

    def handle_request(self):
        try:
            self.dispatch()
        except (BrokenPipeError,ConnectionResetError,socket.timeout):
            self.close_connection=True
        except OSError as error:
            if error.errno in (errno.ENOSPC,errno.EDQUOT):
                self.reply({'error':'服务器存储空间或写入配额已用尽，请释放空间后重试。'},507)
            else:
                logging.exception('Studio I/O failed')
                self.reply({'error':'服务器读写暂时不可用'},500)
        except KeyError:
            self.reply({'error':'找不到此页面、项目或媒体'},404)
        except (EditConflict,Conflict,AnnotationConflict,RuntimeError) as error:
            self.reply({'error':str(error)[:300]},409)
        except (UnicodeError,json.JSONDecodeError,TypeError):
            self.reply({'error':'输入格式无效'},400)
        except ValueError as error:
            self.reply({'error':str(error)[:300]},400)
        except Exception:
            logging.exception('Studio request failed')
            self.reply({'error':'服务器暂时无法完成操作'},500)

    do_GET=do_HEAD=do_POST=handle_request


class Server(ThreadingHTTPServer):
    daemon_threads=True
    request_queue_size=64
    def get_request(self):
        conn,addr=super().get_request()
        conn.settimeout(40)
        return conn,addr


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--base',type=Path,required=True)
    parser.add_argument('--data',type=Path,required=True)
    parser.add_argument('--port',type=int,default=7860)
    args=parser.parse_args()
    os.umask(0o077)
    args.data.mkdir(parents=True,exist_ok=True)
    tokenfile=args.data/'access'
    if not tokenfile.exists():
        with tokenfile.open('x') as f:
            f.write(secrets.token_urlsafe(30))
    import shutil
    if tokenfile.is_symlink() or tokenfile.stat().st_mode & 0o077 or not re.fullmatch(r'[A-Za-z0-9_-]{32,}',tokenfile.read_text().strip()):
        raise RuntimeError('Invalid private access file')
    app=Studio(args.data,args.base,tokenfile.read_text().strip(),Path(shutil.which('ffmpeg') or '/usr/bin/ffmpeg').parent)
    print('Film Studio ready. Private access token stored in',tokenfile,flush=True)
    from service_socket import serve_http
    serve_http(Server,Handler,('127.0.0.1',args.port),app,args.data)


if __name__=='__main__':
    main()
