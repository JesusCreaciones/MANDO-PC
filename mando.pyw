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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VERSION = 3  # sube este numero en cada cambio: solo se instala una version mayor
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


def ejecutar(orden):
    tipo = orden["t"]
    if tipo == "tecla":
        vk, extendida = TECLAS[orden["k"]]
        ext = 1 if extendida else 0
        enviar([evento_tecla(vk, 0, ext), evento_tecla(vk, 0, ext | 2)])
    elif tipo == "mover":
        enviar([evento_raton(limitar(orden["x"], 3000), limitar(orden["y"], 3000), 0, 0x0001)])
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
        if self.path != "/orden":
            return self.responder(404)
        estado = comprobar_pin(self.client_address[0],
                               self.headers.get("X-Pin", ""), self.server.pin)
        if estado != 200:
            return self.responder(estado)
        try:
            ejecutar(json.loads(cuerpo))
        except (ValueError, KeyError, TypeError, OverflowError):
            return self.responder(400)
        self.responder(200)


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
    "t5NWrLkVxgAAAABJRU5ErkJggg=="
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
button{flex:1;min-height:58px;border:0;border-radius:14px;background:#262b34;color:inherit;
 font:600 16px system-ui,sans-serif;touch-action:manipulation}
button:active{background:#3a4250}
.grande{min-height:84px;background:#f2b84b;color:#1c1503;font-size:21px}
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
 <div id="panel">Desliza para mover el ratón. Toca para hacer clic. Con dos dedos, desplazas.</div>
 <div class="fila">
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

document.querySelectorAll('[data-k]').forEach(b => {
  const o = {t: 'tecla', k: b.dataset.k};
  if (!('rep' in b.dataset)) { b.onclick = () => mandar(o); return; }
  let espera, rep, tactil = false;
  const parar = () => { clearTimeout(espera); clearInterval(rep); };
  b.onpointerdown = () => { parar(); tactil = true; mandar(o);
    espera = setTimeout(() => rep = setInterval(() => mandar(o), 120), 400); };
  b.onpointerup = b.onpointercancel = b.onpointerleave = parar;
  b.onclick = () => { if (!tactil) mandar(o); tactil = false; };
  b.oncontextmenu = e => e.preventDefault();
});
document.querySelectorAll('[data-b]').forEach(b => b.onclick = () => mandar({t: 'clic', b: b.dataset.b}));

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

# ---------- Ventana del PC ----------


def ruta_arranque():
    return (Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs/Startup"
            / "MandoPC.bat")


def cambiar_arranque(activar):
    ruta = ruta_arranque()
    if activar:
        exe = Path(sys.executable).with_name("pythonw.exe")
        # En un .bat, % se escribe doble
        orden = f'start "" "{exe}" "{Path(__file__).resolve()}" --minimizado'.replace("%", "%%")
        ruta.write_bytes(f"@echo off\r\nchcp 65001 >nul\r\n{orden}\r\n".encode("utf-8"))
    else:
        ruta.unlink(missing_ok=True)


def main():
    import tkinter as tk
    from tkinter import messagebox

    ventana = tk.Tk()
    ventana.title("Mando PC")
    ventana.resizable(False, False)
    try:
        servidor = Servidor(("0.0.0.0", PUERTO), Peticion)
    except OSError:
        ventana.withdraw()
        messagebox.showerror("Mando PC", "Mando PC ya está abierto, u otro programa usa el puerto "
                             f"{PUERTO}.")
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

        def al_cambiar():
            try:
                cambiar_arranque(activo.get())
            except OSError as error:
                activo.set(not activo.get())
                messagebox.showerror("Mando PC", str(error))
        tk.Checkbutton(marco, text="Abrir al encender el PC", variable=activo,
                       command=al_cambiar, font=("Segoe UI", 10)).pack()
    tk.Label(marco, text="Puedes minimizar esta ventana. Si la cierras, el mando se apaga.",
             font=("Segoe UI", 9)).pack(pady=(8, 0))
    if "--minimizado" in sys.argv:
        ventana.iconify()
    listo = threading.Event()
    threading.Thread(target=vigilar, args=(listo,), daemon=True).start()
    minimizada = False

    def mirar_actualizacion():
        nonlocal minimizada
        if listo.is_set():
            minimizada = ventana.state() == "iconic"
            ventana.destroy()
        else:
            ventana.after(1000, mirar_actualizacion)
    mirar_actualizacion()
    ventana.mainloop()
    servidor.shutdown()
    servidor.server_close()
    if listo.is_set():
        subprocess.Popen([sys.executable, str(Path(__file__).resolve())]
                         + (["--minimizado"] if minimizada else []))


if __name__ == "__main__":
    comprobar() if "--comprobar" in sys.argv else main()
