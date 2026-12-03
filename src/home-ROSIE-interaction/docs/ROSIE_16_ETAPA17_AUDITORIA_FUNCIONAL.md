# ROSIE Interaction — Etapa 17: auditoria funcional do desenvolvimento teórico

> Atualização de 19/11/2026 — Navigation and Follow Me: a configuração de WP3/TF
> mencionada neste histórico foi substituída pela parada indicada pelo operador,
> seguida de confirmação terminal da Action. Os pontos cadastrados agora são
> entrada, WP1, WP2 e saída. Consulte o fluxo vigente em
> [ROSIE_FLUXOS_REGULAMENTO.md](ROSIE_FLUXOS_REGULAMENTO.md#navigation-and-follow-me--páginas-3840).

**Base auditada:** `feature/interaction-intents`, `6502ae2` (`feat: track fixed tray items by manipulation object ID`), ZIP recebido em 06/11/2026.
**Escopo:** somente `rosie_interaction`; sem intervenções em Face, Navigation, Vision ou Manipulation.
**Conclusão desta revisão:** interfaces locais e fluxos simulados inspecionados; **nenhuma prova está homologada fisicamente**. O congelamento teórico e a branch de testes ainda não estão autorizados.

## 1. Execução reproduzida

- Suíte original no snapshot: **1.340 testes, sem falhas** no ambiente de auditoria.
- Após o patch de autorização controlada do Object: **1.350 testes, sem falhas** no mesmo ambiente.
- Executor da auditoria: Python **3.13**; análise sintática dos 121 arquivos Python do pacote com gramática **3.10** aprovada. **Não** houve `colcon build`, ROS 2 Humble ou ações ROS 2 reais neste ambiente.
- Condicionais `skipUnless` dependem de pacotes instalados: a contagem de *skips* não é necessariamente a mesma da máquina do usuário (checkpoint informado: 1.335 passam, 5 skips).
- O ZIP contém `.git`, com HEAD `6502ae2`; ao extrair, o script `tools/rosie_preflight.py` perde o bit executável (100755 → 100644), **sem diferença de conteúdo**. Não incluir esse modo alterado no commit.

## 2. Cinco provas: rastreio do fluxo e parecer

| Prova | Fluxo conferido no código | Limite concreto / dependência | Parecer |
|---|---|---|---|
| **Navigation and Follow Me** | Porta liberada pelo início do procedimento; WP1 → WP2 → apresentação do operador → `RegisterPerson` → `FollowPerson` → parada confirmada → verificação espacial WP3 → retorno WP2 → saída. FSM `navigation_follow_procedure.py`, executor `navigation_follow_executor.py`. | WP1, WP2, WP3 e saída precisam ser definidos na arena; `ResolveLocation`/TF, Follow/Stop, botão e condições de porta dependem de integração. O início **substitui temporariamente** a detecção automática da porta. | **Teórico implementado; validação real pendente**. |
| **Personal Recognition** | Saudação, seleção de operador visível, cadastro, anúncio, espera de 60 s, estado `ready_to_turn`, identificação por frame novo, `CountPeople`, JPEG/PDF anotado. FSM e executor `personal_recognition_*`. | **Contrato recebido e conectado no Patch 3:** Action `/spin` Nav2 Humble, 180°/30 s, somente resultado terminal avança. Foto final da multidão com BB/IDs, espaço seguro para giro e hardware demandam validação. | **Teórico integrado em simulação**; giro real ainda não homologado. |
| **Object Recognition and Manipulation** | `NavigateToLocation` → `SubmitEvidence` com JPEG anotado → objetos/classes aprovados → `PickAndPlaceMany` → conferência de Result, contagem e relatório. FSM `object_manipulation_procedure.py`, executor correspondente. | `collection_location` inicia vazio; `auto_transfer=false`; `allowed_classes` inicia sem classe aprovada. **Falha de fluxo corrigida na Etapa 17:** com transferência manual, o software dizia aguardar autorização mas não oferecia Service público para liberá-la. Sem whitelist e JPEG, a nova autorização falha fechada. Teste físico, classes oficiais e posição de entrega ainda pendentes. | **Teórico condicionado, seguro por padrão**; patch de autorização simulado. |
| **Restaurant** | TF e `AddLocation` para bar/mesa, `ApproachRaisedHand`, pedido de 1–3 unidades, confirmação, ida ao bar, anúncio, `PickObject` por classe, `PlaceObject` nos três slots, retorno à mesa, retirada pelo ID numérico e `PlaceObject(target="table")`, relatório. FSM e executor `restaurant_*`. | `restaurant.tray_execution_enabled` e `restaurant.tray_object_id_verified` permanecem `false`. João deve validar servidor da última posição por ID numérico único, garra vazia e slots físicos. **Não ativar** com base apenas em testes simulados. | **Teórico implementado, transferência física bloqueada**. |
| **Verbal Interaction** | Serviço/launch selecionam sessão **sem quinta FSM**; até 6 questões, sessão de 300 s, resposta Qwen, logs SQLite e PDF; STT sem Wake Word durante sessão. | A janela de 10 s medida pela aplicação começa **após receber o texto de STT**, e não inclui integralmente captação/Whisper, enfileiramento ou TTS; validar com microfone e relógio externo. Correção da resposta depende dos juízes. | **Teórico implementado; prazo físico de resposta não homologado**. |

## 3. Launches, serviços e parâmetros

**Launch principal:** `ros2 launch rosie_interaction interaction.launch.py`. Inicializa `llama-server` (Qwen3), `tts_node`, `interaction_node`, `stt_node`. Exige `ROSIE_LLAMA_DIR` e modelo em `ROSIE_QWEN_MODEL` ou no caminho padrão. `ROSIE_TTS_PYTHON` configura o ambiente do Piper.

**Os cinco launches de prova** (`navigation_follow`, `personal_recognition`, `object_manipulation`, `restaurant`, `verbal_interaction`) iniciam exclusivamente `procedure_request` via `std_srvs/srv/Trigger`; **não** criam uma segunda instância de Whisper, Piper ou Qwen.

| Área | ROS 2 / parâmetros relevantes no código |
|---|---|
| Controle | `/rosie/interaction/start_<prova>`, `/rosie/interaction/stop_procedure`, `/rosie/interaction/procedure_status` — `std_srvs/srv/Trigger`; nova autorização explícita: `/rosie/interaction/authorize_object_transfer` — `Trigger`. |
| Fala | `/rosie/interaction/text`, `/say`, `/transcript`, `/speech_finished`, `/expect_response`, `/verbal_active` — `std_msgs/String`; `/speaking` — `std_msgs/Bool`. |
| Navigation | `/rosie/navigation/navigate_to_location` (`NavigateToLocation`), `/rosie/world/resolve_location` (`ResolveLocation`), `navigation_follow.waypoint_1`, `.waypoint_2`, `.waypoint_3`, `.exit_location`, `.wp3_tolerance_m`, `.base_frame`, `.resolve_service`. |
| Vision | `/rosie/vision/persons`, `/rosie/vision/objects` — JSON em `std_msgs/String`; Actions `FollowPerson`, `RegisterPerson`, `FindObject`, `ApproachRaisedHand`; Services `StopFollowing`, `CountPeople` e `CountObject`. |
| Object | `/rosie/manipulation/pick_and_place_many` (`PickAndPlaceMany`), `object_manipulation.collection_location`, `.delivery_target`, `.auto_transfer`, `.allowed_classes`. |
| Restaurant | `/rosie/world/add_location` (`AddLocation`), `PickObject`, `PlaceObject` e *guards* `restaurant.tray_execution_enabled` / `restaurant.tray_object_id_verified`; `bar_location`, `add_location_service`, `map_frame`, `base_frame`, `table_prefix`, `menu_items`, `pick_class_map`. |
| Evidence | `/rosie/interaction/submit_evidence` (`rosie_evidence_interfaces/srv/SubmitEvidence`), `/rosie/interaction/export_reports` (`Trigger`). Interface própria declara `sensor_msgs/CompressedImage`. |

**Parâmetros/configuração:** o launch principal só injeta YAML quando a variável `ROSIE_RESTAURANT_PARAMS` aponta para um arquivo existente; esse YAML tecnicamente pode configurar outros parâmetros do nó Interaction, mas o exemplo versionado cobre apenas Restaurant. `navigation_follow` e `object_manipulation` têm parâmetros obrigatórios vazios por padrão; preparar YAML de arena **sem inventar nomes nem habilitar movimentos prematuramente**. O pacote instala arquivos `config/*.yaml` e `launch/*.launch.py` por `setup.py`.

**Limite da auditoria de contratos:** os pacotes externos `rosie_map_interfaces`, `rosie_interfaces` e `rosie_manipulation_interfaces` não vieram no ZIP. Foram verificados seus nomes, imports, campos consumidos e testes simulados locais, **não a definição real de cada Action/Service nem a disponibilidade na rede ROS**. Use o `tools/rosie_preflight.py --profile competition` quando os nós reais estiverem disponíveis.

## 4. Patch incremental da Etapa 17

Problema reproduzível: depois de uma imagem anotada aceita com `object_manipulation.auto_transfer=false`, a FSM entrava em `ready_to_transfer` e dizia que aguardaria autorização, mas `_start_transfer()` só era chamado pelo caminho automático. O procedimento não dispunha de comando de aprovação.

Solução circunscrita a Interaction:

1. `ObjectManipulationExecutor.authorize_transfer()` libera **uma única** solicitação de transferência somente com prova ativa, estado `ready_to_transfer`, classes pré-aprovadas, sem Action ativa, sem cancelamento e com `auto_transfer=false`.
2. Novo Service `/rosie/interaction/authorize_object_transfer` (`std_srvs/srv/Trigger`) em `InteractionNode`, com falha segura fora da prova e registro de evento quando aceita.
3. Testes cobrem antes/depois de JPEG, rejeição de duplicidade, whitelist vazia, Action ocupada, cancelamento e rota do Service. **Nenhum acionamento de hardware foi feito**.

Uso *apenas quando Manipulation estiver aprovada para testes controlados* e o JSON/JPEG anotado já tiver colocado a prova em `ready_to_transfer`:

```bash
ros2 service call /rosie/interaction/procedure_status std_srvs/srv/Trigger '{}'
ros2 service call /rosie/interaction/authorize_object_transfer std_srvs/srv/Trigger '{}'
```

Resposta `success=true` significa **solicitação de Action enviada**, não conclusão de manipulação.

## 5. Pendências e critério de encerramento

- **Contrato de Ricardo recebido em 06/11/2026:** `/spin` (`nav2_msgs/action/Spin`); giro positivo de 180° = `3.1415927` rad, `time_allowance.sec=30`. O Patch 3 conecta a Action à FSM Personal Recognition; manter validação de resultado terminal/cancelamento e testar o giro real com Ricardo antes da homologação. Face permanece fora do escopo.
- **Aguardar João** validar `PickObject.Result.object_id > 0`, instâncias únicas, `PlaceObject` e última posição; só depois abrir os dois *guards* de Restaurant na configuração aprovada.
- Preparar parâmetros reais de arena e classes oficiais; validar `target_lost`, botão físico, ações reais, áudio e PDFs de multidão.
- Atualizar README histórico na **Etapa 18**, que ainda descreve predominantemente `rosie_face` e não reflete o pacote Interaction atual. Documentar instalação, comandos, parâmetros, recuperação e limites.
- Rodar testes no alvo Ubuntu 22.04 / Python 3.10 / ROS 2 Humble. Confirmar status da branch e resultados antes de commit/push.
- **Somente após Etapa 18**: criar tag `interaction-theory-rc1` e branch `test/interaction-field-validation`; Draft PR para `main` sem merge prematuro.

### Testes locais

```bash
PYTHONPATH=ros2/interaction_pkg python3 -m unittest discover \
  -s ros2/interaction_pkg/test -p 'test_interaction*.py' -q
```

## 6. Adendo posterior — contrato confirmado para giro (Patch 3)

Ricardo confirmou a interface `/spin` (`nav2_msgs/action/Spin`) do Nav2 Humble:
`target_yaw` em radianos (positivo: anti-horário; negativo: horário),
`time_allowance` (30 s para 180°), feedback `angular_distance_traveled`.
A versão Humble da mensagem de resultado contém `total_elapsed_time`;
**somente `GoalStatus.STATUS_SUCCEEDED` confirma o giro**. Em versões com
`error_code`, ele também deve ser `0`. `STATUS_CANCELED` ou `STATUS_ABORTED`
não são sucesso. A implementação mantém o procedimento bloqueado enquanto a
Action estiver ativa, inclusive após cancelamento solicitado.

A FSM existente recebe a solicitação automaticamente após os 60 s oficiais,
não existe nova FSM ou controle de giro manual separado. O cliente é acionado
somente pela prova Personal Recognition; a Action não é executada pelos testes
unitários (que usam dublês). Confirmar no robô `ros2 action list -t` e o campo
`ros2 interface show nav2_msgs/action/Spin`, com Nav2 ativo. Depois, testar
**com área livre, supervisão e liberação de Ricardo**. Não experimentar giros
remotos antes da branch dedicada a testes físicos.
