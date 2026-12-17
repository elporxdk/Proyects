#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
medibot_actualizador: buscar e instalar versiones nuevas DESDE LA INTERFAZ.
==========================================================================
La ventana "Actualizaciones" de Vision_MEDIBOT.py usa este modulo. No hace la
instalacion por su cuenta: llama al MISMO actualizar.sh que se usa desde la
terminal (medibot-actualizar), asi que se conservan todas sus protecciones:
respaldo de los cambios hechos a mano en la Pi, comprobacion de sintaxis y
vuelta atras si la version nueva viene rota, repaso de instalar.sh, etc.

Lo unico que hace por su cuenta es MIRAR (git fetch + git log) para ensenar
que hay de nuevo antes de instalar. No necesita Tk, por eso se puede probar
sin pantalla (pruebas/test_medibot_actualizador.py).

Todo lo que hace tarda (red), asi que la interfaz lo llama desde un hilo y
recibe el resultado con root.after (ver Vision_MEDIBOT.py).
"""

import os
import re
import subprocess
import sys

#  La rama del codigo de la Pi (la de por defecto en GitHub es 'web').
RAMA = "main"

BASE = os.path.dirname(os.path.abspath(__file__))

#  Colores de la terminal que escribe actualizar.sh (\033[1;34m...): en la
#  ventana de Tk saldrian como basura, se quitan.
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def limpiar_ansi(texto):
    return _ANSI.sub("", texto)


def carpeta_repo(base=BASE):
    """Carpeta raiz de la copia de MEDIBOT (la que tiene .git y actualizar.sh).
    MEDIBOT_DIR manda, como en actualizar.sh."""
    elegida = os.environ.get("MEDIBOT_DIR", "").strip()
    if elegida:
        return os.path.abspath(elegida)
    return os.path.dirname(os.path.abspath(base))


def _git(repo, *args, timeout=30):
    entorno = dict(os.environ, GIT_TERMINAL_PROMPT="0", LC_ALL="C")
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True,
                       text=True, timeout=timeout, env=entorno)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip() or f"git {args[0]} fallo")
    #  Solo rstrip: 'git status --porcelain' empieza con espacio (" M fichero")
    #  y quitarlo descolocaria los nombres.
    return r.stdout.rstrip()


class Estado:
    """Lo que la ventana necesita ensenar."""

    def __init__(self):
        self.ok = False             # se pudo mirar (aunque sin internet)
        self.error = ""             # por que no se pudo mirar
        self.aviso = ""             # se pudo mirar a medias (p.ej. sin internet)
        self.rama = ""
        self.instalada = ""         # "abc1234 (12/11/2026 18:30) mensaje"
        self.nueva = ""             # igual, la de GitHub (vacio si no hay)
        self.cambios = []           # mensajes de los commits nuevos
        self.cambios_a_mano = []    # ficheros tocados en la Pi

    @property
    def hay_nueva(self):
        return bool(self.cambios)

    def resumen(self):
        if not self.ok:
            return f"No se pudo comprobar: {self.error}"
        if self.hay_nueva:
            n = len(self.cambios)
            return f"Hay una version nueva ({n} cambio{'s' if n != 1 else ''})."
        if self.aviso:
            return self.aviso
        return "MEDIBOT esta al dia."


def _describir(repo, ref):
    return _git(repo, "log", "-1", "--format=%h (%cd) %s",
                "--date=format:%d/%m/%Y %H:%M", ref)


def comprobar(repo=None, descargar=True, max_cambios=50):
    """Mira si hay version nueva en GitHub. Nunca lanza: devuelve un Estado.

    Con descargar=True hace 'git fetch' de la rama main (solo descarga; no
    cambia ni un fichero de la Pi). Lo que se instala lo decide despues
    actualizar.sh."""
    repo = repo or carpeta_repo()
    e = Estado()
    try:
        if not os.path.isdir(os.path.join(repo, ".git")):
            e.error = f"{repo} no es una copia de git (instala MEDIBOT con instalar.sh)"
            return e
        e.rama = _git(repo, "branch", "--show-current")
        e.instalada = _describir(repo, "HEAD")
        e.cambios_a_mano = [l[3:] for l in _git(
            repo, "status", "--porcelain", "--untracked-files=no").splitlines() if l]
        if e.rama != RAMA:
            e.error = (f"esta copia esta en la rama '{e.rama or '(ninguna)'}' y el "
                       f"actualizador solo sigue '{RAMA}'")
            return e

        if descargar:
            try:
                _git(repo, "fetch", "--quiet", "origin",
                     f"+refs/heads/{RAMA}:refs/remotes/origin/{RAMA}", timeout=120)
            except (RuntimeError, subprocess.TimeoutExpired):
                e.aviso = "Sin conexion con GitHub (¿hay internet?): se muestra lo ultimo descargado."

        remota = f"refs/remotes/origin/{RAMA}"
        try:
            _git(repo, "rev-parse", "--verify", "-q", remota + "^{commit}")
        except RuntimeError:
            e.ok = not e.aviso
            if e.aviso:
                e.error = "no hay nada descargado de GitHub todavia y no hay conexion"
            return e

        log = _git(repo, "log", f"-n{max_cambios}", "--format=%s", "--no-decorate",
                   f"HEAD..{remota}")
        e.cambios = [l for l in log.splitlines() if l]
        if e.cambios:
            e.nueva = _describir(repo, remota)
        e.ok = True
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as ex:
        e.error = str(ex) or type(ex).__name__
    return e


def comando_instalar(repo=None):
    """La orden que instala: el actualizar.sh de esta copia, en modo
    --sin-terminal (no pide contraseñas; lo que necesite sudo se deja
    anotado para hacerlo a mano, como en la actualizacion automatica)."""
    repo = repo or carpeta_repo()
    return ["bash", os.path.join(repo, "actualizar.sh"), "--sin-terminal"]


def instalar(repo=None, al_escribir=print):
    """Ejecuta actualizar.sh y va pasando cada linea que escribe a
    al_escribir (ya sin colores). Devuelve el codigo de salida (0 = bien).
    Bloquea hasta que termina: llamar desde un hilo."""
    repo = repo or carpeta_repo()
    script = os.path.join(repo, "actualizar.sh")
    if not os.path.isfile(script):
        al_escribir(f"No encuentro {script}.")
        return 127
    entorno = dict(os.environ, MEDIBOT_DIR=repo, GIT_TERMINAL_PROMPT="0")
    entorno.pop("MEDIBOT_PAUSA", None)
    try:
        proc = subprocess.Popen(comando_instalar(repo), cwd=repo, env=entorno,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, bufsize=1,
                                errors="replace")
    except OSError as ex:
        al_escribir(f"No se pudo ejecutar el actualizador: {ex}")
        return 127
    for linea in proc.stdout:
        linea = limpiar_ansi(linea.rstrip("\n"))
        al_escribir(linea)
    return proc.wait()


# ----------------------------------------------------------- reiniciar
#  Para usar la version nueva hay que cerrar y volver a abrir MEDIBOT. El
#  boton "Reiniciar MEDIBOT" marca esta variable y cierra con normalidad;
#  quien lanzo MEDIBOT (main.py, o Vision suelto) ve la marca al terminar y
#  se vuelve a ejecutar con el codigo nuevo (ver reiniciar_si_se_pidio).
VAR_REINICIO = "MEDIBOT_REINICIAR"
VAR_LANZADOR = "MEDIBOT_LANZADOR"


def pedir_reinicio():
    os.environ[VAR_REINICIO] = "1"


def reinicio_pedido():
    return os.environ.get(VAR_REINICIO) == "1"


def reiniciar_si_se_pidio(script, argv=None):
    """Si se pidio reiniciar, sustituye este proceso por uno nuevo del mismo
    script (os.execv: mismo PID, misma terminal). Si no, no hace nada."""
    if not reinicio_pedido():
        return False
    os.environ.pop(VAR_REINICIO, None)
    argv = list(sys.argv[1:] if argv is None else argv)
    print("\nReiniciando MEDIBOT con la version nueva...\n", flush=True)
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(sys.executable, [sys.executable, os.path.abspath(script), *argv])
    return True     # (no se llega: execv no vuelve)
