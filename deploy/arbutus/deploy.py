#!/usr/bin/env python3
"""Archive an exact committed source revision and deploy the dedicated tool VM."""
from __future__ import annotations
import argparse
import hashlib
from pathlib import Path
import re
import subprocess
import tempfile

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]

def main():
 parser=argparse.ArgumentParser(description=__doc__)
 parser.add_argument('--ssh-config',required=True,type=Path)
 parser.add_argument('--revision',default='HEAD')
 args=parser.parse_args()
 if args.ssh_config.parent.name!='pipetask-staging':parser.error('Expected dedicated staging SSH config')
 sha=subprocess.check_output(['git','rev-parse','--verify',args.revision+'^{commit}'],cwd=ROOT,text=True).strip()
 if not re.fullmatch('[a-f0-9]{40}',sha):raise SystemExit('Invalid revision')
 changed=subprocess.check_output(['git','status','--porcelain'],cwd=ROOT,text=True)
 if changed.strip():raise SystemExit('Commit or preserve uncommitted work before archiving a release.')
 with tempfile.TemporaryDirectory(prefix='candiapl-pipetask-release-') as temp:
  archive=Path(temp)/f'{sha}.tar'
  subprocess.run(['git','archive','--format=tar','--output',str(archive),sha],cwd=ROOT,check=True)
  digest=hashlib.sha256(archive.read_bytes()).hexdigest()
  remote=f'/tmp/candiapl-pipetask-{sha}-{digest[:12]}.tar'
  subprocess.run(['scp','-F',str(args.ssh_config),str(archive),'pipetask-staging:'+remote],check=True)
  remote_script=f'/tmp/candiapl-pipetask-deploy-{sha}.sh'
  command=(f"set -e; umask 077; printf '%s  %s\\n' '{digest}' '{remote}' | sha256sum -c -; "
           f"tar -xOf '{remote}' deploy/arbutus/deploy.sh > '{remote_script}'; "
           f"sudo -n bash '{remote_script}' '{sha}' '{remote}'; rm -- '{remote_script}'")
  subprocess.run(['ssh','-F',str(args.ssh_config),'pipetask-staging',command],check=True)
  subprocess.run(['ssh','-F',str(args.ssh_config),'pipetask-staging','rm -- '+remote],check=True)

if __name__=='__main__':main()
