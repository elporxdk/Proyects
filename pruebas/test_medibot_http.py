#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Pruebas de la conexion ligera (medibot_http): gzip, cache y revalidacion.
=========================================================================
Se monta una app de Flask minima con las mismas formas de respuesta que las
webs de MEDIBOT (pagina grande, JSON de la API, un stream continuo) y se
comprueba lo que de verdad viaja por la red.

    python3 pruebas/test_medibot_http.py
"""

import gzip
import json
import os
import sys
import unittest

_RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(_RAIZ, "medibot")]

import medibot_http as http   # noqa: E402

try:
    from flask import Flask, Response, jsonify
except ImportError:            # en un PC sin Flask se salta
    Flask = None

PAGINA = "<!DOCTYPE html><html><body>" + ("<p>MEDIBOT</p>" * 2000) + "</body></html>"
HUELLA = "abc123"


def _app():
    app = Flask(__name__)

    @app.route("/")
    def inicio():
        return PAGINA

    @app.route("/api/all")
    def api():
        return jsonify({"fps1": 12.0, "relleno": ["camara"] * 400})

    @app.route("/api/poco")
    def poco():
        return jsonify({"ok": True})

    @app.route("/video/0")
    def video():
        def gen():
            for _ in range(3):
                yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + b"\xff" * 2000 + b"\r\n"
        return Response(gen(), mimetype="multipart/x-mixed-replace; boundary=frame")

    http.instalar(app, paginas={"/": HUELLA}, cabecera_build=("X-Medibot-Build", "b1"))
    return app


class PruebasFunciones(unittest.TestCase):
    def test_acepta_gzip(self):
        self.assertTrue(http.acepta_gzip("gzip, deflate, br"))
        self.assertTrue(http.acepta_gzip("br;q=1.0, gzip;q=0.8"))
        self.assertTrue(http.acepta_gzip("*"))
        self.assertFalse(http.acepta_gzip("gzip;q=0"))
        self.assertFalse(http.acepta_gzip("identity"))
        self.assertFalse(http.acepta_gzip(None))

    def test_etag_coincide(self):
        self.assertTrue(http.etag_coincide('"abc-gz"', '"abc-gz"'))
        self.assertTrue(http.etag_coincide('W/"abc-gz"', '"abc-gz"'))
        self.assertTrue(http.etag_coincide('"x", "abc"', '"abc"'))
        self.assertTrue(http.etag_coincide("*", '"abc"'))
        self.assertFalse(http.etag_coincide('"abc"', '"abc-gz"'))
        self.assertFalse(http.etag_coincide(None, '"abc"'))

    def test_comprimir_es_determinista(self):
        self.assertEqual(http.comprimir(b"hola" * 500), http.comprimir(b"hola" * 500))


@unittest.skipIf(Flask is None, "Flask no instalado")
class PruebasApp(unittest.TestCase):
    def setUp(self):
        self.c = _app().test_client()

    def test_pagina_comprimida_y_revalidable(self):
        r = self.c.get("/", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["Content-Encoding"], "gzip")
        self.assertEqual(gzip.decompress(r.data).decode(), PAGINA)
        self.assertLess(len(r.data), len(PAGINA) // 5)
        self.assertEqual(r.headers["Cache-Control"], "no-cache")
        self.assertEqual(r.headers["ETag"], f'"{HUELLA}-gz"')
        self.assertIn("Accept-Encoding", r.headers["Vary"])
        self.assertEqual(r.headers["X-Medibot-Build"], "b1")

    def test_recarga_sin_cambios_es_304_vacio(self):
        r = self.c.get("/", headers={"Accept-Encoding": "gzip"})
        r2 = self.c.get("/", headers={"Accept-Encoding": "gzip",
                                      "If-None-Match": r.headers["ETag"]})
        self.assertEqual(r2.status_code, 304)
        self.assertEqual(r2.data, b"")
        self.assertEqual(r2.headers["ETag"], r.headers["ETag"])

    def test_huella_vieja_recibe_la_pagina_nueva(self):
        """El fallo antiguo (HTML viejo guardado) no puede volver."""
        r = self.c.get("/", headers={"Accept-Encoding": "gzip",
                                     "If-None-Match": '"otra-gz"'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(gzip.decompress(r.data).decode(), PAGINA)

    def test_sin_gzip_va_en_claro_con_su_propio_etag(self):
        r = self.c.get("/")
        self.assertNotIn("Content-Encoding", r.headers)
        self.assertEqual(r.data.decode(), PAGINA)
        self.assertEqual(r.headers["ETag"], f'"{HUELLA}"')

    def test_api_comprimida_y_sin_cache(self):
        r = self.c.get("/api/all", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(r.headers["Content-Encoding"], "gzip")
        self.assertEqual(json.loads(gzip.decompress(r.data))["fps1"], 12.0)
        self.assertIn("no-store", r.headers["Cache-Control"])
        self.assertNotIn("ETag", r.headers)

    def test_api_pequena_no_se_comprime(self):
        r = self.c.get("/api/poco", headers={"Accept-Encoding": "gzip"})
        self.assertNotIn("Content-Encoding", r.headers)
        self.assertIn("no-store", r.headers["Cache-Control"])

    def test_el_video_no_se_toca(self):
        r = self.c.get("/video/0", headers={"Accept-Encoding": "gzip"})
        self.assertNotIn("Content-Encoding", r.headers)
        self.assertTrue(r.data.startswith(b"--frame"))
        self.assertIn("no-store", r.headers["Cache-Control"])


class PruebasInterfaces(unittest.TestCase):
    """Las dos webs usan el modulo (lectura del codigo: importarlas arranca
    camaras, Tk y el hub serie)."""

    def _fuente(self, nombre):
        with open(os.path.join(_RAIZ, "medibot", nombre), encoding="utf-8") as f:
            return f.read()

    def test_vision_y_pastillero_lo_instalan(self):
        for nombre in ("Vision_MEDIBOT.py", "Pastillero.py"):
            src = self._fuente(nombre)
            self.assertIn("medibot_http.instalar(", src, nombre)
            self.assertIn('paginas=', src, nombre)

    def test_vision_sondea_encadenado_y_pausa_el_video(self):
        src = self._fuente("Vision_MEDIBOT.py")
        codigo = "\n".join(l for l in src.splitlines()
                            if not l.strip().startswith(("//", "#")))
        self.assertNotIn("setInterval(fetchData", codigo,
                         "setInterval acumula peticiones con la red lenta")
        self.assertIn("pausarVideos()", src)
        self.assertIn("reabrirVideos()", src)

    def test_pastillero_no_sondea_oculto(self):
        src = self._fuente("Pastillero.py")
        self.assertIn("setInterval(siVisible(refreshSerial)", src)
        self.assertIn("setInterval(siVisible(verificarPosicion)", src)


if __name__ == "__main__":
    unittest.main()
