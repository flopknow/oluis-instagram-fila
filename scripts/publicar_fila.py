"""Robô de publicação: roda no GitHub Actions a cada 15 minutos.

Para cada pasta em fila/ cujo horário já chegou (carrossel: imagens; Reel: campo "video"):
  1. cria um item de carrossel por imagem (image_url público do próprio repositório)
  2. cria o container do carrossel com a legenda
  3. espera o Instagram processar e publica
  4. move a pasta para publicados/ e grava o resultado em resultado.json

API oficial do Instagram. Dois modos (o primeiro que estiver configurado):
  A) Login unificado (apps novos): IG_SYSTEM_TOKEN = token do usuário do sistema (não expira),
     com as 3 contas atribuídas. Usa graph.facebook.com e os IDs de contas.json.
  B) Login do Instagram (apps antigos): IG_TOKEN_BR / IG_TOKEN_US / IG_TOKEN_PT, um por perfil.
Outras variáveis:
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

sys.path.insert(0, str(Path(__file__).resolve().parent))

GRAPH_IG = "https://graph.instagram.com"
GRAPH_FB = "https://graph.facebook.com"
RAIZ = Path(__file__).resolve().parent.parent
FILA = RAIZ / "fila"
PUBLICADOS = RAIZ / "publicados"
SIMULAR = os.getenv("SIMULAR") == "1"


class ErroIG(RuntimeError):
    pass


def chamar(metodo: str, caminho: str, token: str, base: str = GRAPH_IG, **params) -> dict:
    params["access_token"] = token
    r = requests.request(metodo, f"{base}/{caminho}", params=params if metodo == "GET" else None,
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


def esperar_pronto(container: str, token: str, base: str, limite_s: int = 300) -> None:
    inicio = time.time()
    while time.time() - inicio < limite_s:
        status = chamar("GET", container, token, base, fields="status_code").get("status_code")
        if status == "FINISHED":
            return
        if status in ("ERROR", "EXPIRED"):
            raise ErroIG(f"container {container} com status {status}")
        time.sleep(5)
    raise ErroIG(f"container {container} não ficou pronto em {limite_s}s")


def enviar_video_direto(ig_id: str, token: str, base: str, arquivo: Path, params: dict) -> str:
    """Upload "resumable" da API do Instagram: cria o container e manda o arquivo para rupload.facebook.com."""
    cont = chamar("POST", f"{ig_id}/media", token, base, upload_type="resumable", **params)
    cid = cont["id"]
    destino = cont.get("uri") or f"https://rupload.facebook.com/ig-api-upload/v23.0/{cid}"
    dados = arquivo.read_bytes()
    r = requests.post(destino, data=dados, timeout=600, headers={
        "Authorization": f"OAuth {token}", "offset": "0", "file_size": str(len(dados))})
    if r.status_code >= 400:
        raise ErroIG(f"upload do vídeo HTTP {r.status_code}: {r.text[:300]}")
    return cid


def publicar(post: dict, pasta: Path, raw_base: str) -> dict:
    perfil = post["perfil"]
    rel = pasta.relative_to(RAIZ).as_posix()
    urls = [f"{raw_base}/{urllib.parse.quote(rel)}/{urllib.parse.quote(img)}" for img in post.get("imagens", [])]
    if SIMULAR:
        if post.get("video"):
            u = f"{raw_base}/{urllib.parse.quote(rel)}/{urllib.parse.quote(post['video'])}"
            print(f"[SIMULAR] {perfil}: Reel {u}")
            return {"simulado": True, "video": u}
        print(f"[SIMULAR] {perfil}: {'Story' if post.get('tipo') == 'story' else str(len(urls)) + ' imagens'}, ex.: {urls[0]}")
        return {"simulado": True, "urls": urls}
    sistema = os.getenv("IG_SYSTEM_TOKEN")
    if sistema:
        token, base = sistema, GRAPH_FB
        contas = json.loads((RAIZ / "contas.json").read_text(encoding="utf-8"))
        ig_id, nome = contas[perfil]["ig_id"], contas[perfil]["username"]
    else:
        token, base = os.getenv(f"IG_TOKEN_{perfil.upper()}"), GRAPH_IG
        if not token:
            raise ErroIG(f"Nenhum token: configure IG_SYSTEM_TOKEN (ou IG_TOKEN_{perfil.upper()})")
        usuario = chamar("GET", "me", token, base, fields="user_id,username")
        ig_id, nome = usuario["user_id"], usuario.get("username")
    if post.get("video"):
        url_video = f"{raw_base}/{urllib.parse.quote(rel)}/{urllib.parse.quote(post['video'])}"
        print(f"publicando Reel em @{nome}")
        params = dict(media_type="REELS", caption=post["legenda"], share_to_feed="true")
        if post.get("capa_ms") is not None:
            params["thumb_offset"] = str(post["capa_ms"])
        try:
            # 1º jeito: envia os bytes do vídeo direto para a Meta (não depende do link do GitHub)
            reel = enviar_video_direto(ig_id, token, base, pasta / post["video"], params)
        except ErroIG as e:
            print(f"envio direto falhou ({e}); tentando pelo link público")
            reel = chamar("POST", f"{ig_id}/media", token, base, video_url=url_video, **params)["id"]
        esperar_pronto(reel, token, base, limite_s=900)
        publicado = chamar("POST", f"{ig_id}/media_publish", token, base, creation_id=reel)
        return {"media_id": publicado.get("id"), "username": nome, "tipo": "reel"}
    if post.get("tipo") == "story":
        musica = post.get("musica") or {}
        if musica.get("id"):
            # Story em vídeo: arte + zoom leve + música livre (Mixkit), montado aqui na hora (story_video.py)
            try:
                import tempfile
                from story_video import montar_com_id
                with tempfile.TemporaryDirectory() as tmp:
                    mp4 = montar_com_id(pasta / post["imagens"][0], Path(tmp) / "story.mp4", musica["id"], musica.get("inicio"))
                    print(f"publicando Story em vídeo em @{nome} (música {musica.get('nome', musica['id'])})")
                    cont = enviar_video_direto(ig_id, token, base, mp4, dict(media_type="STORIES"))
                    esperar_pronto(cont, token, base, limite_s=600)
                publicado = chamar("POST", f"{ig_id}/media_publish", token, base, creation_id=cont)
                return {"media_id": publicado.get("id"), "username": nome, "tipo": "story", "musica": musica}
            except Exception as e:  # sem música não é motivo para perder o Story: publica a imagem
                print(f"vídeo com música falhou ({e}); publicando a imagem sem música")
        # Story de imagem pela API oficial (sem música e sem sticker: isso só no app)
        print(f"publicando Story em @{nome}")
        cont = chamar("POST", f"{ig_id}/media", token, base, media_type="STORIES", image_url=urls[0])["id"]
        esperar_pronto(cont, token, base)
        publicado = chamar("POST", f"{ig_id}/media_publish", token, base, creation_id=cont)
        return {"media_id": publicado.get("id"), "username": nome, "tipo": "story"}
    print(f"publicando em @{nome} ({len(urls)} imagens)")
    filhos = []
    for u in urls:
        filhos.append(chamar("POST", f"{ig_id}/media", token, base, image_url=u, is_carousel_item="true")["id"])
    for f in filhos:
        esperar_pronto(f, token, base)
    carrossel = chamar("POST", f"{ig_id}/media", token, base, media_type="CAROUSEL",
                       children=",".join(filhos), caption=post["legenda"])["id"]
    esperar_pronto(carrossel, token, base)
    publicado = chamar("POST", f"{ig_id}/media_publish", token, base, creation_id=carrossel)
    return {"media_id": publicado.get("id"), "username": nome}


def verificar() -> int:
    """Confere se o token enxerga as 3 contas (não publica nada)."""
    token = os.getenv("IG_SYSTEM_TOKEN")
    if not token:
        print("IG_SYSTEM_TOKEN não configurado")
        return 1
    contas = json.loads((RAIZ / "contas.json").read_text(encoding="utf-8"))
    falhas = 0
    for perfil, c in contas.items():
        try:
            d = chamar("GET", c["ig_id"], token, GRAPH_FB, fields="username")
            print(f"{perfil.upper()}: OK, token enxerga @{d.get('username')}")
        except ErroIG as e:
            falhas += 1
            print(f"{perfil.upper()}: ERRO {e}")
    return 1 if falhas else 0


def main() -> int:
    if "--verificar" in sys.argv:
        return verificar()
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
