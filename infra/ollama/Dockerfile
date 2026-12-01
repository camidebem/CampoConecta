# Servidor de modelos de linguagem locais (Ollama) do assistente do CampoConecta.
#
# Customização em relação à imagem oficial:
#  - na subida, baixa automaticamente os modelos definidos em OLLAMA_MODELO e
#    OLLAMA_MODELO_EMBEDDINGS (só na primeira vez: depois ficam no volume);
#  - mantém o modelo carregado na memória por 30 min, para a primeira pergunta
#    depois de um tempo parado não pagar o custo de carregar o modelo de novo;
#  - healthcheck: saudável quando o servidor responde.
#
# GPU é opcional: ver docker-compose.gpu.yml. Sem ela, roda no processador.

FROM ollama/ollama:0.6.8

ENV OLLAMA_HOST=0.0.0.0:11434 \
    OLLAMA_KEEP_ALIVE=30m

COPY --chmod=0755 iniciar.sh /usr/local/bin/iniciar.sh

EXPOSE 11434

HEALTHCHECK --interval=10s --timeout=5s --start-period=30s --retries=6 \
  CMD ollama list > /dev/null || exit 1

ENTRYPOINT ["/usr/local/bin/iniciar.sh"]
