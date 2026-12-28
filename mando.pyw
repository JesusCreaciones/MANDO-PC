# -*- coding: utf-8 -*-
"""Mando PC: controla este ordenador desde el navegador del movil.

Solo usa la biblioteca estandar de Python. Doble clic para abrirlo.
"""
import base64
import ctypes
import hmac
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VERSION = 9  # sube este numero en cada cambio: solo se instala una version mayor
ORIGEN = "https://raw.githubusercontent.com/JesusCreaciones/mando-pc/main/mando.pyw"
CADA = 120  # segundos entre comprobaciones
PUERTO = 8765
ES_WINDOWS = sys.platform == "win32"
CARPETA = Path(os.environ.get("APPDATA") or Path.home()) / "MandoPC"
CONFIG = CARPETA / "config.json"

# ---------- Teclado y raton ----------

TECLAS = {  # nombre: (codigo de tecla de Windows, extendida)
    "pausa": (0xB3, True), "siguiente": (0xB0, True), "anterior": (0xB1, True),
    "silencio": (0xAD, True), "bajar": (0xAE, True), "subir": (0xAF, True),
    "espacio": (0x20, False), "intro": (0x0D, False), "escape": (0x1B, False),
    "borrar": (0x08, False), "izquierda": (0x25, True), "derecha": (0x27, True),
    "arriba": (0x26, True), "abajo": (0x28, True), "pantalla": (0x46, False),
    "volver": (0xA6, True), "intro_serie": (0x53, False),
}
WEBS = {  # nombre: (portada, busqueda)
    "netflix": ("https://www.netflix.com/browse", "https://www.netflix.com/search?q="),
    "youtube": ("https://www.youtube.com/", "https://www.youtube.com/results?search_query="),
    "prime": ("https://www.primevideo.com/", "https://www.primevideo.com/search?phrase="),
    "disney": ("https://www.disneyplus.com/home", "https://www.disneyplus.com/browse/search?q="),
    "spotify": ("https://open.spotify.com/", "https://open.spotify.com/search/"),
}
BOTONES = {"izquierdo": (0x0002, 0x0004), "derecho": (0x0008, 0x0010)}


class RATON(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_int32), ("dy", ctypes.c_int32),
                ("datos", ctypes.c_uint32), ("flags", ctypes.c_uint32),
                ("tiempo", ctypes.c_uint32), ("extra", ctypes.c_size_t)]


class TECLADO(ctypes.Structure):
    _fields_ = [("vk", ctypes.c_uint16), ("scan", ctypes.c_uint16),
                ("flags", ctypes.c_uint32), ("tiempo", ctypes.c_uint32),
                ("extra", ctypes.c_size_t)]


class UNION(ctypes.Union):
    _fields_ = [("raton", RATON), ("teclado", TECLADO)]


class ENTRADA(ctypes.Structure):
    _fields_ = [("tipo", ctypes.c_uint32), ("u", UNION)]


registro = []  # fuera de Windows no se pulsa nada: se apunta aqui para probar


def enviar(entradas):
    if not ES_WINDOWS:
        registro.append(len(entradas))
        return
    lista = (ENTRADA * len(entradas))(*entradas)
    ctypes.windll.user32.SendInput(len(entradas), lista, ctypes.sizeof(ENTRADA))


def evento_raton(dx=0, dy=0, datos=0, flags=0):
    return ENTRADA(0, UNION(raton=RATON(dx, dy, datos & 0xFFFFFFFF, flags, 0, 0)))


def evento_tecla(vk=0, scan=0, flags=0):
    return ENTRADA(1, UNION(teclado=TECLADO(vk, scan, flags, 0, 0)))


def limitar(valor, maximo):
    return max(-maximo, min(maximo, int(valor)))


class RECT(ctypes.Structure):
    _fields_ = [(lado, ctypes.c_long) for lado in ("izq", "arr", "der", "aba")]


class MONITOR(ctypes.Structure):
    _fields_ = [("tam", ctypes.c_uint32), ("todo", RECT), ("util", RECT), ("flags", ctypes.c_uint32)]


def dll(nombre, **funciones):
    """Copia propia de una DLL con los tipos de cada funcion: nombre=(resultado, argumentos...)."""
    libreria = ctypes.WinDLL(nombre, use_last_error=True)
    for funcion, (resultado, *argumentos) in funciones.items():
        f = getattr(libreria, funcion)
        f.restype, f.argtypes = resultado, argumentos
    return libreria


P, I, U = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint32
if ES_WINDOWS:
    AL_ENUMERAR = ctypes.WINFUNCTYPE(I, P, P)
    USER = dll("user32", GetForegroundWindow=(P,), MonitorFromWindow=(P, P, U),
               GetMonitorInfoW=(I, P, P), GetCursorPos=(I, P), SetCursorPos=(I, I, I),
               EnumWindows=(I, AL_ENUMERAR, P), IsWindowVisible=(I, P), IsIconic=(I, P),
               ShowWindow=(I, P, I), SetForegroundWindow=(I, P), GetWindow=(P, P, U),
               GetWindowThreadProcessId=(U, P, P), GetWindowTextLengthW=(I, P),
               GetWindowTextW=(I, P, ctypes.c_wchar_p, I), BringWindowToTop=(I, P),
               SwitchToThisWindow=(None, P, I), AttachThreadInput=(I, U, U, I))
    KERNEL = dll("kernel32", GetCurrentThreadId=(U,), OpenProcess=(P, U, I, U), CloseHandle=(I, P),
                 QueryFullProcessImageNameW=(I, P, U, ctypes.c_wchar_p, P))


def pantalla_activa():
    """Bordes de la pantalla donde esta la ventana que se esta usando."""
    monitor = USER.MonitorFromWindow(USER.GetForegroundWindow(), 1)  # 1: si no hay, la principal
    datos = MONITOR(tam=ctypes.sizeof(MONITOR))
    if not USER.GetMonitorInfoW(monitor, ctypes.byref(datos)):
        raise ctypes.WinError(ctypes.get_last_error())
    return datos.todo.izq, datos.todo.arr, datos.todo.der, datos.todo.aba


