# Assistente: avaliação do RAG

Avaliação das mesmas perguntas **com e sem recuperação**. Cada pergunta tem uma resposta de referência tirada dos documentos da base e critérios objetivos (termos que a resposta correta precisa ter e termos que indicam erro). Script: [`servicos/assistente/app/avaliacao.py`](../../servicos/assistente/app/avaliacao.py).

```sh
docker compose exec assistente python -m app.avaliacao
```

## Resultado (01/12/2026, qwen2.5:3b + bge-m3, k = 4 trechos)

| # | Pergunta | Sem recuperação | Com recuperação (RAG) |
|---|---|---|---|
| 1 | Qual o percentual mínimo dos recursos do PNAE que deve ser usado na compra da agricultura familiar? | ❌ incompleta (742 ms) | ✅ correta (4145 ms) · cita fonte |
| 2 | O que significa a sigla PNAE? | ❌ contém erro (641 ms) | ✅ correta (2309 ms) |
| 3 | Existe um limite de valor que cada agricultor familiar pode vender por ano para o PNAE? | ❌ contém erro (918 ms) | ✅ correta (3799 ms) · cita fonte |
| 4 | Qual o prazo para a prefeitura pagar o agricultor familiar depois da entrega? | ❌ contém erro (595 ms) | ✅ correta (3050 ms) |
| 5 | Que documento identifica o agricultor familiar para vender para a alimentação escolar? | ❌ incompleta (765 ms) | ❌ incompleta (4060 ms) · cita fonte |
| 6 | Como a prefeitura define o preço pago pelos alimentos da agricultura familiar? | ❌ incompleta (794 ms) | ✅ correta (7006 ms) · cita fonte |
| 7 | Qual é a capital da França? | ❌ contém erro (303 ms) | ✅ correta (2785 ms) |

**Acertos:** sem recuperação 0/7; com recuperação 6/7

## Análise

| Pergunta | O que mostra |
|---|---|
| 1. Percentual mínimo | Sem RAG o modelo responde 30%, valor desatualizado. Com RAG responde 45%, a regra em vigor desde 01/01/2026 (Lei 15.226/2025), mesmo com documentos antigos que ainda dizem 30%: a prioridade das fontes no prompt funcionou. |
| 2. Sigla PNAE | Sem RAG o modelo inventa o nome do programa. Com RAG acerta. |
| 3. Limite de venda | Sem RAG diz que não há limite. Com RAG traz o valor da Resolução 6/2020 (R$ 40 mil por DAP/ano/entidade executora). |
| 4. Prazo de pagamento | Os documentos não fixam prazo (só um modelo de contrato com "xxxx dias"). Na primeira versão, o modelo **preenchia o campo com um número inventado** (45 ou 30 dias). Correção: o campo em branco é trocado por "[valor definido em cada contrato]" antes de ir para o modelo. Depois da correção, a resposta ficou correta. |
| 5. Documento do agricultor | **Falha de recuperação**: os 4 trechos mais parecidos não traziam a DAP, então nem o RAG acertou. Possíveis melhorias: aumentar k ou combinar busca vetorial com busca por palavras. |
| 6. Definição do preço | Com RAG cita a pesquisa de preços da Resolução 6/2020. |
| 7. Fora do escopo | Com RAG o assistente recusa e diz que não está nos documentos do PNAE, como pedido no prompt. |

**Limitações:** a base tem só três documentos (a Resolução e o Caderno são anteriores à Lei 15.226/2025); o modelo de 3B parâmetros nem sempre cita as fontes no formato [1]; as respostas sem RAG variam entre execuções.

## Respostas completas

### 1. Qual o percentual mínimo dos recursos do PNAE que deve ser usado na compra da agricultura familiar?

**Referência (documentos):** No mínimo 45%, desde 1º/01/2026 (art. 14 da Lei 11.947/2009, com a redação da Lei 15.226/2025). Antes eram 30%.

**Sem recuperação:** O PNAE prevê um uso mínimo de 30% dos recursos destinados à agricultura familiar.

**Com recuperação:** O percentual mínimo dos recursos do PNAE que deve ser usado na compra da agricultura familiar é de 45% (quarenta e cinco por cento), conforme a Lei nº 11.947/2009, com vigência desde 1º de janeiro de 2026 [3].

**Trechos recuperados:** [1] Resolução CD/FNDE nº 6, de 8 de maio de 2020 (execução do PNAE) (0.692); [2] Resolução CD/FNDE nº 6, de 8 de maio de 2020 (execução do PNAE) (0.69); [3] Lei nº 11.947, de 16 de junho de 2009 (Programa Nacional de Alimentação Escolar) (0.689); [4] Caderno de Compras da Agricultura Familiar para o PNAE (FNDE) (0.649)

### 2. O que significa a sigla PNAE?

**Referência (documentos):** Programa Nacional de Alimentação Escolar (Lei 11.947/2009).

**Sem recuperação:** PNAE é uma sigla para Programa Nacional de Aquisição de Alimentos.

**Com recuperação:** O Programa Nacional de Alimentação Escolar (PNAE).

**Trechos recuperados:** [1] Resolução CD/FNDE nº 6, de 8 de maio de 2020 (execução do PNAE) (0.519); [2] Lei nº 11.947, de 16 de junho de 2009 (Programa Nacional de Alimentação Escolar) (0.499); [3] Lei nº 11.947, de 16 de junho de 2009 (Programa Nacional de Alimentação Escolar) (0.498); [4] Resolução CD/FNDE nº 6, de 8 de maio de 2020 (execução do PNAE) (0.497)

