"""Cliente HTTP mínimo da Evolution API v2.

Rotas (código-fonte da Evolution, src/api/routes):
  POST   /instance/create                     {instanceName, qrcode, integration}
  GET    /instance/connect/{instance}         QR code / código de pareamento
  GET    /instance/connectionState/{instance}
  DELETE /instance/logout/{instance}
  DELETE /instance/delete/{instance}
  GET    /instance/fetchInstances
  POST   /message/sendText/{instance}         {number, text}
  POST   /message/sendMedia/{instance}        multipart: file + number, mediatype, mimetype, caption, fileName
Todas autenticadas pelo header "apikey".
"""
import mimetypes
import os

import requests

TIMEOUT = 30
MEDIA_TIMEOUT = 600


class EvolutionError(Exception):
    pass


class EvolutionClient:
    def __init__(self, base_url: str, api_key: str):
        self.base_url = str(base_url or "").rstrip("/")
        self.api_key = str(api_key or "")

    # ------------------------------------------------------------ base
    def _request(self, method: str, path: str, *, key: str | None = None, timeout: int = TIMEOUT, **kwargs):
        url = f"{self.base_url}{path}"
        headers = {"apikey": key or self.api_key}
        try:
            response = requests.request(method, url, headers=headers, timeout=timeout, **kwargs)
        except requests.RequestException as exc:
            raise EvolutionError(f"Sem resposta do servidor Evolution: {exc.__class__.__name__}") from None
        try:
            data = response.json()
        except ValueError:
            data = {"raw": response.text[:300]}
        if response.status_code >= 400:
            raise EvolutionError(f"Evolution respondeu {response.status_code}: {self._error_text(data)}")
        return data

    @staticmethod
    def _error_text(data) -> str:
        if isinstance(data, dict):
            inner = data.get("response") if isinstance(data.get("response"), dict) else data
            message = inner.get("message") or inner.get("error") or data.get("raw") or data
            if isinstance(message, list):
                message = "; ".join(str(m) for m in message)
            return str(message)[:300]
        return str(data)[:300]

    # ------------------------------------------------------------ instâncias
    def fetch_instances(self) -> list:
        data = self._request("GET", "/instance/fetchInstances")
        return data if isinstance(data, list) else []

    def create_instance(self, instance_name: str) -> dict:
        return self._request("POST", "/instance/create", json={
            "instanceName": instance_name, "qrcode": True, "integration": "WHATSAPP-BAILEYS",
        }, timeout=60)

    def connect(self, instance_name: str) -> dict:
        return self._request("GET", f"/instance/connect/{instance_name}", timeout=60)

    def connection_state(self, instance_name: str) -> str:
        data = self._request("GET", f"/instance/connectionState/{instance_name}")
        instance = data.get("instance") if isinstance(data, dict) else None
        return str((instance or {}).get("state") or data.get("state") or "desconhecido")

    def logout(self, instance_name: str) -> None:
        self._request("DELETE", f"/instance/logout/{instance_name}")

    def delete(self, instance_name: str) -> None:
        self._request("DELETE", f"/instance/delete/{instance_name}")

    # ------------------------------------------------------------ mensagens
    def send_text(self, instance_name: str, token: str, number: str, text: str) -> dict:
        return self._request("POST", f"/message/sendText/{instance_name}", key=token or None,
                             json={"number": number, "text": text})

    def send_media(self, instance_name: str, token: str, number: str, path: str, mediatype: str, caption: str = "") -> dict:
        mimetype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        filename = os.path.basename(path)
        with open(path, "rb") as fh:
            return self._request(
                "POST", f"/message/sendMedia/{instance_name}", key=token or None, timeout=MEDIA_TIMEOUT,
                data={"number": number, "mediatype": mediatype, "mimetype": mimetype, "caption": caption, "fileName": filename},
                files={"file": (filename, fh, mimetype)},
            )


def qr_from_response(data) -> tuple[str | None, str | None]:
    """Devolve (imagem do QR em data URI, código de pareamento) das respostas de create/connect."""
    if not isinstance(data, dict):
        return None, None
    source = data.get("qrcode") if isinstance(data.get("qrcode"), dict) else data
    image = source.get("base64") or None
    if image and not str(image).startswith("data:"):
        image = "data:image/png;base64," + image
    return image, source.get("pairingCode") or None