def saltar(direccion):
    """Flechas: a los lados mueve el cursor un hueco; arriba y abajo desplaza una fila.

    El cursor se queda en la pantalla de la ventana que se esta usando.
    """
    if ES_WINDOWS:
        izq, arr, der, aba = pantalla_activa()
        punto = (ctypes.c_long * 2)()
        USER.GetCursorPos(ctypes.byref(punto))
        x, y = punto
    else:
        izq, arr, der, aba, x, y = 0, 0, 1920, 1080, 2500, 500
    ancho = der - izq
    if not (izq <= x < der and arr <= y < aba):  # estaba en otra pantalla
        x, y = izq + ancho // 2, (arr + aba) // 2
    paso = {"izquierda": -1, "derecha": 1}.get(direccion, 0) * ancho * 15 // 100
    x = max(izq + ancho * 4 // 100, min(izq + ancho * 96 // 100, x + paso))
    if ES_WINDOWS:
        USER.SetCursorPos(x, y)
    else:
        registro.append((x, y))
    if direccion in ("arriba", "abajo"):
        enviar([evento_raton(datos=240 if direccion == "arriba" else -240, flags=0x0800)])


def cambiar_pantalla():
    """Windows + Mayusculas + Derecha: pasa la ventana al otro monitor. Los juegos no se mueven."""
    if ES_WINDOWS and es_juego(ruta_de(USER.GetForegroundWindow()), carpetas_de_juegos()):
        return {"aviso": "Estás en un juego: no lo muevo"}
    teclas = ((0x5B, 1), (0x10, 0), (0x27, 1))
    enviar([evento_tecla(vk, 0, ext) for vk, ext in teclas]
           + [evento_tecla(vk, 0, ext | 2) for vk, ext in reversed(teclas)])
    return None


# ---------- Webs y Spotify ----------

NAVEGADORES = {"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "opera.exe",
               "applicationframehost.exe"}
FIN_NAVEGADOR = re.compile(r"\s[-–—]\s(google chrome|brave|opera|mozilla firefox|"
                           r"[^-–—]*microsoft\W*edge)\b.*$", re.I)
TITULOS = {  # como se llama la ventana cuando ese servicio es la pestana que se ve
    "netflix": r"^netflix\b|\bnetflix$", "youtube": r"\byoutube$",
    "prime": r"\bprime video\b", "disney": r"\bdisney\+", "spotify": r"\bspotify\b",
}


def es_servicio(nombre, titulo, ruta):
    programa_abierto = ruta.rsplit("\\", 1)[-1]
    if nombre == "spotify" and programa_abierto == "spotify.exe":
        return True  # su titulo es la cancion que suena
    if programa_abierto not in NAVEGADORES:
        return False
    titulo = FIN_NAVEGADOR.sub("", titulo).strip()
    if re.search(r"\b(google|bing)\b", titulo, re.I):  # una busqueda no es el servicio
        return False
    return bool(re.search(TITULOS[nombre], titulo, re.I))


def abrir_web(nombre, busqueda=""):
    """Lleva a un servicio de la lista (si ya esta abierto, a su ventana) o busca algo en el."""
    portada, buscador = WEBS[nombre]
    texto = urllib.parse.quote(busqueda.strip()[:200], safe="")
    url = buscador + texto if texto else portada
    if not ES_WINDOWS:
        registro.append(url)
        return
    abierta = next((v for v, ruta, titulo in ventanas_abiertas()
                    if es_servicio(nombre, titulo, ruta)), None)
    if abierta:
        traer(abierta)
        if not texto:
            return
        time.sleep(0.4)  # la busqueda se abre como pestana de la ventana que esta delante
    if nombre == "spotify":
        try:  # la aplicacion, si esta instalada
            import winreg
            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "spotify"))
            os.startfile("spotify:search:" + texto if texto else "spotify:")
            return
        except OSError:
            pass
    for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        chrome = Path(os.environ.get(variable, "")) / "Google/Chrome/Application/chrome.exe"
        if chrome.is_absolute() and chrome.exists():
            # Ventana nueva, para no tapar las pestanas que ya haya abiertas
            nueva = [] if abierta else ["--new-window", "--window-position=0,0"]
            subprocess.Popen([str(chrome), *nueva, url])
            return
    webbrowser.open(url)


# ---------- Volver al juego ----------

PREFERIDO = "rocketleague.exe"
NO_JUEGOS = {"epicgameslauncher.exe", "epicwebhelper.exe", "steam.exe", "steamwebhelper.exe",
             "riotclientservices.exe", "riotclientux.exe", "wallpaper32.exe", "wallpaper64.exe"}


def carpetas_de_juegos():
    carpetas = ["\\steamapps\\common\\", "\\xboxgames\\", "\\riot games\\", "\\epic games\\"]
    fichas = Path(os.environ.get("ProgramData", "C:/ProgramData")) / "Epic/EpicGamesLauncher/Data/Manifests"
    for ficha in fichas.glob("*.item"):
        try:
            sitio = json.loads(ficha.read_text("utf-8")).get("InstallLocation")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(sitio, str) and len(sitio) > 3:
            carpetas.append(sitio.replace("/", "\\").rstrip("\\").lower() + "\\")
    return carpetas


def ruta_de(ventana):
    pid = U()
    USER.GetWindowThreadProcessId(ventana, ctypes.byref(pid))
    proceso = KERNEL.OpenProcess(0x1000, 0, pid)  # solo consultar su nombre
    if not proceso:
        return ""
    try:
        texto, largo = ctypes.create_unicode_buffer(1024), U(1024)
        if KERNEL.QueryFullProcessImageNameW(proceso, 0, texto, ctypes.byref(largo)):
            return texto.value.lower()
        return ""
    finally:
        KERNEL.CloseHandle(proceso)


def es_juego(ruta, carpetas):
    return ruta.rsplit("\\", 1)[-1] not in NO_JUEGOS and any(c in ruta for c in carpetas)


def elegir_juego(ventanas, actual, carpetas):
    """ventanas: [(id, ruta)], de la mas reciente a la mas antigua."""
    juegos = [(v, r) for v, r in ventanas if es_juego(r, carpetas)]
    juegos.sort(key=lambda j: not j[1].endswith("\\" + PREFERIDO))  # Rocket League, el primero
    ids = [v for v, _ in juegos]
    if not ids:
        return None
    return ids[(ids.index(actual) + 1) % len(ids)] if actual in ids else ids[0]


def ventanas_abiertas():
    """[(id, ruta del programa, titulo)], de la mas reciente a la mas antigua."""
    ventanas = []

    def mirar(ventana, _):
        if USER.IsWindowVisible(ventana) and not USER.GetWindow(ventana, 4):
            largo = USER.GetWindowTextLengthW(ventana)
            if largo:
                titulo = ctypes.create_unicode_buffer(largo + 1)
                USER.GetWindowTextW(ventana, titulo, largo + 1)
                ventanas.append((ventana, ruta_de(ventana), titulo.value))
        return 1
    USER.EnumWindows(AL_ENUMERAR(mirar), None)
    return ventanas


def volver_al_juego():
    if not ES_WINDOWS:
        return {"aviso": "No hay ningún juego abierto"}
    ventanas = [(ventana, ruta) for ventana, ruta, _ in ventanas_abiertas()]
    elegido = elegir_juego(ventanas, USER.GetForegroundWindow(), carpetas_de_juegos())
    if not elegido:
        return {"aviso": "No hay ningún juego abierto"}
    traer(elegido)
    return {"aviso": "Volviendo al juego"}


def traer(ventana):
    """Pone una ventana delante. Devuelve el numero del metodo que ha servido, o 0."""
    if USER.IsIconic(ventana):
        USER.ShowWindow(ventana, 9)

    def con_tecla(vk):
        # Windows solo deja cambiar de ventana a quien acaba de pulsar una tecla
        enviar([evento_tecla(vk), evento_tecla(vk, 0, 2)])
        time.sleep(0.05)
        USER.SetForegroundWindow(ventana)

    def unido():
        otro = USER.GetWindowThreadProcessId(USER.GetForegroundWindow(), None)
        propio = KERNEL.GetCurrentThreadId()
        USER.AttachThreadInput(propio, otro, 1)
        try:
            USER.BringWindowToTop(ventana)
            USER.SetForegroundWindow(ventana)
        finally:
            USER.AttachThreadInput(propio, otro, 0)

    metodos = (lambda: con_tecla(0xE8),  # una tecla que no hace nada
               lambda: USER.SwitchToThisWindow(ventana, 1), unido, lambda: con_tecla(0x12))
    for numero, probar in enumerate(metodos, 1):
        probar()
        for _ in range(6):
            if USER.GetForegroundWindow() == ventana:
                return numero
            time.sleep(0.05)
    return 0