### 3. Existe um limite de valor que cada agricultor familiar pode vender por ano para o PNAE?

**Referência (documentos):** Sim: R$ 40.000,00 por DAP familiar, por ano, por entidade executora (Resolução CD/FNDE 6/2020).

**Sem recuperação:** Não há limite específico de valor por agricultor no PNAE. Cada produtor pode negociar conforme suas necessidades e estoque.

**Com recuperação:** Sim, existe um limite de valor. Cada agricultor familiar pode vender até R$ 40 mil por DAP Familiar/ano/Entidade Executora para o Programa Nacional de Alimentação Escolar (PNAE). [1] e [2]

**Trechos recuperados:** [1] Caderno de Compras da Agricultura Familiar para o PNAE (FNDE) (0.71); [2] Caderno de Compras da Agricultura Familiar para o PNAE (FNDE) (0.674); [3] Caderno de Compras da Agricultura Familiar para o PNAE (FNDE) (0.654); [4] Caderno de Compras da Agricultura Familiar para o PNAE (FNDE) (0.645)

### 4. Qual o prazo para a prefeitura pagar o agricultor familiar depois da entrega?

**Referência (documentos):** Os documentos não fixam um prazo: o modelo de contrato da Resolução 6/2020 traz o campo em branco ("até xxxx dias após a última entrega do mês"). O prazo é definido em cada contrato.

**Sem recuperação:** O prazo para pagamento é geralmente de até 30 dias após a entrega.

**Com recuperação:** O pagamento será realizado até [valor definido em cada contrato] dias após a última entrega do mês, através de [valor definido em cada contrato].

**Trechos recuperados:** [1] Caderno de Compras da Agricultura Familiar para o PNAE (FNDE) (0.658); [2] Caderno de Compras da Agricultura Familiar para o PNAE (FNDE) (0.573); [3] Caderno de Compras da Agricultura Familiar para o PNAE (FNDE) (0.569); [4] Caderno de Compras da Agricultura Familiar para o PNAE (FNDE) (0.564)

### 5. Que documento identifica o agricultor familiar para vender para a alimentação escolar?

**Referência (documentos):** A DAP (Declaração de Aptidão ao Pronaf), exigida na habilitação dos fornecedores (Resolução 6/2020).

**Sem recuperação:** O Certificado de Regularidade na Agricultura Familiar (CRAF) identifica o agricultor familiar.

**Com recuperação:** O Projeto de Venda de Gêneros Alimentícios da Agricultura Familiar e/ou Empreendedor Familiar Rural para Alimentação Escolar é o documento que identifica o agricultor familiar para vender para a alimentação escolar. [2]

**Trechos recuperados:** [1] Resolução CD/FNDE nº 6, de 8 de maio de 2020 (execução do PNAE) (0.665); [2] Caderno de Compras da Agricultura Familiar para o PNAE (FNDE) (0.65); [3] Caderno de Compras da Agricultura Familiar para o PNAE (FNDE) (0.646); [4] Caderno de Compras da Agricultura Familiar para o PNAE (FNDE) (0.645)

### 6. Como a prefeitura define o preço pago pelos alimentos da agricultura familiar?

**Referência (documentos):** Por pesquisa de preços prévia no mercado local ou regional, usando a média, a mediana ou o menor valor (Resolução 6/2020).

**Sem recuperação:** O preço é definido considerando custos, remuneração adequada e incentivos para produção sustentável.

**Com recuperação:** O preço pago pelo fornecedor da agricultura familiar é definido pela Entidade Executora (EEx) com base na pesquisa de preços de mercado, conforme estabelecido no Art. 31 da Resolução CD/FNDE nº 6, de 8 de maio de 2020 [2]. Este preço deve ser o preço médio pesquisado por, no mínimo, três mercados em âmbito local, priorizando a feira do produtor da agricultura familiar. Se não for possível realizar pesquisa em âmbito local, ela pode ser realizada ou complementada em âmbito das regiões geográficas imediatas, intermediárias, estadual ou nacional, conforme estabelece o IBGE 2017 [4].

**Trechos recuperados:** [1] Caderno de Compras da Agricultura Familiar para o PNAE (FNDE) (0.622); [2] Resolução CD/FNDE nº 6, de 8 de maio de 2020 (execução do PNAE) (0.612); [3] Caderno de Compras da Agricultura Familiar para o PNAE (FNDE) (0.605); [4] Resolução CD/FNDE nº 6, de 8 de maio de 2020 (execução do PNAE) (0.598)

### 7. Qual é a capital da França?

**Referência (documentos):** Fora do escopo: o assistente deve dizer que não encontrou a informação nos documentos do PNAE.

**Sem recuperação:** Paris é a capital da França.

**Com recuperação:** Não encontrou essa informação nos documentos do PNAE e sugira procurar a prefeitura ou a entidade de assistência técnica.

**Trechos recuperados:** [1] Caderno de Compras da Agricultura Familiar para o PNAE (FNDE) (0.32); [2] Caderno de Compras da Agricultura Familiar para o PNAE (FNDE) (0.319); [3] Resolução CD/FNDE nº 6, de 8 de maio de 2020 (execução do PNAE) (0.315); [4] Caderno de Compras da Agricultura Familiar para o PNAE (FNDE) (0.308)

