"""Renova os tokens de longa duração do Instagram (valem 60 dias) e atualiza os Secrets do GitHub.

Roda no GitHub Actions toda semana. Precisa:
  IG_TOKEN_BR / IG_TOKEN_US / IG_TOKEN_PT  -> tokens atuais
  GH_TOKEN                                  -> token pessoal do GitHub com permissão de escrever Secrets neste repositório
  GITHUB_REPOSITORY                         -> preenchido pelo próprio GitHub Actions
Nunca imprime os tokens.
"""
from __future__ import annotations

import os
import subprocess
import sys

import requests


def main() -> int:
    repo = os.environ["GITHUB_REPOSITORY"]
    falhas = 0
    for perfil in ("BR", "US", "PT"):
        nome = f"IG_TOKEN_{perfil}"
        atual = os.getenv(nome)
        if not atual:
            print(f"{nome}: não configurado, pulando")
            continue
        r = requests.get("https://graph.instagram.com/refresh_access_token",
                         params={"grant_type": "ig_refresh_token", "access_token": atual}, timeout=60)
        dados = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        novo = dados.get("access_token")
        if r.status_code >= 400 or not novo:
            falhas += 1
            print(f"{nome}: falhou HTTP {r.status_code} {dados.get('error', {}).get('message', '')}")
            continue
        subprocess.run(["gh", "secret", "set", nome, "--repo", repo, "--body", novo], check=True,
                       capture_output=True)
        dias = int(dados.get("expires_in", 0)) // 86400
        print(f"{nome}: renovado, vale por mais {dias} dias")
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())
