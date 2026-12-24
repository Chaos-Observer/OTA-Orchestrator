#!/usr/bin/env python3
"""Run the five generated instances on the documented two-level cascade."""
import argparse, json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path: sys.path.insert(0, str(ROOT))
from ota import Executor, make_framework
from ota.rules import load_archive, load_instance, load_rule_template


def ver(v): return tuple(int(x) for x in str(v).split('.') if x.isdigit())

def load_node(fw, cfg, names):
    rules = load_rule_template(str(cfg / 'rules.schema.yaml'))
    archives = [load_archive(str(p)) for p in sorted((cfg / 'manifests').glob('*.json'))]
    for arc in archives: fw.publish_archive(arc)
    instances = []
    for name in names:
        inst = load_instance(str(cfg / 'instances' / (name + '.yaml')))
        fw.register_instance(inst)
        instances.append(inst)
    return rules, archives, instances

def run_node(fw, rules, archives, instances):
    executor = Executor(fw, owner=fw.node_id + '-executor', rules=rules)
    result = []
    for inst in instances:
        versions = sorted((a.version for a in archives if a.version_set_id == inst.target_version_ptr.version_set), key=ver)
        run = fw.create_run(inst.instance_id, fw.node_id, versions[-1])
        for _ in range(len(run.tasks) * 4 + 4):
            if not executor.execute_ready(run.run_id): break
        fresh = fw.get_run(run.run_id)
        result.append(dict(instance_id=inst.instance_id, run_id=run.run_id,
                           status=fresh.status.value, closed=fresh.closed,
                           tasks=[dict(device_id=t.device_id, state=t.state.value) for t in fresh.tasks]))
    return result

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--root',type=Path,required=True); args=ap.parse_args()
    cfg=args.root/'config'; out={}
    with make_framework(1,'level-1',state_root=str(args.root/'state-level-1')) as upper, \
         make_framework(2,'level-2',state_root=str(args.root/'state-level-2')) as lower:
        rules1, arcs1, ins1=load_node(upper,cfg,['field-glove-can','field-gripper-uart','field-puppeteer-deb'])
        rules2, arcs2, ins2=load_node(lower,cfg,['field-glove-usb','field-aiplc-network'])
        out['level_1']=run_node(upper,rules1,arcs1,ins1)
        out['level_2']=run_node(lower,rules2,arcs2,ins2)
        out['ack']=lower.report_up(upper)
        out['level_1_status']=upper.cascade_status()
        out['level_2_status']=lower.cascade_status()
    (args.root/'cascade-rehearsal-report.json').write_text(json.dumps(out,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    print(json.dumps(out,ensure_ascii=False,indent=2))

if __name__=='__main__': main()