# ---------- Volumen ----------

def guid(texto):
    return (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(texto).bytes_le)


def metodo(objeto, indice, *tipos):
    tabla = ctypes.cast(ctypes.cast(objeto, ctypes.POINTER(P))[0], ctypes.POINTER(P))
    f = ctypes.WINFUNCTYPE(ctypes.HRESULT, P, *tipos)(tabla[indice])
    return lambda *argumentos: f(objeto, *argumentos)


def volumen(nuevo=None):
    """Lee o cambia el volumen general. Devuelve (0-100, silenciado)."""
    if not ES_WINDOWS:
        if nuevo is not None:
            registro.append(("volumen", nuevo))
        return nuevo or 40, False
    ole = ctypes.OleDLL("ole32")
    ole.CoInitializeEx.argtypes = [P, U]
    ole.CoCreateInstance.argtypes = [P, P, U, P, P]
    ole.CoInitializeEx(None, 0)
    objetos = []
    try:
        lista, salida, control = P(), P(), P()
        ole.CoCreateInstance(guid("BCDE0395-E52F-467C-8E3D-C4579291692E"), None, 23,
                             guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), ctypes.byref(lista))
        objetos.append(lista)
        metodo(lista, 4, I, I, P)(0, 1, ctypes.byref(salida))
        objetos.append(salida)
        metodo(salida, 3, P, U, P, P)(guid("5CDF2C82-841E-4546-9722-0CF74078229A"), 23, None,
                                      ctypes.byref(control))
        objetos.append(control)
        if nuevo is not None:
            metodo(control, 7, ctypes.c_float, P)(limitar(max(0, nuevo), 100) / 100, None)
            metodo(control, 14, I, P)(0, None)
        nivel, mudo = ctypes.c_float(), I()
        metodo(control, 9, P)(ctypes.byref(nivel))
        metodo(control, 15, P)(ctypes.byref(mudo))
        return round(nivel.value * 100), bool(mudo.value)
    finally:
        for objeto in reversed(objetos):
            metodo(objeto, 2)()
        ctypes.windll.ole32.CoUninitialize()


# ---------- Dormir ----------

class Temporizador:
    """Suspende el PC a una hora. Usa el reloj, por si el PC se duerme antes."""

    def __init__(self):
        self.hora = 0

    def poner(self, minutos):
        self.hora = time.time() + minutos * 60 if minutos else 0

    def quedan(self):
        return max(0, round(self.hora - time.time())) if self.hora else 0

    def vencido(self):
        """True una sola vez, cuando toca dormir."""
        if not self.hora or time.time() < self.hora:
            return False
        tarde = time.time() - self.hora
        self.hora = 0
        return tarde < 60  # si el PC estaba ya dormido a esa hora, no hay que repetirlo

    def vigilar(self):
        while True:
            time.sleep(1)
            if self.vencido():
                ejecutar({"t": "tecla", "k": "pausa"})
                time.sleep(2)
                suspender()


temporizador = Temporizador()


def suspender():
    if not ES_WINDOWS:
        registro.append("suspender")
        return
    dll("powrprof", SetSuspendState=(ctypes.c_ubyte,) + (ctypes.c_ubyte,) * 3).SetSuspendState(0, 0, 0)


def mac():
    """Direccion fisica de la tarjeta de red en uso, para encender el PC desde el movil."""
    if not ES_WINDOWS:
        return "00-11-22-33-44-55"
    destino = int.from_bytes(socket.inet_aton(ip_local()), "little")
    datos, largo = (ctypes.c_ubyte * 8)(), U(8)
    if dll("iphlpapi", SendARP=(U, U, U, P, P)).SendARP(destino, 0, datos, ctypes.byref(largo)):
        return ""
    return "-".join(f"{b:02X}" for b in datos[:largo.value])


def situacion(completa=False):
    datos = {"dormir": temporizador.quedan()}
    try:
        datos["vol"], datos["mudo"] = volumen()
    except OSError:
        pass  # sin altavoces conectados
    if completa:
        datos["mac"] = mac()
    return datos


def ejecutar(orden):
    tipo = orden["t"]
    if tipo == "tecla":
        vk, extendida = TECLAS[orden["k"]]
        ext = 1 if extendida else 0
        enviar([evento_tecla(vk, 0, ext), evento_tecla(vk, 0, ext | 2)])
    elif tipo == "mover":
        enviar([evento_raton(limitar(orden["x"], 3000), limitar(orden["y"], 3000), 0, 0x0001)])
    elif tipo == "salto":
        if orden["d"] not in ("izquierda", "derecha", "arriba", "abajo"):
            raise ValueError(orden["d"])
        saltar(orden["d"])
    elif tipo == "web":
        abrir_web(orden["w"], str(orden.get("s", "")))
    elif tipo == "juego":
        return volver_al_juego()
    elif tipo == "monitor":
        return cambiar_pantalla()
    elif tipo == "volumen":
        nivel, mudo = volumen(int(orden["v"]))
        return {"vol": nivel, "mudo": mudo}
    elif tipo == "dormir":
        minutos = int(orden["m"])
        if not 0 <= minutos <= 600:
            raise ValueError(minutos)
        temporizador.poner(minutos)
        return situacion()
    elif tipo == "suspender":
        temporizador.poner(0)
        # Un segundo de margen, para que al movil le llegue la respuesta
        threading.Timer(1, suspender).start()
        return {"aviso": "Suspendiendo el PC"}
    elif tipo == "hola":
        return situacion(completa=True)
    elif tipo == "clic":
        abajo, arriba = BOTONES[orden["b"]]
        enviar([evento_raton(flags=abajo), evento_raton(flags=arriba)])
    elif tipo == "rueda":
        enviar([evento_raton(datos=limitar(orden["y"], 1200), flags=0x0800)])
    elif tipo == "texto":
        crudo = str(orden["s"])[:500].encode("utf-16-le")
        eventos = []
        for i in range(0, len(crudo), 2):
            unidad = int.from_bytes(crudo[i:i + 2], "little")
            eventos += [evento_tecla(0, unidad, 4), evento_tecla(0, unidad, 6)]
        if eventos:
            enviar(eventos)
    else:
        raise ValueError(tipo)
    return None


# ---------- PIN ----------

def cargar_pin():
    try:
        pin = json.loads(CONFIG.read_text("utf-8"))["pin"]
        if isinstance(pin, str) and len(pin) == 6:
            return pin
    except (OSError, ValueError, KeyError, TypeError):
        pass
    pin = f"{secrets.randbelow(10**6):06d}"
    CARPETA.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps({"pin": pin}), "utf-8")
    return pin


fallos = {}  # ip: (numero de fallos, bloqueada hasta)
cerrojo = threading.Lock()


