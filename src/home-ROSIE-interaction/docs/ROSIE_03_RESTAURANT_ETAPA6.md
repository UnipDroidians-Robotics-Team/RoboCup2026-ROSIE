# ROSIE — Restaurant, etapa 6: coleta controlada

Data do checkpoint: 06/11/2026. Responsável pela Interaction: Salomão.

## Contexto consolidado

- Base: `feature/interaction-intents`, commit `10808b7`, 1.050 testes automatizados aprovados.
- O commit posterior `05ca5b5` adicionou a documentação de continuidade e foi enviado ao remoto privado pelo operador. Este patch de código não altera esses arquivos.
- Etapas 1–5: registrar `bar` pelo TF/AddLocation, detectar cliente com `ApproachRaisedHand`, registrar ponto da mesa, obter/confirmar pedido de 1–3 itens sem Wake Word, voltar ao `bar`, anunciar ao barman depois do Result da navegação e aguardar o TTS terminar.
- Etapa 6: solicitar **um** `PickObject` e verificar `Result.success`, `object_name` e `holding` antes de registrar qualquer objeto coletado.

## Decisão arquitetural importante

O contrato fornecido pelo João documenta que `PickAndPlaceMany` pega e deixa diversos objetos **no mesmo móvel ou em móveis próximos**. Não é o transporte de três produtos pela arena. `PickObject` deixa **um item na garra** para transporte posterior por Navegação e entrega usando `PlaceObject`.

Portanto, a etapa 6 coleta só a primeira unidade do pedido. Um pedido de três unidades **NÃO está concluído** após este passo. A etapa 7 terá de registrar cada entrega e resolver viagens adicionais ou um suporte de transporte fisicamente validado. Não atribuir status de pedido servido antes dos Results reais de entrega.

## Parâmetros ROS 2 — seguros por padrão

- `restaurant.auto_pick = false`: o braço não é acionado automaticamente após o anúncio ao barman.
- `restaurant.pick_class_map = [""]`: sem mapeamento pré-aprovado não é permitido pedir a pega.
- `restaurant.pick_allow_base_motion = false`: desabilita ajustes da base durante a pega até os testes físicos de segurança.
- Exemplo apenas para simulação: `restaurant.pick_class_map = ["bottle=bottle", "apple=apple"]`. O lado esquerdo é o nome no cardápio; o direito é a classe YOLO conforme as Actions de Manipulação.
- O `object_id` passado ao PickObject permanece **0** (escolha por classe feita pelo servidor); não converter o `object_id` textual do tópico da Visão em inteiro. O João documentou `track_id` como inteiro apenas se houver seleção validada de um objeto específico.

O exemplo `Coca-Cola=bottle` é tecnicamente possível, mas **não comprova a marca** de uma garrafa; só uma identificação de produto específica ou conferência humana resolve isso.

## Comportamento validado por testes simulados

1. A coleta não começa antes do TTS do barman terminar.
2. Aceite da Action e feedback `carrying` **não** confirmam coleta.
3. Só Result final com sucesso, classe esperada e gripper `holding` correspondente registra uma unidade.
4. Cancelamento e timeout durante a Action aguardam o resultado terminal.
5. Falha sem produto confirmado é registrada como falha.
6. Resultado desconhecido, gripper com item inesperado ou cancelamento com carga entram em `manual_recovery`; a seleção da prova fica bloqueada. A recuperação requer parar fisicamente a ROSIE, inspecionar a garra e reiniciar a Interaction de modo controlado. Não enviar outros movimentos automaticamente.
7. `restaurant.auto_pick=false` mantém o estado `ready_to_collect` e não solicita movimento físico.

## Pendências de hardware/competição

- Confirmar o nome das classes dos produtos oficiais com Ricardo/João e a disposição da bancada para pega segura (~1 m, de frente para o móvel).
- Testar a Action `/rosie/manipulation/pick_object` com segurança física; manipulação pode requerer ajuste da base.
- Confirmar que o barman preparou e posicionou o item antes de liberar `auto_pick`.
- Validar a diferença entre produto de cardápio e classe YOLO, especialmente marcas.
- Etapa 7: navegar à mesa registrada, executar `PlaceObject`, validar entrega, retornar ao bar para os demais itens, lidar com resultados parciais.
- Continuar procedimento das demais provas; PDFs/registro e escuta adaptativa pendentes conforme checklist geral; microfone oficial ainda depende de validação.
- Revisão final e PR para `main` somente após testes, nunca por automatismo do ChatGPT.
- Face na Raspberry Pi segue sendo **a última etapa**.

## Para retomar em outra conversa

Anexar ZIP do repositório atualizado, conferir branch/commit com `git status --short --branch && git log -3 --oneline`, executar `PYTHONPATH=ros2/interaction_pkg python3 -m unittest discover -s ros2/interaction_pkg/test -p 'test_interaction*.py' -q`, ler os arquivos `docs/ROSIE_00_RETOMADA.md`, `docs/ROSIE_01_DECISOES.md`, `docs/ROSIE_02_CHECKLIST.md` e este documento; continuar da **etapa 7 do Restaurant** após aplicar/commitar a etapa 6.
