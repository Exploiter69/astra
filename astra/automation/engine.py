from ..core.legacy import cmd_autopilot_35, cmd_auto
class AutomationEngine:
    def __init__(self, context): self.context=context
    def run(self,args=None): return cmd_autopilot_35(self.context,args or [])
    def auto(self,args=None): return cmd_auto(self.context,args or [])
