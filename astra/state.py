"""Persistent Astra state, independent of the CLI implementation."""
import json, time
from pathlib import Path
class StateStore:
    def __init__(self, path='.astra_state.json'):
        self.path=Path(path); self.path.parent.mkdir(parents=True, exist_ok=True)
    def load(self):
        if not self.path.exists(): return {}
        try: return json.loads(self.path.read_text(encoding='utf-8'))
        except Exception: return {}
    def save(self,data): self.path.write_text(json.dumps(data,indent=2,default=str),encoding='utf-8')
    def update(self,**values):
        state=self.load(); state.update(values); state['updated_at']=time.time(); self.save(state); return state
