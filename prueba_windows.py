import ctypes, importlib.machinery as im, importlib.util as iu, os, subprocess, sys, time
l = im.SourceFileLoader("m", "mando.pyw"); m = iu.module_from_spec(iu.spec_from_loader("m", l)); l.exec_module(m)
m.comprobar(); print("comprobar ok"); mal = []
def ver(n, v):
    print(("ok   " if v else "MAL  ") + n)
    if not v: mal.append(n)
P = ctypes.c_void_p
def leer(h):
    ctypes.OleDLL("ole32").CoInitialize(None)
    B = ctypes.c_ubyte * 8
    iid = m.GUID(0x886D8EEB, 0x8CF2, 0x4446, B(0x8D,2,0xCD,0xBA,0x1D,0xBD,0xCF,0x99)); g = m.GUID(0x9F4C2855, 0x9F79, 0x4B39, B(0xA8,0xD0,0xE1,0xD4,0x2D,0xE1,0xD5,0xF3))
    f = ctypes.OleDLL("shell32").SHGetPropertyStoreForWindow; f.argtypes = [P]*3; a = P(); f(h, ctypes.byref(iid), ctypes.byref(a))
    t = ctypes.cast(ctypes.cast(a, ctypes.POINTER(P))[0], ctypes.POINTER(P)); r = {}
    for n in (2, 3, 4, 5):
        v = m.VALOR(); ctypes.WINFUNCTYPE(ctypes.HRESULT, P, P, P)(t[5])(a, ctypes.byref(m.CLAVE(g, n)), ctypes.byref(v)); r[n] = v.texto if v.tipo == 31 else None
    return r
u = ctypes.WinDLL("user32"); u.FindWindowW.restype = P; u.FindWindowW.argtypes = [ctypes.c_wchar_p]*2
u.IsWindowVisible.argtypes = [P]; u.PostMessageW.argtypes = [P, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
ven = lambda: u.FindWindowW("TkTopLevel", "Mando PC"); vis = lambda: bool(ven() and u.IsWindowVisible(ven()))
p = subprocess.Popen([str(m.programa()), "mando.pyw"]); time.sleep(6)
ver("ventana visible", vis()); d = leer(ven()); print(d)
ver("propiedades", d[4] == "Mando PC" and d[5] == m.ID_APP and "mando.pyw" in (d[2] or "") and "mando.ico" in (d[3] or ""))
ico = P(); n = ctypes.WinDLL("shell32").ExtractIconExW(str(m.CARPETA / "mando.ico"), 0, ctypes.byref(ico), None, 1); ver("icono valido", n >= 1 and bool(ico.value))
u.PostMessageW(ven(), 0x10, 0, 0); time.sleep(1.5); ver("X la oculta", not vis() and p.poll() is None)
subprocess.run(d[2], timeout=20); time.sleep(1.5); ver("el comando del anclaje la reabre", vis())
d = leer(ven()); ver("propiedades tras reabrir", d[4] == "Mando PC")
p.kill(); print("RESULTADO", mal or "todo bien", flush=True); os._exit(1 if mal else 0)