def comprobar_pin(ip, recibido, correcto):
    """Devuelve 200, 401 (PIN malo) o 429 (demasiados intentos)."""
    with cerrojo:
        cuenta, hasta = fallos.get(ip, (0, 0))
        if time.monotonic() < hasta:
            return 429
        if hmac.compare_digest(recibido.encode(), correcto.encode()):
            fallos.pop(ip, None)
            return 200
        cuenta += 1
        # Cada 5 fallos, espera de 1, 2, 4... minutos
        espera = 60 * 2 ** min(cuenta // 5 - 1, 10) if cuenta % 5 == 0 else 0
        fallos[ip] = (cuenta, time.monotonic() + espera)
        return 401


# ---------- Servidor ----------

class Servidor(ThreadingHTTPServer):
    daemon_threads = True
    # En Windows, reutilizar la direccion dejaria abrir dos copias a la vez
    allow_reuse_address = not ES_WINDOWS
    pin = ""
    mostrar = threading.Event()  # pide volver a ensenar la ventana


class Peticion(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True
    timeout = 60

    def log_message(self, *args):
        pass

    def responder(self, codigo, cuerpo=b"", tipo="text/plain"):
        self.send_response(codigo)
        self.send_header("Content-Type", tipo + "; charset=utf-8")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Version", str(VERSION))
        self.end_headers()
        self.wfile.write(cuerpo)

    def do_GET(self):
        ruta = self.path.split("?")[0]
        if ruta == "/icono.png":
            self.responder(200, ICONO, "image/png")
        elif ruta == "/manifest.json":
            self.responder(200, MANIFIESTO, "application/manifest+json")
        elif ruta == "/":
            self.responder(200, PAGINA.replace("__VERSION__", str(VERSION)).encode("utf-8"), "text/html")
        else:
            self.responder(404)

    def do_POST(self):
        try:
            largo = int(self.headers.get("Content-Length", ""))
        except ValueError:
            largo = -1
        if not 0 <= largo <= 5000:
            self.close_connection = True
            return self.responder(400)
        cuerpo = self.rfile.read(largo)
        if self.path == "/mostrar" and self.client_address[0] == "127.0.0.1" \
                and self.headers.get("X-Mando"):
            self.server.mostrar.set()
            return self.responder(200)
        if self.path != "/orden":
            return self.responder(404)
        estado = comprobar_pin(self.client_address[0],
                               self.headers.get("X-Pin", ""), self.server.pin)
        if estado != 200:
            return self.responder(estado)
        try:
            resultado = ejecutar(json.loads(cuerpo))
        except (ValueError, KeyError, TypeError, OverflowError, OSError):
            return self.responder(400)
        self.responder(200, json.dumps(resultado).encode("utf-8") if resultado else b"",
                       "application/json")


def mostrar_abierto():
    """Si el mando ya esta en marcha, hace que ensene su ventana."""
    peticion = urllib.request.Request(f"http://127.0.0.1:{PUERTO}/mostrar", data=b"",
                                      headers={"X-Mando": "1"})
    try:
        abrir = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
        with abrir(peticion, timeout=5) as respuesta:
            return respuesta.status == 200
    except OSError:
        return False


def ip_local():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))  # no envia nada, solo elige la red de salida
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


# ---------- Actualizacion automatica ----------

def instalar(nuevo, destino):
    """Cambia el programa por la version nueva si es mayor y arranca bien."""
    encontrada = re.search(rb"^VERSION = (\d+)", nuevo, re.M)
    if not encontrada or int(encontrada[1]) <= VERSION:
        return False
    prueba = destino.with_name("mando_nuevo.pyw")
    try:
        prueba.write_bytes(nuevo)
        # Se prueba aparte: si falla, sigue la version que ya funciona
        subprocess.run([sys.executable, str(prueba), "--comprobar"], check=True, timeout=30,
                       creationflags=0x08000000 if ES_WINDOWS else 0)
        os.replace(prueba, destino)
        return True
    finally:
        prueba.unlink(missing_ok=True)


def vigilar(listo):
    while True:
        if temporizador.hora:  # al reiniciar se perderia el temporizador
            time.sleep(CADA)
            continue
        try:
            with urllib.request.urlopen(ORIGEN, timeout=20) as respuesta:
                nuevo = respuesta.read(2_000_000)
            if instalar(nuevo, Path(__file__).resolve()):
                listo.set()
                return
        except (OSError, ValueError, subprocess.SubprocessError):
            pass  # sin internet o version defectuosa: se reintenta luego
        time.sleep(CADA)


def comprobar():
    """Arranca el servidor en un puerto libre y pide la pagina."""
    import tkinter  # noqa: F401
    servidor = Servidor(("127.0.0.1", 0), Peticion)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    abrir = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
    with abrir(f"http://127.0.0.1:{servidor.server_port}/", timeout=10) as r:
        assert r.status == 200 and b"</html>" in r.read()
    servidor.shutdown()


# ---------- Pagina del movil ----------

ICONO = base64.b64decode(
    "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"
    "BKPJAVqSCoQAAAAASUVORK5CYII="
)
# Iconos de la barra de tareas: 64 y 32 pixeles
ICONO_64 = (
    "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"
    "QmCC"
)
ICONO_32 = (
    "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"
    "/t8AAAAASUVORK5CYII="
)
MANIFIESTO = json.dumps({
    "name": "Mando PC", "short_name": "Mando PC", "start_url": "/", "display": "standalone",
    "background_color": "#14171c", "theme_color": "#14171c",
    "icons": [{"src": "/icono.png", "sizes": "192x192", "type": "image/png"}],
}).encode("utf-8")

