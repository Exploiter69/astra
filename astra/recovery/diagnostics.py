from dataclasses import dataclass
@dataclass
class Diagnostic:
    kind:str; message:str; output:str=''; action_id:str|None=None
    def as_text(self): return f'{self.kind}: {self.message}\n{self.output}'.strip()
