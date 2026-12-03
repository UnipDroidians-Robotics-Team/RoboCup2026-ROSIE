# ROSIE - etapa 10: integridade das evidencias de Personal e Object Recognition

**Status:** 1.212 testes automatizados locais aprovados, sem validacao de hardware.
Base: etapa 8 + etapa 9 (1.187 testes). Nenhuma Action ROS 2 nova.

## Objetivo

Evitar paginas de evidencia repetidas em caso de retransmissao de JPEG e
**distinguir foto recebida da Visao de foto efetivamente aceita pela FSM**.
O transporte ROS 2 comprovado anteriormente foi preservado.

## Contrato de Visao - permanece identico

- Service: `/rosie/interaction/submit_evidence`
- Request `SubmitEvidence`: `evidence_id`, `kind`, `label`, `annotated`,
  `names`, `classes`, `ids`, `image` (`sensor_msgs/CompressedImage`).
- JPEG verdadeiro, anotado, tamanho maximo de 4 MiB.
- `evidence_id` deve ser unico por sessao. **Retransmissão apenas com o mesmo
  ID, conteudo e execucao da prova**. Mudar de execucao exige ID novo.
- Uma nova identificacao com o mesmo JPEG e mesma legenda na mesma execucao
  nao cria outra pagina. JPEGs identicos em execucoes distintas sao mantidos.
- `names`, `classes`, `ids` sao rotulos informados pela Visao; a Interaction
  **nao valida por imagem a correcao semantica desses campos**.

## Associacao por procedimento

1. A Interaction atribui um identificador de execucao aleatorio quando inicia
   `personal_recognition` ou `object_manipulation` pelo controle normal.
2. O Service salva o JPEG validado; isso **nao comprova** que a prova o aceitou.
3. A FSM avalia os dados conforme o seu proprio criterio.
4. **Somente se `evidence_received` retornar True**, o registro salvo fica
   associado a `personal_recognition` ou `object_manipulation` e a essa execucao.
5. Caso a foto nao se enquadre na prova, permanece **Unassigned camera evidence**.
6. Se a ultima imagem conclui a prova dentro da callback, o PDF e exportado
   novamente **depois** da associacao. Evita arquivo final marcado indevidamente
   como nao associado.

## Banco de dados e compatibilidade

- Usa a tabela preexistente `evidence` com as mesmas colunas e a tabela
  preexistente `evidence_receipts`; mantem `evidence(kind)` retornando tres
  campos para os clientes antigos.
- Cria tabela auxiliar `evidence_metadata` para id, hash, escopo de captura,
  procedimento e execucao. Arquivos SQLite antigos continuam legiveis.
- O mesmo `evidence_id` com dados diferentes ou escopo diferente e rejeitado.
- Dentro da mesma execucao, dois IDs com hash/legenda iguais sao reconhecidos
  como duplicatas de conteudo, com comprovantes de recebimento para ambos.
- JPEGs antigos sem metadados aparecem como nao associados, **nunca** como
  evidencia comprovada retroativamente.

## Relatorios

- `UnipDroidians_PersonalRecognition_<sessao>.pdf`
- `UnipDroidians_ObjectRecognition_<sessao>.pdf`
- Associacao explicita no cabecalho de cada imagem: procedimento + prefixo
  do identificador da execucao ou "Unassigned camera evidence".
- O PDF nao representa pontuacao oficial, validacao de um arbitro ou
  classificacao oficial dos objetos. Retem apenas dados efetivamente recebidos
  e a aceitacao programatica da FSM.
- Continuam sendo gerados apenas quando existe uma imagem JPEG legivel.

## Validacao

```bash
PYTHONPATH=ros2/interaction_pkg python3 -m unittest discover \
  -s ros2/interaction_pkg/test -p 'test_interaction*.py' -q
```

Os testes cobrem retransmissao, ID duplicado com conteudo alterado,
deduplicacao de conteudo, fotos em execucoes diferentes, dados legados,
linkagem negada/aceita, finalizacao sincronica e exportacao PDF.

## Nao incluido nesta etapa

- Nao modifica operacoes da bandeja. A retirada pelo `object_id` e a
  configuracao do proprio controlador de manipulacao continuam pendentes do Joao.
- Nao altera nomes/categorias oficiais sem confirmacao com regulamento/Visao.
- Nao prova que as caixas desenhadas correspondem visualmente as deteccoes.
- Nao substitui testes reais com Ricardo e fotos da arena.
