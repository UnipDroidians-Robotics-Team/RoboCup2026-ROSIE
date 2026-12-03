# ROSIE — Restaurant: integração dos três pontos da bandeja usando Actions existentes

**Checkpoint:** 06/11/2026 — etapa após `bc531f1` (Restaurant entrega simulada, 1141 testes).

## Decisão de Salomão com João

- Bandeja **fixa ao corpo** da ROSIE. Não disputar o bônus da bandeja destacável.
- Braço alcança bar, bandeja e mesa; ajustes mecânicos sob responsabilidade da equipe.
- João define as poses reais, evitando colisões, para três pontos com os nomes **exatos**:
  `tray_point_1`, `tray_point_2`, `tray_point_3`.
- Reutilizar `PickObject` e `PlaceObject`, sem inventar uma nova Action.
- Colocar **cada** item sobre a **mesa do cliente**, não nas mãos dele.
- Os nomes são de pontos de Manipulação, NÃO são nomes de destino do mapa global.

## Protocolo de Goals previsto

| Etapa | ROS Action | Campo enviado | Condição para avançar |
|---|---|---|---|
| Pegar no bar | `/rosie/manipulation/pick_object` | `object_name=<classe reconhecida>`, `object_id=0`, `allow_base_motion=false` | `Result` final, sucesso, item e `holding` corretos |
| Colocar na bandeja | `/rosie/manipulation/place_object` | `target=tray_point_N`, `allow_base_motion=false` | `Result` final, objeto compatível, `holding=''` |
| Retirar da bandeja | `/rosie/manipulation/pick_object` | **Proposta:** `object_name=tray_point_N`, `object_id=0`, `allow_base_motion=false` | `Result` final precisa identificar e segurar o produto correto |
| Entregar na mesa | `/rosie/manipulation/place_object` | `target=table`, `allow_base_motion=false` | `Result` final, objeto correto, garra vazia |

**ATENÇÃO — único contrato ainda não comprovado:** o Goal do `PickObject` disponível na
Interaction tem `object_name`, `object_id` e `allow_base_motion`, **mas não possui
campo `source`**. A forma `object_name=tray_point_N` para retirar da bandeja é uma
**convenção proposta** que João ainda deve confirmar que o servidor entende. A
escolha da nomenclatura dos destinos por si só **não garante** esse comportamento.
Aparecer `success=True` numa Action não substitui teste real da garra e da pose.

## Implementação

- Novo `RestaurantTrayPointTransfer` faz Pick→Place para cada um dos até 3 itens.
- Um item repetido ocupa um slot distinto. A remoção segue os mesmos slots.
- O adaptador produz recibos apenas a partir de resultados finais das Actions.
- A máquina de estados existente recusa navegar com a bandeja parcialmente
  carregada e só conta uma entrega depois do `PlaceObject(target='table')`.
- Se qualquer resultado for desconhecido, cancelar ou houver objeto errado na
  garra, mantém a prova em `manual_recovery`; exige inspeção do operador.
- O registro de `PickObject`/`PlaceObject` utiliza o sistema atual de Action logs.

## Segurança: NÃO habilitar na ROSIE real automaticamente

Os parâmetros ROS 2 na inicialização da Interaction são:

- `restaurant.tray_execution_enabled`: `false` (padrão)
- `restaurant.tray_pick_source_verified`: `false` (padrão)
- `restaurant.pick_class_map`: `['']` (padrão; menu→classe)

O nó só habilita a transferência quando **ambas** as opções são `true` e o mapa
de classes é válido. NÃO ativar as opções até João confirmar que o servidor
interpreta `PickObject.object_name=tray_point_N` como **origem da bandeja**,
que `PlaceObject.target=tray_point_N` é aceito, que `table` corresponde à mesa
do cliente e que as poses e forças foram validadas fisicamente.

As interfaces de terceiros são consumidas pelos endereços ROS 2 já acordados;
não é necessário clonar o repositório do outro desenvolvedor, mas os tipos ROS 2
gerados devem estar disponíveis no ambiente em execução.

## Próximo passo

Confirmar com João o protocolo do `PickObject` para recuperar o objeto de um
slot, executar validação física controlada e fechar relatórios automáticos.
A face da ROSIE permanece na última etapa do planejamento.
