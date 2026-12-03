# ROSIE — Restaurant: bandeja fixa e entrega na mesa

Data: 2026-11-06 | Interaction: Salomão | Origem: `10808b7` + patch de `PickObject` (1088 testes)

## Decisão de arquitetura e pontuação

A bandeja da ROSIE **é presa ao corpo do robô**. A equipe **não pretende disputar**
o bônus de 400 pontos de bandeja destacável. A bandeja fixa serve para carregar
**1–3 itens do mesmo pedido em uma única viagem**, se houver capacidade e alcance
físico confirmados. Não presumir que isso está validado no hardware.

Conforme o Rulebook RoboCup@Home 2026, seção 7.1 Restaurant, pp. 45–48:
- Os objetos podem ser transportados individualmente ou usando bandeja.
- **Todos os itens entregues precisam ser colocados na mesa do cliente**.
- Se o cliente tirar o objeto da garra ou bandeja, existe penalidade.
- O bônus de 2 × 200 pontos é só para bandeja **destacável** e manipulada.
- Bandejas customizadas precisam passar pela inspeção do robô (p. 22).

## Sequência acordada

1. Detectar cliente, chegar à mesa, registrar sua posição.
2. Perguntar pedido de 1–3 itens e confirmá-lo, sem Wake Word na resposta.
3. Voltar ao `bar` e comunicar ao barman por TTS, aguardando fim da fala.
4. **Coletar cada item no bar e depositar na bandeja fixa**, com resultado final
   específico para a colocação na bandeja e garra vazia.
5. Só sair do bar quando os itens estiverem todos confirmados a bordo.
6. Voltar ao ponto de mesa salvo e **retirar os itens da bandeja para deixá-los
   sobre a mesa**, um a um, usando resultados finais de colocação.
7. Contabilizar cada produto entregue; concluir pedido e emitir registros.

## Importante: contrato atual do João não suporta bandeja fixa

As interfaces entregues até aqui documentam:
- `PickObject`: pega na mesa à frente e deixa na garra.
- `PlaceObject`: destino `table` ou `person` somente.
- `PickAndPlaceMany`: destino `table`, `shelf` ou `person` em superfícies próximas.

Nenhuma delas tem um comando para **colocar na bandeja presa ao próprio robô**
ou **pegar da bandeja**. Não enviar `target='tray'` a esses contratos e não
usar `target='table'` como se significasse a bandeja.

Precisaremos combinar com João como disponibilizar **duas operações reais**:

- `transfer_to_tray(menu_item, on_finished)`: pegar do bar e colocar na
  bandeja do corpo. Resultado deve trazer `success`, `placement_confirmed`,
  `item_name`, `destination='robot_tray'`, `holding=''`.
- `transfer_from_tray_to_table(menu_item, on_finished)`: com a base já parada
  na mesa do cliente, pegar da bandeja e posicionar sobre a mesa. Resultado
  deve identificar `destination='customer_table'` e `holding=''` com colocação
  confirmada.

Os nomes acima são **contrato lógico da Interaction** para planejar e testar,
**não são Actions/Services ROS 2 existentes** e não serão chamados no robô
até serem implementados, ligados e aprovados fisicamente. Adaptação final poderá
usar Actions novas ou ajustes nas existentes, desde que sem violar o contrato.

## Patch de preparação (etapa 6 corrigida)

- Cria `restaurant_tray.py`, inventário por unidade e validação estrita de
  resultados de depósito na bandeja e, futuramente, na mesa.
- Acrescenta lógica de carregamento serial de 1–3 itens, respeitando pedido
  duplicado (por exemplo, duas garrafas).
- Apenas após **todos os recibos finais confiáveis** grava
  `customer['collected']` e passa ao estado `ready_to_return_customer`.
- Respostas incertas, parada com carga e timeouts deixam a tarefa bloqueada
  em `manual_recovery` para inspeção física; não liberam outra prova.
- A integração física fica **desligada por padrão** (`tray_loading_enabled=False`)
  e **não há adapter ROS real** conectado. Sem ele, não existe movimento físico.
- A etapa 7 conectará navegação à mesa e transferências de bandeja → mesa.

## Estado do projeto / pontos a testar

- Código anterior: `10808b7` com 1050 testes; patch anterior de `PickObject`: 1088 testes.
- Migração compatível com `PickObject` + repetição global: **1121 testes simulados** em cópia local.
- Falta definir coordenadas do tabuleiro em relação à base, alcance do braço,
  altura de deposição, espaço por item, fixação e segurança contra quedas.
- A base deve estar parada nas transferências; as movimentações físicas
  exigem validação com João e inspeção da equipe.
- A branch de desenvolvimento permanece privada; `git push` nela não abre PR. A integração à `main` exige revisão e decisão explícita do usuário.

## Próximo passo

Quando o patch estiver aplicado, receber do João o contrato funcional de
bandeja fixa e integrar o adaptador ROS 2. Em seguida, fazer Restaurant 7:
navegação de volta à mesa e entrega **sobre a mesa**, com resultado verificado.
Manter os PDFs, Verbal Interaction e face conforme a prioridade combinada.
