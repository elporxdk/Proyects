#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
medibot_http: conexion mas ligera entre el navegador y las webs de MEDIBOT.
============================================================================
Lo usan las dos interfaces (Vision en :5000 y Pastillero en :5001). Hace dos
cosas, las dos sin dependencias nuevas (solo gzip de la libreria estandar):

1) COMPRIME (gzip) lo que es texto: el HTML, el JSON de la API, CSS/JS.
   La pagina de Vision son ~110 KB de HTML con el JavaScript dentro; en gzip
   son ~28 KB. /api/all se pide CADA SEGUNDO mientras la pagina esta abierta
   y es JSON muy repetitivo (claves largas, mismas cadenas): baja a una
   fraccion. En una WiFi floja o con datos moviles por el tunel, es la
   diferencia entre una interfaz que responde y una que se arrastra.

   NO se tocan las respuestas en continuo (el video MJPEG, el audio WAV): el
   JPEG ya va comprimido y meterle gzip solo gastaria CPU de la Pi y anadiria
   retraso. Tampoco los ficheros (send_from_directory: videos grabados).

2) LA PAGINA SE REVALIDA EN VEZ DE DESCARGARSE ENTERA CADA VEZ.
   Antes la pagina iba con "no-store": el navegador no podia guardarla, asi
   que cada recarga bajaba los 110 KB otra vez. Se puso asi para arreglar un
   fallo real (el movil ejecutaba un HTML viejo guardado en cache). Ahora va
   con "no-cache" + ETag = huella de la pagina:
     * "no-cache" OBLIGA al navegador a preguntar al servidor ANTES de usar
       su copia. Nunca enseña una version vieja sin preguntar, asi que el
       fallo antiguo no puede volver.
     * Si la pagina no ha cambiado, el servidor contesta 304 sin cuerpo
       (unos 200 bytes en vez de 110 KB).
     * En cuanto cambia una letra del HTML cambia la huella, el ETag ya no
       coincide y el navegador recibe la version nueva.
   La API sigue con "no-store": es estado en vivo y nunca debe salir de una
   copia guardada.

USO:
    import medibot_http
    medibot_http.instalar(app, paginas={"/": huella}, cabecera_build=("X-Medibot-Build", BUILD))
