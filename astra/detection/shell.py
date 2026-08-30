from .detector import _classify_command, _extract_commands

def extract_commands(text): return _extract_commands(text)[0]
def allowed_unattended(command):
    from ..security.command_policy import allowed_unattended as _allowed_unattended
    return _allowed_unattended(command)
def classify_command(command): return _classify_command(command)