PAGINA = r"""<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="Mando PC">
<link rel="manifest" href="/manifest.json">
<link rel="icon" href="/icono.png"><link rel="apple-touch-icon" href="/icono.png">
<meta name="theme-color" content="#0c0e11"><title>Mando PC</title>
<style>
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
[hidden]{display:none!important}
html,body{height:100%;margin:0;background:#0c0e11;color:#f3efe6;
 font:16px ui-rounded,"SF Pro Rounded",system-ui,sans-serif;overscroll-behavior:none}
body{user-select:none;-webkit-user-select:none}
main{min-height:100dvh;max-width:440px;margin:auto;display:flex;
 padding:calc(8px + env(safe-area-inset-top)) 10px calc(10px + env(safe-area-inset-bottom))}
.cuerpo{flex:1;min-width:0;display:flex;flex-direction:column;gap:12px;padding:14px 16px 16px;border-radius:40px;
 background:linear-gradient(#262a30,#1a1d22 45%,#15181c);
 box-shadow:inset 0 1px 0 #ffffff24,inset 0 0 0 1px #ffffff0d,0 14px 40px #000a}
button{border:0;margin:0;padding:0;border-radius:18px;color:inherit;font-family:inherit;font-size:15px;font-weight:600;line-height:1.15;
 background:linear-gradient(#3a4048,#2c3138);box-shadow:inset 0 1px 0 #ffffff1f,0 3px 0 #0d0f12,0 5px 10px #0006;
 touch-action:manipulation;transition:transform .07s,box-shadow .07s}
button:active{transform:translateY(3px);box-shadow:inset 0 1px 0 #ffffff14,0 0 0 #0d0f12}
button:focus-visible,input:focus-visible{outline:3px solid #f2b84b;outline-offset:2px}
svg{width:26px;height:26px;display:block;margin:auto;fill:none;stroke:currentColor;stroke-width:2.4;
 stroke-linecap:round;stroke-linejoin:round;pointer-events:none}
.fila{display:flex;gap:10px}
.fila button{flex:1;min-height:48px}
#estado{min-height:18px;font-size:13px;text-align:center;color:#b9b3a6}
#estado::before{content:"";display:inline-block;width:8px;height:8px;margin-right:7px;border-radius:50%;background:#6fce97}
#estado.mal{color:#ffb99a}
#estado.mal::before{background:#ff7a4d}
.webs{gap:7px}
.webs span{display:block;margin-top:4px}
.webs svg{width:24px;height:24px;stroke-width:2}
.fila.webs button{min-height:64px}
.fila.busca button{min-height:48px}
.webs button{min-width:0;font-size:11.5px;line-height:1.1;font-weight:700;color:#14171c;box-shadow:inset 0 1px 0 #ffffff80,0 3px 0 #0d0f12,0 5px 10px #0006}
.webs button:active{box-shadow:inset 0 1px 0 #ffffff50,0 0 0 #0d0f12}
.w1{background:#7fd1c4}.w2{background:#b9a5ee}.w3{background:#f5a583}.w4{background:#b5d67c}.w5{background:#f3cf6b}
.modos{display:flex;gap:4px;padding:4px;border-radius:16px;background:#0f1114;box-shadow:inset 0 1px 4px #000}
.modos button{flex:1;min-height:36px;border-radius:12px;font-size:14px;color:#b9b3a6;background:none;box-shadow:none}
.modos button:active{transform:none}
.modos button[aria-pressed=true]{background:#3a4048;color:#fff}
.zona{flex:1;min-height:216px;display:grid;place-items:center}
#flechas .cruz{position:relative;width:min(62vw,37dvh,280px);min-width:210px;aspect-ratio:1;border-radius:50%;
 background:linear-gradient(#3d434c,#292e34);box-shadow:inset 0 1px 0 #ffffff26,0 0 0 8px #0f1114,0 0 0 9px #ffffff12,0 12px 24px #0008}
.cruz button{position:absolute;inset:0;border-radius:50%;background:none;box-shadow:none}
.cruz button:active{transform:none;background:#ffffff1f}
.cruz svg{position:absolute;width:32px;height:32px}
.cruz [data-d=arriba]{clip-path:polygon(0 0,100% 0,50% 50%)}.cruz [data-d=arriba] svg{top:7%;left:calc(50% - 16px)}
.cruz [data-d=abajo]{clip-path:polygon(0 100%,100% 100%,50% 50%)}.cruz [data-d=abajo] svg{bottom:7%;left:calc(50% - 16px)}
.cruz [data-d=izquierda]{clip-path:polygon(0 0,0 100%,50% 50%)}.cruz [data-d=izquierda] svg{left:7%;top:calc(50% - 16px)}
.cruz [data-d=derecha]{clip-path:polygon(100% 0,100% 100%,50% 50%)}.cruz [data-d=derecha] svg{right:7%;top:calc(50% - 16px)}
.cruz .ok{inset:27%;font-size:22px;font-weight:800;color:#1c1503;background:linear-gradient(#ffd077,#eba835);
 box-shadow:inset 0 1px 0 #fff9,0 0 0 6px #14171b,0 4px 10px #0009}
.cruz .ok:active{transform:scale(.95);background:#dc9a2b}
#raton{display:flex;flex-direction:column;gap:12px}
#raton .fila{width:100%}
#panel{flex:1;width:100%;min-height:150px;border-radius:24px;background:#0f1114;box-shadow:inset 0 2px 8px #000,inset 0 0 0 1px #ffffff12;
 display:grid;place-items:center;text-align:center;color:#a8a294;font-size:14px;line-height:1.4;touch-action:none;padding:16px}
#teclado{align-content:center;gap:12px}
#teclado .fila{width:100%}
#teclado .fila button{font-size:14px}
input{min-width:0;min-height:52px;border-radius:18px;border:1px solid #565d68;background:#0f1114;
 color:inherit;padding:0 16px;font-family:inherit;font-size:17px;user-select:text;-webkit-user-select:text}
#texto{width:100%}
.repro{align-items:center;justify-content:center;gap:18px}
.repro button{flex:none;width:60px;height:60px;border-radius:50%}
.repro .pausa{width:78px;height:78px;color:#1c1503;background:linear-gradient(#ffd077,#eba835);
 box-shadow:inset 0 1px 0 #fff9,0 4px 0 #8a5d12,0 8px 16px #0008}
.repro .pausa:active{transform:translateY(4px);box-shadow:inset 0 1px 0 #fff6,0 0 0 #8a5d12}
.repro .pausa svg{width:38px;height:38px}
.volumen{align-items:center;gap:8px}
.volumen button{flex:none;width:46px;min-height:46px;font-size:24px}
.volumen button[aria-pressed=true]{color:#1c1503;background:#f2b84b}
.volumen output{width:30px;text-align:right;font-weight:700;font-size:15px;font-variant-numeric:tabular-nums}
#vol{-webkit-appearance:none;appearance:none;flex:1;min-width:0;min-height:44px;margin:0;padding:0;border:0;background:none;touch-action:none}
#vol::-webkit-slider-runnable-track{height:10px;border-radius:5px;box-shadow:inset 0 1px 3px #000;
 background:linear-gradient(90deg,#f2b84b var(--v,0%),#0f1114 var(--v,0%))}
#vol::-webkit-slider-thumb{-webkit-appearance:none;width:26px;height:26px;margin-top:-8px;border-radius:50%;background:#fff3d9;box-shadow:0 2px 6px #000a}
#mas{align-content:center;gap:10px}
#mas .fila{width:100%}
#mas .fila button{min-height:42px}
#mas .destaca{color:#1c1503;background:linear-gradient(#ffd077,#eba835)}
#mas button[aria-pressed=true]{color:#1c1503;background:#f2b84b}
.nota{font-size:13px;color:#b9b3a6;text-align:center}
#mac{user-select:text;-webkit-user-select:text;color:#f3efe6}
#entrada .cuerpo{justify-content:center;gap:18px;text-align:center}
#entrada input{font-size:30px;font-weight:700;text-align:center;letter-spacing:10px;min-height:70px}
#entrar{min-height:58px;font-size:18px;color:#1c1503;background:linear-gradient(#ffd077,#eba835)}
#aviso{min-height:22px;color:#ffb99a}
h1{font-size:23px;margin:0}
@media (prefers-reduced-motion:reduce){button{transition:none}}
</style></head><body>
<main id="entrada" hidden><div class="cuerpo">
 <h1><label for="pin">PIN que sale en el PC</label></h1>
 <input id="pin" inputmode="numeric" maxlength="6" autocomplete="off">
 <button id="entrar">Entrar</button>
 <div id="aviso" role="status"></div>
</div></main>
<main id="mando" hidden><div class="cuerpo">
 <div id="estado" role="status">Conectado</div>
 <div class="fila webs">
  <button class="w1" data-w="netflix"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 10l1.500 11h9L18 10zM10 10l.500 11M14 10l-.500 11M6 10a2.500 2.500 0 0 1 1-4.500 3 3 0 0 1 5-2 3 3 0 0 1 5 2 2.500 2.500 0 0 1 1 4.500"/></svg><span>Netflix</span></button>
  <button class="w2" data-w="youtube"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="8" width="18" height="12" rx="3"/><path d="M8 3l4 5 4-5M16.500 12v0M16.500 16v0"/></svg><span>YouTube</span></button>
  <button class="w3" data-w="prime"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 10h16v10H4zM4 10l-.600-3.500L19 3.500l.600 3.300zM8.500 5.700l2 3.300M13.500 4.700l2 3.300"/></svg><span>Prime Video</span></button>
  <button class="w4" data-w="disney"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3a5.500 6.500 0 0 1 0 13 5.500 6.500 0 0 1 0-13zM12 16c-2 2 2 3 0 6"/></svg><span>Disney+</span></button>
  <button class="w5" data-w="spotify"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 15v-2a8 8 0 0 1 16 0v2"/><rect x="3" y="14" width="4.500" height="7" rx="2"/><rect x="16.500" y="14" width="4.500" height="7" rx="2"/></svg><span>Spotify</span></button>
 </div>
 <div class="modos">
  <button data-m="flechas">Flechas</button>
  <button data-m="raton">Ratón</button>
  <button data-m="teclado">Buscar</button>
  <button data-m="mas">Más</button>
 </div>
 <div id="flechas" class="zona"><div class="cruz">
  <button data-d="arriba" data-rep aria-label="Subir"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 15l7-7 7 7"/></svg></button>
  <button data-d="abajo" data-rep aria-label="Bajar"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 9l7 7 7-7"/></svg></button>
  <button data-d="izquierda" data-rep aria-label="Izquierda"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 5l-7 7 7 7"/></svg></button>
  <button data-d="derecha" data-rep aria-label="Derecha"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 5l7 7-7 7"/></svg></button>
  <button class="ok" data-b="izquierdo">OK</button>
 </div></div>
 <div id="raton" class="zona">
  <div id="panel">Desliza para mover el ratón y toca para hacer clic. Con dos dedos, desplazas.</div>
  <div class="fila">
   <button data-b="izquierdo">Clic</button>
   <button data-b="derecho">Clic derecho</button>
  </div>
 </div>
 <div id="teclado" class="zona">
  <input id="texto" aria-label="Qué quieres buscar o escribir" placeholder="Peli, serie, canción…" autocomplete="off">
  <div class="fila webs busca">
   <button class="w1" data-q="netflix" aria-label="Buscar en Netflix"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 10l1.500 11h9L18 10zM10 10l.500 11M14 10l-.500 11M6 10a2.500 2.500 0 0 1 1-4.500 3 3 0 0 1 5-2 3 3 0 0 1 5 2 2.500 2.500 0 0 1 1 4.500"/></svg></button>
   <button class="w2" data-q="youtube" aria-label="Buscar en YouTube"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="8" width="18" height="12" rx="3"/><path d="M8 3l4 5 4-5M16.500 12v0M16.500 16v0"/></svg></button>
   <button class="w3" data-q="prime" aria-label="Buscar en Prime Video"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 10h16v10H4zM4 10l-.600-3.500L19 3.500l.600 3.300zM8.500 5.700l2 3.300M13.500 4.700l2 3.300"/></svg></button>
   <button class="w4" data-q="disney" aria-label="Buscar en Disney+"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3a5.500 6.500 0 0 1 0 13 5.500 6.500 0 0 1 0-13zM12 16c-2 2 2 3 0 6"/></svg></button>
   <button class="w5" data-q="spotify" aria-label="Buscar en Spotify"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 15v-2a8 8 0 0 1 16 0v2"/><rect x="3" y="14" width="4.500" height="7" rx="2"/><rect x="16.500" y="14" width="4.500" height="7" rx="2"/></svg></button>
  </div>
  <div class="nota">Toca dónde buscarlo, o escríbelo donde está el cursor:</div>
  <div class="fila"><button id="mandar">Escribir</button><button data-k="intro">Intro</button><button data-k="espacio">Espacio</button><button data-k="borrar" data-rep>Borrar</button></div>
 </div>
 <div id="mas" class="zona">
  <div class="fila"><button id="juego" class="destaca">Volver al juego</button></div>
  <div class="fila"><button id="monitor">Cambiar de pantalla</button><button data-k="intro_serie">Saltar intro</button></div>
  <div class="nota" id="sueno">Suspender el PC dentro de</div>
  <div class="fila"><button data-min="30">30 min</button><button data-min="60">1 h</button><button data-min="90">1 h 30</button><button data-min="0">Quitar</button></div>
  <div class="fila"><button id="suspender">Suspender ahora</button></div>
  <div class="nota">Dirección MAC: <span id="mac">sin datos</span></div>
 </div>
 <div class="fila">
  <button data-k="volver">Volver</button>
  <button data-k="pantalla">Pantalla (F)</button>
  <button data-k="escape">Salir</button>
 </div>
 <div class="fila repro">
  <button data-k="izquierda" data-rep aria-label="Atrasar"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 6l-6 6 6 6M19 6l-6 6 6 6"/></svg></button>
  <button class="pausa" data-k="pausa" aria-label="Pausa o seguir"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 6.500v11l7.500-5.500zM16 7v10M20 7v10"/></svg></button>
  <button data-k="derecha" data-rep aria-label="Adelantar"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 6l6 6-6 6M5 6l6 6-6 6"/></svg></button>
 </div>
 <div class="fila volumen">
  <button data-k="silencio" id="mudo" aria-label="Silencio"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 9.5v5h3.5L12 18.5v-13L7.500 9.500zM16.500 9.500l5 5M21.500 9.500l-5 5"/></svg></button>
  <button data-k="bajar" data-rep aria-label="Bajar volumen">−</button>
  <input type="range" id="vol" min="0" max="100" value="0" aria-label="Volumen">
  <button data-k="subir" data-rep aria-label="Subir volumen">+</button>
  <output id="nivel">–</output>
 </div>
</div></main>
<script>
const $ = id => document.getElementById(id);
let pin = ''; try { pin = localStorage.getItem('pin') || ''; } catch (e) {}
function ver(mando) { $('mando').hidden = !mando; $('entrada').hidden = mando; }
async function pedir(orden) {
  const c = new AbortController(), t = setTimeout(() => c.abort(), 4000);
  try {
    const r = await fetch('/orden', {method: 'POST', headers: {'X-Pin': pin},
      body: JSON.stringify(orden), signal: c.signal});
    const v = r.headers.get('X-Version');
    if (r.status === 200 && v && v !== '__VERSION__' && !$('texto').value) location.reload();
    const cuerpo = r.status === 200 ? await r.text() : '';
    if (cuerpo) aplicar(JSON.parse(cuerpo));
    return r.status;
  } catch (e) { return 0; } finally { clearTimeout(t); }
}
let dormir = 0, tocado = 0, aviso = '', avisoT;
function pintarVol(v) { $('vol').value = v; $('vol').style.setProperty('--v', v + '%'); $('nivel').textContent = v; }
function pintarEstado() {
  $('estado').textContent = aviso || (dormir ? 'Conectado · se suspende en ' + Math.ceil(dormir / 60) + ' min' : 'Conectado');
  $('sueno').textContent = dormir ? 'Se suspende en ' + Math.ceil(dormir / 60) + ' min' : 'Suspender el PC dentro de';
}
function avisar(t) { aviso = t; clearTimeout(avisoT); avisoT = setTimeout(() => { aviso = ''; pintarEstado(); }, 3000); pintarEstado(); }
function aplicar(d) {
  if ('vol' in d && Date.now() - tocado > 700) pintarVol(d.vol);
  if ('mudo' in d) $('mudo').setAttribute('aria-pressed', d.mudo);
  if ('dormir' in d) dormir = d.dormir;
  if (d.mac) $('mac').textContent = d.mac;
  if (d.aviso) avisar(d.aviso);
}
function mostrar(s) {
  if (s === 401 || s === 429) {
    ver(false);
    $('aviso').textContent = s === 429 ? 'Demasiados intentos. Espera un poco.' : 'Ese PIN no es correcto.';
    return;
  }
  if (s === 200) pintarEstado();
  else $('estado').textContent = s ? 'El PC no ha aceptado la orden'
    : 'Sin conexión: mira que el PC esté encendido y en la misma wifi';
  $('estado').className = s === 200 ? '' : 'mal';
}
// Una orden cada vez, para que lleguen en orden
let cola = [], ocupado = false, mx = 0, my = 0, rueda = 0, volNuevo = null, volT;
async function vaciar() {
  if (ocupado) return;
  ocupado = true;
  for (;;) {
    let o, x = Math.trunc(mx), y = Math.trunc(my), w = Math.trunc(rueda);
    if (x || y) { o = {t: 'mover', x, y}; mx -= x; my -= y; }
    else if (cola.length) o = cola.shift();
    else if (volNuevo !== null) { o = {t: 'volumen', v: volNuevo}; volNuevo = null; }
    else if (w) { o = {t: 'rueda', y: w}; rueda -= w; }
    else break;
    const s = await pedir(o);
    mostrar(s);
    if (o.t === 'tecla' && ['subir', 'bajar', 'silencio'].includes(o.k)) { clearTimeout(volT); volT = setTimeout(latido, 250); }
    if (s !== 200) { volNuevo = null; cola = []; mx = my = rueda = 0; }
  }
  ocupado = false;
}
function mandar(o) { if (cola.length < 30) cola.push(o); vaciar(); }

document.querySelectorAll('[data-k],[data-d]').forEach(b => {
  const o = b.dataset.d ? {t: 'salto', d: b.dataset.d} : {t: 'tecla', k: b.dataset.k};
  if (!('rep' in b.dataset)) { b.onclick = () => mandar(o); return; }
  let espera, rep, tactil = false;
  const parar = () => { clearTimeout(espera); clearInterval(rep); };
  b.onpointerdown = () => { parar(); tactil = true; mandar(o);
    espera = setTimeout(() => rep = setInterval(() => mandar(o), b.dataset.d ? 280 : 120), 400); };
  b.onpointerup = b.onpointercancel = b.onpointerleave = parar;
  b.onclick = () => { if (!tactil) mandar(o); tactil = false; };
  b.oncontextmenu = e => e.preventDefault();
});
document.querySelectorAll('[data-w]').forEach(b => b.onclick = () => mandar({t: 'web', w: b.dataset.w}));
document.querySelectorAll('[data-b]').forEach(b => b.onclick = () => mandar({t: 'clic', b: b.dataset.b}));

$('vol').oninput = () => { tocado = Date.now(); volNuevo = +$('vol').value; pintarVol(volNuevo); vaciar(); };
document.querySelectorAll('[data-q]').forEach(b => b.onclick = () => {
  const s = $('texto').value.trim();
  if (!s) { $('texto').focus(); return; }
  mandar({t: 'web', w: b.dataset.q, s}); $('texto').value = ''; $('texto').blur();
});
$('juego').onclick = () => mandar({t: 'juego'});
$('monitor').onclick = () => mandar({t: 'monitor'});
document.querySelectorAll('[data-min]').forEach(b => b.onclick = () => mandar({t: 'dormir', m: +b.dataset.min}));
let seguro;
$('suspender').onclick = () => {
  const b = $('suspender'), fin = () => { clearTimeout(seguro); seguro = 0; b.textContent = 'Suspender ahora'; b.setAttribute('aria-pressed', false); };
  if (seguro) { fin(); mandar({t: 'suspender'}); return; }
  b.textContent = '¿Seguro? Toca otra vez'; b.setAttribute('aria-pressed', true); seguro = setTimeout(fin, 3000);
};
const zonas = ['flechas', 'raton', 'teclado', 'mas'];
function modo(m) {
  if (!zonas.includes(m)) m = 'flechas';
  zonas.forEach(z => $(z).hidden = z !== m);
  document.querySelectorAll('[data-m]').forEach(b => b.setAttribute('aria-pressed', b.dataset.m === m));
  try { localStorage.setItem('modo', m); } catch (e) {}
}
document.querySelectorAll('[data-m]').forEach(b => b.onclick = () => modo(b.dataset.m));
let guardado = ''; try { guardado = localStorage.getItem('modo'); } catch (e) {}
modo(guardado);

const dedos = new Map(); let inicio = 0, recorrido = 0, maximo = 0;
const panel = $('panel');
panel.onpointerdown = e => {
  panel.setPointerCapture(e.pointerId);
  if (!dedos.size) { inicio = Date.now(); recorrido = 0; maximo = 0; }
  dedos.set(e.pointerId, [e.clientX, e.clientY]);
  maximo = Math.max(maximo, dedos.size);
};
panel.onpointermove = e => {
  const p = dedos.get(e.pointerId); if (!p) return;
  const dx = e.clientX - p[0], dy = e.clientY - p[1];
  dedos.set(e.pointerId, [e.clientX, e.clientY]);
  recorrido += Math.abs(dx) + Math.abs(dy);
  if (recorrido < 6) return;
  if (dedos.size > 1) rueda += dy * 2;
  else if (maximo === 1) { const v = 1.4 + Math.min(Math.hypot(dx, dy) / 12, 1.6); mx += dx * v; my += dy * v; }
  vaciar();
};
panel.onpointerup = e => {
  dedos.delete(e.pointerId);
  if (!dedos.size && maximo === 1 && recorrido < 6 && Date.now() - inicio < 300) mandar({t: 'clic', b: 'izquierdo'});
};
panel.onpointercancel = e => dedos.delete(e.pointerId);

function escribir() { const s = $('texto').value; if (s) { mandar({t: 'texto', s}); $('texto').value = ''; } }
$('mandar').onclick = escribir;


async function entrar() {
  pin = $('pin').value.trim();
  const s = await pedir({t: 'hola'});
  if (s === 200) { try { localStorage.setItem('pin', pin); } catch (e) {} ver(true); mostrar(s); }
  else if (s) mostrar(s);
  else $('aviso').textContent = 'No llego al PC. ¿Estáis en la misma wifi?';
}
$('entrar').onclick = entrar;
$('pin').onkeydown = e => { if (e.key === 'Enter') entrar(); };
// Si el PC se ha actualizado, la pagina se recarga sola
async function latido() { if (!document.hidden && !$('mando').hidden && !ocupado) mostrar(await pedir({t: 'hola'})); }
setInterval(latido, 20000);
document.addEventListener('visibilitychange', latido);
if (pin) { ver(true); pedir({t: 'hola'}).then(mostrar); } else ver(false);
</script></body></html>
"""

