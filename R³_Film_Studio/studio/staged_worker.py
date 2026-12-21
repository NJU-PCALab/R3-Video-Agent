"""Run one explicitly requested stage in a private, project-bound Agent workspace."""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time

from production import (
    Gate, LostOwnership, Production, apply_cast, cast_rows, dispatch_provider,
    identity, locked, make_cast, prepare_config, read, source_input, write,
)

PROJECT_ID = re.compile(r'stage_[a-f0-9]{32}')
OPERATION_ID = re.compile(r'[a-f0-9]{32}')
STAGES = ('screenplay', 'storyboard', 'assets')


def validation_message(error):
    message = str(error)
    if isinstance(error, ValueError) and message and len(message) <= 360 and not re.search(r'[/\\]|https?:', message):
        return message
    return '该阶段的内容未通过结构校验。'


def project_folder(data, project_id):
    if not isinstance(project_id, str) or not PROJECT_ID.fullmatch(project_id):
        raise KeyError('找不到分步制作项目。')
    root = Path(data) / 'staged' / project_id
    if root.resolve() != root or not (root/'project.json').is_file():
        raise KeyError('找不到分步制作项目。')
    return root


def operation_folder(root, name):
    if not isinstance(name, str) or not OPERATION_ID.fullmatch(name):
        raise KeyError('找不到此阶段任务。')
    folder = root / 'ops' / name
    if folder.resolve() != folder or not (folder/'request.json').is_file():
        raise KeyError('找不到此阶段任务。')
    return folder


def project_runtime(production, project_id):
    root = project_folder(production.data, project_id)
    runtime = read(root/'agent_runtime.json')
    if not runtime or not Path(runtime['python']).is_file() or not (Path(runtime['profile']['release'])/'manifest.json').is_file():
        raise RuntimeError('该项目的固定 Agent 发布版本不可用。')
    return runtime


@lru_cache(maxsize=8)
def release_prompts(python, release):
    process = subprocess.run([python,'-B',str(Path(__file__).resolve()),'defaults',release],
                             capture_output=True,text=True,timeout=15,check=True)
    prompts = json.loads(process.stdout)
    if set(prompts) != set(STAGES) or not all(isinstance(v,str) and v for v in prompts.values()):
        raise RuntimeError('分步制作的模板格式无效。')
    return prompts


def default_prompts(production, profile_id):
    profile = production.staged_profile(profile_id)
    return release_prompts(production.settings['python'],profile['release'])


