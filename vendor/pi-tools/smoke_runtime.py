#!/usr/bin/env python3
"""Run the Linux runtime in ONE disposable restricted container; never touches a live run."""
import argparse
import json
from pathlib import Path
import subprocess
import uuid

parser=argparse.ArgumentParser()
parser.add_argument('--runtime',required=True)
parser.add_argument('--image',required=True)
args=parser.parse_args()
name='loola-pi-smoke-'+uuid.uuid4().hex[:10]
docker=['sudo','-n','docker']
checks=[]
def call(tool,arguments,**options):
    payload=dict(action='invoke',name=tool,args=arguments,cwd='/tmp/pi-smoke',**options)
    result=subprocess.run(docker+['exec','-i',name,'/opt/loola-tools/bin/node','/opt/loola-tools/bridge.mjs'],input=json.dumps(payload),text=True,capture_output=True,check=True,timeout=20)
    assert len(result.stdout.encode())<=options.get('max_output_bytes',16384)
    output=json.loads(result.stdout)
    assert not output['isError'],output
    checks.append(tool)
    return output
try:
    subprocess.run(docker+['run','-d','--name',name,'--network','none','--runtime','runc','--cpus','1','--memory','512m','--pids-limit','64','--read-only','--tmpfs','/tmp:rw,size=64m','--mount',f'type=bind,src={Path(args.runtime).resolve()},dst=/opt/loola-tools,readonly','--entrypoint','/bin/sleep',args.image,'300'],check=True,capture_output=True)
    subprocess.run(docker+['exec',name,'mkdir','-p','/tmp/pi-smoke'],check=True)
    versions={}
    for executable in ['node','rg','fd']:
        versions[executable]=subprocess.check_output(docker+['exec',name,f'/opt/loola-tools/bin/{executable}','--version'],text=True).splitlines()[0]
    call('write',{'path':'example.txt','content':'unique hello\nsecond line\n'})
    assert 'second line' in call('read',{'path':'example.txt','offset':2,'limit':1})['content'][0]['text']
    call('edit',{'path':'example.txt','edits':[{'oldText':'unique hello','newText':'changed hello'}]})
    assert 'changed hello' in call('grep',{'pattern':'changed','glob':'*.txt'})['content'][0]['text']
    assert 'example.txt' in call('find',{'pattern':'*.txt'})['content'][0]['text']
    assert 'example.txt' in call('ls',{})['content'][0]['text']
    output=call('bash',{'command':"printf 'line\\n%.0s' {1..2000}"},max_output_bytes=2048,max_output_lines=20)
    artifact=next(a['path'] for a in output['artifacts'] if a['kind']=='full_output')
    count=subprocess.check_output(docker+['exec',name,'wc','-l',artifact],text=True)
    assert int(count.split()[0])==2000
    print(json.dumps({'passed':checks,'versions':versions,'full_artifact_lines':2000,'max_serialized_bytes':2048,'max_text_lines':20,'image':args.image,'network':'none','gpu':False}))
finally:
    subprocess.run(docker+['rm','-f',name],capture_output=True)
