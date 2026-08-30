import py_compile
def validate(path):
    try: py_compile.compile(str(path),doraise=True); return True,''
    except Exception as e: return False,str(e)
