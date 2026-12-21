"""Reviewable screenplay, storyboard and image stages, independent of automatic film jobs."""
from copy import deepcopy
from functools import lru_cache
import hashlib
import logging
import os
from pathlib import Path
import re
import secrets
import subprocess
import tempfile
import time

from production import fingerprint, locked, owner_live, read, source_input, write


STAGES = ('screenplay', 'storyboard', 'assets')
PROJECT_ID = re.compile(r'stage_[a-f0-9]{32}')
TOKEN = re.compile(r'[a-zA-Z0-9_-]{12,96}')
DIGEST = re.compile(r'[a-f0-9]{64}')
DEFAULT_PROMPTS = {
    'screenplay': '围绕人物的选择、阻力和代价展开，用可拍的动作与自然对白写出转折和结尾。',
    'storyboard': '按观众需要看到的动作、听到的台词和人物反应安排景别、切点与时长。',
    'assets': '统一人物身份、服装、场景空间和道具状态，让每张图都能作为正式镜头的参考。',
}
IMAGE_SUFFIXES = {'.jpeg', '.jpg', '.png', '.webp'}
PRIVATE_KEY = re.compile(r'(^_|(^|_)(path|paths|file|files|directory|directories|dir|root|'
                         r'credential|credentials|authorization|token|secret|password|api_key|'
                         r'endpoint|runtime|config|log|argv|provider_response)($|_))', re.I)
PRIVATE_VALUE = re.compile(r'(?:/mnt/|/Users/|/home/|/private/(?:tmp|var)/|file://|'
                           r'Bearer [A-Za-z0-9._=-]{12,}|sk-[A-Za-z0-9_-]{15,})', re.I)


def message(raw, default):
    value = str(raw or '').strip()
    if not value or PRIVATE_VALUE.search(value) or 'Traceback' in value:
        return default
    return value[:300]


def text_input(value, limit, label):
    if not isinstance(value, str) or len(value) > limit or '\0' in value:
        raise ValueError(f'{label}格式或长度无效。')
    return value.strip()


def public_text(value):
    if isinstance(value, dict):
        return {k: public_text(v) for k, v in value.items() if not PRIVATE_KEY.search(k)}
    if isinstance(value, list):
        return [public_text(x) for x in value]
    if isinstance(value, str) and PRIVATE_VALUE.search(value):
        return '［内部记录］'
    return value


def restore_private(original, edited):
    """Keep hidden execution fields attached to their original object during a public edit."""
    if edited == public_text(original):
        return deepcopy(original)
    if isinstance(original, dict) and isinstance(edited, dict):
        merged = {k: deepcopy(v) for k, v in original.items() if PRIVATE_KEY.search(k)}
        for key, value in edited.items():
            merged[key] = restore_private(original[key], value) if key in original else value
        return merged
    if isinstance(original, list) and isinstance(edited, list):
        keyed = {item['id']: item for item in original if isinstance(item, dict) and isinstance(item.get('id'), str)}
        items = []
        for i, item in enumerate(edited):
            if isinstance(item, dict) and isinstance(item.get('id'), str):
                before = keyed.get(item['id'])
            else:
                before = original[i] if i < len(original) else None
            items.append(restore_private(before, item) if before is not None else item)
        return items
    return edited


def public_image_key(project_id, image):
    return fingerprint([project_id, image['id'], image['sha256']])


