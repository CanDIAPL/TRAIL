#!/usr/bin/env python3
"""Archive an exact committed source revision and deploy the dedicated tool VM."""
from __future__ import annotations
import argparse
import hashlib
from pathlib import Path
import re
import subprocess
import tempfile
import time
import uuid

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]

def main():
 started=time.monotonic()
 def report(phase,since):
  print(f'TRAIL staging {phase}: {time.monotonic()-since:.1f}s',flush=True)
 parser=argparse.ArgumentParser(description=__doc__)
 parser.add_argument('--ssh-config',required=True,type=Path)
 parser.add_argument('--revision',default='HEAD')
 parser.add_argument('--resident-image',metavar='sha256:INDEX',help='Require this exact already-unpacked local staging image; never build or pull it.')
 args=parser.parse_args()
 if args.resident_image is not None and not re.fullmatch(r'sha256:[0-9a-f]{64}',args.resident_image):
  parser.error('--resident-image requires a full lowercase sha256 OCI index')
 if args.ssh_config.parent.name!='trail-staging':parser.error('Expected dedicated staging SSH config')
 sha=subprocess.check_output(['git','rev-parse','--verify',args.revision+'^{commit}'],cwd=ROOT,text=True).strip()
 if not re.fullmatch('[a-f0-9]{40}',sha):raise SystemExit('Invalid revision')
 changed=subprocess.check_output(['git','status','--porcelain'],cwd=ROOT,text=True)
 if changed.strip():raise SystemExit('Commit or preserve uncommitted work before archiving a release.')
 phase_started=time.monotonic()
 with tempfile.TemporaryDirectory(prefix='candiapl-trail-release-') as temp:
  archive=Path(temp)/f'{sha}.tar'
  subprocess.run(['git','archive','--format=tar','--output',str(archive),sha],cwd=ROOT,check=True)
  digest=hashlib.sha256(archive.read_bytes()).hexdigest()
  suffix=uuid.uuid4().hex
  remote=f'/tmp/candiapl-trail-{sha}-{suffix}.tar'
  remote_script=f'/tmp/candiapl-trail-deploy-{sha}-{suffix}.sh'
  report('archive',phase_started)
  phase_started=time.monotonic()
  subprocess.run(['scp','-F',str(args.ssh_config),str(archive),'trail-staging:'+remote],check=True)
  report('transfer',phase_started)
  phase_started=time.monotonic()
  image_option=f" --resident-image '{args.resident_image}'" if args.resident_image else ''
  command=(f"set -e; umask 077; trap 'rm -f -- {remote_script} {remote}' EXIT; printf '%s  %s\\n' '{digest}' '{remote}' | sha256sum -c -; "
           f"tar -xOf '{remote}' deploy/arbutus/deploy.sh > '{remote_script}'; "
           f"sudo -n bash '{remote_script}' '{sha}' '{remote}'{image_option}")
  subprocess.run(['ssh','-F',str(args.ssh_config),'trail-staging',command],check=True)
  report('remote-activation',phase_started)
 report('total',started)

if __name__=='__main__':main()
