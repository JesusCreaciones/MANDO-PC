import ctypes, importlib.machinery as im, importlib.util as iu, json, os, shutil, subprocess, sys, threading, time, traceback, urllib.request
l = im.SourceFileLoader("m", "mando.pyw"); m = iu.module_from_spec(iu.spec_from_loader("m", l)); l.exec_module(m)
m.comprobar(); mal = []
def ver(n, f):
    try: v = f()
    except BaseException: v = False; traceback.print_exc()
    print(("ok   " if v else "MAL  ") + n, v)
    if not v: mal.append(n)
def vol():
    try: r = m.volumen(37); print("volumen", r, m.volumen()); return r == (37, False)
    except OSError as e: print("sin salida de sonido:", e); return "sin sonido"
ver("volumen", vol)
ver("mac", m.mac); print(subprocess.run("getmac", capture_output=True, text=True).stdout)
ver("mac coincide", lambda: m.mac() in subprocess.run("getmac", capture_output=True, text=True).stdout)
ver("pantalla", m.pantalla_activa); print("flechas"); [m.saltar(d) for d in ("izquierda","derecha","arriba","abajo")]
p = (ctypes.c_long*2)(); m.USER.GetCursorPos(p); print("cursor", list(p))
# Un juego de mentira: una ventana de Python dentro de una carpeta "steamapps/common"
d = "C:/pru/steamapps/common/juego"; shutil.copytree(sys.base_prefix, d, ignore=shutil.ignore_patterns("Lib/test","test","Doc"))
cod = "import tkinter as t;r=t.Tk();r.title('%s');r.geometry('300x200');r.after(60000,r.destroy);r.mainloop()"
j = subprocess.Popen([d + "/pythonw.exe", "-c", cod % "JUEGO"]); time.sleep(4)
o = subprocess.Popen([sys.executable.replace("python.exe","pythonw.exe"), "-c", cod % "OTRA"]); time.sleep(4)
u = ctypes.WinDLL("user32"); u.FindWindowW.restype = ctypes.c_void_p; u.FindWindowW.argtypes = [ctypes.c_wchar_p]*2
act = lambda: m.USER.GetForegroundWindow(); jh = u.FindWindowW(None, "JUEGO"); oh = u.FindWindowW(None, "OTRA"); print("juego", jh, "otra", oh, "activa", act())
print(m.volver_al_juego()); time.sleep(1); ver("vuelve al juego", lambda: act() == jh)
m.USER.ShowWindow(jh, 6); time.sleep(1); m.volver_al_juego(); time.sleep(1); ver("vuelve aunque este minimizado", lambda: act() == jh and not m.USER.IsIconic(jh))
ver("con un juego delante no se mueve", lambda: "juego" in (m.cambiar_pantalla() or {}).get("aviso", ""))
m.traer(oh); time.sleep(1); ver("con otra ventana si", lambda: act() == oh and m.cambiar_pantalla() is None)
j.kill(); o.kill(); time.sleep(1); ver("sin juegos avisa", lambda: "ningún" in m.volver_al_juego()["aviso"])
m.cambiar_pantalla(); print("cambiar pantalla enviado")
q = subprocess.Popen([str(m.programa()), "mando.pyw"]); time.sleep(6)
pin = json.loads(m.CONFIG.read_text("utf-8"))["pin"]
def orden(x):
    r = urllib.request.Request("http://127.0.0.1:8765/orden", json.dumps(x).encode(), {"X-Pin": pin}); a = urllib.request.urlopen(r, timeout=8); return a.status, a.read().decode()
print(orden({"t":"hola"})); ver("dormir", lambda: 1790 < json.loads(orden({"t":"dormir","m":30})[1])["dormir"] <= 1800); print(orden({"t":"dormir","m":0}))
ver("spotify sin app", lambda: orden({"t":"web","w":"spotify","s":"hola"})[0] == 200); 
from pathlib import Path
ch = [Path(os.environ[v])/"Google/Chrome/Application/chrome.exe" for v in ("ProgramFiles","ProgramFiles(x86)")]; print("chrome", [c.exists() for c in ch])
Path("yt.html").write_text("<title>Prueba - YouTube</title>hola"); Path("ot.html").write_text("<title>Papeles</title>hola")
cx = str(next(c for c in ch if c.exists())); subprocess.run("taskkill /f /im chrome.exe", capture_output=True); time.sleep(2)
subprocess.Popen([cx, "--no-first-run", "--no-default-browser-check", "--new-window", Path("yt.html").resolve().as_uri()]); time.sleep(8)
subprocess.Popen([cx, "--new-window", Path("ot.html").resolve().as_uri()]); time.sleep(5)
v = m.ventanas_abiertas(); print([(t, r.rsplit(chr(92),1)[-1]) for _, r, t in v]); nc = lambda: sum("chrome.exe" in r for _, r, _ in m.ventanas_abiertas())
yt = next((h for h, r, t in v if "YouTube" in t and "chrome" in r), None); n0 = nc(); print("activa antes", act() == yt)
u.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
def quien():
    h = act(); b = ctypes.create_unicode_buffer(200); u.GetClassNameW(h, b, 200); t = ctypes.create_unicode_buffer(200); m.USER.GetWindowTextW(h, t, 200)
    return h, b.value, t.value, m.ruta_de(h or 0), "dueno", m.USER.GetWindow(h, 4)
print("delante:", quien()); u.keybd_event(0x1B,0,0,0); u.keybd_event(0x1B,0,2,0); time.sleep(1); print("tras Esc:", quien())
print("respuesta", orden({"t":"web","w":"youtube"})); time.sleep(2); print("delante:", quien()); print("activa", act(), "yt", yt, "ventanas", n0, nc(), [(h, t) for h, r, t in m.ventanas_abiertas()][:4]); ver("lleva a la ventana abierta", lambda: yt and act() == yt and nc() == n0)
orden({"t":"web","w":"youtube","s":"gatos"}); time.sleep(4); print("delante:", quien(), [(h,t) for h,r,t in m.ventanas_abiertas()][:3]); ver("buscar no abre otra ventana", lambda: nc() == n0 and act() == yt)
print("traer metodo", m.traer(yt)); orden({"t":"web","w":"netflix"}); time.sleep(4); ver("si no esta, abre una nueva", lambda: nc() == n0 + 1)
ver("tecla", lambda: orden({"t":"tecla","k":"subir"})[0] == 200)
ver("powrprof", lambda: bool(m.dll("powrprof", SetSuspendState=(ctypes.c_ubyte,)).SetSuspendState))
q.kill(); print("RESULTADO", mal or "todo bien", flush=True); os._exit(1 if mal else 0)