# ---------- Ventana del PC ----------


ID_APP = "JesusCreaciones.MandoPC"


def programa():
    return Path(sys.executable).with_name("pythonw.exe")


def guardar_ico():
    """Escribe el icono en un archivo .ico, que es lo que Windows usa al anclar."""
    imagenes = [(lado, base64.b64decode(datos)) for lado, datos in ((32, ICONO_32), (64, ICONO_64))]
    cabecera = (0).to_bytes(2, "little") + (1).to_bytes(2, "little") + len(imagenes).to_bytes(2, "little")
    posicion = 6 + 16 * len(imagenes)
    for lado, png in imagenes:
        cabecera += (bytes([lado, lado, 0, 0]) + (1).to_bytes(2, "little") + (32).to_bytes(2, "little")
                     + len(png).to_bytes(4, "little") + posicion.to_bytes(4, "little"))
        posicion += len(png)
    CARPETA.mkdir(parents=True, exist_ok=True)
    ruta = CARPETA / "mando.ico"
    ruta.write_bytes(cabecera + b"".join(png for _, png in imagenes))
    return ruta


class GUID(ctypes.Structure):
    _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16),
                ("d", ctypes.c_ubyte * 8)]


class CLAVE(ctypes.Structure):
    _fields_ = [("grupo", GUID), ("numero", ctypes.c_uint32)]


