#!/usr/bin/env python3
"""Create/install dedicated staging tokens without logging their values."""
from __future__ import annotations
import argparse
import base64
import json
import os
from pathlib import Path
import secrets
import subprocess
from provision import private_path

REMOTE = r'''
import json,os,tempfile
from pathlib import Path
request=json.load(__import__('sys').stdin)
allowed={
 '/opt/pipetask-staging/secrets/pipetask.env':{'PIPETASK_API_TOKEN','PIPETASK_CALLBACK_TOKEN','PIPETASK_CALLBACK_URL','PIPETASK_STEP_TIMEOUT_SECONDS'},
 '/opt/mmp-staging/secrets/mmp.env':{'PIPETASK_UPSTREAM','PIPETASK_API_TOKEN'},
 '/opt/mmp-staging/secrets/silken.env':{'PIPETASK_BASE_URL','PIPETASK_API_TOKEN','PIPETASK_CALLBACK_TOKEN'},
}
for name,updates in request.items():
 if name not in allowed or set(updates)-allowed[name]: raise SystemExit('Unreviewed runtime destination/key')
 p=Path(name)
 if p.is_symlink(): raise SystemExit('Runtime file must not be a symlink')
 old=p.read_text() if p.exists() else ''
 lines=old.splitlines();current={line.split('=',1)[0]:line.split('=',1)[1] for line in lines if '=' in line and not line.lstrip().startswith('#')}
 for key,value in updates.items():
  if not isinstance(value,str) or any(c in value for c in '\r\n\x00'): raise SystemExit('Invalid runtime value')
  if key.endswith('_TOKEN') and current.get(key) and current[key]!=value: raise SystemExit('Existing dedicated token differs; explicit rotation required')
 p.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
 result='\n'.join([line for line in lines if line.split('=',1)[0] not in updates]+[f'{key}={value}' for key,value in updates.items()])+'\n'
 fd,tmp=tempfile.mkstemp(prefix='.pipetask-',dir=p.parent)
 try:
  os.fchmod(fd,0o600)
  with os.fdopen(fd,'w') as f:f.write(result)
  os.replace(tmp,p);os.chown(p,0,0);os.chmod(p,0o600)
 finally:
  if os.path.exists(tmp):os.unlink(tmp)
 print('Installed dedicated staging settings:',name,','.join(sorted(updates)))
'''

def main():
 p=argparse.ArgumentParser(description=__doc__)
 p.add_argument('--config-directory',required=True,type=Path)
 p.add_argument('--mmp-ssh-config',required=True,type=Path)
 args=p.parse_args()
 config=args.config_directory.resolve()
 if config.name!='pipetask-staging':p.error('Expected dedicated pipetask-staging directory')
 token_file=config/'runtime.json'
 if token_file.exists():
  tokens=json.loads(token_file.read_text())
 else:
  tokens={key:secrets.token_urlsafe(48) for key in ['PIPETASK_API_TOKEN','PIPETASK_CALLBACK_TOKEN']}
  config.mkdir(parents=True,exist_ok=True);private_path(config)
  with token_file.open('x',encoding='utf-8') as stream:json.dump(tokens,stream)
  private_path(token_file)
 if set(tokens)!={'PIPETASK_API_TOKEN','PIPETASK_CALLBACK_TOKEN'} or any(len(v)<43 for v in tokens.values()):
  raise SystemExit('Invalid dedicated runtime token file')
 service={**tokens,'PIPETASK_CALLBACK_URL':'https://staging.portal.candiapl.ca/workspace','PIPETASK_STEP_TIMEOUT_SECONDS':'21600'}
 stage={'/opt/mmp-staging/secrets/mmp.env':{'PIPETASK_UPSTREAM':'https://staging.portal.candiapl.ca/launch/pipetask/','PIPETASK_API_TOKEN':tokens['PIPETASK_API_TOKEN']},
        '/opt/mmp-staging/secrets/silken.env':{'PIPETASK_BASE_URL':'https://staging.portal.candiapl.ca/launch/pipetask/',**tokens}}
 encoded=base64.b64encode(REMOTE.encode()).decode()
 command="sudo -n python3 -c \"import base64;exec(base64.b64decode('"+encoded+"'))\""
 for ssh_config,host,updates in [(config/'ssh-config','pipetask-staging',{'/opt/pipetask-staging/secrets/pipetask.env':service}),(args.mmp_ssh_config,'mmp-staging',stage)]:
  subprocess.run(['ssh','-F',str(ssh_config),host,command],input=json.dumps(updates).encode(),check=True,timeout=45)
 print('Staging runtime tokens installed. Recreate applications through their normal staged deployments.')

if __name__=='__main__':main()
