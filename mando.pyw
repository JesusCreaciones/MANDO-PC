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
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VERSION = 6  # sube este numero en cada cambio: solo se instala una version mayor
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
    "volver": (0xA6, True),
}
WEBS = {
    "netflix": "https://www.netflix.com/browse", "youtube": "https://www.youtube.com/",
    "prime": "https://www.primevideo.com/", "disney": "https://www.disneyplus.com/home",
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


def saltar(direccion):
    """Flechas: a los lados mueve el cursor un hueco; arriba y abajo desplaza una fila.

    El cursor se queda siempre en la pantalla principal.
    """
    if ES_WINDOWS:
        usuario = ctypes.windll.user32
        ancho, alto = usuario.GetSystemMetrics(0), usuario.GetSystemMetrics(1)
        punto = (ctypes.c_long * 2)()
        usuario.GetCursorPos(ctypes.byref(punto))
        x, y = punto
    else:
        ancho, alto, x, y = 1920, 1080, 2500, 500
    if not (0 <= x < ancho and 0 <= y < alto):  # estaba en otra pantalla
        x, y = ancho // 2, alto // 2
    paso = {"izquierda": -1, "derecha": 1}.get(direccion, 0) * ancho * 15 // 100
    x = max(ancho * 4 // 100, min(ancho * 96 // 100, x + paso))
    if ES_WINDOWS:
        usuario.SetCursorPos(x, y)
    else:
        registro.append((x, y))
    if direccion in ("arriba", "abajo"):
        enviar([evento_raton(datos=240 if direccion == "arriba" else -240, flags=0x0800)])


def abrir_web(nombre):
    """Abre una web de la lista en Chrome o, si no esta, en el navegador normal."""
    url = WEBS[nombre]
    if not ES_WINDOWS:
        registro.append(url)
        return
    for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        chrome = Path(os.environ.get(variable, "")) / "Google/Chrome/Application/chrome.exe"
        if chrome.is_absolute() and chrome.exists():
            # Ventana nueva, para no tapar las pestanas que ya haya abiertas
            subprocess.Popen([str(chrome), "--new-window", "--window-position=0,0", url])
            return
    webbrowser.open(url)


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
        abrir_web(orden["w"])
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
    elif tipo != "hola":
        raise ValueError(tipo)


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
            ejecutar(json.loads(cuerpo))
        except (ValueError, KeyError, TypeError, OverflowError, OSError):
            return self.responder(400)
        self.responder(200)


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
<meta name="theme-color" content="#14171c"><title>Mando PC</title>
<style>
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
[hidden]{display:none!important}
html,body{height:100%;margin:0;background:#14171c;color:#eef1f5;
 font:16px system-ui,sans-serif;overscroll-behavior:none}
body{user-select:none;-webkit-user-select:none}
main{min-height:100dvh;max-width:520px;margin:auto;display:flex;flex-direction:column;gap:10px;
 padding:calc(12px + env(safe-area-inset-top)) 14px calc(14px + env(safe-area-inset-bottom))}
#estado{min-height:20px;font-size:14px;color:#aab3c0;text-align:center}
#estado.mal{color:#ffb27a}
.fila{display:flex;gap:10px}
.modo button{min-height:44px;font-size:15px;color:#aab3c0}
.modo button[aria-pressed=true]{background:#eef1f5;color:#14171c}
#flechas{flex:1;min-height:190px;display:grid;grid-template-columns:1fr 1fr 1fr;grid-template-rows:repeat(3,1fr);gap:8px}
#flechas button{min-height:56px}
#flechas svg{width:28px;height:28px;display:block;margin:auto;fill:none;stroke:currentColor;stroke-width:3;stroke-linecap:round;stroke-linejoin:round;pointer-events:none}
#flechas .ok{background:#f2b84b;color:#1c1503;font-size:20px}
button{flex:1;min-height:58px;border:0;border-radius:14px;background:#262b34;color:inherit;
 font:600 16px system-ui,sans-serif;touch-action:manipulation}
button:active{background:#3a4250}
.webs{gap:8px}
.webs button{min-height:48px;font-size:14px;padding:0 4px}
.grande{min-height:72px;background:#f2b84b;color:#1c1503;font-size:21px}
.grande:active{background:#d79c2f}
#panel{flex:1;min-height:190px;border-radius:14px;background:#1c2027;border:1px solid #343b47;
 display:grid;place-items:center;text-align:center;color:#aab3c0;font-size:14px;touch-action:none;padding:12px}
input{flex:3;min-width:0;min-height:52px;border-radius:14px;border:1px solid #4a5361;background:#1c2027;
 color:inherit;padding:0 14px;font-size:17px;user-select:text;-webkit-user-select:text}
#entrada{justify-content:center}
#entrada input{flex:none;text-align:center;font-size:28px;letter-spacing:8px;min-height:66px}
#entrada button{flex:none}
h1{font-size:22px;margin:0;text-align:center}
</style></head><body>
<main id="entrada" hidden>
 <h1><label for="pin">PIN que sale en el PC</label></h1>
 <input id="pin" inputmode="numeric" maxlength="6" autocomplete="off">
 <button id="entrar" class="grande">Entrar</button>
 <div id="aviso" role="status" style="text-align:center"></div>
</main>
<main id="mando" hidden>
 <div id="estado" role="status">Conectado</div>
 <div class="fila webs">
  <button data-w="netflix">Netflix</button>
  <button data-w="youtube">YouTube</button>
  <button data-w="prime">Prime Video</button>
  <button data-w="disney">Disney+</button>
 </div>
 <button class="grande" data-k="pausa">Pausa / Seguir</button>
 <div class="fila">
  <button data-k="bajar" data-rep>Vol −</button>
  <button data-k="silencio">Silencio</button>
  <button data-k="subir" data-rep>Vol +</button>
 </div>
 <div class="fila">
  <button data-k="izquierda" data-rep>Atrás</button>
  <button data-k="pantalla">Pantalla (F)</button>
  <button data-k="derecha" data-rep>Adelante</button>
 </div>
 <div class="fila modo">
  <button id="modoRaton" aria-pressed="true">Ratón</button>
  <button id="modoFlechas" aria-pressed="false">Flechas</button>
 </div>
 <div id="flechas" hidden>
  <button data-k="volver">Volver</button>
  <button data-d="arriba" data-rep aria-label="Subir"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 15l7-7 7 7"/></svg></button>
  <button data-k="escape">Salir</button>
  <button data-d="izquierda" data-rep aria-label="Izquierda"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 5l-7 7 7 7"/></svg></button>
  <button class="ok" data-b="izquierdo">OK</button>
  <button data-d="derecha" data-rep aria-label="Derecha"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 5l7 7-7 7"/></svg></button>
  <span></span>
  <button data-d="abajo" data-rep aria-label="Bajar"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 9l7 7 7-7"/></svg></button>
  <span></span>
 </div>
 <div id="panel">Desliza para mover el ratón. Toca para hacer clic. Con dos dedos, desplazas.</div>
 <div class="fila" id="clics">
  <button data-b="izquierdo">Clic</button>
  <button data-b="derecho">Clic derecho</button>
 </div>
 <div class="fila">
  <button data-k="espacio">Espacio</button>
  <button data-k="escape">Esc</button>
  <button data-k="borrar" data-rep>Borrar</button>
  <button data-k="intro">Intro</button>
 </div>
 <div class="fila">
  <input id="texto" aria-label="Texto para escribir en el PC" placeholder="Escribir en el PC" autocomplete="off">
  <button id="mandar" style="min-height:52px">Enviar</button>
 </div>
</main>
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
    return r.status;
  } catch (e) { return 0; } finally { clearTimeout(t); }
}
function mostrar(s) {
  if (s === 401 || s === 429) {
    ver(false);
    $('aviso').textContent = s === 429 ? 'Demasiados intentos. Espera un poco.' : 'Ese PIN no es correcto.';
    return;
  }
  $('estado').textContent = s === 200 ? 'Conectado' : s ? 'El PC no ha aceptado la orden'
    : 'Sin conexión: mira que el PC esté encendido y en la misma wifi';
  $('estado').className = s === 200 ? '' : 'mal';
}
// Una orden cada vez, para que lleguen en orden
let cola = [], ocupado = false, mx = 0, my = 0, rueda = 0;
async function vaciar() {
  if (ocupado) return;
  ocupado = true;
  for (;;) {
    let o, x = Math.trunc(mx), y = Math.trunc(my), w = Math.trunc(rueda);
    if (x || y) { o = {t: 'mover', x, y}; mx -= x; my -= y; }
    else if (cola.length) o = cola.shift();
    else if (w) { o = {t: 'rueda', y: w}; rueda -= w; }
    else break;
    const s = await pedir(o);
    mostrar(s);
    if (s !== 200) { cola = []; mx = my = rueda = 0; }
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

function modo(flechas) {
  $('flechas').hidden = !flechas; $('panel').hidden = $('clics').hidden = flechas;
  $('modoFlechas').setAttribute('aria-pressed', flechas); $('modoRaton').setAttribute('aria-pressed', !flechas);
  try { localStorage.setItem('modo', flechas ? 'flechas' : 'raton'); } catch (e) {}
}
$('modoRaton').onclick = () => modo(false);
$('modoFlechas').onclick = () => modo(true);
try { modo(localStorage.getItem('modo') === 'flechas'); } catch (e) {}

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
$('texto').onkeydown = e => { if (e.key === 'Enter') escribir(); };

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

# ---------- Icono junto al reloj ----------

class Bandeja(threading.Thread):
    """Icono de la bandeja de Windows: clic para abrir, clic derecho para el menu."""

    def __init__(self, al_abrir, al_apagar):
        super().__init__(daemon=True)
        self.al_abrir, self.al_apagar = al_abrir, al_apagar
        self.ventana = None
        self.lista = threading.Event()
        self.visible = False

    def run(self):
        try:
            self._bucle()
        except (OSError, AttributeError, ValueError, ctypes.ArgumentError):
            pass  # sin icono, el mando funciona igual
        finally:
            self.lista.set()

    def cerrar(self):
        if self.ventana:
            self.user32.PostMessageW(self.ventana, 0x0010, 0, 0)  # WM_CLOSE
            self.join(3)

    def _bucle(self):
        from ctypes import wintypes as w
        P = ctypes.c_void_p
        LRESULT = ctypes.c_ssize_t
        PROC = ctypes.WINFUNCTYPE(LRESULT, P, w.UINT, w.WPARAM, w.LPARAM)

        class CLASE(ctypes.Structure):
            _fields_ = [("style", w.UINT), ("proc", PROC), ("a", ctypes.c_int),
                        ("b", ctypes.c_int), ("instancia", P), ("icono", P), ("cursor", P),
                        ("fondo", P), ("menu", w.LPCWSTR), ("nombre", w.LPCWSTR)]

        class AVISO(ctypes.Structure):
            _fields_ = [("tam", w.DWORD), ("ventana", P), ("id", w.UINT), ("flags", w.UINT),
                        ("mensaje", w.UINT), ("icono", P), ("texto", w.WCHAR * 128),
                        ("estado", w.DWORD), ("mascara", w.DWORD), ("info", w.WCHAR * 256),
                        ("version", w.UINT), ("titulo", w.WCHAR * 64), ("infoflags", w.DWORD),
                        ("guid", ctypes.c_byte * 16), ("globo", P)]

        # Copias propias de las DLL, para no cambiar los tipos en el resto del programa
        u = self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        shell = ctypes.WinDLL("shell32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)

        def tipos(funcion, resultado, *argumentos):
            funcion.restype, funcion.argtypes = resultado, argumentos
        I = ctypes.c_int
        tipos(kernel.GetModuleHandleW, P, w.LPCWSTR)
        tipos(u.DefWindowProcW, LRESULT, P, w.UINT, w.WPARAM, w.LPARAM)
        tipos(u.RegisterClassW, w.ATOM, P)
        tipos(u.CreateWindowExW, P, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, I, I, I, I, P, P, P, P)
        tipos(u.PostMessageW, w.BOOL, P, w.UINT, w.WPARAM, w.LPARAM)
        tipos(u.GetMessageW, I, P, P, w.UINT, w.UINT)
        tipos(u.DispatchMessageW, LRESULT, P)
        tipos(u.DestroyWindow, w.BOOL, P)
        tipos(u.CreateIconFromResourceEx, P, w.LPCSTR, w.DWORD, w.BOOL, w.DWORD, I, I, w.UINT)
        tipos(u.CreatePopupMenu, P)
        tipos(u.AppendMenuW, w.BOOL, P, w.UINT, ctypes.c_size_t, w.LPCWSTR)
        tipos(u.TrackPopupMenu, I, P, w.UINT, I, I, I, P, P)
        tipos(u.DestroyMenu, w.BOOL, P)
        tipos(u.SetForegroundWindow, w.BOOL, P)
        tipos(u.GetCursorPos, w.BOOL, P)
        tipos(u.RegisterWindowMessageW, w.UINT, w.LPCWSTR)
        tipos(shell.Shell_NotifyIconW, w.BOOL, w.DWORD, P)

        PROPIO = 0x8001
        renacida = u.RegisterWindowMessageW("TaskbarCreated")  # el Explorador se ha reiniciado
        aviso = AVISO()

        def poner():
            for _ in range(30):  # al encender el PC, la barra puede tardar en estar lista
                if shell.Shell_NotifyIconW(0, ctypes.byref(aviso)):
                    self.visible = True
                    return
                time.sleep(1)

        def menu(ventana):
            m = u.CreatePopupMenu()
            u.AppendMenuW(m, 0, 1, "Abrir Mando PC")
            u.AppendMenuW(m, 0, 2, "Apagar el mando")
            punto = w.POINT()
            u.GetCursorPos(ctypes.byref(punto))
            u.SetForegroundWindow(ventana)  # para que el menu se cierre al pulsar fuera
            elegido = u.TrackPopupMenu(m, 0x0100 | 0x0020, punto.x, punto.y, 0, ventana, None)
            u.PostMessageW(ventana, 0, 0, 0)
            u.DestroyMenu(m)
            if elegido == 1:
                self.al_abrir()
            elif elegido == 2:
                self.al_apagar()

        def proceso(ventana, mensaje, wp, lp):
            if mensaje == PROPIO:
                if lp == 0x0202:  # clic izquierdo
                    self.al_abrir()
                elif lp == 0x0205:  # clic derecho
                    menu(ventana)
                return 0
            if mensaje == renacida:
                poner()
                return 0
            if mensaje == 0x0010:  # WM_CLOSE
                shell.Shell_NotifyIconW(2, ctypes.byref(aviso))
                u.DestroyWindow(ventana)
                return 0
            if mensaje == 0x0002:  # WM_DESTROY
                u.PostQuitMessage(0)
                return 0
            return u.DefWindowProcW(ventana, mensaje, wp, lp)

        self.proceso = PROC(proceso)  # hay que guardarlo mientras viva la ventana
        instancia = kernel.GetModuleHandleW(None)
        clase = CLASE(proc=self.proceso, instancia=instancia, nombre="MandoPCBandeja")
        if not u.RegisterClassW(ctypes.byref(clase)):
            raise ctypes.WinError(ctypes.get_last_error())
        ventana = u.CreateWindowExW(0, "MandoPCBandeja", "MandoPCBandeja", 0, 0, 0, 0, 0,
                                    None, None, instancia, None)
        if not ventana:
            raise ctypes.WinError(ctypes.get_last_error())
        png = base64.b64decode(ICONO_32)
        aviso.tam = ctypes.sizeof(AVISO)
        aviso.ventana, aviso.id = ventana, 1
        aviso.flags, aviso.mensaje = 1 | 2 | 4, PROPIO
        aviso.icono = u.CreateIconFromResourceEx(png, len(png), True, 0x00030000, 32, 32, 0)
        aviso.texto = "Mando PC"
        self.ventana = ventana
        poner()
        self.lista.set()
        mensaje = w.MSG()
        while u.GetMessageW(ctypes.byref(mensaje), None, 0, 0) > 0:
            u.DispatchMessageW(ctypes.byref(mensaje))


# ---------- Ventana del PC ----------


def ruta_arranque():
    return (Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs/Startup"
            / "MandoPC.bat")


def cambiar_arranque(activar):
    ruta = ruta_arranque()
    if activar:
        exe = Path(sys.executable).with_name("pythonw.exe")
        # En un .bat, % se escribe doble
        orden = f'start "" "{exe}" "{Path(__file__).resolve()}" --oculto'.replace("%", "%%")
        ruta.write_bytes(f"@echo off\r\nchcp 65001 >nul\r\n{orden}\r\n".encode("utf-8"))
    else:
        ruta.unlink(missing_ok=True)


def main():
    import tkinter as tk
    from tkinter import messagebox

    if ES_WINDOWS:
        try:  # sin esto, la barra de tareas muestra el icono de Python
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                ctypes.c_wchar_p("JesusCreaciones.MandoPC"))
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
             "Para volver a verla, pulsa el icono del mando junto al reloj\n"
             "(en la flechita ^) o abre otra vez mando.pyw.",
             font=("Segoe UI", 9)).pack(pady=(8, 8))
    tk.Button(marco, text="Apagar el mando", command=ventana.destroy, font=("Segoe UI", 10)).pack()
    ventana.protocol("WM_DELETE_WINDOW", ventana.withdraw)
    if "--minimizado" in sys.argv:
        ventana.iconify()
    elif "--oculto" not in sys.argv:
        ventana.deiconify()
    apagar = threading.Event()
    bandeja = None
    if ES_WINDOWS:
        bandeja = Bandeja(servidor.mostrar.set, apagar.set)
        bandeja.start()
    listo = threading.Event()
    threading.Thread(target=vigilar, args=(listo,), daemon=True).start()
    estado = []

    def mirar_actualizacion():
        if listo.is_set():
            estado.extend({"iconic": ["--minimizado"], "withdrawn": ["--oculto"]}
                          .get(ventana.state(), []))
            ventana.destroy()
            return
        if apagar.is_set():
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
    if bandeja:
        bandeja.cerrar()
    servidor.shutdown()
    servidor.server_close()
    if listo.is_set():
        subprocess.Popen([sys.executable, str(Path(__file__).resolve())] + estado)


if __name__ == "__main__":
    comprobar() if "--comprobar" in sys.argv else main()
