"""Clipboard adapter supporting Wayland and X11."""
import shutil, subprocess
class Clipboard:
    @staticmethod
    def read():
        for cmd in (['wl-paste','-n'],['xclip','-selection','clipboard','-o']):
            if shutil.which(cmd[0]):
                p=subprocess.run(cmd,text=True,capture_output=True)
                if p.returncode==0:return p.stdout
        return ''
    @staticmethod
    def write(text):
        for cmd in (['wl-copy'],['xclip','-selection','clipboard']):
            if shutil.which(cmd[0]):
                p=subprocess.run(cmd,input=text,text=True,capture_output=True)
                if p.returncode==0:return True
        return False
