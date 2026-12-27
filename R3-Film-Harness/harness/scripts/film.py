#!/usr/bin/env python3
"""Small deterministic tools for a Codex-directed film. No autonomous planner."""
import argparse, json, os, sys, subprocess, shutil
from pathlib import Path
from worker import execute, runtime, images, write, load, fingerprint, digest, image_dir
from direct import compile_clip, bind, ident, get_plan

def avcheck(path):
    data=json.loads(subprocess.check_output(["ffprobe","-v","error","-show_streams","-show_format","-of","json",str(path)]))
    stream={x["codec_type"]:x for x in data["streams"]}
    if not {"video","audio"}<=set(stream): raise ValueError(f"Native video and sound required in {path}")
    v=stream["video"]
    duration=float(data["format"]["duration"])
    if duration<=0: raise ValueError("Empty take")
    subprocess.run(["ffmpeg","-v","error","-xerror","-i",str(path),"-map","0:v:0","-map","0:a:0","-f","null","-"],check=True)
    return dict(duration=duration,frames=int(v.get('nb_frames',0)),video_seconds=float(v.get('duration',duration)),width=v["width"],height=v["height"],fps=v["avg_frame_rate"],sample_rate=stream["audio"]["sample_rate"])

def get_takes(root,film,clip,cfg):
    plan=compile_clip(film,clip)
    from inventory import check_choices
    check_choices(root,film,clip,plan)
    request=bind(root,film,plan)
    snapshot=dict(request=request,video=cfg['video'],worker=digest(Path(cfg['workers'])/'scripts/h3_diffsynth_worker.py'))
    # Preserve existing job IDs. New ones omit optional settings equal to the native defaults.
    parent=root/'takes'/plan['id']
    folder=parent/fingerprint(snapshot)[:16]
    if not folder.exists():
        defaults={'export_width':1344,'export_height':768,'attention_backend':'auto'}
        profile={k:v for k,v in cfg['video'].items() if k not in defaults or defaults[k]!=v}
        snapshot=dict(snapshot,video=profile)
        folder=parent/fingerprint(snapshot)[:16]
    return plan,request,snapshot,folder

def render(root,film,clips,gpu,cfg=None,expected=None):
    if cfg is None: cfg=runtime()
    if cfg.get('media_bin'): os.environ['PATH']=cfg['media_bin']+os.pathsep+os.environ['PATH']
    for clip in clips:
        plan,req,snap,dest=get_takes(root,film,clip,cfg)
        if expected and expected!=fingerprint(snap):
            raise ValueError('Input changed after queueing. Inspect and prepare the new request.')
        dest.mkdir(parents=True,exist_ok=True)
        # Keep the actual first submission when a new annotation leads to the same request.
        # Metadata-only edits are not a new take. The worker guards native files separately.
        for file,data in (('binding.json',plan),('profile.json',snap['video'])):
            if not (dest/file).exists():
                write(dest/file,data)
        print('start',clip['id'],dest.name,plan['seconds'],plan['warnings'],flush=True)
        def check(path):
            data=avcheck(path)
            if abs(data['duration']-plan['seconds'])>0.85: raise ValueError(f"Unexpected take duration {data}")
            return data
        execute('video',cfg,gpu,dest,req,check)
        print('verified',clip['id'],dest.name,flush=True)

from board import report as board