class VALOR(ctypes.Structure):  # PROPVARIANT con un texto dentro
    _fields_ = [("tipo", ctypes.c_uint16), ("r", ctypes.c_uint16 * 3),
                ("texto", ctypes.c_wchar_p), ("resto", ctypes.c_void_p)]


def preparar_anclaje(ventana):
    """Al anclar la ventana a la barra de tareas, que salga Mando PC y no Python."""
    propiedades = {
        5: ID_APP,
        2: f'"{programa()}" "{Path(__file__).resolve()}"',
        3: f"{guardar_ico()},0",
        4: "Mando PC",
    }
    P = ctypes.c_void_p
    ctypes.OleDLL("ole32").CoInitialize(None)
    iid = GUID(0x886D8EEB, 0x8CF2, 0x4446, (ctypes.c_ubyte * 8)(0x8D, 0x02, 0xCD, 0xBA, 0x1D, 0xBD, 0xCF, 0x99))
    grupo = GUID(0x9F4C2855, 0x9F79, 0x4B39, (ctypes.c_ubyte * 8)(0xA8, 0xD0, 0xE1, 0xD4, 0x2D, 0xE1, 0xD5, 0xF3))
    abrir = ctypes.OleDLL("shell32").SHGetPropertyStoreForWindow
    abrir.argtypes = [P, P, P]
    almacen = P()
    abrir(ventana, ctypes.byref(iid), ctypes.byref(almacen))
    tabla = ctypes.cast(ctypes.cast(almacen, ctypes.POINTER(P))[0], ctypes.POINTER(P))
    try:
        poner = ctypes.WINFUNCTYPE(ctypes.HRESULT, P, P, P)(tabla[6])
        for numero, texto in propiedades.items():
            poner(almacen, ctypes.byref(CLAVE(grupo, numero)), ctypes.byref(VALOR(31, texto=texto)))
        ctypes.WINFUNCTYPE(ctypes.HRESULT, P)(tabla[7])(almacen)
    finally:
        ctypes.WINFUNCTYPE(ctypes.c_ulong, P)(tabla[2])(almacen)


