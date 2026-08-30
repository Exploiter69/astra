from enum import Enum
class LoopState(str,Enum):
    IDLE='idle'; OBSERVE='observe'; PLAN='plan'; VALIDATE='validate'; APPLY='apply'; TEST='test'; SUCCESS='success'; FAILURE='failure'; RECOVER='recover'
