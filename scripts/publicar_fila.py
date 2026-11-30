"""Robô de publicação: roda no GitHub Actions a cada 15 minutos.

Para cada pasta em fila/ cujo horário já chegou:
  1. cria um item de carrossel por imagem (image_url público do próprio repositório)
  2. cria o container do carrossel com a legenda
  3. espera o Instagram processar e publica
  4. move a pasta para publicados/ e grava o resultado em resultado.json

API oficial: Instagram API com login do Instagram (graph.instagram.com).
Variáveis de ambiente (vêm dos Secrets do GitHub):
  IG_TOKEN_BR, IG_TOKEN_US, IG_TOKEN_PT  -> token de longa duração de cada perfil
  RAW_BASE                                -> https://raw.githubusercontent.com/<usuario>/<repo>/<branch>
  SIMULAR=1                               -> não chama o Instagram (teste)
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

import requests

GRAPH = "https://graph.instagram.com"
RAIZ = Path(__file__).resolve().parent.parent
FILA = RAIZ / "fila"
PUBLICADOS = RAIZ / "publicados"
SIMULAR = os.getenv("SIMULAR") == "1"


class ErroIG(RuntimeError):
    pass


def chamar(metodo: str, caminho: str, token: str, **params) -> dict:
    params["access_token"] = token
    r = requests.request(metodo, f"{GRAPH}/{caminho}", params=params if metodo == "GET" else None,
                         data=params if metodo != "GET" else None, timeout=60)
    try:
        dados = r.json()
    except ValueError:
        dados = {"erro_bruto": r.text[:300]}
    if r.status_code >= 400 or "error" in dados:
        msg = dados.get("error", dados)
        if isinstance(msg, dict):
            msg = {k: msg.get(k) for k in ("message", "type", "code", "error_subcode")}
        raise ErroIG(f"{metodo} {caminho} -> HTTP {r.status_code}: {msg}")
    return dados


def esperar_pronto(container: str, token: str, limite_s: int = 300) -> None:
    inicio = time.time()
    while time.time() - inicio < limite_s:
        status = chamar("GET", container, token, fields="status_code").get("status_code")
        if status == "FINISHED":
            return
        if status in ("ERROR", "EXPIRED"):
            raise ErroIG(f"container {container} com status {status}")
        time.sleep(5)
    raise ErroIG(f"container {container} não ficou pronto em {limite_s}s")


def publicar(post: dict, pasta: Path, raw_base: str) -> dict:
    perfil = post["perfil"]
    rel = pasta.relative_to(RAIZ).as_posix()
    urls = [f"{raw_base}/{urllib.parse.quote(rel)}/{urllib.parse.quote(img)}" for img in post["imagens"]]
    if SIMULAR:
        print(f"[SIMULAR] {perfil}: {len(urls)} imagens, ex.: {urls[0]}")
        return {"simulado": True, "urls": urls}
    token = os.getenv(f"IG_TOKEN_{perfil.upper()}")
    if not token:
        raise ErroIG(f"Secret IG_TOKEN_{perfil.upper()} não configurado")
    usuario = chamar("GET", "me", token, fields="user_id,username")
    ig_id = usuario["user_id"]
    print(f"publicando em @{usuario.get('username')} ({len(urls)} imagens)")
    filhos = []
    for u in urls:
        filhos.append(chamar("POST", f"{ig_id}/media", token, image_url=u, is_carousel_item="true")["id"])
    for f in filhos:
        esperar_pronto(f, token)
    carrossel = chamar("POST", f"{ig_id}/media", token, media_type="CAROUSEL",
                       children=",".join(filhos), caption=post["legenda"])["id"]
    esperar_pronto(carrossel, token)
    publicado = chamar("POST", f"{ig_id}/media_publish", token, creation_id=carrossel)
    return {"media_id": publicado.get("id"), "username": usuario.get("username")}


def main() -> int:
    raw_base = os.getenv("RAW_BASE", "").rstrip("/")
    if not raw_base:
        print("RAW_BASE não definido")
        return 1
    agora = datetime.now(timezone.utc)
    falhas = 0
    for pasta in sorted(p for p in FILA.iterdir() if p.is_dir()):
        arq = pasta / "post.json"
        if not arq.is_file():
            continue
        post = json.loads(arq.read_text(encoding="utf-8"))
        if post.get("pausado"):
            print(f"PAUSADO {pasta.name} (3 falhas; veja ultimo_erro em post.json)")
            continue
        quando = datetime.fromisoformat(post["quando_utc"].replace("Z", "+00:00"))
        if quando > agora:
            continue
        resultado = {"tentado_em_utc": agora.isoformat()}
        try:
            resultado.update(publicar(post, pasta, raw_base))
            resultado["status"] = "publicado"
            destino = PUBLICADOS / pasta.name
            if not SIMULAR:
                shutil.move(str(pasta), str(destino))
                (destino / "resultado.json").write_text(json.dumps(resultado, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"OK {pasta.name}: {resultado}")
        except Exception as e:  # registra e segue para o próximo
            falhas += 1
            post["tentativas"] = post.get("tentativas", 0) + 1
            post["ultimo_erro"] = str(e)[:500]
            if post["tentativas"] >= 3:
                post["pausado"] = True
            if not SIMULAR:
                arq.write_text(json.dumps(post, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"ERRO {pasta.name}: {e}")
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())