"""

import gzip

#  Por debajo de esto gzip no merece la pena: las cabeceras y el coste de
#  CPU pesan mas que lo que se ahorra.
MINIMO_COMPRIMIR = 1024

#  Nivel 5: casi todo el ahorro del 9 con una fraccion del tiempo. Medido con
#  la pagina de Vision: nivel 5 -> 27,9 KB; nivel 9 -> 27,6 KB.
NIVEL_GZIP = 5

TIPOS_TEXTO = (
    "text/html", "text/plain", "text/css", "text/javascript",
    "application/json", "application/javascript", "image/svg+xml",
)

CACHE_API = "no-store, no-cache, must-revalidate"
CACHE_PAGINA = "no-cache"   # se puede guardar, pero SIEMPRE se pregunta antes


def acepta_gzip(cabecera_accept_encoding):
    """True si el navegador admite gzip (y no lo ha prohibido con q=0)."""
    for trozo in (cabecera_accept_encoding or "").lower().split(","):
        partes = [p.strip() for p in trozo.split(";")]
        if partes[0] not in ("gzip", "*"):
            continue
        q = 1.0
        for p in partes[1:]:
            if p.startswith("q="):
                try:
                    q = float(p[2:])
                except ValueError:
                    q = 0.0
        if q > 0:
            return True
    return False


def comprimible(respuesta):
    """True si tiene sentido comprimir esta respuesta."""
    if respuesta.status_code != 200:
        return False
    if respuesta.direct_passthrough or respuesta.is_streamed:
        return False                  # MJPEG, audio, ficheros: se dejan tal cual
    if respuesta.headers.get("Content-Encoding"):
        return False
    tipo = (respuesta.mimetype or "").lower()
    if not tipo.startswith(TIPOS_TEXTO):
        return False
    return (respuesta.content_length or 0) >= MINIMO_COMPRIMIR


def comprimir(datos, nivel=NIVEL_GZIP):
    #  mtime=0: la misma entrada da SIEMPRE los mismos bytes (sirve para
    #  cachear la pagina comprimida y para las pruebas).
    return gzip.compress(datos, compresslevel=nivel, mtime=0)


def etag_coincide(cabecera_if_none_match, etag):
    """True si el navegador ya tiene esta version (If-None-Match)."""
    if not cabecera_if_none_match:
        return False
    if cabecera_if_none_match.strip() == "*":
        return True
    limpio = etag.strip('"')
    for candidata in cabecera_if_none_match.split(","):
        c = candidata.strip()
        if c.startswith("W/"):
            c = c[2:]
        if c.strip('"') == limpio:
            return True
    return False


def _anadir_vary(respuesta, valor):
    actual = respuesta.headers.get("Vary", "")
    valores = [v.strip() for v in actual.split(",") if v.strip()]
    if valor.lower() not in [v.lower() for v in valores]:
        valores.append(valor)
    respuesta.headers["Vary"] = ", ".join(valores)


def instalar(app, paginas=None, cabecera_build=None):
    """Engancha a la app de Flask la compresion, la cache y la revalidacion.

    paginas: {ruta: huella}. Esas rutas (GET) se revalidan con ETag en vez de
             descargarse enteras. La huella tiene que cambiar cuando cambia
             la pagina (p.ej. sha256 del HTML final).
    cabecera_build: (nombre, valor) que se anade a TODAS las respuestas, para
             saber desde fuera que version sirve el robot.

    Sustituye al antiguo _sin_cache de cada interfaz (mismas cabeceras para
    la API, mas la revalidacion para la pagina)."""
    from flask import request

    paginas = dict(paginas or {})
    #  Pagina comprimida cacheada: la pagina no cambia mientras corre el
    #  programa, no hay por que recomprimir 110 KB en cada visita.
    cache_gzip = {}

    @app.after_request
    def _conexion_ligera(respuesta):
        if cabecera_build:
            respuesta.headers[cabecera_build[0]] = cabecera_build[1]

        huella = paginas.get(request.path) if request.method in ("GET", "HEAD") else None
        es_pagina = huella is not None and respuesta.status_code in (200, 304)

        if es_pagina:
            respuesta.headers["Cache-Control"] = CACHE_PAGINA
            respuesta.headers.pop("Pragma", None)
            respuesta.headers.pop("Expires", None)
        else:
            respuesta.headers["Cache-Control"] = CACHE_API
            respuesta.headers["Pragma"] = "no-cache"      # proxies y HTTP/1.0
            respuesta.headers["Expires"] = "0"

        gz = acepta_gzip(request.headers.get("Accept-Encoding"))

        if es_pagina:
            #  El ETag distingue la version comprimida de la normal: son
            #  bytes distintos y una cache intermedia no debe mezclarlas.
            etag = f'"{huella}-gz"' if gz else f'"{huella}"'
            respuesta.headers["ETag"] = etag
            _anadir_vary(respuesta, "Accept-Encoding")
            if etag_coincide(request.headers.get("If-None-Match"), etag):
                respuesta.status_code = 304
                respuesta.set_data(b"")
                respuesta.headers.pop("Content-Length", None)
                respuesta.headers.pop("Content-Type", None)
                return respuesta

        if not (gz and comprimible(respuesta)):
            return respuesta

        if es_pagina:
            clave = (request.path, huella)
            datos = cache_gzip.get(clave)
            if datos is None:
                datos = cache_gzip[clave] = comprimir(respuesta.get_data())
        else:
            datos = comprimir(respuesta.get_data())

        respuesta.set_data(datos)
        respuesta.headers["Content-Encoding"] = "gzip"
        respuesta.headers["Content-Length"] = str(len(datos))
        _anadir_vary(respuesta, "Accept-Encoding")
        return respuesta

    return _conexion_ligera
