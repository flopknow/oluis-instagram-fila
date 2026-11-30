# Fila de publicação do Instagram — O Luis Editor

Robô grátis que publica carrosséis aprovados nos perfis @oluis.editor, @luiss.editor.us e @luiss.editor.pt pela API oficial do Instagram.

- `fila/` — posts aprovados esperando o horário (uma pasta por post: `post.json` + `slide-XX.jpg`).
- `publicados/` — posts já publicados (com `resultado.json`).
- `.github/workflows/publicar.yml` — roda a cada 15 minutos e publica o que venceu.
- `.github/workflows/renovar-tokens.yml` — renova os tokens toda segunda.

Posts entram na fila **só** pelo script local `agendar_fila.py`, depois da aprovação do Luis.

Para cancelar um post: apagar a pasta dele em `fila/` (pelo site do GitHub ou pedindo ao Claude).