def file_identity(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


@lru_cache(maxsize=512)
def image_digest(path, identity):
    with path.open('rb') as fp:
        if file_identity(os.fstat(fp.fileno())) != identity:
            return None
        header = fp.read(16)
        if not (header.startswith((b'\x89PNG\r\n\x1a\n', b'\xff\xd8\xff')) or
                header[:4] == b'RIFF' and header[8:12] == b'WEBP'):
            return None
        checksum = hashlib.sha256(header)
        for chunk in iter(lambda: fp.read(1024 * 1024), b''):
            checksum.update(chunk)
        return checksum.hexdigest() if file_identity(os.fstat(fp.fileno())) == identity else None


def image_file(project, image):
    """Serve only original generated image files inside this project's own operation runs."""
    raw = image.get('path')
    if not isinstance(raw, str) or not DIGEST.fullmatch(str(image.get('sha256', ''))):
        return None
    path = Path(raw)
    if not path.is_absolute():
        path = project / path
    try:
        path = path.resolve(strict=True)
        path.relative_to(project / 'ops')
        if path.suffix.lower() not in IMAGE_SUFFIXES or not path.is_file():
            return None
        if image_digest(path, file_identity(path.stat())) != image['sha256']:
            return None
        return path
    except (OSError, ValueError):
        return None


class StagedProjects:
    def __init__(self, data, production, worker=None):
        self.root = Path(data).resolve() / 'staged'
        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.prod = production
        self._worker = worker

    @property
    def worker(self):
        if self._worker is None:
            import staged_worker
            return staged_worker
        return self._worker

    def defaults(self, profile='local'):
        fn = getattr(self.worker, 'default_prompts', None)
        if fn:
            try:
                return fn(self.prod, profile)
            except (OSError, RuntimeError, subprocess.SubprocessError):
                # Drafts and previously saved projects stay readable if a model profile is offline.
                pass
        return dict(DEFAULT_PROMPTS)

    def folder(self, ident):
        if not isinstance(ident, str) or not PROJECT_ID.fullmatch(ident):
            raise KeyError()
        path = self.root / ident
        if path.is_symlink() or not (path / 'project.json').is_file():
            raise KeyError()
        return path

    def create(self, data):
        spec = source_input(data)
        spec.pop('full_preflight',None)
        profiles = self.prod.settings.get('profiles', {})
        if spec['profile'] not in profiles and (profiles or spec['profile'] != 'local'):
            raise ValueError('模型方案未在此服务中配置。')
        key = data.get('submission')
        if key is not None and (not isinstance(key, str) or not TOKEN.fullmatch(key)):
            raise ValueError('提交标识无效。')
        ident = 'stage_' + (hashlib.sha256(key.encode()).hexdigest()[:32] if key else secrets.token_hex(16))
        with locked(self.root / '.create.lock'):
            path = self.root / ident
            if path.exists():
                prior = read(self.folder(ident) / 'project.json')
                if prior['input'] != spec:
                    raise RuntimeError('同一提交标识已用于不同内容。')
            else:
                now = time.time()
                defaults = self.defaults(spec['profile'])
                stages = {stage: {'status': 'empty', 'prompt': defaults[stage], 'default_prompt': defaults[stage],
                                  'revision': 0, 'document': None, 'input_revisions': {}}
                          for stage in STAGES}
                project = {'id': ident, 'created': now, 'updated_at': now, 'revision': 1, 'input': spec,
                           'stages': stages, 'requests': {}, 'operation': None, 'video_job': None,
                           'reviews': {}, 'error': None, 'submitting': False}
                with tempfile.TemporaryDirectory(dir=self.root) as tmp:
                    work = Path(tmp) / ident
                    work.mkdir(mode=0o700)
                    (work / 'ops').mkdir(mode=0o700)
                    write(work / 'project.json', project)
                    work.rename(path)
        return self.get(ident)

    def list(self):
        rows = []
        for path in self.root.glob('stage_*'):
            if not PROJECT_ID.fullmatch(path.name) or path.is_symlink():
                continue
            # List only metadata. Reconcile completed workers even when the tab was closed.
            proj = self._reconciled(path)
            rows.append(self._summary(proj))
        rows.sort(key=lambda r: (-r['updated_at'], r['id']))
        return {'items': rows, 'defaults': self.defaults()}

    @staticmethod
    def _summary(p):
        stages = p['stages']
        status = ('submitted' if p['video_job'] else 'submitting' if p.get('submitting')
                  else 'running' if p['operation'] else 'ready' if stages['assets']['status'] == 'approved'
                  else 'review' if any(s['document'] is not None for s in stages.values()) else 'draft')
        return {'id': p['id'], 'title': p['input']['title'], 'seconds': p['input']['seconds'], 'aspect': p['input']['aspect'],
                'created': p['created'], 'updated_at': p['updated_at'], 'status': status,
                'revision': p['revision'], 'video_job': p['video_job'], 'error': p['error']}

    def project_view(self, p):
        summary = self._summary(p)
        stages = {key: {**value, 'document': self.public_document(p, key)} for key, value in p['stages'].items()}
        operation = None
        if p['operation']:
            operation = {k: p['operation'][k] for k in ('id', 'stage', 'status')}
        return {**summary, 'input': deepcopy(p['input']), 'stages': stages, 'operation': operation}

    def public_document(self, p, stage):
        doc = p['stages'][stage]['document']
        if doc is None or stage != 'assets':
            return public_text(doc)
        images = []
        for item in doc.get('images', []):
            token = public_image_key(p['id'], item)
            shown = {k: public_text(item[k]) for k in ('id', 'name', 'role', 'description', 'prompt', 'sha256', 'version')
                     if k in item}
            shown.update(review=p['reviews'].get(token),
                         preview_url=f"staged/{p['id']}/images/{token}")
            images.append(shown)
        missing = self.planned_images(p) - {x['id'] for x in images}
        return {'images': images, 'missing_ids': sorted(missing), 'storyboard_sha256': doc.get('storyboard_sha256')}

    def get(self, ident):
        return self.project_view(self._reconciled(self.folder(ident)))

    def _reconciled(self, path):
        with locked(path / 'project.lock'):
            proj = read(path / 'project.json')
            self.sync(path, proj)
            return proj

    @staticmethod
    def save(path, p):
        p['revision'] += 1
        p['updated_at'] = time.time()
        write(path / 'project.json', p)

    @staticmethod
    def parents(p, stage):
        index = STAGES.index(stage)
        return {parent: p['stages'][parent]['revision'] for parent in STAGES[:index]}

    @staticmethod
    def require_parents(p, stage):
        if any(p['stages'][name]['status'] != 'approved' for name in STAGES[:STAGES.index(stage)]):
            raise RuntimeError('请先确认当前版本的上游结果。')

    @staticmethod
    def invalidate(p, stage):
        for name in STAGES[STAGES.index(stage)+1:]:
            downstream = p['stages'][name]
            if downstream['document'] is not None:
                downstream['status'] = 'stale'

    def set_document(self, p, stage, doc):
        row = p['stages'][stage]
        self.invalidate(p, stage)
        row.update(document=doc, status='review', revision=row['revision'] + 1, input_revisions=self.parents(p, stage))
        p['error'] = None

    def check_image_package(self, path, doc, planned):
        images = doc.get('images')
        if not isinstance(images, list):
            raise ValueError('图像包缺少图片列表。')
        ids = set()
        for image in images:
            if (not isinstance(image, dict) or not isinstance(image.get('id'), str)
                    or image['id'] not in planned or image['id'] in ids):
                raise ValueError('图像包包含不正确或重复的资产标识。')
            ids.add(image['id'])
            if not image_file(path, image):
                raise ValueError('参考图文件与本项目生成记录的归属、内容或格式不一致。')

    def sync(self, path, p):
        if p.get('submitting') and not p['video_job']:
            self.recover_submission(path, p)
        op = p['operation']
        if not op:
            return
        work = path / 'ops' / op['id']
        result = read(work / 'result.json')
        error = read(work / 'error.json')
        if result is None and error is None:
            runtime = read(work / 'runtime.json', {})
            if runtime.get('owner') and owner_live(runtime['owner']):
                phase = runtime.get('phase')
                op['status'] = ('waiting_gpu' if (work / 'waiting_gpu').is_file()
                                else phase if phase in ('queued', 'running', 'waiting_gpu') else 'running')
                return
            if time.time() - op['created'] < 30 and not runtime.get('owner'):
                return
            # A worker can publish and exit between our initial reads and the identity check.
            result = read(work / 'result.json')
            error = read(work / 'error.json')
        if result is not None:
            try:
                doc = result['document']
                if not isinstance(doc, dict):
                    raise ValueError('阶段输出缺少可审阅的文档。')
                if op['stage'] == 'assets':
                    self.check_image_package(path, doc, self.planned_images(p))
                self.set_document(p, op['stage'], doc)
            except (KeyError, ValueError, TypeError) as e:
                p['error'] = message(e, '阶段结果格式错误，请重试。')
        elif error is not None:
            p['error'] = message(error.get('message'), '本次生成失败，已保留上一份结果。')
        else:
            # Never automatically repeat a possibly charged provider call after a lost worker.
            p['error'] = '阶段进程已结束但未留下结果。上一份结果已保留，可手动重试。'
        p['operation'] = None
        self.save(path, p)

    def handoff(self, p):
        ident = 'film_' + hashlib.sha256(('staged_' + p['id']).encode()).hexdigest()[:32]
        receipt = self.root.parent / 'jobs' / ident / 'staged_input.json'
        return ident, receipt

    def recover_submission(self, path, p):
        """Reconcile the explicit handoff after a server restart, without dispatching work."""
        ident, receipt = self.handoff(p)
        if not receipt.is_file():
            p['submitting'] = False
            p['error'] = '上次视频提交未保存到制作队列。已保留审阅结果，可以继续编辑或再次提交。'
            p['video_retry'] = [p.get('video_key'), p['revision'] + 1]
            self.save(path, p)
            return
        if read(receipt, {}).get('project_id') != p['id']:
            raise RuntimeError('已有任务与本项目的提交记录不一致。')
        job = self.prod.get(ident)
        if job['status'] not in ('draft', 'archived'):
            p.update(submitting=False, video_job=ident, error=None)
            self.save(path, p)

    def media(self, ident, token):
        if not DIGEST.fullmatch(token):
            raise KeyError()
        path = self.folder(ident)
        p = self._reconciled(path)
        doc = p['stages']['assets']['document'] or {}
        for item in doc.get('images', []):
            if public_image_key(ident, item) == token:
                return image_file(path, item)
        raise KeyError()

    def change(self, ident, stage, action, body):
        if action != 'video' and stage not in STAGES:
            raise KeyError()
        key = body.get('request_id')
        if not isinstance(key, str) or not TOKEN.fullmatch(key):
            raise ValueError('需要一个有效的请求标识。')
        path = self.folder(ident)
        with locked(path / 'project.lock'):
            p = read(path / 'project.json')
            self.sync(path, p)
            digest = fingerprint([stage, action, {k: v for k, v in body.items() if k != 'base'}])
            receipt = p['requests'].get(key)
            retry = action == 'video' and p.get('video_retry') == [key, p['revision']]
            if receipt and receipt != digest:
                raise RuntimeError('同一请求标识已用于不同操作。')
            if receipt and not (action == 'video' and (p.get('submitting') or retry) and not p['video_job']):
                return self.project_view(p)
            if p['video_job'] and action == 'video':
                return self.project_view(p)
            if p.get('submitting') and action != 'video':
                raise RuntimeError('视频提交已开始，请先完成本次提交。')
            if not (action == 'video' and (p.get('submitting') or retry)) and (type(body.get('base')) is not int or body['base'] != p['revision']):
                raise RuntimeError('项目已更新，请刷新后再保存。')
            if p['operation'] or p['video_job']:
                raise RuntimeError('项目正在生成或已提交，请等待当前操作完成。')
            if action == 'video':
                return self.submit_video(path, p, key, digest)
            row = p['stages'][stage]
            if action == 'generate':
                return self.generate(path, p, stage, body, key, digest)
            if action == 'prompt':
                row['prompt'] = text_input(body.get('prompt'), 16000, '阶段提示词') or row['default_prompt']
            elif action == 'review' and stage == 'assets':
                self.review_image(p, body)
            elif action in ('edit', 'approve'):
                self.require_parents(p, stage)
                if row['status'] not in ('review', 'approved'):
                    raise RuntimeError('请先生成基于当前上游版本的结果。')
                if action == 'edit':
                    self.edit_document(path, p, stage, body.get('document'))
                else:
                    self.approve_document(path, p, stage)
            else:
                raise KeyError()
            p['requests'][key] = digest
            self.save(path, p)
            return self.project_view(p)

    def approved_doc(self, p, stage):
        return p['stages'][stage]['document']

    def generate(self, path, p, stage, body, key, digest):
        self.require_parents(p, stage)
        row = p['stages'][stage]
        prompt = text_input(body.get('prompt', row['prompt']), 16000, '阶段提示词') or row['default_prompt']
        inputs = {k: self.approved_doc(p, k) if STAGES.index(k) <= STAGES.index(stage)
                  and p['stages'][k]['status'] != 'stale' else None for k in STAGES}
        ids = body.get('asset_ids')
        edits = body.get('image_edits', {})
        if stage != 'assets' and (ids is not None or edits):
            raise ValueError('单张图像参数仅用于图像阶段。')
        if stage == 'assets':
            planned = self.planned_images(p)
            if ids is not None and (not isinstance(ids, list) or not ids or
                                    any(not isinstance(i, str) or i not in planned for i in ids) or len(set(ids)) != len(ids)):
                raise ValueError('请选择当前分镜中有效且唯一的图像资产。')
            if not isinstance(edits, dict) or any(i not in (ids if ids is not None else planned) for i in edits):
                raise ValueError('图像指令包含超出所选范围的资产。')
            edits = {i: text_input(v, 4000, '图像提示词') for i, v in edits.items()}
        op_id = secrets.token_hex(16)
        work = path / 'ops' / op_id
        work.mkdir(mode=0o700)
        write(work / 'request.json', {'project_id': p['id'], 'operation_id': op_id, 'stage': stage,
                                      'input': p['input'], 'prompt': prompt, **inputs, 'asset_ids': ids,
                                      'image_edits': edits})
        row['prompt'] = prompt
        p.update(operation={'id': op_id, 'stage': stage, 'status': 'queued', 'created': time.time()}, error=None)
        p['requests'][key] = digest
        self.save(path, p)
        try:
            self.worker.launch(self.prod, path, work)
        except Exception as exc:
            # The worker can finish before its parent records the launch receipt.
            logging.exception('Staged worker launch did not confirm')
            if not any((work / name).exists() for name in ('runtime.json', 'result.json', 'error.json')):
                write(work / 'error.json', {'message': message(exc, '阶段进程未能启动。')})
        self.sync(path, p)
        return self.project_view(p)

    @staticmethod
    def planned_images(p):
        board = p['stages']['storyboard']['document'] or {}
        return {item['id'] for item in board.get('assets', []) if isinstance(item, dict) and
                item.get('kind', 'image') == 'image' and isinstance(item.get('id'), str)}

    def edit_document(self, path, p, stage, document):
        if stage == 'assets':
            raise ValueError('请使用逐图审阅或修改提示词后重绘。')
        if not isinstance(document, dict) or document != public_text(document):
            raise ValueError('编辑文稿只能包含公开的创作内容。')
        old = self.approved_doc(p, stage)
        if document == public_text(old):
            return
        document = restore_private(old, document)
        doc = self.worker.validate_edit(self.prod, path, stage, document, old, self.approved_doc(p, 'screenplay'))
        self.set_document(p, stage, doc if doc is not None else document)

    def approve_document(self, path, p, stage):
        row = p['stages'][stage]
        if stage == 'assets':
            self.check_image_package(path, row['document'], self.planned_images(p))
            images = row['document']['images']
            if self.planned_images(p) - {x['id'] for x in images}:
                raise RuntimeError('尚有分镜所需图像未生成。请补齐后确认。')
            if any(p['reviews'].get(public_image_key(p['id'], x), {}).get('approved') is False for x in images):
                raise RuntimeError('有图片已标记需重做。请重绘或更改复核意见。')
        self.worker.validate_edit(self.prod, path, stage, row['document'], row['document'], self.approved_doc(p, 'screenplay'))
        row['status'] = 'approved'
        p['error'] = None

    def review_image(self, p, body):
        self.require_parents(p, 'assets')
        row = p['stages']['assets']
        if row['status'] not in ('approved', 'review'):
            raise RuntimeError('请先生成当前版本的图片。')
        approved = body.get('approved')
        note = text_input(body.get('note', ''), 2000, '复核意见')
        if type(approved) is not bool:
            raise ValueError('需要明确说明图片是否通过。')
        for item in row['document']['images']:
            if item['id'] == body.get('asset_id') and item['sha256'] == body.get('sha256'):
                p['reviews'][public_image_key(p['id'], item)] = {'approved': approved, 'note': note, 'at': time.time()}
                if not approved:
                    row['status'] = 'review'
                return
        raise RuntimeError('参考图已更新，请复核当前版本。')

    def submit_video(self, path, p, key, digest):
        if not all(s['status'] == 'approved' for s in p['stages'].values()):
            raise RuntimeError('请先确认剧本、分镜与参考图。')
        self.check_image_package(path, p['stages']['assets']['document'], self.planned_images(p))
        payload = {k: self.approved_doc(p, k) for k in STAGES}
        payload.update(project_id=p['id'], input=p['input'])
        p['requests'][key] = digest
        p['submitting'] = True
        p['video_key'] = key
        self.save(path, p)
        try:
            job = self.worker.submit_video(self.prod, path, payload)
        except Exception as e:
            p['error'] = message(e, '视频提交未完成，可使用同一份已确认结果重试。')
            # Once Production has atomically created its handoff, that job owns this approval set.
            # A failure before creation keeps the stages editable.
            p['submitting'] = self.handoff(p)[1].is_file()
            p['video_retry'] = [key, p['revision'] + 1]
            self.save(path, p)
            raise RuntimeError(p['error']) from e
        p.update(video_job=job['id'], submitting=False, error=None)
        self.save(path, p)
        return self.project_view(p)