def launch(production, project_root, operation_root):
    root = project_folder(production.data, project_root.name)
    op = operation_folder(root, operation_root.name)
    if root != project_root or op != operation_root:
        raise RuntimeError('阶段任务目录不属于此项目。')
    request = read(op/'request.json')
    spec = source_input(request['input'])
    runtime_path = root/'agent_runtime.json'
    if not runtime_path.is_file():
        import llm_settings
        profile = llm_settings.pin(production.data,production.staged_profile(spec['profile']),spec)
        python = production.settings.get('python')
        if not python or not Path(python).is_file():
            raise RuntimeError('分步制作环境尚未接入。')
        write(runtime_path, {'profile':profile,'python':python,
                             'protected_runs':production.settings.get('protected_runs', [])})
    runtime = project_runtime(production, root.name)
    capacity = production.capacity_for(runtime['profile'])
    if not capacity['ok']:
        raise RuntimeError(capacity['message'])
    with locked(op/'control.lock'):
        if (op/'runtime.json').exists():
            return
        with (op/'worker.log').open('ab') as log:
            child = subprocess.Popen([runtime['python'], '-B', str(Path(__file__).resolve()), 'run',
                                      str(production.data), root.name, op.name],
                                     stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        threading.Thread(target=child.wait, daemon=True).start()
        owner = identity(child.pid)
        if owner is None:
            raise RuntimeError('阶段工作进程未能启动。')
        ledger = {'owner':owner,'phase':'queued','started_at':time.time()}
        write(op/'control.json', ledger)
        write(op/'runtime.json', ledger)


def phase(op, owner, value):
    with locked(op/'control.lock'):
        current = read(op/'runtime.json', {})
        if current.get('owner') != owner:
            raise LostOwnership('阶段作业的归属已改变。')
        write(op/'runtime.json', {**current,'phase':value,'updated_at':time.time()})


class StageGate:
    def __init__(self, op, data, runtime, owner, *, images):
        self.op, self.owner = op, owner
        self.gpu = Gate(op,data,runtime,owner=owner) if images else None

    def ready(self):
        if read(self.op/'control.json',{}).get('owner') != self.owner:
            raise LostOwnership('阶段作业的归属已改变。')
        if self.gpu:
            self.gpu.ready()

    def close(self):
        if self.gpu:
            self.gpu.release()
            self.gpu.lease.close()


def worker(data, project_id, operation_id):
    os.umask(0o077)
    prod = Production(data)
    root = project_folder(prod.data, project_id)
    op = operation_folder(root, operation_id)
    with locked(op/'control.lock'):
        owner = identity(os.getpid())
        ledger = read(op/'runtime.json', {})
        if not owner or ledger.get('owner') != owner or ledger.get('phase') != 'queued':
            return 4
    gate = None
    try:
        runtime = project_runtime(prod, project_id)
        request = read(op/'request.json')
        stage = request['stage']
        if request['project_id'] != project_id or request['operation_id'] != operation_id or stage not in STAGES:
            raise ValueError('阶段请求与当前项目不匹配。')
        work = op/'agent'
        work.mkdir(mode=0o700)
        run = op/('stage_' + operation_id)
        spec = {**source_input(request['input']), 'manual':False, 'manual_takes':False}
        cfg = prepare_config(work,run,spec,runtime['profile'])
        sys.path.insert(0,cfg['lite_root'])
        os.environ.update(PYTHONPATH=cfg['lite_root'],PATH=cfg['media_bin']+os.pathsep+os.environ.get('PATH',''))

        from lite.__main__ import preflight
        from lite import asset_lifecycle, staged_production
        from lite.agent import FilmAgent
        from lite.h3_defaults import new_run_config
        from lite.media import Media
        from lite.providers import Models
        from lite.storage import Store, write as write_run

        gate = StageGate(op,prod.data,runtime,owner,images=stage=='assets')
        if stage == 'assets':
            phase(op,owner,'waiting_gpu')
        gate.ready()
        phase(op,owner,'running')

        cast = read(root/'cast.json')
        if cast is None:
            if stage != 'screenplay':
                raise ValueError('请先完成剧本阶段。')
            cast = spec['cast'] or make_cast(work,spec,cfg,gate)
            write(root/'cast.json', cast)
        apply_cast(cfg,cast_rows(cast))
        with new_run_config(cfg, run) as effective:
            cfg = effective
            asset_lifecycle.admit_entry(cfg,new_story=True)
            if not asset_lifecycle.verify_runtime(cfg):
                raise RuntimeError('分步制作版本未通过完整性校验。')
            if stage == 'assets':
                check = preflight(cfg)
                write_run(run/'preflight.json', check)
                if not check['ready']:
                    raise RuntimeError('参考图工作节点未通过模型和设备预检。')
            run.mkdir(mode=0o700,exist_ok=True)
            (run/'source.txt').write_bytes((work/'source.md').read_bytes())
            write_run(run/'config.json', cfg)
            store = Store(run)
            store.save()

            class StageModels(Models):
                def text(self, name, system, user, **kwargs):
                    gate.ready()
                    kwargs['provider'] = dispatch_provider(cfg['studio_routes'],name,kwargs.get('provider','glm'),kwargs.get('media'))
                    return super().text(name,system,user,**kwargs)

            class StageMedia(Media):
                def _worker(self, *args, **kwargs):
                    gate.ready()
                    return super()._worker(*args, **kwargs)

            agent = FilmAgent(store,StageModels(store,cfg),StageMedia(store,cfg),cfg)
            result = staged_production.generate(agent,stage,project_root=root,
                         screenplay=request.get('screenplay'),storyboard=request.get('storyboard'),
                         assets=request.get('assets'),asset_ids=request.get('asset_ids'),
                         image_edits=request.get('image_edits'),prompt=request.get('prompt',''))
            if stage == 'screenplay':
                write(root/'agent_config.json', {'path':str(run/'config.json'),
                                               'sha256':hashlib.sha256((run/'config.json').read_bytes()).hexdigest()})
            write(op/'result.json', {'document':result})
            phase(op,owner,'ready')
            return 0
    except Exception as error:
        import traceback
        traceback.print_exc()
        # Raw provider errors can contain paths or credentials; they stay in the private worker log.
        status = getattr(error,'status','')
        if status == 'awaiting_original_receipt':
            message = '阶段请求已留档，服务没有返回确定回执。请核对该次请求后再试。'
        elif isinstance(error, ValueError):
            message = validation_message(error)
        else:
            message = '该阶段生成未通过。可以检查上一阶段内容并调整生成提示词。'
        write(op/'error.json', {'message':message})
        return 1
    finally:
        if gate:
            gate.close()


def validator(production, project_root, mode, data, *, config=None):
    runtime = project_runtime(production, project_root.name)
    if config is None:
        context = read(project_root/'agent_config.json', {})
        if not context:
            raise ValueError('请先生成剧本。')
        path = Path(context['path'])
        if (not path.is_relative_to(project_root) or path.resolve() != path
                or hashlib.sha256(path.read_bytes()).hexdigest() != context['sha256']):
            raise RuntimeError('该项目的校验上下文已改变。')
        config = str(path)
    # A fresh interpreter avoids mixing the frozen Agent modules of unrelated projects.
    try:
        process = subprocess.run([runtime['python'],'-B',str(Path(__file__).resolve()), mode,
                                   runtime['profile']['release'],config],
                                 input=json.dumps(data,ensure_ascii=False), capture_output=True,text=True,timeout=45)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RuntimeError('校验服务暂不可用。') from error
    if process.returncode != 0:
        raise RuntimeError('校验服务暂不可用。')
    result = json.loads(process.stdout)
    if 'error' in result:
        raise ValueError(result['error'])
    return result['result']


def validate_edit(production, project_root, stage, document, original, screenplay):
    return validator(production,project_root,'validate',{'stage':stage,'document':document,
                      'original':original,'screenplay':screenplay})


def submit_video(production, project_root, payload):
    root = project_folder(production.data, payload['project_id'])
    if root != project_root:
        raise ValueError('制作输入不属于当前项目。')
    project_runtime(production, root.name)
    cast = read(root/'cast.json',{})
    if not cast:
        raise ValueError('请先确认剧本角色。')
    handoff = {key:payload[key] for key in ('project_id','screenplay','storyboard','assets')}
    validator(production,root,'check-video',{'project_root':str(root),
              **{k:handoff[k] for k in ('screenplay','storyboard','assets')}})
    handoff['cast'] = cast
    spec = {**payload['input'],'manual':False,'submission':'staged_'+root.name}
    job = production.create(spec, staged=handoff)
    if job['status'] == 'draft':
        job = production.action(job['id'],'start')
    return job


def validate_cli(mode, release, config):
    sys.path.insert(0,release)
    value = json.load(sys.stdin)
    config = read(Path(config))
    try:
        if mode == 'validate':
            from lite.staged_production import validate
            result = validate(value['stage'],value['document'],config=config,original=value.get('original'),screenplay=value.get('screenplay'))
        else:
            from lite.staged_production import check_video_inputs
            check_video_inputs(config=config,**value)
            result = {'ready':True}
    except (RuntimeError,ValueError,KeyError,TypeError) as error:
        # Content/schema diagnostics can be shown. File and network diagnostics stay private.
        print(json.dumps({'error':validation_message(error)},ensure_ascii=False))
    else:
        print(json.dumps({'result':result},ensure_ascii=False))


if __name__ == '__main__':
    if len(sys.argv)==5 and sys.argv[1]=='run':
        sys.exit(worker(*sys.argv[2:]))
    if len(sys.argv)==4 and sys.argv[1] in ('validate','check-video'):
        validate_cli(*sys.argv[1:])
        sys.exit(0)
    if len(sys.argv)==3 and sys.argv[1]=='defaults':
        sys.path.insert(0,sys.argv[2])
        from lite.staged_production import DEFAULT_PROMPTS
        print(json.dumps(DEFAULT_PROMPTS,ensure_ascii=False))
        sys.exit(0)
    raise SystemExit('Invalid staged production worker invocation')
