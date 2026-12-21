"""Studio-owned projects, cooperative operator controls and a pinned local GPU runtime."""
from contextlib import contextmanager
from copy import deepcopy
import errno
import llm_settings as keys
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time

JOB_ID = re.compile(r'film_[a-f0-9]{32}')
API_NAMES = {'doubao': 'Doubao', 'glm': 'GLM', 'gemini': 'Gemini'}
COMPLETE = {'completed', 'completed_with_warnings', 'finished_stopped'}
LIVE = {'queued', 'preparing', 'casting', 'preflight', 'running'}


def read(path, default=None):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return default


def write(path, value):
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, encoding='utf-8', delete=False) as out:
            tmp = Path(out.name)
            json.dump(value, out, ensure_ascii=False, allow_nan=False)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp,path)
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)


def disk_capacity(path):
    st = os.statvfs(path)
    return {'bytes':st.f_bavail * (st.f_frsize or st.f_bsize), 'block':st.f_frsize or st.f_bsize,
            'files':st.f_favail if st.f_files>0 else None}


def enough_space(capacity, size, files):
    return capacity['bytes']>=size and (capacity['files'] is None or capacity['files']>=files)


def workspace_size(profile, block):
    # A concrete lower bound: bytes and file entries for the immutable files before any generation.
    release=Path(profile['release'])
    manifest=read(release/'manifest.json',{})
    paths=[release/'manifest.json', *(release/n for n in manifest.get('files',{}))]
    blocks=sum((path.stat().st_size+block-1)//block for path in paths)
    return blocks*block,len(paths)


@contextmanager
def locked(path):
    with path.open('a') as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        yield


def fingerprint(doc):
    return hashlib.sha256(json.dumps(doc, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def identity(pid):
    if type(pid) is not int or pid <= 0:
        return None
    try:
        process = Path('/proc')/str(pid)
        fields = (process/'stat').read_text().rsplit(')',1)[1].split()
        argv = (process/'cmdline').read_bytes()
        if fields[0] not in ('Z','X') and argv:
            return {'pid':pid,'start_ticks':fields[19],
                    'argv_sha256':hashlib.sha256(argv).hexdigest(),
                    'boot_id':Path('/proc/sys/kernel/random/boot_id').read_text().strip()}
    except (FileNotFoundError, PermissionError, ProcessLookupError, IndexError):
        pass
    return None


def owner_live(owner):
    required={'pid','start_ticks','argv_sha256','boot_id'}
    if not isinstance(owner,dict) or set(owner)!=required:
        return False
    return owner == identity(owner['pid'])


def server_settings(base):
    agent=Path(__file__).resolve().parents[1]/'agent'
    template=Path(os.environ.get('FILM_STUDIO_TEMPLATE',str(Path(os.environ.get('FILM_STUDIO_DATA',Path.home()/'.r3-film-studio'))/'runtime.json'))).expanduser().resolve()
    gpu=int(os.environ.get('FILM_STUDIO_GPU',str(read(template)['image_provider']['device'] if template.is_file() else 0)))
    if gpu not in (0,1):raise ValueError('Select GPU 0 or 1')
    profile=dict(label='R³ · H3 Pika 6 · GPU '+str(gpu),gpu=gpu,public_only=True,
                 template=str(template),release=str(agent),description='本地生成 · 请先配置 Gemini 评审与本地模型')
    return dict(snapshot_profiles=True,public_only=True,python=sys.executable,profiles={'local':profile},
                staged_release=str(agent),preflight_release=str(agent),protected_runs=[])

def pin_profiles(directory, settings):
    """Snapshot only operator runtime inputs. Later films use this private copy and release."""
    directory.mkdir(parents=True,mode=0o700,exist_ok=True)
    profiles = settings.get('profiles',{})
    with locked(directory/'.pin.lock'):
        for profile in profiles.values():
            original, release = Path(profile['template']), Path(profile['release'])
            ident = fingerprint({'release':str(release),'template':str(original),'gpu':profile['gpu']})[:24]
            if original.is_file():
                source = read(original)
                ident = fingerprint([ident, source, read(Path(source['h3_config'])), read(Path(source['authorization']))])[:24]
            target = directory/ident
            if not target.exists():
                if not original.is_file() or not (release/'manifest.json').is_file():
                    continue
                cfg = read(original)
                h3 = read(Path(cfg['h3_config']))
                auth = read(Path(cfg['authorization']))
                with tempfile.TemporaryDirectory(dir=directory) as temp:
                    bundle = Path(temp)/'profile'
                    bundle.mkdir(mode=0o700)
                    # The snapshot supplies runtime settings, never another film's cast, grants or memory.
                    for k in ('source_text_sha256','external_supervision','explicit_recovery','unknown_request_recovery',
                              'selective_repair','calibration_recovery','asset_adoptions','asset_attempt_exception'):
                        cfg.pop(k,None)
                    cfg['generation_contract']['cast'] = {}
                    cfg['character_reference_policy'].update(first_stage_from_bound_image_roles=[],
                                                             stable_single_stage_roles=[],role_transition_modes={})
                    for k in ('source_sha256','benchmark_id','story_index'):
                        cfg['task_contract'].pop(k,None)
                    for k in ('benchmark_id','story_title','source_sha256','run_ids','story_indices','scope'):
                        auth.pop(k,None)
                    cfg.update(h3_config=str(target/'h3.json'), authorization=str(target/'authorization.json'),
                               lite_root=str(release),framework_release=str(release))
                    write(bundle/'h3.json',h3)
                    write(bundle/'authorization.json',auth)
                    write(bundle/'template.json',cfg)
                    bundle.rename(target)
            profile['template'] = str(target/'template.json')


def cast_rows(cast):
    if cast is None or cast == '' or cast == {}:
        return {}
    if isinstance(cast, str):
        pairs = [tuple(part.strip() for part in line.partition('|')[::2]) for line in cast.splitlines() if line.strip()]
    elif isinstance(cast, dict):
        pairs = list(cast.items())
    else:
        raise ValueError('演职员请按「角色 | 外观描述」逐行填写。')
    result = {}
    for role, desc in pairs:
        if (not isinstance(role, str) or not isinstance(desc, str) or not 1 <= len(role.strip()) <= 40
                or not 2 <= len(desc.strip()) <= 600 or role.strip() in result):
            raise ValueError('角色名需要唯一，每位角色均需外观描述。')
        result[role.strip()] = desc.strip()
    if len(result) > 12:
        raise ValueError('最多支持 12 位角色。')
    return result


def source_input(data):
    if not isinstance(data, dict):
        raise ValueError('请提交项目表单。')
    title = data.get('title')
    prompt = data.get('prompt')
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 100:
        raise ValueError('片名须为 1–100 字。')
    if not isinstance(prompt, str) or not 4 <= len(prompt.strip()) <= 50_000:
        raise ValueError('故事设定须为 4–50,000 字。')
    seconds = data.get('seconds', 120)
    if type(seconds) is not int or not 30 <= seconds <= 600:
        raise ValueError('时长须为 30–600 秒的整数。')
    aspect, mode = data.get('aspect', '16:9'), data.get('mode', 'original')
    api, profile = data.get('cast_api', 'doubao'), data.get('profile', 'local')
    writer, visual = data.get('writer_api', 'doubao'), data.get('visual_api', 'doubao')
    if (aspect not in ('16:9', '9:16') or mode not in ('original', 'adaptation')
            or writer not in keys.SERVICES or visual not in ('doubao','gemini')
            or not isinstance(api, str) or api not in keys.SERVICES or not isinstance(profile, str)
            or re.fullmatch(r'[a-z0-9_-]{1,48}', profile) is None):
        raise ValueError('画幅、创作方式或模型方案无效。')
    if type(data.get('full_preflight', False)) is not bool:
        raise ValueError('全片预检选项无效。')
    if any(type(data.get(k, False)) is not bool for k in ('manual','manual_takes')):
        raise ValueError('选案方式无效。')
    if type(data.get('validate_only',False)) is not bool:raise ValueError('非法验证选项')
    return {**({'validate_only':True} if data.get('validate_only') else {}),**({'full_preflight':True} if data.get('full_preflight') else {}),
            'title': title.strip(), 'prompt': prompt.strip(), 'seconds': seconds, 'aspect': aspect,
            'manual_takes':data.get('manual_takes',False), 'mode': mode, 'manual': data.get('manual', False) and mode == 'original',
            'cast': cast_rows(data.get('cast')), 'cast_api': api, 'writer_api': writer, 'visual_api': visual, 'profile': profile}


def public_pitches(run, manual):
    arts = run / 'artifacts'
    doc = read(arts / 'production_pitches.json', {})
    approved = read(arts / 'production_pitch_review.json', {})
    choice = read(arts / 'production_choice.json', {})
    rows = doc.get('pitches', [])
    if not approved.get('substantively_distinct') or len(rows) != 3:
        return [], '', None, False
    exposed = [{k: row[k] for k in ('title', 'choice', 'opposition', 'cost', 'opening', 'last_image', 'key_scene') if k in row}
               for row in rows]
    for letter, row in zip('ABC', exposed):
        row['id'] = letter
    return exposed, fingerprint(doc)[:24], choice.get('selected'), bool(manual and not choice)


def preflight_summary(run, status):
    progress=read(run/'artifacts'/'real_media_gate'/'progress.json',{}) or {}
    if progress.get('phase')=='passed':
        return '全片预检通过 · %d 段 · %d 个镜头 · %d 句对白' % (
            progress['total'],progress['shots'],progress['lines'])
    label={'script':'剧本与分镜','assets':'参考图与角色音色','coverage':'机位与对白',
           'requests':'真实资产与 H3 提示词'}.get(progress.get('phase'),'准备中')
    count=progress.get('total',0)
    if count:
        label+=' · 第 %d / %d 段' % (progress.get('index',1),count)
    if status in ('error','interrupted','stopped'):
        return '全片预检未完成 · '+label+' · 未放行正片'
    if status in ('draft','queued','archived','awaiting_choice','preparing','casting','preflight') and not progress:
        return '已开启全片预检，通过后自动开拍'
    return '全片预检 · '+label


def safe_stage(state):
    cur = state.get('current') or {}
    stage = str(cur.get('stage', ''))
    # Machine stage IDs only. Errors containing private filesystem paths stay on the server.
    if not re.fullmatch(r'[a-zA-Z0-9_.\-/]{1,120}', stage) or stage.startswith('/'):
        stage = ''
    clip = cur.get('clip_id')
    if isinstance(clip, str) and re.fullmatch(r'clip_\d{1,5}', clip):
        stage += ' · ' + clip
    if type(cur.get('take')) is int:
        stage += f" · 候选 {cur['take']}"
    return stage


def live_evidence(run, state):
    current = state.get('current') or {}
    clip_id = current.get('clip_id', '')
    stage = str(current.get('stage', ''))
    take = current.get('take')
    if not clip_id:
        match = re.search(r'(?:^|/)(clip_[0-9]{1,5})/([1-9][0-9]?)(?:/|$)',stage)
        if match:
            clip_id, take = match[1], int(match[2])
    result = {}
    if isinstance(clip_id,str) and re.fullmatch(r'clip_[0-9]{1,5}',clip_id) and type(take) is int and 1<=take<=99:
        folder = run/'media/videos'/f'{clip_id}_take_{take}'
        worker = read(folder/'worker_status.json',{}) or {}
        status = worker.get('status')
        result = {'clip':clip_id,'take':take,'submitted':(folder/'submitted.json').is_file(),
                  'native':(folder/'native.mp4').is_file(), 'receipt':(folder/'receipt.json').is_file(),
                  'worker':status if status in ('submitted','running','completed','failed') else None}
    recent = []
    for item in (state.get('selected') or [])[-4:]:
        if not isinstance(item,dict):
            continue
        clip = item.get('clip') or {}
        if not isinstance(clip,dict):
            continue
        ident = clip.get('id')
        if isinstance(ident,str) and re.fullmatch(r'clip_[0-9]{1,5}',ident):
            recent.append({'clip':ident, 'take':item.get('take') if type(item.get('take')) is int else None,
                           'candidates': item.get('candidate_count') if type(item.get('candidate_count')) is int else None})
    return result, recent


class Production:
    def __init__(self, data_dir, settings=None):
        self.data = Path(data_dir).resolve()
        self.jobs, self.runs = self.data / 'jobs', self.data / 'runs'
        for directory in (self.jobs, self.runs):
            directory.mkdir(exist_ok=True, parents=True, mode=0o700)
        self._health_cache = {}
        self._workspace_sizes = {}
        self._state_cache = {}
        self._state_lock = threading.Lock()
        self.settings = deepcopy(settings or {})
        if isinstance(self.settings, (str, Path)):
            self.settings = read(Path(self.settings), {})
        if self.settings.get('snapshot_profiles'):
            pin_profiles(self.data/'profiles',self.settings)

    def capacity_for(self, profile, seconds=0):
        cap=disk_capacity(self.data)
        key=(profile['release'],cap['block'])
        if key not in self._workspace_sizes:
            try:
                self._workspace_sizes[key]=workspace_size(profile,cap['block'])
            except (OSError,TypeError,ValueError):
                return {'ok':False,'message':'生成模板缺少已登记的文件，请检查部署。'}
        size,files=self._workspace_sizes[key]
        # The unchanged pipeline retains a 32 kHz stereo PCM16 file for every selected clip.
        # Video compression/candidate counts vary; their eventual size is intentionally not guessed.
        if seconds:
            size += max(4,round(seconds*.88)) * 32000 * 2 * 2
        ok=enough_space(cap,size,files)
        return {'ok':ok,'message':'' if ok else '服务器可用空间或文件配额不足，无法容纳本片的工作区与必要音轨。'}

    def options(self):
        profiles = []
        vendors=keys.public(self.data)
        choices=[dict(id=x['id'],label=x['label']) for x in vendors]
        if self.settings.get('public_only'):choices.sort(key=lambda x:x['id']!='gemini')
        interpreter = Path(self.settings.get('python', ''))
        for key, p in self.settings.get('profiles', {}).items():
            installed = bool(interpreter.is_file() and Path(p['template']).is_file() and (Path(p['release'])/'manifest.json').is_file())
            config = read(Path(p['template'])) if installed else {}
            ready = installed and read(Path(config['audio_provider']['readiness']), {}).get('runtime_ready') is True
            reason = '请运行本地音频自检后刷新。' if installed else '请先配置本地模型。'
            storage = self.capacity_for(p) if ready else {'ok':False,'message':reason}
            creds = {k:any(x['id']==k and x['configured'] for x in vendors) for k in API_NAMES}
            profiles.append({'id': key, 'label': p.get('label', key), 'description': p.get('description', ''),
                             'enabled': ready and (all(creds.values()) or any(x['id']=='gemini' and x['configured'] for x in vendors)) and storage['ok'], 'storage':storage,'gpu': p['gpu'], 'credentials_configured': creds,
                             'cloud_request_verified': False})
        cap=disk_capacity(self.data)
        return {'enabled': any(p['enabled'] for p in profiles), 'profiles': profiles,
                'draft_writable':enough_space(cap,3*cap['block'],3),
                'cast_apis': choices, 'providers':vendors,
                'writer_apis': choices,
                'visual_apis': [x for x in choices if x['id'] in ('doubao','gemini')],
                'aspects': ['16:9', '9:16'], 'min_seconds': 30, 'max_seconds': 600}

    def folder(self, job):
        if not isinstance(job, str) or not JOB_ID.fullmatch(job):
            raise KeyError('找不到工作台任务。')
        folder = self.jobs/job
        if not (folder/'job.json').is_file() or folder.is_symlink() or (self.runs/job).is_symlink():
            raise KeyError('找不到工作台任务。')
        return folder

    def auto_profile(self, name, checked):
        base = self.settings.get('profiles',{}).get(name)
        if not checked or not base:
            return base
        release = self.settings.get('preflight_release')
        if not release or not (Path(release)/'lite/full_precheck.py').is_file():
            raise RuntimeError('全片预检版本尚未就绪，未提交正片。')
        # Reuse the private snapshot of operator settings; pin a distinct code bundle.
        return {**base,'release':release}

    def staged_profile(self, name):
        profile = self.settings.get('profiles', {}).get(name)
        release = self.settings.get('staged_release')
        if not profile or not release or not (Path(release)/'manifest.json').is_file():
            raise RuntimeError('分步制作的 Agent 发布版本尚未就绪。')
        return {**profile, 'release': release}

    def create(self, data, *, staged=None):
        fields = source_input(data)
        if staged is not None and fields.get("validate_only"):raise ValueError("仅自动制作支持验证")
        if staged is not None and fields.get('full_preflight'):
            raise ValueError('全片预检仅适用于自动制作。')
        if fields['profile'] not in self.settings.get('profiles', {}) and not (not self.settings and fields['profile'] == 'local'):
            raise ValueError('模型方案未在此服务中配置。')
        token = data.get('submission')
        if token is not None and (not isinstance(token, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{12,96}', token)):
            raise ValueError('提交标识无效。')
        if token and token.startswith('staged_') and staged is None:
            raise ValueError('分步项目请从分步制作入口提交。')
        job = 'film_' + (hashlib.sha256(token.encode()).hexdigest()[:32] if token else secrets.token_hex(16))
        folder = self.jobs/job
        handoff_digest = fingerprint(staged) if staged is not None else None
        with locked(self.jobs/'.create.lock'):
            if folder.is_dir():
                existing = read(folder/'job.json', {})
                digests = {fingerprint(fields)}
                if not fields['manual_takes']:
                    digests.add(fingerprint({k:v for k,v in fields.items() if k!='manual_takes'}))
                if existing.get('submission_sha256',fingerprint(existing.get('input'))) not in digests:
                    raise RuntimeError('已存在同一提交标识的其他草稿。')
                if existing.get('staged_input_sha256') != handoff_digest:
                    raise RuntimeError('本次提交已有其他版本的制作输入。')
            else:
                cap=disk_capacity(self.data)
                if not enough_space(cap,len(json.dumps(fields,ensure_ascii=False).encode())+3*cap['block'],3):
                    raise RuntimeError('服务器剩余空间不足以保存此草稿。故事设定保留在当前输入框中。')
                with tempfile.TemporaryDirectory(dir=self.jobs) as temp:
                    staging = Path(temp)/job
                    staging.mkdir(mode=0o700)
                    doc = {'id': job, 'created': time.time(), 'input': fields, 'title':fields['title'], 'submission_sha256':fingerprint(fields)}
                    if staged is not None:
                        doc['staged_input_sha256'] = handoff_digest
                        write(staging/'staged_input.json', staged)
                    write(staging/'job.json', doc)
                    write(staging/'control.json', {'phase': 'draft'})
                    staging.rename(folder)
        return self.get(job)

    def list_jobs(self, archived=False):
        rows=[]
        for work in self.jobs.glob('film_*'):
            if not JOB_ID.fullmatch(work.name) or work.is_symlink() or not (work/'job.json').is_file():
                continue
            job = self.get(work.name)
            if archived == (job['status']=='archived'):
                rows.append({k:job[k] for k in ('id','title','seconds','aspect','created','updated_at','status','stage','detail','selected','total','owned')})
        return sorted(rows, key=lambda j:-j['created'])

    def agent_summary(self, run):
        # A full film state includes every critique. Repeated browser polls only need the changing head.
        path=run/'state.json'
        try:
            st=path.stat()
        except FileNotFoundError:
            return {},0,0
        key=(st.st_ino,st.st_size,st.st_mtime_ns)
        with self._state_lock:
            if self._state_cache.get(run,(None,))[0]==key:
                return self._state_cache[run][1]
            raw=read(path,{})
            selected=raw.get('selected') or []
            tail=[]
            for shot in selected[-4:]:
                if isinstance(shot,dict):
                    clip=shot.get('clip') or {}
                    tail.append({'clip':{'id':clip.get('id')} if isinstance(clip,dict) else {},
                                 'take':shot.get('take'),'candidate_count':shot.get('candidate_count')})
            state={'selected':tail,'status':raw.get('status'),'updated_at':raw.get('updated_at'),
                   'current':raw.get('current') or {}}
            projected=(state,len(selected),len((raw.get('plan') or {}).get('clips') or []))
            self._state_cache[run]=(key,projected)
            return projected

    def get(self, job):
        work = self.folder(job)
        doc, control = read(work/'job.json'), read(work/'control.json', {})
        spec, run = doc['input'], self.runs/job
        phase = control.get('phase')
        if (phase is None or phase in ('draft','archived') and
                ((work/'runtime.json').is_file() or (work/'workspace').exists() or run.exists())):
            phase = 'interrupted'
        status = phase
        state,selected_count,total = self.agent_summary(run)
        pitches, set_id, choice, may_select = public_pitches(run, spec['manual'])
        take_offer = None
        if spec.get('manual_takes'):
            from take_review import public_offer
            take_offer = public_offer(work)
        may_pick = bool(take_offer and take_offer['choice'] is None)
        live = phase in LIVE
        if live and not owner_live(control.get('owner')):
            status = 'interrupted'
        elif live and (work/'pause.json').exists():
            status = 'paused' if (work/'paused.json').exists() else 'pausing'
        elif live and (work/'waiting_gpu').exists():
            status = 'queued'
        elif phase == 'running' and not state and not may_select and not (run/'process.json').exists():
            status = 'preflight'
        elif phase == 'running' and state.get('status') == 'awaiting_resource':
            status = 'queued'
        elif phase == 'running' and may_pick:
            status = 'awaiting_take'
        elif phase == 'running' and may_select:
            status = 'awaiting_choice'
        if phase == 'draft':
            actions = ['start'] if doc.get('staged_input_sha256') else ['update','start','archive']
        elif phase == 'archived':
            actions = ['restore']
        elif status in ('paused', 'pausing'):
            actions = ['resume']
        elif live and status != 'interrupted':
            actions = ['pause']
            if may_select:
                actions.append('select')
            if may_pick:
                actions.append('pick')
        else:
            actions = []
        detail = {'archived':'草稿已归档，可恢复到制作队列','draft':'草稿已保存', 'queued':'等待分配 GPU', 'casting':'正在从故事设定生成角色表',
                  'preparing':'正在准备独立运行目录', 'preflight':'正在检查本地模型和 GPU', 'running':'制作进行中',
                  'pausing':'当前操作完成后暂停', 'paused':'已在操作边界暂停，可原地继续', 'awaiting_take':'多个已评审候选可用，请选定本段镜头','awaiting_choice':'请选择一个剧本方案',
                  'completed':'成片已完成', 'completed_with_warnings':'成片已完成，含评审提示',
                  'interrupted':'工作进程已退出，原始请求和素材已保留', 'error':'制作需要处理，详细记录已保存在服务器',
                  'stopped':'任务已停止'}.get(status, '请检查制作状态')
        if control.get('problem') and status=='error':
            detail += ' · ' + control['problem']
        if status=='stopped' and spec.get('validate_only') and (run/'artifacts/validated_first_request.json').is_file():
            detail='验证通过，已在首段视频提交前停止'
        candidate,recent = live_evidence(run,state)
        profile=self.settings.get('profiles',{}).get(spec['profile'])
        blocker = self.capacity_for(profile,spec['seconds'])['message'] if phase=='draft' and profile and (Path(profile['release'])/'manifest.json').is_file() else ''
        check_info={'preflight_summary':preflight_summary(run,status)} if spec.get('full_preflight') else {}
        return {'id':job, **spec, **check_info, 'start_blocker':blocker, 'created':doc['created'], 'status':status, 'stage':safe_stage(state), 'detail':detail,
                'actions':actions, 'input_revision':fingerprint(spec), 'pitches':pitches, 'take_offer':take_offer,'pitch_set':set_id,'choice':choice,
                'selected':selected_count, 'total':total, 'updated_at':control.get('updated_at',doc['created']),
                'agent_updated_at':state.get('updated_at'), 'candidate':candidate,'recent':recent,'owned':True}

    def action(self, job, action, payload=None):
        work = self.folder(job)
        run = self.runs / job
        payload = payload or {}
        with locked(work/'control.lock'):
            row = self.get(job)
            if action == 'archive' and row['status']=='archived' or action=='restore' and row['status']=='draft':
                return row
            if (action == 'select' and row.get('choice') and row['choice'] == payload.get('choice')
                    and row['pitch_set'] == payload.get('set_id')):
                return row
            if action == 'pick' and row.get('manual_takes'):
                from take_review import slot_for,vote
                slot=slot_for(work,payload.get('set_id'))
                if 'pick' not in row['actions'] and not (slot/'decision.json').is_file():
                    raise RuntimeError('当前任务状态不支持候选选片。')
                vote(work,run,payload.get('set_id'),payload.get('take'))
                return self.get(job)
            if action == 'start' and row['status'] != 'draft':
                return row
            if action == 'pause' and row['status'] in ('paused','pausing'):
                return row
            if action == 'resume' and row['status'] in ('queued','preparing','casting','preflight','running','awaiting_choice','awaiting_take'):
                return row
            if action not in row['actions']:
                raise RuntimeError('当前任务状态不支持此操作。')
            if action in ('archive','restore'):
                if (run/'state.json').exists() or (work/'runtime.json').exists():
                    raise RuntimeError('此项目已经进入制作。')
                write(work/'control.json',{'phase':'archived' if action=='archive' else 'draft','updated_at':time.time()})
            elif action == 'update':
                fields = source_input(payload)
                if fields['profile'] not in self.settings.get('profiles',{}) and not (not self.settings and fields['profile']=='local'):
                    raise ValueError('模型方案未在此服务中配置。')
                if payload.get('input_revision')!=row['input_revision'] and fields!=read(work/'job.json')['input']:
                    raise RuntimeError('其他窗口已修改此草稿。请刷新后继续。')
                old = read(work/'job.json')
                old.setdefault('submission_sha256',fingerprint(old['input']))
                write(work/'job.json',{**old,'input':fields,'title':fields['title']})
            elif action == 'start':
                self.start(work, row)
            elif action == 'pause':
                write(work/'pause.json',{'requested_at':time.time()})
            elif action == 'resume':
                (work/'pause.json').unlink(missing_ok=True)
                (work/'paused.json').unlink(missing_ok=True)
            elif action == 'select':
                if payload.get('choice') not in ('A','B','C') or payload.get('set_id') != row['pitch_set']:
                    raise ValueError('请刷新后选择当前三案之一。')
                # The frozen Agent uses this same lock and exact digest before expanding.
                arts = run/'artifacts'
                with locked(arts/'production_choice.lock'):
                    pitches, key, chosen, enabled = public_pitches(run, row['manual'])
                    if not enabled or key != payload['set_id']:
                        raise RuntimeError('该轮选案已经结束。')
                    write(arts/'production_choice.json', {'selected':payload['choice'],'origin':'user','set_id':key,
                                                          'editor':read(arts/'production_pitch_review.json')})
        return self.get(job)

    def start(self, work, row):
        if row.get('start_blocker'):
            raise RuntimeError(row['start_blocker'])
        staged = read_staged_input(work)
        if staged is not None:
            from staged_worker import project_runtime
            runtime = project_runtime(self, staged['project_id'])
            profile = runtime['profile']
            storage = self.capacity_for(profile, row['seconds'])
            if not storage['ok']:
                raise RuntimeError(storage['message'])
            if not profile.get('studio_keys'):
                raise RuntimeError('该模型方案的服务器运行环境尚未接入。')
        else:
            p = self.auto_profile(row['profile'],row.get('full_preflight',False))
            entry = next((i for i in self.options()['profiles'] if i['id']==row['profile']),{})
            if entry.get('storage',{}).get('message'):
                raise RuntimeError(entry['storage']['message'])
            if p is None or not entry.get('enabled'):
                raise RuntimeError('该模型方案的服务器运行环境尚未接入。')
            p=keys.pin(self.data,p,row)
            runtime = {'python': self.settings['python'], 'profile': p,
                       'protected_runs': self.settings.get('protected_runs', [])}
        write(work/'runtime.json', runtime)
        try:
            with (work/'worker.log').open('ab') as log:
                proc = subprocess.Popen([runtime['python'],'-B',str(Path(__file__).resolve()),'worker',
                                         str(self.data),row['id']], stdin=subprocess.DEVNULL,stdout=log,stderr=log,
                                        start_new_session=True, close_fds=True)
        except OSError:
            # Open/Popen failed before the new Python process could enter the worker.
            (work/'runtime.json').unlink(missing_ok=True)
            raise
        threading.Thread(target=proc.wait, daemon=True).start()
        owner = identity(proc.pid)
        if not owner:
            raise RuntimeError('工作进程未能启动。')
        write(work/'control.json', {'phase':'queued','owner':owner,'updated_at':time.time()})


class LostOwnership(RuntimeError):
    pass


class ResumeStopped(RuntimeError):
    pass


def resume_receipt(work, run, control):
    """Read the original ownership and terminal dispatch evidence before reattaching."""
    def require(condition, message):
        if not condition:
            raise RuntimeError(message)

    if any(p.exists() or p.is_symlink() for p in (run/'STOP', work/'STOP')):
        raise ResumeStopped('已有 STOP，保留原任务。')
    require(not any((work/name).exists() for name in ('pause.json','paused.json')),
            '任务仍有暂停指令。')
    require(control.get('phase') in LIVE | {'error','interrupted'} and not owner_live(control.get('owner')),
            '任务未确认停止，或不属于可恢复状态。')
    paths = (work/'job.json', work/'runtime.json', work/'authorization.json', run/'config.json',
             run/'source.txt', run/'state.json', run/'process.json')
    require(all(p.is_file() and not p.is_symlink() for p in paths), '缺少原任务的启动或执行记录。')
    doc, runtime, grant, cfg = (read(p) for p in paths[:4])
    state, process = (read(p) for p in paths[-2:])
    owner = control.get('owner') or {}
    argv = process.get('argv')
    pid = process.get('pid')
    require(type(pid) is int and pid > 0 and isinstance(argv,list) and len(argv) in (6,7)
            and all(isinstance(x,str) and x for x in argv)
            and argv[0] == runtime.get('python') and argv[1] == '-B' and Path(argv[2]).name == 'production.py'
            and ((argv[3] == 'worker' and len(argv) == 6) or (argv[3] == 'resume-worker' and len(argv) == 7))
            and argv[4:6] == [str(work.parents[1]),work.name],
            '执行记录不是该工作台任务的进程。')
    digest = hashlib.sha256(b'\0'.join(os.fsencode(arg) for arg in argv) + b'\0').hexdigest()
    require(owner.get('pid') == pid and str(owner.get('start_ticks','')).isdigit()
            and str(owner['start_ticks']) == str(process.get('start_ticks')) and owner.get('argv_sha256') == digest,
            '原控制进程与 Agent 执行身份不一致。')
    identity_fields = ('pid','start_ticks','argv')
    exits = []
    for path in (run/'exits').glob('*.json'):
        row = read(path)
        if all(row.get('process',{}).get(k) == process[k] for k in identity_fields):
            require(not path.is_symlink(), 'Agent 退出记录的路径无效。')
            exits.append((path.name,row))
    require(len(exits) == 1, '缺少唯一匹配的 Agent 退出回执。')
    exit_name, result = exits[0]
    require(type(result.get('returncode')) is int and result['returncode'] != 0
            and result.get('status') == state.get('status')
            and state.get('status') not in COMPLETE | LIVE | {'stopped'},
            '原 Agent 不具有已确认的异常退出。')
    profile = runtime.get('profile') or {}
    gpu = profile.get('gpu')
    task = cfg.get('task_contract') or {}
    source_sha = hashlib.sha256((run/'source.txt').read_bytes()).hexdigest()
    workspace = work/'workspace'
    spec = doc['input']
    require(doc.get('id') == work.name == run.name and task.get('benchmark_id') == run.name
            and task.get('source_sha256') == cfg.get('source_text_sha256') == source_sha
            and grant.get('run_ids') == [run.name] and grant.get('source_sha256') == source_sha
            and cfg.get('authorization') == str(work/'authorization.json')
            and cfg.get('lite_root') == str(workspace) and not workspace.is_symlink()
            and (workspace/'lite/__main__.py').is_file()
            and cfg.get('framework_release') == profile.get('release') and Path(runtime['python']).is_file()
            and cfg.get('studio_routes') == {'writer':spec['writer_api'],'visual':spec['visual_api']}
            and bool(cfg.get('studio_validate_only')) == bool(spec.get('validate_only'))
            and bool(cfg.get('studio_full_preflight')) == bool(spec.get('full_preflight'))
            and bool(cfg.get('studio_manual_takes')) == bool(spec.get('manual_takes'))
            and type(gpu) is int and gpu in (0,1) and task.get('physical_gpu') == gpu
            and grant.get('physical_gpus') == [gpu],
            '原任务、输入、工作区、模型路由或 GPU 授权不一致。')
    h3 = Path(cfg['h3_config'])
    require(h3 in (work/'h3.json',run/'h3.runtime.yaml') and h3.is_file() and not h3.is_symlink()
            and str(read(h3).get('cuda_device')) == str(gpu)
            and all(str(cfg.get(name,{}).get('device')) == str(gpu) for name in ('audio_provider','image_provider')),
            '原工作区的模型配置与 GPU 授权不一致。')
    read_staged_input(work)
    verify_resume_operations(run, state, pid)
    return {'control':control, 'process':process, 'exit_name':exit_name, 'exit':result,
            'files':{str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in (*paths,h3)}}



def verified_portrait_repair(run,stage,event,completed):
    """Bind a completed voice-review stage to its successful, untruncated retry."""
    match=re.fullmatch(r'asset/([A-Za-z0-9_-]+)/version_([0-9]+)/review_([0-9]+)/portrait-audio/[^/]+',stage)
    if not match or not event or completed.get('kind')!='stage_completed':return False
    if event.get('name','').rpartition('/format_')[0]!=stage:return False
    ident,version,take=match.groups()
    expected='asset_review_'+version+'_'+take+'_'+hashlib.sha256(ident.encode()).hexdigest()[:12]
    artifact=run/'artifacts'/(expected+'.json')
    if completed.get('stage')!=expected or completed.get('artifact')!=str(artifact) or artifact.resolve()!=artifact:return False
    folder=Path(event['record'])
    if folder.parent!=run/'calls' or folder.resolve()!=folder:return False
    if not re.fullmatch(r'[a-f0-9]{24}',folder.name):return False
    request=read(folder/'request.json')
    if request['name']!=event['name'] or request['provider']!='gemini':return False
    physical=folder/'physical_1'
    chunks=read(physical/'response.json')
    if (not isinstance(chunks,list) or not chunks or not all(isinstance(c,dict) for c in chunks)
            or not any(c.get('finishReason')=='STOP' for chunk in chunks for c in chunk.get('candidates',[]))):return False
    if any(c.get('finishReason')=='MAX_TOKENS' for chunk in chunks for c in chunk.get('candidates',[])):return False
    data=json.loads(read(folder/'answer.json')['text'])
    return (isinstance(data,dict) and data.get('decision') in ('accept','revise')
            and data==read(artifact) and verified_gemini_stream(physical,chunks))

def verified_gemini_stream(folder, chunks):
    """Verify an already completed streamed response without contacting the provider."""
    if not isinstance(chunks,list) or not chunks:
        return False
    try:
        request=folder.parent/'request.json'
        body=folder/'response.body'
        files=(request,body,folder/'submitted.json',folder/'response_metadata.json',
               folder/'response.json',folder.parent/'answer.json')
        if not all(p.is_file() and not p.is_symlink() for p in files):
            return False
        if any((folder/name).exists() for name in ('response_issue.json','failure.json','embedded_failure.json')):
            return False
        meta=read(files[3])
        submitted=read(files[2])
        req=read(request)
        answer=read(files[-1])
        raw=body.read_bytes()
        if not (submitted['provider']==req['provider']=='gemini' and req['name']==submitted['name']
                and meta['http_status']==200 and len(raw)==meta['byte_count']
                and meta['raw_body_sha256']==hashlib.sha256(raw).hexdigest()
                and meta['request_sha256']==hashlib.sha256(request.read_bytes()).hexdigest()):
            return False
        def visible(x):
            if isinstance(x,list):
                return [visible(v) for v in x]
            if isinstance(x,dict):
                return {k:visible(v) for k,v in x.items()
                        if k not in ('reasoning_content','reasoning','thinking_content','thoughtSignature')
                        and not (k=='text' and x.get('thought') is True)}
            return x
        def invalid(value):
            raise ValueError(value)
        if visible(json.loads(raw,parse_constant=invalid))!=chunks:
            return False
        output=[];finished=False;usage={};response_ids=set()
        for item in chunks:
            if not isinstance(item,dict) or 'error' in item:
                return False
            if item.get('responseId'):
                response_ids.add(item['responseId'])
            if item.get('usageMetadata'):
                usage=item['usageMetadata']
            candidates=item.get('candidates',[])
            if not isinstance(candidates,list) or len(candidates)>1:
                return False
            for c in candidates:
                if finished or c.get('index',0)!=0:
                    return False
                if 'finishReason' in c:
                    if c['finishReason']=='MAX_TOKENS':
                        # Only account for an exhausted response when a later format
                        # attempt completed this very stage. Never accept its content.
                        stage,sep,n=req['name'].rpartition('/format_')
                        if not sep or n not in ('1','2'):return False
                        recovered=False
                        retry_event=None
                        with (folder.parents[2]/'events.jsonl').open() as events:
                            for line in events:
                                event=json.loads(line)
                                if (event.get('kind')=='model_completed' and
                                    event.get('name') in {stage+'/format_'+str(j) for j in range(int(n)+1,4)}):
                                    recovered=True
                                    retry_event=event
                                elif retry_event is not None:
                                    if verified_portrait_repair(folder.parents[2],stage,retry_event,event):break
                                    retry_event=None
                                if recovered and event.get('kind')=='stage_completed' and event.get('stage')==stage:
                                    break
                            else:return False
                    elif c['finishReason']!='STOP':
                        return False
                    finished=True
                parts=c['content']['parts']
                if not isinstance(parts,list):
                    return False
                for part in parts:
                    if not isinstance(part,dict):
                        return False
                    if not part.get('thought') and 'text' in part:
                        output.append(part['text'])
        return (finished and len(response_ids)<=1 and bool(output) and bool(''.join(output).strip())
                and answer['text']==''.join(output) and isinstance(usage,dict) and bool(usage)
                and answer['usage']['provider']=='gemini' and answer['usage']['usage_metadata']==usage)
    except (ValueError,TypeError,AttributeError,KeyError,IndexError,OSError,RecursionError):
        return False



def verified_gateway_replacement(source):
    """Allow later resumes only for a successful, hash-bound, single HTTP 504 replacement.
    Original usage remains unknown. This check never authorizes a new submission.
    """
    try:
        folder=source.parent
        if not re.fullmatch('physical_[123]', source.name):return False
        target=folder/('physical_'+str(1+int(source.name[-1])))
        def raw(path):
            if path.is_symlink() or not path.is_file():raise ValueError('missing receipt')
            return path.read_bytes()
        def data(path):return json.loads(raw(path))
        def sha(path):return hashlib.sha256(raw(path)).hexdigest()
        req=folder/'request.json'
        failure=source/'failure.json'
        sent=source/'submitted.json'
        if (source.is_symlink() or target.is_symlink() or any(source.glob('response*'))
                or any((target/f).exists() for f in ('failure.json','response_issue.json','embedded_failure.json'))
                or raw(folder/'gateway504.dispatch').decode()!=target.name
                or data(folder/'gateway504.json')!={'version':'gateway504_once','original':source.name,
                'replacement':target.name,'request_sha256':sha(req),'submitted_sha256':sha(sent),
                'failure_sha256':sha(failure),'original_cost_unknown':True}):
            return False
        f=data(failure)
        if not (f.get('http_status') in (408,425,500,502,503,504,520,521,522,523,524,529,598,599)
                or (f.get('http_status') is None and f.get('transient_transport') is True)) or f['definitive'] is not False or f['request_sha256']!=sha(req):return False
        request=data(req)
        for p in (sent,target/'submitted.json'):
            submit=data(p)
            if submit['provider']!=request['provider'] or submit['name']!=request['name']:return False
        body=raw(target/'response.body')
        meta=data(target/'response_metadata.json')
        if (meta['http_status']!=200 or meta['request_sha256']!=sha(req)
                or meta['raw_body_sha256']!=hashlib.sha256(body).hexdigest() or meta['byte_count']!=len(body)):
            return False
        result=json.loads(body)
        answer=data(folder/'answer.json')
        provider=request['provider']
        if provider=='gemini':
            if isinstance(result,list):return verified_gemini_stream(target,data(target/'response.json'))
            parts=result['candidates'][0]['content']['parts']
            return (answer['usage']['provider']=='gemini' and isinstance(data(target/'response.json'),dict)
                    and bool(answer['text'].strip()) and answer['text']==''.join(
                        part.get('text','') for part in parts if not part.get('thought')))
        return (provider in ('doubao','glm') and answer['usage']['provider']==provider
                and isinstance(data(target/'response.json'),dict) and bool(answer['text'].strip())
                and answer['text']==result['choices'][0]['message']['content'])
    except (ValueError,TypeError,KeyError,OSError,AttributeError,IndexError,RecursionError):
        return False


def verify_resume_operations(run, state, old_pid):
    """An unresolved physical submission is an operator blocker, not a restart budget."""
    groups = {old_pid}
    accounted = state.get('accounted_operations')
    if not isinstance(accounted,list) or not all(isinstance(p,str) for p in accounted):
        raise RuntimeError('缺少原始调用记账。')
    submitted = list((run/'calls').glob('*/physical_*/submitted.json'))
    submitted.extend((run/'media').rglob('submitted.json'))
    for folder in {Path(p) for p in accounted} | {p.parent for p in submitted}:
        if not folder.is_absolute() or folder.resolve() != folder or run not in folder.parents:
            raise RuntimeError('原始调用记录不在任务目录内。')
        if folder.parent.parent == run/'calls' and re.fullmatch(r'physical_[0-9]+',folder.name):
            failure = read(folder/'failure.json',{})
            reply=read(folder/'response.json')
            if (folder/'response_issue.json').exists() or not (
                isinstance(reply,dict) or verified_gemini_stream(folder,reply)
                or (reply is None and failure and verified_gateway_replacement(folder))
                or (not isinstance(reply,list) and failure.get('definitive') is True)
            ):
                raise RuntimeError('有未确认的原模型请求，须先对账。')
        elif run/'media' in folder.parents:
            process = read(folder/'process.json',{})
            failure = read(folder/'launch_failure.json',{}) or read(folder/'worker_failure.json',{})
            if type(process.get('pid')) is int and process['pid'] > 0 and str(process.get('start_ticks','')).isdigit():
                groups.add(process['pid'])
            elif failure.get('definitive') is not True:
                raise RuntimeError('有未确认的原始本地进程。')
            if not (failure.get('definitive') is True or isinstance(read(folder/'worker_response.json'),dict)
                    or read(folder/'worker_status.json',{}).get('status') in ('completed','failed')):
                raise RuntimeError('有未完成对账的原始本地请求。')
        else:
            raise RuntimeError('原始调用种类无法确认。')
    for entry in Path('/proc').iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry/'stat').read_text().rsplit(')',1)[1].split()
            if stat[0] not in ('Z','X') and int(stat[2]) in groups:
                raise RuntimeError('原执行进程组尚未退出。')
        except (FileNotFoundError,ProcessLookupError,PermissionError,IndexError):
            continue


def resume_job(data_dir, ident):
    """Private operator entry point. Keep the original control record in an exclusive claim."""
    os.umask(0o077)
    service = Production(data_dir)
    work, run = service.folder(ident), service.runs/ident
    with locked(work/'control.lock'):
        control = read(work/'control.json',{})
        proof = resume_receipt(work,run,control)
        key = fingerprint(proof['exit'])
        claims = work/'resume_claims'
        if claims.is_symlink():
            raise RuntimeError('同任务恢复记录目录无效。')
        claims.mkdir(mode=0o700,exist_ok=True)
        with (claims/(key+'.json')).open('x',encoding='utf-8') as stream:
            json.dump(proof,stream,ensure_ascii=False,allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        runtime = read(work/'runtime.json')
        with (work/'worker.log').open('ab') as log:
            child = subprocess.Popen([runtime['python'],'-B',str(Path(__file__).resolve()),'resume-worker',
                                      str(service.data),ident,key], stdin=subprocess.DEVNULL,
                                     stdout=log,stderr=log,start_new_session=True,close_fds=True)
        threading.Thread(target=child.wait,daemon=True).start()
        owner = identity(child.pid)
        if not owner:
            raise RuntimeError('同任务恢复进程未能启动，原证据已保留。')
        write(work/'control.json',{'phase':'queued','owner':owner,'resume_claim':key,'updated_at':time.time()})
    return {'job':ident,'phase':'queued','resume_claim':key,'owner':owner}


def read_staged_input(work):
    expected = read(work/'job.json', {}).get('staged_input_sha256')
    if expected is None:
        return None
    value = read(work/'staged_input.json')
    if not isinstance(value, dict) or fingerprint(value) != expected:
        raise RuntimeError('分步制作的批准输入已改变。')
    return value


def set_phase(work, phase, *, owner=None, **extra):
    with locked(work/'control.lock'):
        doc = read(work/'control.json', {})
        if owner and doc.get('owner')!=owner:
            raise LostOwnership('制作授权记录已改变，待核对原始回执。')
        doc.update(phase=phase, updated_at=time.time(), **extra)
        write(work/'control.json', doc)


def gpu_available(device):
    """Delay entry while another GPU client holds the selected physical GPU."""
    try:
        inventory = subprocess.run(['nvidia-smi','--query-gpu=index,uuid','--format=csv,noheader,nounits'],
                                   capture_output=True,text=True,timeout=12,check=True)
        ids = dict(tuple(x.strip() for x in row.split(',',1)) for row in inventory.stdout.splitlines())
        uuid = ids[str(device)]
        jobs = subprocess.run(['nvidia-smi','--query-compute-apps=gpu_uuid,pid','--format=csv,noheader,nounits'],
                              capture_output=True,text=True,timeout=12,check=True)
        return all(line.split(',',1)[0].strip()!=uuid for line in jobs.stdout.splitlines())
    except (OSError, KeyError, ValueError, subprocess.SubprocessError):
        raise RuntimeError('GPU 状态查询失败。') from None


def protected_active(profile, protected):
    for name in protected:
        run = Path(name)
        cfg = read(run/'config.json',{})
        if (cfg.get('task_contract') or {}).get('physical_gpu') != profile['gpu']:
            continue
        p = read(run/'process.json',{})
        observed = identity(p.get('pid'))
        if observed and observed['start_ticks'] == str(p.get('start_ticks')):
            return True
    return False


class Gate:
    """Hold a Studio capacity lease. Honor pause only outside dispatched operations."""
    def __init__(self, work, shared, runtime, owner=None, *, resume_run=None):
        self.work, self.profile, self.owner = work, runtime['profile'], owner
        self.protected = runtime.get('protected_runs', [])
        self.lease = (shared/f"gpu-{self.profile['gpu']}.lock").open('a')
        self.held = False
        self.resume_run = resume_run

    def release(self):
        if self.held:
            fcntl.flock(self.lease, fcntl.LOCK_UN)
            self.held = False

    def verify_owner(self):
        if self.owner and read(self.work/'control.json',{}).get('owner') != self.owner:
            raise LostOwnership('制作授权记录已改变，待核对原始回执。')
        if self.resume_run is not None and any(
            p.exists() or p.is_symlink() for p in (self.resume_run/'STOP', self.work/'STOP')
        ):
            raise ResumeStopped('等候 GPU 时收到 STOP，保留原任务。')

    def checkpoint(self):
        # Never poll for pause from inside a network request, H3 job, or GPU lock.
        # This adapter runs before the next generate/review call and at a manual selection.
        paused = False
        while (self.work/'pause.json').is_file():
            self.verify_owner()
            with locked(self.work/'control.lock'):
                if not (self.work/'pause.json').is_file():
                    break
                self.release()
                if not (self.work/'paused.json').exists():
                    write(self.work/'paused.json', {'at':time.time()})
                paused = True
            time.sleep(0.5)
        if paused:
            (self.work/'paused.json').unlink(missing_ok=True)
        while not self.held:
            self.verify_owner()
            if not (self.work/'waiting_gpu').exists():
                (self.work/'waiting_gpu').touch()
            if (self.work/'pause.json').is_file():
                return
            try:
                fcntl.flock(self.lease, fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                time.sleep(1)
                continue
            try:
                available = not protected_active(self.profile, self.protected) and gpu_available(self.profile['gpu'])
            except Exception:
                fcntl.flock(self.lease, fcntl.LOCK_UN)
                raise
            if available:
                (self.work/'waiting_gpu').unlink(missing_ok=True)
                self.held = True
                return
            fcntl.flock(self.lease, fcntl.LOCK_UN)
            for _ in range(8):
                if (self.work/'pause.json').is_file():
                    break
                time.sleep(1)

    def wait_for_user(self, ready, check_stop):
        self.release()
        while True:
            self.verify_owner()
            check_stop()
            with locked(self.work/'control.lock'):
                if (self.work/'pause.json').is_file():
                    if not (self.work/'paused.json').is_file():
                        write(self.work/'paused.json',{'at':time.time()})
                elif ready():
                    break
            time.sleep(.5)
        # Committing the selected take may trigger more generation or review.
        self.ready()

    def ready(self):
        self.checkpoint()
        while not self.held:
            self.checkpoint()
        self.verify_owner()


def prepare_config(work, run, spec, profile):
    release = Path(profile['release']).resolve(strict=True)
    manifest = read(release/'manifest.json')
    paths = manifest['files']
    if not paths or 'lite/__main__.py' not in paths:
        raise RuntimeError('发布清单不完整。')
    workspace = work/'workspace'
    workspace.mkdir(mode=0o700)
    shutil.copyfile(release/'manifest.json', workspace/'manifest.json')
    for name, digest in paths.items():
        if Path(name).is_absolute() or '..' in Path(name).parts:
            raise RuntimeError('发布清单路径无效。')
        origin = release / name
        if origin.is_symlink() or not origin.resolve().is_relative_to(release):
            raise RuntimeError('Invalid source path')
        (workspace / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(origin, workspace / name)
        if hashlib.sha256((workspace/name).read_bytes()).hexdigest() != digest:
            raise RuntimeError('发布文件校验失败。')
    cfg = read(Path(profile['template']))
    # Bind private media paths to this workspace.
    # Strip any old recovery or evidence grants before constructing the new project's authorization.
    for name in ('selective_repair','unknown_request_recovery','explicit_recovery','asset_adoptions',
                 'calibration_recovery','asset_attempt_exception','external_supervision'):
        cfg.pop(name,None)
    auth = read(Path(cfg['authorization']))
    src = ('# '+spec['title']+'\n\n'+spec['prompt']+'\n').encode()
    (work/'source.md').write_bytes(src)
    digest = hashlib.sha256(src).hexdigest()
    gpu = profile['gpu']
    if type(gpu) is not int or gpu not in (0,1):
        raise ValueError('配置的 GPU 无效。')
    seconds = spec['seconds']
    limits = [max(4,round(seconds*.88)), min(630,round(seconds*1.15))]
    cfg.update(lite_root=str(workspace), framework_release=str(release),
               target_seconds=seconds, max_final_seconds=limits[1], video_aspect_ratio=spec['aspect'],
               source_text_sha256=digest, authorization=str(work/'authorization.json'))
    cfg.pop('studio_validate_only',None)
    if spec.get('validate_only'):
        if 'studio_validate_only' not in (workspace/'lite/media.py').read_text():raise RuntimeError('版本不支持验证')
        cfg['studio_validate_only']=True
    cfg.pop('studio_full_preflight',None)
    if spec.get('full_preflight'):
        if 'lite/full_precheck.py' not in paths:
            raise RuntimeError('当前版本不支持全片预检，任务未开拍。')
        cfg['studio_full_preflight'] = True
    policy = cfg['character_reference_policy']
    policy.pop('max_candidates_per_character', None)
    policy.update(max_candidates_per_stage=6, max_stages_per_character=8)
    cfg.update(readiness_policy='execution', preparation_policy='studio_preparation',
               audition_revision_policy='bound_voice', reference_review_scope='technical',
               asset_fallback_policy='reference_fallback')

    cfg['studio_sound_design'] = True
    cfg['post_score'] = False
    cfg.setdefault('editing_policy',{})['background_music'] = 'none'
    import re as sound_re
    cfg.pop('native_score',None)
    brief=spec['prompt']
    if not sound_re.search(r'(?:不要|严禁|禁止|无|不加|不用|不允许|关闭|不需要|禁用|不使用|取消|去掉|不含|没有|不带)(?:任何|所有|添加|加入|全程|出现|使用|生成|有)*\s*(?:背景配乐|背景音乐|音乐|配乐|bgm)|纯环境音|只保留环境声|\b(?:no|without|disable)\s+(?:any\s+)?(?:background\s+)?(?:music|score|bgm)\b',brief,sound_re.I):
        cfg['native_score']='period' if sound_re.search(r'古代|古风|古装|国风|古典|江湖|武侠|仙侠|朝代|ancient China|wuxia',brief,sound_re.I) else 'modern'
    auth['maximum_post_music_cues'] = 0
    cfg['studio_manual_takes'] = bool(spec.get('manual_takes'))
    cfg['studio_routes'] = {'writer':spec['writer_api'],'visual':spec['visual_api']}
    cfg['review_system']['visual_provider'] = spec['visual_api']
    cfg.setdefault('industrial_production',{'multishot':True}).update(input_mode=spec['mode'], selection='manual' if spec['manual'] else 'editor')
    cfg['task_contract'].update(benchmark_id=run.name, story_index=1, source_sha256=digest, physical_gpu=gpu,
                                min_seconds=limits[0], max_seconds=limits[1])
    cfg['image_provider']['device'] = cfg['audio_provider']['device'] = gpu
    cfg['audio_provider']['lock_file'] = str(Path(cfg['gpu_lock_dir'])/f'gpu_{gpu}.lock')
    h3 = read(Path(cfg['h3_config']))
    h3['cuda_device'] = str(gpu)
    write(work/'h3.json',h3)
    cfg['h3_config'] = str(work/'h3.json')
    auth.update(benchmark_id=run.name,source_sha256=digest,physical_gpus=[gpu],run_ids=[run.name],
                story_indices=[1],story_title=spec['title'],target_seconds=seconds,
                duration_seconds=limits,video_aspect_ratio=spec['aspect'],scope='Single Studio submission')
    keys.configure(cfg,profile,spec)
    write(work/'authorization.json',auth)
    return cfg


def apply_cast(cfg, cast):
    modes=cfg.pop('_cast_modes',{}) if cfg.get('readiness_policy')=='execution' else {}
    cfg['generation_contract']['cast'] = {name: {'image_asset_id':f'char_r{i}', 'voice_asset_id':f'voice_r{i}',
                                                  'description': desc} for i,(name,desc) in enumerate(cast.items(),1)}
    cfg['character_reference_policy'].update(first_stage_from_bound_image_roles=list(cast),
                                           stable_single_stage_roles=list(cast),role_transition_modes={k:v for k,v in modes.items() if k in cast})


def make_cast(work, spec, cfg, gate):
    from lite.providers import Models
    from lite.storage import Store
    s = Store(work/'casting')
    model = Models(s, cfg)
    def validate(doc):
        rows = doc.get('cast')
        if not isinstance(rows,list) or not 1 <= len(rows) <= 12:
            raise ValueError('Return one to twelve cast entries.')
        result = {}
        for row in rows:
            if not isinstance(row,dict):
                raise ValueError('Expected a named role.')
            name = row.get('name')
            val = row.get('appearance')
            if not isinstance(name,str) or name.strip() in result:
                raise ValueError('Use distinct role names.')
            result.update(cast_rows({name:val}))
        if cfg.get('readiness_policy')=='execution':
            cfg['_cast_modes']={r['name'].strip():'reversible_appearance' for r in rows
                if r.get('transition')=='reversible_appearance' and r.get('age_change') is False}
        return result
    gate.ready()
    cast = model.json('studio/cast', '抽取或设计这部故事必需的发声角色。原作保留人名和关系。给每位角色一个简短、唯一、固定的中文名和一到两句英文外观描述。'
                      '返回 {"cast":[{"name":"角色名","appearance":"English visual description","transition":"reversible_appearance","age_change":false}]}。同龄换装、分身、本体与魂魄、同时存在的不同形态必须用 reversible_appearance。存在真实年龄跨度时用 chronological_age 且 age_change 为 true。只保留必要角色。',
                      {'title':spec['title'],'brief':spec['prompt'],'duration_seconds':spec['seconds']},
                      provider=spec['cast_api'], max_tokens=2200,validate=validate)
    write(work/'cast.json',cast)
    return cast


def dispatch_provider(routes, name, provider, media):
    if name.startswith(('screenplay/', 'director/')) and provider == 'glm' and not media:
        # Leave the existing writing route in charge of its native Doubao sampling.
        return 'gemini' if routes.get('writer') == 'gemini' else provider
    if provider == 'doubao' and media:
        return routes.get('visual', 'doubao')
    return provider


def launch_cli(work, run, cfg, gate, *, staged=None, resume=False):
    """Per-submission UI adapters delegate to the unchanged release at dispatch boundaries."""
    import lite.__main__ as cli
    if staged is not None:
        from lite.staged_production import commit_video_inputs
        from staged_worker import project_folder
        root = project_folder(work.parents[1], staged['project_id'])

        class StagedFilmAgent(cli.FilmAgent):
            def run(self):
                commit_video_inputs(self, project_root=root, screenplay=staged['screenplay'],
                                    storyboard=staged['storyboard'], assets=staged['assets'])
                return super().run()

        cli.FilmAgent = StagedFilmAgent
    if cfg.get('studio_manual_takes'):
        from lite import completion_flow
        from lite.storage import Stopped, candidate_quality
        from take_review import select, annotate
        if not completion_flow.enabled(cfg):
            raise RuntimeError('当前发布版本不支持制作中选片。')
        choose = completion_flow.choose
        def check_stop():
            if (run/'STOP').exists():
                raise Stopped('Explicit STOP requested')
        def choose_for_studio(candidates):
            return select(work,run,candidates,choose(candidates),candidate_quality,gate,check_stop)
        prefix = completion_flow.realized_prefix
        def record_choice(agent):
            annotate(work,agent.s.data.get('selected'))
            return prefix(agent)
        completion_flow.choose,completion_flow.realized_prefix = choose_for_studio,record_choice
    class StudioModels(cli.Models):
        def text(self, name, system, user, **kwargs):
            gate.ready()
            kwargs['provider'] = dispatch_provider(cfg['studio_routes'],name,kwargs.get('provider','glm'),kwargs.get('media'))
            return super().text(name,system,user,**kwargs)
    class StudioMedia(cli.Media):
        def _worker(self,*args,**kwargs):
            gate.ready()
            return super()._worker(*args,**kwargs)
        def render(self,*args,**kwargs):
            gate.ready()
            return super().render(*args,**kwargs)
        def assemble(self,*args,**kwargs):
            gate.ready()
            return super().assemble(*args,**kwargs)
    class StudioStore(cli.Store):
        def check_stop(self):
            super().check_stop()
            if ((self.data.get('current') or {}).get('stage')=='awaiting_story_choice'
                    and not (self.run/'artifacts/production_choice.json').exists()):
                gate.wait_for_user(lambda:(self.run/'artifacts/production_choice.json').is_file(),super().check_stop)
    # This Python process and its imported class bindings are private to this new job.
    cli.Models,cli.Media,cli.Store = StudioModels,StudioMedia,StudioStore
    sys.argv = ['lite','resume','--run',str(run)] if resume else [
        'lite','start','--run',str(run),'--config',str(work/'config.json'),'--source',str(work/'source.md')]
    return cli.main()


def worker(data_dir, ident, *, resume_claim=None):
    os.umask(0o077)
    service = Production(data_dir)
    work, run = service.folder(ident), service.runs/ident
    # Parent saves the launch receipt while holding this lock. No second owner is admitted.
    with locked(work/'control.lock'):
        control = read(work/'control.json',{})
        owner = identity(os.getpid())
        if (not owner or control.get('owner') != owner or control.get('phase') != 'queued'
                or control.get('resume_claim') != resume_claim):
            return 4
    gate = None
    try:
        spec = read(work/'job.json')['input']
        staged = read_staged_input(work)
        runtime = read(work/'runtime.json')
        if resume_claim is not None:
            if not re.fullmatch(r'[a-f0-9]{64}',resume_claim):
                raise LostOwnership('同任务恢复记录无效。')
            claim = work/'resume_claims'/(resume_claim+'.json')
            if claim.is_symlink() or claim.parent.is_symlink():
                raise LostOwnership('同任务恢复记录的路径无效。')
            proof = read(claim,{})
            if not proof or fingerprint(proof.get('exit')) != resume_claim:
                raise LostOwnership('同任务恢复记录已改变。')
            gate = Gate(work,service.data,runtime,owner=owner,resume_run=run)
            gate.ready()
            if proof != resume_receipt(work,run,proof['control']):
                raise LostOwnership('等待期间原任务的执行证据已改变。')
            cfg = read(run/'config.json')
            gate.resume_run = None  # The native Store checks STOP at its normal dispatch boundaries.
        else:
            if run.exists() or (work/'workspace').exists():
                raise RuntimeError('任务目录已有制作记录。')
            gate = Gate(work,service.data,runtime,owner=owner)
            gate.ready()
            storage=service.capacity_for(runtime['profile'],spec['seconds'])
            if not storage['ok']:
                set_phase(work,'error',owner=owner,problem='磁盘空间不足')
                return 1
            set_phase(work,'preparing',owner=owner)
            cfg = prepare_config(work,run,spec,runtime['profile'])
        os.chdir(cfg['lite_root'])
        sys.path.insert(0,cfg['lite_root'])
        os.environ.update(PYTHONPATH=cfg['lite_root'],PATH=cfg['media_bin']+os.pathsep+os.environ.get('PATH',''))
        if resume_claim is None:
            cast = staged['cast'] if staged is not None else spec['cast']
            if not cast:
                set_phase(work,'casting',owner=owner)
                cast = make_cast(work,spec,cfg,gate)
            apply_cast(cfg,cast)
            write(work/'config.json',cfg)
            gate.ready()
            set_phase(work,'preflight',owner=owner)
            # The Agent start entry performs its normal preflight and keeps the receipt in the new run.
        set_phase(work,'running',owner=owner)
        if read(work/'job.json')['input'].get('validate_only'):
            if cfg.get('studio_validate_only') is not True:raise RuntimeError('验证配置丢失')
        code = launch_cli(work,run,cfg,gate,staged=staged,resume=resume_claim is not None)
        outcome = read(run/'state.json',{}).get('status','error')
        if code==0 and outcome in COMPLETE and (run/'report.json').is_file():
            set_phase(work,outcome,owner=owner)
        elif outcome=='stopped':
            set_phase(work,'stopped',owner=owner)
        else:
            code_txt = outcome if re.fullmatch(r'[a-z_]{1,55}',str(outcome)) else 'agent_error'
            set_phase(work,'error',owner=owner,problem=code_txt)
        return code
    except LostOwnership:
        return 4
    except ResumeStopped:
        set_phase(work,'stopped',owner=owner)
        return 0
    except Exception as err:
        import traceback
        traceback.print_exc()
        problem = '磁盘写入空间或配额已用尽' if isinstance(err,OSError) and err.errno in (errno.ENOSPC,errno.EDQUOT) else type(err).__name__
        try:
            set_phase(work,'error',owner=owner,problem=problem)
        except LostOwnership:
            return 4
        return 1
    finally:
        if gate:
            gate.release()
            gate.lease.close()


if __name__=='__main__':
    if len(sys.argv) == 4:
        if sys.argv[1] == 'worker':
            sys.exit(worker(sys.argv[2],sys.argv[3]))
        if sys.argv[1] == 'resume-job':
            print(json.dumps(resume_job(sys.argv[2],sys.argv[3]),ensure_ascii=False))
    if len(sys.argv) == 5 and sys.argv[1] == 'resume-worker':
        sys.exit(worker(sys.argv[2],sys.argv[3],resume_claim=sys.argv[4]))
