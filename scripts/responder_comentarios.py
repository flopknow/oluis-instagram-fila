"""Robô de comentários: quem comenta a palavra-chave num post recente recebe resposta.

Roda no GitHub Actions junto com o robô de publicação (a cada 15 min).
Configuração: respostas.json (palavras, textos por perfil, modo).
Estado: estado_comentarios.json (comentários já tratados, para não responder duas vezes).

Modos (campo "modo" em respostas.json):
  "teste"    -> só lê e registra quem comentou a palavra (não responde nada)
  "publico"  -> responde o comentário em público (ex.: "Me chama na DM")
  "dm"       -> tenta mandar DM (resposta privada ao comentário); se a Meta recusar, cai para resposta pública
Saída: leads_comentarios.md (lista de quem pediu, para o Luis acompanhar)
"""
from __future__ import annotations

import json
import os
import random
import sys
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

GRAPH = "https://graph.facebook.com"
RAIZ = Path(__file__).resolve().parent.parent
CFG = RAIZ / "respostas.json"
ESTADO = RAIZ / "estado_comentarios.json"
LEADS = RAIZ / "leads_comentarios.md"
BRASILIA = timezone(timedelta(hours=-3))



def escolher(opcoes, comentario: dict, link: str = "") -> str:
    """Sorteia uma das variações (texto igual em todo comentário tem cara de robô)."""
    txt = random.choice(opcoes) if isinstance(opcoes, list) else opcoes
    return txt.replace("{usuario}", "@" + (comentario.get("username") or "")).replace("{link}", link).strip()

def norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().upper()
    return " ".join("".join(c if c.isalnum() else " " for c in t).split())


def g(metodo: str, caminho: str, token: str, **params) -> dict:
    params["access_token"] = token
    r = requests.request(metodo, f"{GRAPH}/{caminho}", params=params if metodo == "GET" else None,
                         data=params if metodo != "GET" else None, timeout=60)
    d = r.json() if r.content else {}
    if r.status_code >= 400 or "error" in d:
        e = d.get("error", {})
        raise RuntimeError(f"{metodo} {caminho} HTTP {r.status_code}: {e.get('message', d)} (code {e.get('code')})")
    return d


def main() -> int:
    token = os.getenv("IG_SYSTEM_TOKEN")
    if not token:
        print("IG_SYSTEM_TOKEN não configurado")
        return 1
    cfg = json.loads(CFG.read_text(encoding="utf-8"))
    contas = json.loads((RAIZ / "contas.json").read_text(encoding="utf-8"))
    estado = json.loads(ESTADO.read_text(encoding="utf-8")) if ESTADO.exists() else {"tratados": {}}
    palavras = [norm(p) for p in cfg["palavras"]]
    limite = datetime.now(timezone.utc) - timedelta(days=cfg.get("dias", 7))
    novos, erros = [], 0
    for perfil, c in contas.items():
        modo = cfg.get("modo_por_perfil", {}).get(perfil, cfg.get("modo", "teste"))
        try:
            midias = g("GET", f"{c['ig_id']}/media", token, fields="id,timestamp,permalink", limit=15).get("data", [])
        except Exception as e:
            erros += 1
            print(f"{perfil}: não consegui listar posts: {e}")
            continue
        for m in midias:
            if datetime.fromisoformat(m["timestamp"].replace("+0000", "+00:00")) < limite:
                continue
            try:
                coms = g("GET", f"{m['id']}/comments", token, fields="id,text,username,timestamp", limit=50).get("data", [])
            except Exception as e:
                erros += 1
                print(f"{perfil}: não consegui ler comentários de {m['id']}: {e}")
                continue
            for cm in coms:
                if cm["id"] in estado["tratados"] or cm.get("username") == c["username"]:
                    continue
                texto = norm(cm.get("text", ""))
                if not any(p in texto.split() or p == texto for p in palavras):
                    continue
                reg = {"perfil": perfil, "usuario": cm.get("username"), "comentario": cm.get("text"),
                       "post": m.get("permalink"), "quando": datetime.now(BRASILIA).strftime("%d/%m/%Y %H:%M"), "acao": "registrado"}
                link = cfg.get("link", {}).get(perfil, "")
                if modo in ("dm", "publico") and not link:
                    reg["acao"] = "registrado (sem link do material ainda)"
                elif modo in ("dm", "publico"):
                    enviado_dm = False
                    if modo == "dm":
                        try:
                            g("POST", f"{c['ig_id']}/messages", token,
                              recipient=json.dumps({"comment_id": cm["id"]}),
                              message=json.dumps({"text": escolher(cfg["dm"][perfil], cm, link)}))
                            enviado_dm = True
                            reg["acao"] = "DM enviada"
                        except Exception as e:
                            reg["erro_dm"] = str(e)[:300]
                    try:
                        txt = escolher(cfg["resposta_publica_dm" if enviado_dm else "resposta_publica"][perfil], cm, link)
                        g("POST", f"{cm['id']}/replies", token, message=txt)
                        reg["acao"] = reg["acao"] + " + resposta pública" if enviado_dm else "resposta pública"
                    except Exception as e:
                        reg["erro_publica"] = str(e)[:300]
                        erros += 1
                estado["tratados"][cm["id"]] = reg
                novos.append(reg)
                print(f"{perfil} @{reg['usuario']}: {reg['acao']}")
    ESTADO.write_text(json.dumps(estado, ensure_ascii=False, indent=1), encoding="utf-8")
    if novos:
        linhas = LEADS.read_text(encoding="utf-8") if LEADS.exists() else (
            "# Leads vindos de comentários\n\n| Quando | Perfil | Usuário | Comentário | Ação | Post |\n|---|---|---|---|---|---|\n")
        for r in novos:
            linhas += f"| {r['quando']} | {r['perfil'].upper()} | @{r['usuario']} | {r['comentario']} | {r['acao']} | {r['post']} |\n"
        LEADS.write_text(linhas, encoding="utf-8")
    print(f"modos={cfg.get('modo_por_perfil', cfg.get('modo'))} novos={len(novos)} erros={erros}")
    return 1 if erros else 0


if __name__ == "__main__":
    sys.exit(main())
