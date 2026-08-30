from ..security.command_policy import allowed_unattended

def requires_confirmation(plan):
    return any(not allowed_unattended(c.get('command','')) for c in plan.get('commands',[]))
