import ctypes, importlib.machinery as im, importlib.util as iu, os, subprocess, sys, threading, time, urllib.request
from pathlib import Path
print(sys.version)
l = im.SourceFileLoader("m", "mando.pyw"); m = iu.module_from_spec(iu.spec_from_loader("m", l)); l.exec_module(m)
m.comprobar(); print("comprobar ok")
mal = []
def ver(n, v):
    print(("ok   " if v else "MAL  ") + n)
    if not v: mal.append(n)
# Icono: sin tapar los errores
fallo = []
class B(m.Bandeja):
    def run(self):
        try: self._bucle()
        except BaseException as e: fallo.append(repr(e))
        finally: self.lista.set()
abrir, apagar = threading.Event(), threading.Event()
b = B(abrir.set, apagar.set); b.start(); b.lista.wait(45)
print("fallo:", fallo); ver("icono puesto", b.visible and not fallo)
if b.ventana:
    b.user32.PostMessageW(b.ventana, 0x8001, 1, 0x0202); ver("clic abre", abrir.wait(3))
    b.cerrar(); ver("cierra limpio", not b.is_alive())
# Programa completo
u = ctypes.WinDLL("user32"); u.FindWindowW.restype = ctypes.c_void_p
u.FindWindowW.argtypes = [ctypes.c_wchar_p] * 2
u.IsWindowVisible.argtypes = [ctypes.c_void_p]
u.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
Path("copia.pyw").write_text(Path("mando.pyw").read_text("utf-8").replace("https://raw.", "https://nada.invalid/"), "utf-8")
exe = Path(sys.executable).with_name("pythonw.exe")
p = subprocess.Popen([str(exe), "copia.pyw"]); time.sleep(6)
vis = lambda: bool((h := u.FindWindowW("TkTopLevel", "Mando PC")) and u.IsWindowVisible(h))
ver("ventana visible", vis())
u.PostMessageW(u.FindWindowW("TkTopLevel", "Mando PC"), 0x0010, 0, 0); time.sleep(1.5)
ver("X la oculta y sigue vivo", not vis() and p.poll() is None)
bd = u.FindWindowW("MandoPCBandeja", None); ver("icono sigue", bool(bd))
if bd: u.PostMessageW(bd, 0x8001, 1, 0x0202); time.sleep(1.5); ver("clic en el icono la reabre", vis())
import json
pin = json.loads(m.CONFIG.read_text("utf-8"))["pin"]
def orden(o):
    r = urllib.request.Request("http://127.0.0.1:8765/orden", json.dumps(o).encode(), {"X-Pin": pin}); return urllib.request.urlopen(r, timeout=5).status
ver("volumen, salto y raton", all(orden(o) == 200 for o in [{"t":"tecla","k":"subir"},{"t":"salto","d":"derecha"},{"t":"mover","x":5,"y":5}]))
p.kill()
m.ruta_arranque().parent.mkdir(parents=True, exist_ok=True); m.cambiar_arranque(True); print(m.ruta_arranque().read_text("utf-8")); m.cambiar_arranque(False)
print("RESULTADO", mal or "todo bien"); os._exit(1 if mal else 0)
