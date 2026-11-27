"""Envío de avisos por correo con la API de Brevo (https://www.brevo.com).

Configuración (variables de entorno, nunca en el código):
  BREVO_API_KEY  clave de la API de Brevo
  EMAIL_FROM     correo remitente verificado en Brevo
Sin estas variables la app funciona igual y registra los avisos como «no enviado».
"""
import html
import json
import os
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime, timezone

from sqlalchemy import insert, select, update

from . import db

LIMITE_POR_HORA = 60   # tope de correos por hora para no superar el plan gratuito (300/día)
URL_BREVO = 'https://api.brevo.com/v3/smtp/email'


def ahora_iso():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def plantilla(asunto, parrafos):
    cuerpo = ''.join(f'<p style="margin:0 0 12px">{html.escape(p)}</p>' for p in parrafos)
    return f"""<div style="font-family:Arial,sans-serif;max-width:560px;margin:auto;border:1px solid #dde3dc;border-radius:12px;overflow:hidden">
<div style="background:#1F6B45;color:#fff;padding:14px 18px;font-weight:bold;font-size:18px">RiegoIA</div>
<div style="padding:18px;color:#17201B;font-size:15px;line-height:1.5">
<p style="margin:0 0 12px;font-weight:bold">{html.escape(asunto)}</p>{cuerpo}
<p style="margin:16px 0 0;font-size:12px;color:#4E5A53">Recibes este correo porque registraste tu dirección en RiegoIA. Para dejar de recibirlos, date de baja en la sección «Usuarios y avisos».</p>
</div></div>"""


class Notificador:
    def __init__(self):
        self.api_key = os.environ.get('BREVO_API_KEY', '').strip()
        self.remitente = os.environ.get('EMAIL_FROM', '').strip()
        self._enviados = deque()
        self._lock = threading.Lock()

    @property
    def configurado(self):
        return bool(self.api_key and self.remitente)

    def _cupo(self, n):
        with self._lock:
            limite = time.time() - 3600
            while self._enviados and self._enviados[0] < limite:
                self._enviados.popleft()
            if len(self._enviados) + n > LIMITE_POR_HORA:
                return False
            self._enviados.extend([time.time()] * n)
            return True

    def _enviar_uno(self, email, asunto, contenido_html):
        datos = json.dumps({
            'sender': {'name': 'RiegoIA', 'email': self.remitente},
            'to': [{'email': email}],
            'subject': asunto,
            'htmlContent': contenido_html,
        }).encode('utf-8')
        req = urllib.request.Request(URL_BREVO, data=datos, method='POST', headers={
            'api-key': self.api_key, 'content-type': 'application/json', 'accept': 'application/json'})
        with urllib.request.urlopen(req, timeout=15) as r:
            return 200 <= r.status < 300

    def avisar(self, tipo, asunto, parrafos, hora_sim, destinatarios=None):
        """Registra el envío y lo manda en segundo plano. Devuelve el id del registro."""
        with db.engine.begin() as cx:
            if destinatarios is None:
                destinatarios = [r.email for r in cx.execute(select(db.usuarios.c.email))]
            if not destinatarios:
                return None
            estado = 'enviando' if self.configurado else 'no enviado: falta configurar el correo'
            if self.configurado and not self._cupo(len(destinatarios)):
                estado = 'omitido: límite de correos por hora'
            res = cx.execute(insert(db.envios).values(
                creado=ahora_iso(), hora_sim=hora_sim, tipo=tipo, asunto=asunto,
                cuerpo=' '.join(parrafos), destinatarios=len(destinatarios), estado=estado))
            id_envio = res.inserted_primary_key[0]
        if estado == 'enviando':
            contenido = plantilla(asunto, parrafos)
            threading.Thread(target=self._enviar_lote, args=(id_envio, list(destinatarios), asunto, contenido),
                             daemon=True).start()
        return id_envio

    def _enviar_lote(self, id_envio, destinatarios, asunto, contenido):
        ok, errores = 0, []
        for email in destinatarios:
            try:
                if self._enviar_uno(email, asunto, contenido):
                    ok += 1
            except urllib.error.HTTPError as e:
                errores.append(f'HTTP {e.code}')
            except Exception as e:  # red caída, timeout, etc.
                errores.append(type(e).__name__)
        estado = f'enviado a {ok} de {len(destinatarios)}'
        if errores:
            estado += f' (error: {errores[0]})'
        with db.engine.begin() as cx:
            cx.execute(update(db.envios).where(db.envios.c.id == id_envio).values(estado=estado[:80]))