def ruta_arranque():
    return (Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs/Startup"
            / "MandoPC.bat")


def cambiar_arranque(activar):
    ruta = ruta_arranque()
    if activar:
        # En un .bat, % se escribe doble
        orden = f'start "" "{programa()}" "{Path(__file__).resolve()}" --oculto'.replace("%", "%%")
        ruta.write_bytes(f"@echo off\r\nchcp 65001 >nul\r\n{orden}\r\n".encode("utf-8"))
    else:
        ruta.unlink(missing_ok=True)


def main():
    import tkinter as tk
    from tkinter import messagebox

    if ES_WINDOWS:
        try:  # sin esto, la barra de tareas muestra el icono de Python
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                ctypes.c_wchar_p(ID_APP))
        except (AttributeError, OSError):
            pass
    ventana = tk.Tk()
    try:
        iconos = [tk.PhotoImage(data=datos) for datos in (ICONO_64, ICONO_32)]
        ventana.iconphoto(True, *iconos)
    except tk.TclError:
        pass
    ventana.withdraw()
    ventana.title("Mando PC")
    ventana.resizable(False, False)
    try:
        servidor = Servidor(("0.0.0.0", PUERTO), Peticion)
    except OSError:
        if not mostrar_abierto():
            messagebox.showerror("Mando PC", "Mando PC ya está abierto, u otro programa usa el "
                                 f"puerto {PUERTO}.")
        return
    servidor.pin = cargar_pin()
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    threading.Thread(target=temporizador.vigilar, daemon=True).start()

    marco = tk.Frame(ventana, padx=28, pady=20)
    marco.pack()
    tk.Label(marco, text="Abre esto en el navegador del móvil:", font=("Segoe UI", 11)).pack()
    direccion = tk.Label(marco, font=("Segoe UI", 18, "bold"))
    direccion.pack(pady=(2, 0))
    # Este nombre no cambia aunque cambie la IP
    tk.Label(marco, text=f"o mejor: http://{socket.gethostname().lower()}.local:{PUERTO}",
             font=("Segoe UI", 12)).pack(pady=(0, 12))
    tk.Label(marco, text="PIN", font=("Segoe UI", 11)).pack()
    tk.Label(marco, text=servidor.pin, font=("Consolas", 28, "bold")).pack(pady=(0, 12))

    def refrescar():  # la IP puede cambiar, o la wifi tardar en conectar
        direccion.config(text=f"http://{ip_local()}:{PUERTO}")
        ventana.after(5000, refrescar)
    refrescar()

    if ES_WINDOWS:
        activo = tk.BooleanVar(value=ruta_arranque().exists())
        if activo.get():
            try:  # por si el archivo se ha movido o es de una version anterior
                cambiar_arranque(True)
            except OSError:
                pass

        def al_cambiar():
            try:
                cambiar_arranque(activo.get())
            except OSError as error:
                activo.set(not activo.get())
                messagebox.showerror("Mando PC", str(error))
        tk.Checkbutton(marco, text="Abrir al encender el PC", variable=activo,
                       command=al_cambiar, font=("Segoe UI", 10)).pack()
    tk.Label(marco, text="Puedes cerrar esta ventana: el mando sigue en segundo plano.\n"
             "Para volver a verla, abre otra vez mando.pyw.",
             font=("Segoe UI", 9)).pack(pady=(8, 8))
    tk.Button(marco, text="Apagar el mando", command=ventana.destroy, font=("Segoe UI", 10)).pack()
    ventana.protocol("WM_DELETE_WINDOW", ventana.withdraw)
    if ES_WINDOWS:
        try:
            ventana.update_idletasks()
            preparar_anclaje(int(ventana.wm_frame(), 16))
        except (OSError, AttributeError, ValueError, ctypes.ArgumentError):
            pass  # solo afecta a como se ve al anclarlo
    if "--minimizado" in sys.argv:
        ventana.iconify()
    elif "--oculto" not in sys.argv:
        ventana.deiconify()
    listo = threading.Event()
    threading.Thread(target=vigilar, args=(listo,), daemon=True).start()
    estado = []

    def mirar_actualizacion():
        if listo.is_set():
            estado.extend({"iconic": ["--minimizado"], "withdrawn": ["--oculto"]}
                          .get(ventana.state(), []))
            ventana.destroy()
            return
        if servidor.mostrar.is_set():
            servidor.mostrar.clear()
            ventana.deiconify()
            ventana.lift()
            ventana.focus_force()
        ventana.after(300, mirar_actualizacion)
    mirar_actualizacion()
    ventana.mainloop()
    servidor.shutdown()
    servidor.server_close()
    if listo.is_set():
        subprocess.Popen([sys.executable, str(Path(__file__).resolve())] + estado)


if __name__ == "__main__":
    comprobar() if "--comprobar" in sys.argv else main()
