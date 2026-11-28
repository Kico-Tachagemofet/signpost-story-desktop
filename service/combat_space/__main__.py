"""Discoverable developer CLI; no model, old bridge or formal-save writes."""
import argparse
from dataclasses import asdict
import importlib.metadata
import json
from pathlib import Path
import sys

from service.combat_rules.validator import read_json
from . import APPROVED_BASELINE
from .scene import compile_scene,SpatialError,verify_contract
from .engine import query_with_diagnostics


def main(argv=None):
    parser=argparse.ArgumentParser(description='Pure continuous combat space. Validates shared DTOs and stored observer snapshots; never rolls dice, spends resources, starts a bridge or writes a formal save.')
    sub=parser.add_subparsers(dest='command',required=True)
    sub.add_parser('environment',help='Read local library versions and the externally approved contract fingerprint.')
    def context(p):
        group=p.add_mutually_exclusive_group(required=True)
        group.add_argument('--demo',action='store_true',help='Explicit isolated contract/demo identity; never a formal new-game pin.')
        group.add_argument('--content-installation',type=Path,help='Trusted BP-B/K3 installed content context, never supplied by an action request.')
        p.add_argument('--observer',help='Stored observer ID. Omit for internal authority queries only.')
    p=sub.add_parser('validate-scene',help='Validate SceneState schema, geometry topology, grounded positions and connection endpoints. Read-only.')
    p.add_argument('scene',type=Path);context(p)
    p=sub.add_parser('query',help='Execute one shared SceneQuery against a matching SceneState. Read-only JSON result.')
    p.add_argument('--scene',type=Path,required=True);p.add_argument('--query',type=Path,required=True);context(p)
    p=sub.add_parser('benchmark',help='Run all five synthetic benchmark groups. Explicitly generates only package-local evidence, fixtures and HTML.')
    p.add_argument('--repetitions',type=int,default=12);p.add_argument('--no-report',action='store_true',help='Run without writing report or evidence files.')
    args=parser.parse_args(argv)
    try:
        if args.command=='environment':
            import shapely
            result={'python':sys.version,'shapely':shapely.__version__,'geos':shapely.geos_version_string,
                    'numpy':importlib.metadata.version('numpy'),'approved_baseline':APPROVED_BASELINE,
                    'baseline':verify_contract()}
        elif args.command=='benchmark':
            if not 3<=args.repetitions<=100:parser.error('--repetitions must be between 3 and 100')
            from .benchmark import run_benchmarks
            result=run_benchmarks(write_report=not args.no_report,repetitions=args.repetitions)
        else:
            scene=read_json(args.scene);installation=read_json(args.content_installation) if args.content_installation else None
            if args.command=='validate-scene':
                compiled=compile_scene(scene,args.observer,installed_content=installation,allow_demo=args.demo)
                result={'ok':True,'identity':compiled.identity,'surfaces':len(compiled.surfaces),'message':'Shared contract and selected-world geometry validation passed.'}
            else:
                request=read_json(args.query)
                selected=request['identity']['observer']
                oid=selected['observer_id'] if selected else None
                if args.observer is not None and oid!=args.observer:parser.error('--observer must match the query identity')
                answer=query_with_diagnostics(scene,request,installed_content=installation,allow_demo=args.demo)
                result={'document':answer.document,'reasons':list(answer.reasons),'alternative_positions':list(answer.alternative_positions)}
        print(json.dumps(result,ensure_ascii=True,indent=2));return 0
    except SpatialError as error:
        print(json.dumps({'ok':False,'errors':[error.issue.as_dict()]},ensure_ascii=True,indent=2));return 2
    except (OSError,ValueError,KeyError,TypeError) as error:
        print(json.dumps({'ok':False,'errors':[{'code':'INVALID_INPUT','message':str(error)}]},ensure_ascii=True,indent=2));return 2


if __name__=='__main__':raise SystemExit(main())
