"""Workspace adapter with a stable public API."""
from pathlib import Path
import hashlib, subprocess

class Workspace:
    def __init__(self, root=None):
        if root is None:
            root = subprocess.check_output(['git','rev-parse','--show-toplevel'], text=True, stderr=subprocess.DEVNULL).strip()
        self.root = Path(root).resolve()
    def git(self, *args):
        return subprocess.run(['git', *args], cwd=self.root, text=True, capture_output=True)
    def status(self):
        return self.git('status','--porcelain=v1','--untracked-files=all').stdout
    def fingerprint(self):
        h=hashlib.sha256(); status=self.status(); h.update(status.encode())
        paths=set()
        for line in status.splitlines():
            if len(line)>=4:
                p=line[3:]
                if ' -> ' in p: p=p.split(' -> ',1)[1]
                paths.add(p)
        for p in sorted(paths):
            f=self.root/p
            if f.is_file():
                try: h.update(p.encode()); h.update(f.read_bytes())
                except OSError: pass
        return h.hexdigest()
