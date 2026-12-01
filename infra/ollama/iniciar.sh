#!/bin/sh
# Sobe o servidor do Ollama e baixa os modelos configurados, se ainda não estiverem no volume.
set -eu

ollama serve &
servidor=$!

# Espera o servidor aceitar comandos.
until ollama list > /dev/null 2>&1; do
    sleep 1
done

for modelo in "${OLLAMA_MODELO:-}" "${OLLAMA_MODELO_EMBEDDINGS:-}"; do
    [ -z "$modelo" ] && continue
    if ollama list | awk 'NR > 1 {print $1}' | grep -qx "$modelo" \
       || ollama list | awk 'NR > 1 {print $1}' | grep -qx "$modelo:latest"; then
        echo "Modelo '$modelo' já está no volume."
    else
        echo "Baixando o modelo '$modelo' (só acontece na primeira subida)..."
        # Sem internet, o servidor continua no ar: o assistente usa o fallback
        # e o download é tentado de novo na próxima subida.
        ollama pull "$modelo" || echo "Falha ao baixar '$modelo'; nova tentativa na próxima subida."
    fi
done
echo "Modelos prontos."

# docker stop envia SIGTERM ao script (PID 1); repassa ao servidor para encerrar limpo.
trap 'kill -TERM "$servidor"' TERM INT
wait "$servidor"
