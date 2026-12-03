# ROSIE — Etapa 11: cenários integrados e limites de validação

> Atualização de 19/11/2026 — Navigation and Follow Me: a configuração de WP3/TF
> mencionada neste histórico foi substituída pela parada indicada pelo operador,
> seguida de confirmação terminal da Action. Os pontos cadastrados agora são
> entrada, WP1, WP2 e saída. Consulte o fluxo vigente em
> [ROSIE_FLUXOS_REGULAMENTO.md](ROSIE_FLUXOS_REGULAMENTO.md#navigation-and-follow-me--páginas-3840).

**Base de aplicação:** `feature/interaction-intents`, após a etapa 10 (`c48e52d`).
**Data do checkpoint:** 06/11/2026. **Tipo de validação:** simulação local sem ROS 2/hardware.

## Objetivo

Conferir em sequências de início até resultado (e não apenas métodos isolados) os
quatro executores de prova e os bloqueios globais do nó Interaction. As respostas
externas são simuladas com dublês de Navigation, Vision, Manipulation, mapa e TTS;
os objetos reais em teste são as FSMs e os executores da Interaction.

## Cobertura adicional (37 cenários)

| Sistema | Cenários novos | Pontos de aceitação |
| --- | ---: | --- |
| Exclusividade global (`ProcedureActivation`) | 6 | Só uma prova selecionada; cancelamento requer confirmação; não começar com robô ocupado |
| Navigation and Follow Me | 7 | WP1, WP2, operador, FollowPerson, stop confirmado, WP3 por pose, retorno, saída; erro, cancelamento e timeout |
| Object Recognition and Manipulation | 6 | Chegada confirmada, visão anotada, Action autorizada, feedback não final, resultado terminal, timeout e cancelamento |
| Personal Recognition | 5 | Aviso de registro, 60 s, giro sinalizado, reidentificação correta, contagem, JPEG aceito, timeout |
| Restaurant | 7 | Pose do bar e mesa, TTS, confirmação de pedido, 3 itens incluindo repetidos, bandeja, retorno, entrega na mesa, segurança em falha |
| Nó central `InteractionNode` | 6 | Bloqueio de tarefas concorrentes, bloqueio de controle manual, seleção limpa após cancelamento, parâmetros ausentes e recuperação manual |
| **Total** | **37** | |

Executar somente os novos testes:

```bash
PYTHONPATH=ros2/interaction_pkg python3 -m unittest discover \
  -s ros2/interaction_pkg/test -p 'test_interaction_stage11*.py' -q
```

Executar toda a suíte:

```bash
PYTHONPATH=ros2/interaction_pkg python3 -m unittest discover \
  -s ros2/interaction_pkg/test -p 'test_interaction*.py' -q
```

**Resultado na máquina de preparação:** 1.249 testes, `OK` (37 cenários adicionados
sobre os 1.212 anteriores). O número de `skipped` pode variar conforme pacotes
opcionais instalados, sem mascarar erros.

## Critérios de segurança preservados

- Aceitação de Goal, feedback e solicitação de cancelamento **não** significam conclusão.
- A navegação de Follow Me só retorna após confirmação do stop e verificação do WP3.
- Uma imagem salva não é automaticamente uma evidência aceita pela FSM.
- No Restaurant, só há entrega depois de `PlaceObject` confirmado sobre a mesa;
  falhas e cargas incertas mantêm a trava de recuperação manual.
- A simulação usa uma bandeja falsa que retorna resultados terminalmente confirmados
  **somente para testar a coordenação**; não autoriza nenhum motor físico.

## Pendências que os testes NÃO comprovam

1. **João:** `PickObject` por `object_id` deve consultar a última posição do objeto.
   A estratégia de recolhimento pelo ID ainda depende da confirmação do servidor;
   o adaptador legado de etapa 8 usa ponto como origem proposta e está desabilitado
   em produção até validação do protocolo. Não habilitar `restaurant.tray_execution_enabled`
   ou `restaurant.tray_pick_source_verified` sem verificação conjunta.
2. **Ricardo:** comunicação ROS 2 entre máquinas, reconhecimento e JPEG com dados
   de arena, movimento de giro 180° (Personal Recognition), verificações do WP3 e
   dos nomes/categorias oficiais, se ainda pendentes.
3. **Equipe:** testes físicos do braço, garra vazia, alcance do mecanismo, posições
   dos três pontos, estabilidade do transporte e segurança com público.
4. **Áudio:** STT/TTS em equipamento real, ecos e interrupções durante a fala.
5. **Competição:** estes testes não equivalem à validação do árbitro e não asseguram
   pontuação ou robustez física na arena.

## Continuação sugerida

- Manter a branch `feature/interaction-intents` privada, sem PR prematuro.
- Após resposta do João, mapear ID do produto para posição confirmada; atualizar
  apenas com `Result`, testar duplicatas e falhas sem liberar operações incertas.
- Conferir integração com Ricardo e tempos reais dos quatro procedimentos.
- **Rosto expressivo na Raspberry Pi permanece na etapa final**, conforme planejamento.
