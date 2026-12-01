"""Story em vídeo com música livre de direitos (O Luis Editor).

Transforma a arte do Story (PNG/JPG 1080x1920) num vídeo curto, com a imagem PARADA e música da Mixkit
(Mixkit Stock Music Free License: uso comercial em redes sociais, sem crédito). A música NÃO é guardada
no repositório público: o robô baixa da Mixkit na hora de publicar.

O MESMO arquivo existe em dois lugares (manter iguais):
  - cofre:  .claude/skills/carrossel-luis/scripts/story_video.py   (prévia local, story-XX.mp4)
  - robô:   oluis-instagram-fila/scripts/story_video.py           (vídeo na hora de publicar)

Uso local:
    python story_video.py <story.png> <saida.mp4> --musica 763 [--inicio 12.5] [--duracao 15]
    python story_video.py --catalogo     # recalcula o melhor trecho de cada música (assets/musicas.json)
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path

AQUI = Path(__file__).resolve().parent
CATALOGO = AQUI.parent / "assets" / "musicas.json"   # só existe no cofre
CACHE = AQUI.parent / "assets" / "musicas"            # cópia local particular (não vai para o GitHub)
DURACAO = 15
URL_MIXKIT = "https://assets.mixkit.co/music/{id}/{id}.mp3"


def ffmpeg() -> str:
    achado = shutil.which("ffmpeg")
    if achado:
        return achado
    import imageio_ffmpeg  # no robô: pip install imageio-ffmpeg (ffmpeg estático, sem apt)
    return imageio_ffmpeg.get_ffmpeg_exe()


def baixar_musica(id_: str, destino_dir: Path) -> Path:
    destino = destino_dir / f"{id_}.mp3"
    if not destino.exists() or destino.stat().st_size < 50_000:
        req = urllib.request.Request(URL_MIXKIT.format(id=id_), headers={"User-Agent": "Mozilla/5.0 (oluis-robo)"})
        with urllib.request.urlopen(req, timeout=60) as r:
            destino.write_bytes(r.read())
    return destino


def melhor_inicio(mp3: Path, duracao: int = DURACAO) -> float:
    """Trecho com mais energia e estável (pula introdução silenciosa)."""
    import numpy as np
    bruto = subprocess.run([ffmpeg(), "-v", "error", "-i", str(mp3), "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                           capture_output=True, check=True).stdout
    amostras = np.frombuffer(bruto, dtype=np.int16).astype(np.float32)
    seg = 8000
    rms = np.array([np.sqrt(np.mean(amostras[i:i + seg] ** 2)) for i in range(0, len(amostras) - seg, seg)])
    if len(rms) <= duracao + 4:
        return 0.0
    melhor, nota = 0, -1.0
    for ini in range(3, len(rms) - duracao - 2):
        janela = rms[ini:ini + duracao]
        n = janela.mean() - 0.5 * janela.std()
        if n > nota:
            melhor, nota = ini, n
    return float(melhor)


def montar(imagem: Path, mp3: Path, saida: Path, inicio: float = 0.0, duracao: int = DURACAO) -> Path:
    """Vídeo 1080x1920, 30 fps, IMAGEM PARADA (sem zoom nem movimento: o zoom fazia o texto tremer,
    pedido do Luis em 01/12/2026), música com fade e volume normalizado."""
    filtro = (
        "[0:v]scale=1080:1920:flags=lanczos,fps=30,format=yuv420p[v];"
        f"[1:a]atrim=start={inicio}:duration={duracao},asetpts=PTS-STARTPTS,"
        f"afade=t=in:d=0.6,afade=t=out:st={duracao - 1.5}:d=1.5,loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000[a]"
    )
    subprocess.run([ffmpeg(), "-v", "error", "-y", "-loop", "1", "-framerate", "30", "-i", str(imagem), "-i", str(mp3),
                    "-filter_complex", filtro, "-map", "[v]", "-map", "[a]", "-t", str(duracao),
                    "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage", "-crf", "18", "-profile:v", "high",
                    "-g", "9999", "-x264-params", "keyint=9999:min-keyint=9999:scenecut=0",  # 1 quadro-chave: nada "pula"
                    "-c:a", "aac", "-b:a", "128k", "-ac", "2", "-movflags", "+faststart", str(saida)],
                   check=True, capture_output=True, timeout=300)
    return saida


def montar_com_id(imagem: Path, saida: Path, id_: str, inicio: float | None = None, duracao: int = DURACAO,
                  cache: Path | None = None) -> Path:
    with tempfile.TemporaryDirectory() as tmp:
        pasta = cache if cache and cache.is_dir() else Path(tmp)
        mp3 = baixar_musica(str(id_), pasta)
        return montar(imagem, mp3, saida, melhor_inicio(mp3, duracao) if inicio is None else inicio, duracao)


CLIMA_POR_TEMA = {"curiosidades": ["curiosidade", "chill", "lo-fi"], "divulgacao": ["corporativa", "chill"],
                  "dicas": ["lo-fi", "chill"], "bastidores": ["lo-fi", "chill"], "pdf": ["corporativa", "lo-fi"],
                  "data": ["chill", "corporativa"], "pesquisa": ["lo-fi"]}


def escolher_musica(chave: str, tema: str = "") -> dict:
    """Música do catálogo combinando com o tema; varia de Story para Story (mesma chave = mesma música)."""
    import hashlib
    musicas = json.loads(CATALOGO.read_text(encoding="utf-8"))["musicas"]
    climas = CLIMA_POR_TEMA.get(tema, [])
    opcoes = [m for m in musicas if m.get("clima") in climas] or musicas
    m = opcoes[int(hashlib.md5(chave.encode("utf-8")).hexdigest(), 16) % len(opcoes)]
    return {"id": m["id"], "nome": m["nome"], "artista": m.get("artista", ""), "inicio": m.get("inicio", 0.0)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("imagem", nargs="?")
    ap.add_argument("saida", nargs="?")
    ap.add_argument("--musica")
    ap.add_argument("--inicio", type=float)
    ap.add_argument("--duracao", type=int, default=DURACAO)
    ap.add_argument("--catalogo", action="store_true")
    a = ap.parse_args()
    if a.catalogo:
        cat = json.loads(CATALOGO.read_text(encoding="utf-8"))
        for m in cat["musicas"]:
            m["inicio"] = melhor_inicio(baixar_musica(m["id"], CACHE))
            print(f"{m['id']} {m['nome']}: começa em {m['inicio']:.0f}s")
        CATALOGO.write_text(json.dumps(cat, ensure_ascii=False, indent=2), encoding="utf-8")
        return
    cat = {m["id"]: m for m in json.loads(CATALOGO.read_text(encoding="utf-8"))["musicas"]} if CATALOGO.exists() else {}
    inicio = a.inicio if a.inicio is not None else cat.get(a.musica, {}).get("inicio")
    print(montar_com_id(Path(a.imagem), Path(a.saida), a.musica, inicio, a.duracao, CACHE))


if __name__ == "__main__":
    main()