def main():
    if len(sys.argv)>2 and sys.argv[2]=='post':
        from post import main as run_post
        return run_post(Path(sys.argv[1]).resolve(),*sys.argv[3:])
    if len(sys.argv)>2 and sys.argv[2]=='cycle':
        from cycle import main as run_cycle
        return run_cycle(Path(sys.argv[1]).resolve(),*sys.argv[3:])
    parser=argparse.ArgumentParser()
    parser.add_argument('project',type=Path)
    sub=parser.add_subparsers(dest='cmd',required=True)
    sub.add_parser('cycle',help='review gate: status, preview, shoot, resume, decide, revise')
    sub.add_parser('post',help='plan, render, review and iterate on a finished edit')
    sub.add_parser('plan')
    op=sub.add_parser('audit',help='verify an export, trace its source or make a review desk')
    op.add_argument('name')
    scope=op.add_mutually_exclusive_group()
    scope.add_argument('--find',action='append',help='search the requests in this cut for planned dialogue or exact asset IDs')
    op.add_argument('--offset',type=int,help='skip matches for each --find')
    scope.add_argument('--at',action='append',metavar='TIME',help='seconds, M:SS.s or a frame number like 215f')
    op.add_argument('--prompt',action='store_true')
    op.add_argument('--blind',metavar='SECONDS',type=float,help='script-free picture and sound on each side of --at')
    op.add_argument('--scan',action='store_true')
    op.add_argument('--desk',action='store_true')
    sub.add_parser('recover-log',help='preview isolation of a damaged final log record').add_argument('--apply',action='store_true')
    op=sub.add_parser('mark')
    op.add_argument('id')
    op.add_argument('--view',required=True)
    op.add_argument('--shows',nargs='*',default=[])
    op.add_argument('--hands')
    op.add_argument('--state')
    op.add_argument('--grade',choices=['keep','limit','avoid'],required=True)
    op.add_argument('--note',default='')
    op=sub.add_parser('assets')
    op.add_argument('--clip')
    op.add_argument('--apply',action='store_true')
    op=sub.add_parser('frame')
    op.add_argument('clip')
    op.add_argument('shot',type=int)
    op.add_argument('id')
    op.add_argument('--pose',required=True)
    op.add_argument('--look',required=True)
    op.add_argument('--parents',nargs='+')
    op.add_argument('--apply',action='store_true')
    op=sub.add_parser('kit')
    op.add_argument('ids',nargs='+')
    op.add_argument('--apply',action='store_true')
    op=sub.add_parser('story')
    op.add_argument('--clip')
    op.add_argument('--turns', action='store_true', help='read the authored setup/payoff and reveal order across the planned film')
    op.add_argument('--actual',action='store_true')
    op.add_argument('--cut',help='evaluate recorded events in a named export')
    op=sub.add_parser('witness',help='log evidence for one authored event in retained footage')
    op.add_argument('key')
    op.add_argument('event')
    op.add_argument('result',choices=['shown','partial','missing'])
    op.add_argument('note')
    op.add_argument('--at',type=float,required=True)
    sub.add_parser('doctor')
    sub.add_parser('init')
    sub.add_parser('status')
    op=sub.add_parser('prepare')
    op.add_argument('ids',nargs='+')
    op.add_argument('--against',metavar='TAKE',help='choose a verified baseline for one clip')
    op.add_argument('--diff',action='store_true',help='also print the complete request difference')
    for name in ['images','render','queue']:
        op=sub.add_parser(name)
        op.add_argument('ids',nargs='+')
        op.add_argument('--gpu',type=int,default=0)
        if name=='queue': op.add_argument('--screen',action='store_true')
    op=sub.add_parser('wait')
    op.add_argument('keys',nargs='+')
    op.add_argument('--proof',action='store_true',help=argparse.SUPPRESS)
    op.add_argument('--timeout',type=float,default=1800)
    op=sub.add_parser('brief')
    op.add_argument('--clip')
    op.add_argument('--limit',type=int,default=4)
    op.add_argument('--save',action='store_true')
    op=sub.add_parser('observe')
    op.add_argument('key')
    op.add_argument('facts',nargs='+',help='name=value witnessed in this selected edit')
    op.add_argument('--at',type=float,required=True,help='Native take time in seconds')
    op=sub.add_parser('lesson')
    op.add_argument('before')
    op.add_argument('after')
    op.add_argument('topic')
    op.add_argument('note')
    op.add_argument('--outcome',choices=['better','mixed','worse'],required=True)
    op=sub.add_parser('seam')
    op.add_argument('left')
    op.add_argument('right')
    op.add_argument('--seconds',type=float,default=1.5)
    op=sub.add_parser('contacts')
    op.add_argument('key')
    op.add_argument('start',type=float)
    op.add_argument('end',type=float)
    op=sub.add_parser('inspect')
    op.add_argument('keys',nargs='+')
    op.add_argument('--asr',action='store_true')
    op=sub.add_parser('voice')
    op.add_argument('key')
    op.add_argument('speaker')
    op.add_argument('start',type=float)
    op.add_argument('end',type=float)
    op.add_argument('--name')
    for name in ('select','audition'):
        op=sub.add_parser(name)
        if name=='select':
            op.add_argument('key')
            op.add_argument('note')
            op.add_argument('--trial',help='adopt the exact audition after review')
        else:
            op.add_argument('key')
            op.add_argument('--seconds',type=float,default=1.5,help='context on each side')
        op.add_argument('--start',type=float)
        op.add_argument('--end',type=float)
        op.add_argument('--omit-frames',metavar=('FROM','UNTIL'),type=int,nargs=2)
        op.add_argument('--gain-db',type=float,help='Measured adjustment to the original sound')
        crops=op.add_mutually_exclusive_group()
        crops.add_argument('--crop-opening',metavar=('UNTIL','X','Y','W','H'),type=int,nargs=5)
        crops.add_argument('--crop-window',metavar=('FROM','UNTIL','X','Y','W','H'),type=int,nargs=6)
    op=sub.add_parser('note')
    op.add_argument('op',choices=['revise','replan','remember'])
    op.add_argument('clip')
    op.add_argument('note')
    op.add_argument('--evidence',default='')
    op=sub.add_parser('export')
    op.add_argument('name')
    op.add_argument('--splices',type=Path,help='assemble reviewed native ranges into editions/NAME')
    op.add_argument('--partial',action='store_true')
    op.add_argument('--through',metavar='CLIP',help='Export only through this clip, including the clip itself')
    args=parser.parse_args()
    root=args.project.resolve()
    if args.cmd=='recover-log':
        from cut import recover_journal
        print(json.dumps(recover_journal(root,args.apply)))
        return
    if args.cmd=='doctor':
        from environment import doctor
        if not doctor(): sys.exit(2)
        return
    if args.cmd=='init':
        root.mkdir(exist_ok=True,parents=True)
        with (root/'film.json').open('x',encoding='utf-8') as dst:
            example=load(Path(__file__).resolve().parents[1]/'assets/example.json')
            example['pe']=True
            dst.write(json.dumps(example,ensure_ascii=False,indent=2)+'\n')
        from cycle import enable
        enable(root)
        return board(root,get_plan(root))
    if args.cmd=='wait':
        from batch import wait
        return wait(root,args.keys,args.timeout,args.proof)
    film=get_plan(root)
    if args.cmd=='audit':
        import audit
        return audit.run(root,film,args)
    if args.cmd in ('assets','mark'):
        from inventory import assets_report,mark
        if args.cmd=='assets':
            data=assets_report(root,film,args.clip,args.apply)
        else:
            data=mark(root,film,args.id,args.view,args.shows,args.hands,args.state,args.grade,args.note)
        return print(json.dumps(data,ensure_ascii=False,separators=(',',':')))
    if args.cmd=='story' and args.turns:
        if args.actual or args.cut or args.clip:
            raise ValueError('Use story --turns alone for whole-film planning. Use story --actual or --clip separately.')
        from dramaturgy import turns
        return print(json.dumps(turns(film),ensure_ascii=False,separators=(',',':')))
    if args.cmd=='witness' or args.cmd=='story' and (args.actual or args.cut):
        import events
        data=events.witness(root,film,args) if args.cmd=='witness' else events.review(root,film,args.clip,cut=args.cut)
        return print(json.dumps(data,ensure_ascii=False,separators=(',',':')))
    if args.cmd=='story':
        from dramaturgy import preview
        return print(json.dumps(preview(film,args.clip),ensure_ascii=False,separators=(',',':')))
    if args.cmd=='frame':
        from kit import keyframe
        row=keyframe(root,film,args.clip,args.shot,args.id,args.pose,args.look,args.parents,args.apply)
        return print(json.dumps(row,ensure_ascii=False,indent=2))
    if args.cmd=='kit':
        from kit import kit
        return print(json.dumps(kit(root,film,args.ids,args.apply),ensure_ascii=False,separators=(',',':')))
    if args.cmd in ('brief','observe','lesson','seam'):
        import handoff
        return handoff.run(root,film,args)
    if args.cmd=='status':
        from prepare import status
        from batch import list_jobs
        list_jobs(root)
        return status(root,film)
    if args.cmd=='prepare':
        from prepare import prepare
        idx={c['id']:c for c in film['clips']}
        return prepare(root,film,[idx[k] for k in args.ids],args.against,args.diff)
    import cut
    if args.cmd in ('select','audition'):
        crop=args.crop_opening or args.crop_window
        if getattr(args,'trial',None):
            if any(value is not None for value in (args.start,args.end,crop,args.omit_frames,args.gain_db)):
                raise ValueError('Use the exact audition or prepare another one')
            from audition import adopt
            return adopt(root,film,args.key,args.trial,args.note)
        proposal=cut.proposal(root,args.key,args.start or 0,args.end,crop,args.omit_frames,args.gain_db or 0)
        if args.cmd=='select': return cut.record(root,'select',note=args.note,**proposal)
        from audition import preview
        return print(json.dumps(preview(root,film,proposal,args.seconds,avcheck),separators=(',',':')))
    if args.cmd=='note':
        if args.clip not in {c['id'] for c in film['clips']}: raise ValueError('Unknown clip')
        return cut.record(root,args.op,args.clip,args.note,evidence=args.evidence,board=fingerprint(film))
    if args.cmd=='export' and args.splices:
        if args.partial or args.through:
            raise ValueError('Use splices for a complete edition only')
        from conform import assemble
        return print(json.dumps(assemble(root,film,args.name,load(args.splices),avcheck)))
    if args.cmd=='export' and not (args.partial or args.through):
        from cycle import final_check
        final_check(root)
    if args.cmd=='export': return cut.export(root,film,args.name,args.partial,avcheck,args.through)
    if args.cmd=='contacts':
        from contacts import contacts
        return print(json.dumps(contacts(root,args.key,args.start,args.end),ensure_ascii=False))
    if args.cmd=='inspect':
        from review import evidence
        for k in args.keys: evidence(root,k,runtime()['speech'] if args.asr else None)
        return
    if args.cmd=='voice':
        from review import sample
        return sample(root,args.key,args.speaker,args.start,args.end,args.name)
    if args.cmd=='plan': return board(root,film)
    if args.cmd=='images': return images(root,args.ids,args.gpu)
    if args.cmd in ('queue','render'):
        from cycle import guard
        guard(root)
    if args.cmd=='queue':
        from batch import launch
        return launch(root,film,args.ids,args.gpu,args.screen)
    if args.cmd=='render':
        by_id={c['id']:c for c in film['clips']}
        return render(root,film,[by_id[k] for k in args.ids],args.gpu)

if __name__=='__main__':
    try:
        result=main()
        if type(result) is int: sys.exit(result)
    except (OSError,RuntimeError,ValueError,KeyError,subprocess.SubprocessError) as exc:
        sys.exit(f"R³ film: {exc}")
