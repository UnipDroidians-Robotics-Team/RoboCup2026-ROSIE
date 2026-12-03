# ROSIE — Restaurant: bandeja fixa e coleta por ID

**Data:** 06/11/2026 · **Etapa 16** · Continuação da etapa 15 (`ee76b6f`).

## Contrato acordado com João

- Reutilizamos `/rosie/manipulation/pick_object` e `/rosie/manipulation/place_object`.
- Os **destinos fixos** da bandeja são `tray_point_1`, `tray_point_2` e `tray_point_3`.
- João implementa as poses e o vínculo **ID do objeto ↔ última posição** em Manipulação. Não exigimos câmera visualizando a bandeja.
- A Interaction conserva o **ID numérico positivo informado no Result do primeiro PickObject**, a classe reconhecida e o slot ocupado. Produtos repetidos precisam ter IDs distintos.
- A retirada é `PickObject(object_name=<classe>, object_id=<ID>)`. **Não** usar `object_name=tray_point_N`.
- A entrega é sempre `PlaceObject(target="table")`, com resultado confirmado e garra vazia.

## Diferença entre identificadores

`obj_1` era um exemplo conversacional. Na interface ROS 2 atualmente consumida, `PickObject.Goal.object_id` é um **inteiro**, não uma string. O `object_id` textual publicado em `/rosie/vision/objects` é independente e **não pode ser convertido arbitrariamente**. A fonte do ID para a bandeja é o campo `object_id` do **Result de PickObject**.

## Sequência implementada

1. **Bar:** `PickObject(object_name="bottle", object_id=0, allow_base_motion=false)`. A Manipulação seleciona uma instância, devolvendo, por exemplo, `object_id=41` no Result final.
2. **Bandeja:** `PlaceObject(target="tray_point_1", allow_base_motion=false)`. Após sucesso e confirmação de garra vazia, registrar `(tray_point_1, produto, bottle, 41)`.
3. Repetir para os outros itens até completar os três pontos, sem reutilizar IDs ou posições ocupadas.
4. Somente após confirmar **todos** os itens, usar Navigation para voltar à mesa previamente cadastrada.
5. **Retirada:** `PickObject(object_name="bottle", object_id=41, allow_base_motion=false)`. O servidor do João localiza a última posição de `41`.
6. **Mesa:** `PlaceObject(target="table", allow_base_motion=false)`; só retirar a unidade do inventário e contabilizar entrega depois do Result final consistente.

## Proteções mantidas

- Sem ID válido no primeiro PickObject: **não depositar no slot**; recuperação manual.
- ID duplicado enquanto já estiver na bandeja: **não depositar**, recuperar manualmente.
- Resultado de retirada com ID incorreto, classe incorreta, falha ou cancelamento: não iniciar PlaceObject na mesa.
- Resultado de colocação com classe incompatível, garra ocupada ou ID contraditório quando fornecido: não confirmar a transferência.
- Só registrar conclusão de um pedido depois de **todos os produtos confirmados sobre a mesa**, nunca entregues na mão.
- Sem ações paralelas nem resultado inferido a partir de aceitação do Goal.

## Ativação física: desligada por padrão

A Interaction requer **ambos** os parâmetros definidos como `true` e um `restaurant.pick_class_map` válido:

- `restaurant.tray_execution_enabled` (padrão `false`)
- `restaurant.tray_object_id_verified` (padrão `false`)

O parâmetro anterior `restaurant.tray_pick_source_verified` (protocolo de `object_name=tray_point_N`) **não deve ser usado**. O novo identificador deixa explícita a confirmação de busca por ID.

Existe um exemplo seguro em `ros2/interaction_pkg/config/restaurant_params.example.yaml`, com ambos os flags `false`.

Quando a equipe tiver confirmado e testado fisicamente o servidor de João, pode configurar um YAML e apontá-lo na inicialização por `ROSIE_RESTAURANT_PARAMS=/caminho/absoluto/config.yaml` antes de `ros2 launch rosie_interaction interaction.launch.py`. O launch aplica esse YAML **apenas ao nó Interaction**. Um caminho inexistente causa erro explícito no launch.

**Ainda não habilitar os parâmetros nos testes reais** sem validação de alcance configurado, posições, forças, armazenamento do ID, reconhecimento da mesa e procedimento de parada de emergência. Aprovação da interface não equivale à validação física.

## Validações desta etapa

Teste unitário/integração simulada de: IDs distintos (mesma classe), três slots, picks por ID, resultado incompatível, falha em PlaceObject, cancelamento, inventário conservador e uso do protocolo do Goal efetivo.

O teste simulado **não** garante que o servidor real de João guarda e resolve o último ponto do ID. Este contrato precisa ser validado com João em bancada e posteriormente na ROSIE.

## Próximas tarefas obrigatórias

1. João disponibilizar servidor com a atualização da posição por ID e validar pick de `tray_point_N` por ID.
2. Ricardo fornecer Action/Service para giro de 180° do Personal Recognition.
3. Validar as cinco provas com hardware/áudio e fazer apenas correções funcionais.
4. Revisão geral e PR para `main`.

**Face:** responsabilidade de Ricardo; a Interaction fornece eventos de fala conforme necessário.
