# ROSIE Interaction — etapa 12: proteção contra callbacks de provas anteriores

**Checkpoint:** 06/11/2026. **Base:** etapa 11, commit `22ccfb2` (`feature/interaction-intents`).

## Problema que estamos prevenindo

No ROS 2, a resposta de uma Action ou Service pode chegar atrasada. Os executores da
Interaction são reutilizados quando uma nova execução da mesma prova começa. Uma
resposta da execução anterior não pode mudar a máquina de estados, concluir uma
etapa da execução atual, anunciar uma falsa chegada ou liberar o bloqueio global.

Esta etapa acrescenta um **identificador de geração local** a cada início
confirmado de execução em quatro executores:

- Navigation and Follow Me;
- Personal Recognition;
- Object Recognition and Manipulation;
- Restaurant.

Cada callback registrado nos requesters recebe uma guarda que valida se a
execução que o cadastrou ainda é a atual e permanece ativa. Caso contrário, a
resposta é descartada **antes** de chamar o executor.

São protegidos, conforme aplicável, `on_finished`, `on_accepted`, `on_stopped`,
`on_feedback`, resultados de contagem e os registros de bar/mesa do Restaurant.
As rotinas da bandeja já possuem sua própria geração por operação; ela foi
preservada.

## Comportamento deliberadamente preservado

- Cancelamentos permanecem pedidos pendentes até o **resultado terminal** da
  Action atual. A guarda não substitui `cancel_current()` ou o resultado do
  servidor ROS 2.
- Falha/timeout da prova atual continua sendo encaminhado ao executor original.
- Imagens recebidas de Vision continuam sendo aceitas somente com a evidência
  persistida e validada pela máquina de estados; não há mudanças no Service.
- Nenhuma Action externa, tópico ROS 2, campo de Goal ou nome de interface foi
  alterado.
- Integração física da bandeja (`tray_point_1`, `tray_point_2`, `tray_point_3`)
  permanece **desabilitada por padrão**, aguardando confirmação de que
  `PickObject(object_id=...)` localiza o produto na última posição registrada.

## Testes reproduzíveis

```bash
PYTHONPATH=ros2/interaction_pkg python3 -m unittest discover \
  -s ros2/interaction_pkg/test -p 'test_interaction_stage12*.py' -q

PYTHONPATH=ros2/interaction_pkg python3 -m unittest discover \
  -s ros2/interaction_pkg/test -p 'test_interaction*.py' -q
```

No ambiente de preparação: **11 cenários adicionais**, **1.260 testes no total, OK**.
O número de testes `skipped` varia conforme pacotes opcionais disponíveis.

## Limitações

Esta é uma defesa de **ciclo de vida do software**, verificada com requesters
simulados. Ela **não comprova** que um braço, seguidor ou navegador tenha parado
fisicamente; o servidor ROS 2 deve confirmar isso. Não permite retomar uma prova
com carga incerta sem inspeção. Também não substitui os testes físicos de Ricardo
nem a confirmação de interface pelo João.

A interface facial expressiva continua programada para a última etapa.
