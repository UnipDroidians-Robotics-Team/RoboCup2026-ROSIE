# ROSIE Interaction — Guia de inicialização e operação

**Equipe:** UnipDroidians Robotics Team  
**Repositório:** `home-ROSIE-interaction`  
**Referência:** versão teórica `interaction-theory-rc1`, integrada na `main` pelo PR #10; testes práticos na branch `test/interaction-field-validation`.  
**Ambiente assumido:** Ubuntu 22.04, ROS 2 Humble, workspace compilado, modelos/bibliotecas de Qwen3, Whisper e Piper já instalados. **Este documento não ensina a instalar ROS 2, Nav2 ou componentes externos.**

**Caminhos por dispositivo:** no **NUC**, a raiz do workspace é `$HOME/ROSIE` e o repositório está em `$HOME/ROSIE/src/home-ROSIE-interaction`. **Todos os comandos abaixo usam o caminho do NUC.** No PC de desenvolvimento do Salomão, a raiz continua sendo `$HOME/UnipDroidian/Home/ROSIE` (repositório em `.../src/home-ROSIE-interaction`); adapte os caminhos ao operar nesse computador.

> **Segurança:** iniciar a infraestrutura de voz não é o mesmo que iniciar uma prova. Os comandos de seleção de provas podem disparar navegação, visão ou manipulação assim que os servidores estiverem disponíveis. Só os execute com ambiente e robô liberados para teste. A Face é responsabilidade de Ricardo e **não é inicializada por este guia**.

## Voz distribuída: NUC + Whisper e Qwen na Pandora

### Qwen3-1.7B na Pandora — configuração atual

A equipe trocou o servidor da Pandora para **Qwen3 1.7B**. O padrão dos launches
agora é `Qwen3-1.7B-Q4_K_M.gguf`, preservando a seleção explícita de outro
arquivo por `ROSIE_QWEN_MODEL`. O modelo 4B anterior não é apagado.

A Interaction mantém os mesmos prompts, respostas curtas em inglês,
`enable_thinking=false`, limites de tempo e contexto configurado no launch.
Não é necessário alterar os procedimentos de recepção nem reinstalar o Whisper.
A troca não garante a mesma qualidade: validar comandos e respostas no robô.

No Bash do NUC, mantenha:

```bash
export ROSIE_PANDORA_HOST="192.168.0.30"
export ROSIE_QWEN_ON="pandora"
export ROSIE_QWEN_SERVER_PORT="8080"
export ROSIE_QWEN_MODEL="Qwen3-1.7B-Q4_K_M.gguf"
```

**O modelo efetivamente usado é o carregado pelo servidor na Pandora.**
A variável no NUC não muda os pesos remotos, não os baixa e não reinicia o serviço.
No NUC, o modo remoto não exige GGUF nem binário llama-server local.
Se o nome/quantização do arquivo instalado na Pandora for diferente, use seu
caminho real na configuração do servidor; o cliente HTTP permanece compatível.

Com os serviços remotos ativos, ambos os comandos continuam válidos:

```bash
cd ~/ROSIE
source install/setup.bash
# EMEET:
ros2 launch rosie_interaction interaction_nuc_emeet.launch.py
# Ou, em vez do EMEET, o microfone antigo:
# ros2 launch rosie_interaction interaction_nuc.launch.py
```

Para retorno deliberado ao 4B, selecione seu arquivo na máquina que serve Qwen.
`tools/install_qwen4b.sh` é o instalador histórico específico do 4B, não do 1.7B.
`ROSIE_QWEN_ON=nuc` continua sendo uma escolha explícita para execução local.

### Inicialização distribuída

Para a arquitetura com Whisper na Pandora, use **`interaction_nuc.launch.py`**
no NUC. Os nomes antigos `interaction.launch.py` e `interaction_vad.launch.py`
agora encaminham para esse mesmo launch. Nenhum deles inicia Whisper no NUC
nem inicia remotamente o serviço da Pandora.

Depois de adicionar os launch files novos ao workspace, instale-os uma vez:

```bash
cd ~/ROSIE
source /opt/ros/humble/setup.bash
colcon build --packages-select rosie_interaction --symlink-install
source install/setup.bash
```

Com Whisper e Qwen já iniciados na Pandora, execute no NUC:

```bash
cd ~/ROSIE
source install/setup.bash
ROSIE_PANDORA_HOST=192.168.0.30 ROSIE_QWEN_ON=pandora \
ros2 launch rosie_interaction interaction_nuc.launch.py
```

Esse launch envia áudio a `http://192.168.0.30:8091/inference` e consultas Qwen
a `http://192.168.0.30:8080/v1/chat/completions`. Não inicia Qwen localmente. Ele seleciona diretamente o
Python do venv do Silero; não precisa montar `VAD_SITE` manualmente.
O Bash do NUC deve fornecer `ROSIE_TTS_PYTHON` e `ROSIE_TTS_VOICE`.
`ROSIE_LLAMA_DIR` só é necessário para o modo local explícito. O modelo Whisper é selecionado **na Pandora**, por
`ROSIE_WHISPER_MODEL`; defini-lo apenas no NUC não troca o modelo remoto.

Na Pandora, `interaction_pandora.launch.py` requer `ROSIE_WHISPER_DIR`
apontando para a instalação local do whisper.cpp, compilada com CUDA para
usar GPU. O launch sozinho não garante que CUDA esteja disponível.
O transporte de áudio/texto desse serviço é HTTP. Isso não elimina o ROS 2
entre máquinas para Vision, Navigation ou Manipulation quando esses
subsistemas forem executados em outro computador.

## 1. Inicialização da Interaction no NUC (terminal A)

Com Whisper e Qwen já ativos na Pandora:

```bash
cd "$HOME/ROSIE"
source /opt/ros/humble/setup.bash
source install/setup.bash
export ROSIE_QWEN_ON="pandora"
export ROSIE_PANDORA_HOST="192.168.0.30"
ros2 launch rosie_interaction interaction_nuc.launch.py
```

O NUC mantém microfone, Silero, filtro de wake word, cliente HTTP do Whisper,
Interaction, Qwen (quando `ROSIE_QWEN_ON=nuc`) e TTS. O Python do Silero é
selecionado pelo launch, sem precisar de `VAD_SITE` ou de alterar `PYTHONPATH`.

`ROSIE_WHISPER_DIR`, `ROSIE_WHISPER_MODEL`, threads e bibliotecas do Whisper
pertencem somente ao servidor na Pandora. O cliente não abre modelos locais e
não faz fallback para `whisper-stream` quando a rede falha. Os erros HTTP são
registrados e a escuta continua para as próximas falas.

Para parâmetros de arena, continue usando `ROSIE_RESTAURANT_PARAMS`; para outra
pasta de relatórios, `ROSIE_REPORT_DIR`. Os demais parâmetros de áudio, VAD,
cooldown e regras das provas permanecem os mesmos.

## 2. Preparar outro terminal (terminal B)

Deixe o terminal A com o launch em execução. Em qualquer terminal usado para consultar ou ativar funções, execute o bloco abaixo. **Se os ambientes ROS 2 e o workspace já estão automatizados no `~/.bashrc`, pode executar diretamente o `ros2 service call`**:

```bash
cd "$HOME/ROSIE"
source /opt/ros/humble/setup.bash
source install/setup.bash

ros2 service call /rosie/interaction/procedure_status std_srvs/srv/Trigger '{}'
```

O comando acima **consulta** a prova selecionada, sem iniciar movimento.

### 2.1 Verificações sem acionar provas

```bash
ros2 node list
ros2 service list -t
ros2 topic list -t
ros2 action list -t
ros2 pkg executables rosie_interaction
```

Na raiz do repositório, com nós e servidores da equipe ligados, executar a inspeção de contratos (somente leitura):

```bash
cd "$HOME/ROSIE/src/home-ROSIE-interaction"
python3 tools/rosie_preflight.py --profile competition --check-qwen \
  --json-out /tmp/rosie_preflight_competition.json
```

`PASS` significa interface descoberta com o tipo esperado; não comprova movimento real nem qualidade da fala. Outros módulos desligados podem causar `MISSING`, sem indicar defeito na Interaction.

A integração com Vision usa o pacote `rosie_vision_interfaces`, que precisa estar
compilado e carregado também no computador do Interaction. O cadastro usa a
action `/rosie/person/register` (`rosie_vision_interfaces/action/RegisterPerson`).
As demais actions usadas são `/rosie/vision/follow_person`,
`/rosie/vision/find_object` e `/rosie/vision/approach_raised_hand`; os serviços
são `/rosie/vision/stop_following`, `/rosie/vision/count_people` e
`/rosie/vision/count_object`. O launch de voz não inicia os servidores da Vision.

Para conferir os tipos gerados instalados, os campos das mensagens e a
serialização sem iniciar DDS, câmera ou movimento:

```bash
cd "$HOME/ROSIE"
source install/setup.bash
cd src/home-ROSIE-interaction
python3 -m pytest -q ros2/interaction_pkg/test/test_interaction_vision_installed_contract.py
```

Esse teste usa mensagens ROS reais e transporte simulado. Em ambiente sem as
interfaces instaladas, os casos correspondentes aparecem como `skipped`, o que
não valida a integração. Para verificar servidores ativos, use o preflight acima.

## 3. Iniciar cada uma das cinco provas (terminal B)

**Pré-requisito:** launch principal do terminal A ativo, nenhuma outra prova selecionada, contratos e parâmetros da prova conferidos, parada de emergência acessível e equipe ciente. **Use somente um launch de prova por vez.** Esses launches iniciam um cliente breve (`procedure_request`) que solicita a seleção da prova; eles não lançam um segundo Qwen/Whisper/Piper.

| Prova | Comando |
| --- | --- |
| Navigation and Follow Me | `ros2 launch rosie_interaction navigation_follow.launch.py` |
| Personal Recognition | `ros2 launch rosie_interaction personal_recognition.launch.py` |
| Object Recognition and Manipulation | `ros2 launch rosie_interaction object_manipulation.launch.py` |
| Restaurant | `ros2 launch rosie_interaction restaurant.launch.py` |
| Verbal Interaction | `ros2 launch rosie_interaction verbal_interaction.launch.py` |

**Início por voz:** diga o chamado e o comando juntos, sem uma pausa longa.
Os nomes completos continuam aceitos; os atalhos abaixo evitam frases extensas.

| Prova | Frase em inglês |
| --- | --- |
| Verbal Interaction | “Rosie, start verbal.” |
| Personal Recognition | “Rosie, start personal.” |
| Navigation and Follow Me | “Rosie, start navigation.” |
| Object Recognition and Manipulation | “Rosie, start objects.” |
| Object Recognition Only (sem garra) | “Rosie, start object recognition.” |
| Restaurant | “Rosie, start restaurant.” |
| Restaurant Assisted (bandeja, sem braço) | “Rosie, start restaurant assisted.” |

Também são aceitos pedidos como “Rosie, please start verbal” e
“Rosie, could you start verbal?”. Para encerrar, use “Rosie, stop verbal”
(ou o nome da outra prova) ou “Rosie, stop the task”. Um pedido de parada
com nome diferente da prova ativa não encerra a prova atual.

Pontuação inserida pelo Whisper dentro de um comando conhecido é tolerada:
“Rosie, please stop. Verbal.” também encerra a Verbal. Todas as palavras são
preservadas na validação: negações, nomes desconhecidos e comandos compostos
não são convertidos em uma ordem válida. O chamado continua obrigatório nas
perguntas da Verbal; respostas contextuais mantêm suas regras anteriores.

No backend Silero/Whisper, apenas um trecho pode estar admitido para
transcrição, incluindo a chamada HTTP em andamento. Novos trechos completos
são descartados enquanto esse trecho estiver pendente ou sendo transcrito;
não ficam esperando para execução posterior. O limite de frescor de três
segundos antes de iniciar a chamada permanece; ele não limita a duração da fala.
Ao começar o TTS ou mudar o modo Verbal, o áudio anterior é invalidado,
inclusive um resultado do Whisper que termine depois do TTS. O encerramento
do processo não drena a fila. Os descartes aparecem no log `[VAD]`.

Essa política evita executar comandos antigos, mas, sob sobrecarga, pode
descartar uma pergunta válida. Ela não separa vozes e não garante o prazo de
dez segundos. O Silero continua capturando enquanto o Whisper trabalha,
respeitando o bloqueio existente durante TTS e cooldown.

Tentativas explícitas de controle com nome não reconhecido, como “start
variables”, pedem a repetição do nome: não são encaminhadas à classificação,
não iniciam navegação e não contam como perguntas da Verbal Interaction.
Isso não corrige palavras trocadas pelo Whisper nem identifica toda frase
corrompida como comando.

Esses comandos são tratados diretamente, sem classificação do Qwen. Se o
Whisper juntar fala anterior, a recuperação exige “Rosie/Rose” em uma nova
frase ou linha, seguido de um comando completo de início. Nomes distorcidos ou
comandos incompletos não são adivinhados. As proteções de tarefa ativa e robô
ocupado continuam valendo.

**Alternativa equivalente via Service ROS 2** (exemplo: iniciar a prova Verbal):

```bash
ros2 service call /rosie/interaction/start_verbal_interaction std_srvs/srv/Trigger '{}'
```

Os serviços das demais provas seguem `/rosie/interaction/start_navigation_follow`, `start_personal_recognition`, `start_object_manipulation`, `start_restaurant` e `start_restaurant_assisted`, todos `std_srvs/srv/Trigger`.

**Atenção:** a confirmação de um Service indica seleção/solicitação, **não** o sucesso de uma Action física. Verbal Interaction aceita seis perguntas dentro de uma sessão de até cinco minutos, exigindo “Rosie” junto de cada pergunta; as outras provas usam suas condições normais de escuta.

Ao encerrar as seis perguntas, a ROSIE aguarda o evento de fim da reprodução
da última resposta e anuncia uma vez: “Verbal Interaction is complete. All six
questions have been processed.” Se a última pergunta ficou sem resposta e não
há fala pendente, o anúncio é imediato. O limite de tempo usa uma mensagem
própria. A parada manual mantém sua confirmação, sem anúncio automático extra.
“Processed” indica perguntas processadas, não respostas julgadas corretas.

Perguntas usuais de identidade, como “Who created you?”, “What is your name?”
e “Where are you from?”, usam diretamente `rosie_identity.py`, inclusive na
Verbal: ROSIE, equipe UnipDroidians, UNIP em São José dos Campos, São Paulo,
Brasil. Dados pessoais não cadastrados recebem uma resposta de desconhecimento.
Conhecimentos gerais continuam usando Qwen, com os fatos de identidade no
contexto; isso não garante a correção de toda resposta gerada.

Fluxos completos, participação do operador e parâmetros por prova: [ROSIE_FLUXOS_REGULAMENTO.md](ROSIE_FLUXOS_REGULAMENTO.md). Em Verbal Interaction ativa, Rules, Rosen, Rosey, Rossie e Rozzy também são aceitos como variantes iniciais de Rosie; fora dela permanecem os aliases anteriores.

### Início de tarefas por botão

O botão deve publicar **uma mensagem por clique** no tópico
`/rosie/interaction/start_task`, tipo `std_msgs/msg/String`.
O conteúdo é somente o identificador da tarefa, sem wake word e sem `start`:

Quando o início é aceito, a ROSIE **anuncia a tarefa recebida e continua sua
execução**, usando a mesma fala e sequência da ativação por voz. Por exemplo,
`human` anuncia “I'm starting the Human Robot Interaction task.” e
`human_assisted` anuncia “I'm starting the assisted Human Robot Interaction task.”
A abertura é anunciada uma vez pelo fluxo da própria tarefa; o tópico não
acrescenta uma fala duplicada. As verificações de disponibilidade continuam valendo.

| Tarefa | `data` |
| --- | --- |
| Human Robot Interaction | `human` |
| Human sem manipulação | `human_assisted` |
| Inspeção de segurança | `security_inspection` |
| GPSR (procedimento atual) | `gpsr` |
| Chegada à Laundry | `laundry` |
| Pick and Place (chegada à mesa) | `pick_and_place` |

O percurso simplificado de Pick and Place começa com a ROSIE posicionada pela
equipe em `Start`. Ela anuncia o início, aciona `WaitForDoorOpen`, navega até
`Entrance`, anuncia a entrada e navega até `kitchen table`. A conclusão só é
anunciada após a navegação confirmar a chegada. Não há manipulação neste percurso.
Os nomes são configuráveis pelos parâmetros `pick_and_place.start_location`,
`pick_and_place.entrance_location` e `pick_and_place.destination_location`.
Ativação vocal: **“Rosie, start pick and place”**. Serviço equivalente:
`ros2 service call /rosie/interaction/start_pick_and_place std_srvs/srv/Trigger "{}"`.
Para interromper: **“Rosie, stop pick and place”**. O PDF `PickAndPlaceArrival`
registra o percurso e seu resultado, sem declarar execução da manipulação.

Também aceita os identificadores dos demais procedimentos registrados em
`procedure_activation.PROCEDURES`. O tópico não interpreta frases, respostas,
`stop` ou `cancel` e não consulta Whisper/Qwen. A entrada vocal permanece ativa.
O hardware/GUI deve usar publicação volátil, confiável, profundidade 1, sem
republicação periódica; trate o clique/debounce no próprio botão.

Exemplo que **inicia a tarefa real** com os módulos disponíveis:

```bash
ros2 topic pub --once /rosie/interaction/start_task std_msgs/msg/String "{data: 'human_assisted'}"
```

Os bloqueios existentes de tarefa em andamento, ação física e disponibilidade
dos servidores continuam valendo. Pedidos durante fala da ROSIE ou inferência
ocupada são descartados, não agendados. Um segundo clique não reinicia a tarefa
ativa. Aceitação/rejeição aparece no log do `interaction_node`; isso não comprova
a conclusão da tarefa. A parada continua vocal ou pelo serviço abaixo.

### 3.1 Consultar, solicitar parada e exportar relatórios

```bash
# Somente leitura:
ros2 service call /rosie/interaction/procedure_status std_srvs/srv/Trigger '{}'

# Solicita cancelamento seguro da prova atual; aguardar confirmação terminal:
ros2 service call /rosie/interaction/stop_procedure std_srvs/srv/Trigger '{}'

# Reexporta PDFs de execuções encerradas com atividade registrada:
ros2 service call /rosie/interaction/export_reports std_srvs/srv/Trigger '{}'
```

O repositório possui também `/rosie/interaction/authorize_object_transfer` (`Trigger`): ele **só deve ser utilizado em ensaio supervisionado** após evidência válida e classes autorizadas, pois poderá solicitar manipulação física. No Restaurant, manter `restaurant.tray_execution_enabled=false` e `restaurant.tray_object_id_verified=false` até a validação conjunta com João.

O **Object Recognition Only** é selecionado por **“Rosie, start object recognition”**
ou `ros2 launch rosie_interaction object_recognition.launch.py`. Não usa um ponto
pré-cadastrado: busca com câmera/profundidade, gira até confirmar um alvo permitido,
para e usa `/rosie/navigation/navigate_to_object`. Requer `/rosie/world/objects`
com observação recente e válida (memória de objetos, profundidade alinhada e TF),
Navigation/costmaps, `/rosie/navigation/object_status`, Vision publicando
`/rosie/vision/objects`, CountObject e envio de JPEG anotado. A configuração atual
passa por `base_footprint`, `odom` e os tópicos `/local_costmap/...`, como o Nav2
existente. `interaction_nuc.launch.py` inclui o servidor exclusivo de giro; iniciar
esse servidor não movimenta o robô. O giro ocorre somente após iniciar a tarefa.
Não precisa de Manipulation nem ajuda humana. Após se aproximar, anuncia nome e
categoria de até dez instâncias permitidas, sem repetir, e gera `ObjectRecognitionOnly`.
Para parar: **“Rosie, stop task”**. “Rosie, start objects” mantém a prova original.

O catálogo de teste instalado fica em
`$(ros2 pkg prefix rosie_interaction)/share/rosie_interaction/config/object_recognition_catalog.yaml`.
O arquivo editável está em `ros2/interaction_pkg/config/object_recognition_catalog.yaml`;
reinstale o pacote após editá-lo ou configure `object_recognition.catalog_path` para
um arquivo externo. Ele está marcado como `provisional`, com sete exemplos de
Tableware/Cutlery. Preencher a lista TC futura com `status: official`, origem,
`name`, `category`, `detector_classes` e `photo` (referência opcional). Um rótulo
fora do catálogo não vira anúncio. Adicionar um item não ensina a Vision a detectá-lo.
Categorias permitidas: Tableware, Cutlery, Trash Bags, Bags, Trays, Pourable,
Heavy Object, Tiny Object, Fragile Object e Deformable Object.

O **Restaurant Assisted** é selecionado separadamente por voz e usa a mesma
Interaction em execução. Não precisa iniciar Manipulation. Precisa de Navigation,
Vision com poses de pessoas, ApproachPerson, RegisterPerson e envio de evidência
JPEG, mapa/TF e menu configurado. `interaction_nuc.launch.py` inicia também o
servidor Nav2 de giro exclusivo do Restaurante e seu lifecycle manager; iniciar
esse servidor não movimenta o robô. O giro começa apenas na busca da tarefa.
Posicione ROSIE **de frente para o barman antes de iniciar**. A posição e a
orientação salvas serão usadas nos retornos ao bar. A busca gira a no máximo
0,5 rad/s, para ao confirmar o gesto e só depois inicia a aproximação. Após o
primeiro atendimento, retorna ao bar, diz “I'm ready for the next customer.”
e busca o segundo cliente. No bar, “Rosie, repeat the order” repete o pedido
confirmado sem repetir ações físicas.
Nos dois modos, ROSIE pergunta o nome, registra o cliente, salva a foto e a mesa,
atende dois clientes e retorna ao bar após cada entrega. No assistido, o barman
carrega e o cliente descarrega, respondendo **“Yes, Rosie”** somente quando todos
os itens estiverem prontos. **“No, Rosie”** mantém a espera. Veja a sequência de
falas e as penalidades de assistência em
[Fluxos do regulamento](ROSIE_FLUXOS_REGULAMENTO.md#restaurant-e-restaurant-assisted--páginas-4548).
O preflight `competition` verifica todas as provas e por isso ainda lista as
interfaces de manipulação; essa ausência não é requisito do modo assistido.

O Restaurant registra o bar e as mesas por `/rosie/maps/add_location`
(`rosie_map_interfaces/srv/AddLocation`). As coordenadas são obtidas de TF recente
entre `map` e `base_link` e enviadas com `source="manual"`, valor aceito pela
Navigation para coordenadas explícitas. O Map Manager precisa estar executando
com um mapa semântico ativo. Se usar um YAML próprio, atualize também
`restaurant.add_location_service` para esse endereço.

Para conferir a descoberta ROS 2, execute no terminal do computador do robô,
com os subsistemas iniciados:

```bash
cd ~/ROSIE
source install/setup.bash
python3 src/home-ROSIE-interaction/tools/rosie_preflight.py --profile competition
```

Essa verificação não envia movimentos nem inicia tarefas. Se aparecer
`Operation not permitted` ao criar sockets, a descoberta não foi validada;
uma lista vazia nessa condição não demonstra ausência dos servidores.

Os PDFs são automáticos ao encerrar cada execução com atividade registrada; apenas selecionar uma prova não gera relatório. Interrupções com atividade geram relatório parcial. O serviço de exportação não inclui provas ainda em andamento.

O botão (`/rosie/interaction/start_task`), a voz e os serviços usam a mesma abertura
e finalização do relatório. As tarefas atuais geram `HumanRobotInteraction`,
`HumanRobotInteractionAssisted`, `SafetyInspection`, `GPSRPlanning` e `LaundryArrival`,
cada uma na própria pasta. A GPSR inclui os comandos e as declarações propostas,
sem tratar os planos como ações executadas; a navegação de entrada é registrada
separadamente. A exportação também atende às tarefas legadas.
Os eventos e evidências ficam nesse relatório; o fluxo das tarefas não gera mais
PDFs separados `ActionsPerceptions` e `SpeechRecognition`. PDFs antigos são
preservados. O SQLite continua guardando os registros de diagnóstico.

No launch VAD, `[RESPONSE TIME]` e o campo `Response time` do PDF Verbal medem
o intervalo do último quadro de voz detectado pelo VAD até a abertura do processo
de reprodução, após a síntese. Incluem o silêncio necessário para fechar o VAD,
fila, Whisper, Qwen e preparação da voz; excluem a duração da resposta falada.
É uma medição por software no mesmo computador: não mede o atraso interno do
microfone/driver nem do alto-falante. O tempo usa relógio monotônico, não horário UTC.
O resultado chega após terminar a reprodução, mas contém o instante do início.
O horário UTC dos eventos permanece como referência de data, separado da duração.

O PDF Verbal aguarda o retorno do TTS; falta de áudio, falha, interrupção ou
ausência de retorno por 60 segundos aparecem como `unavailable`, nunca como zero.
O tempo de geração do texto fica separado no SQLite (`generation_seconds`).
`answered` indica resposta preparada, sem certificar acerto ou prazo de 10 s;
use `Response time` para avaliar o prazo de início. Registros antigos e comandos
sem timestamp de áudio não têm medição completa recuperável.

O comando de inicialização continua igual. O launch configura automaticamente
`ROSIE_VOICE_TIMING=1` no STT e no Interaction. `/rosie/interaction/text` mantém
o texto simples para observação; nesse launch, o Interaction recebe comandos por
`/rosie/interaction/timed_text` (JSON com texto, identificador e timestamp), evitando
processar a mesma pergunta duas vezes. A execução original sem VAD mantém `/text`.

Os PDFs oficiais ficam em `~/Desktop/ROSIE PDFs Oficiais/` (ou na Área de Trabalho
indicada pelo XDG), como arquivos reais. O SQLite, as fotos e os diagnósticos
permanecem em `~/.local/share/rosie_interaction/reports/`.
`ROSIE_OFFICIAL_REPORT_DIR` substitui apenas o destino oficial. Um `ROSIE_REPORT_DIR`
explícito mantém o destino oficial em `<ROSIE_REPORT_DIR>/official`, a menos
que `ROSIE_OFFICIAL_REPORT_DIR` também esteja definido.

Para organizar os arquivos anteriores, com a Interaction parada:

```bash
python3 ~/ROSIE/src/home-ROSIE-interaction/tools/organize_reports.py --apply
```

Isso move os oficiais e seus manifests para a Área de Trabalho e arquiva os
PDFs não oficiais em `reports/archive/non_official/`. Sem `--apply`, mostra
apenas o plano. Não remove o SQLite nem as fotos de evidência.

#### Organização dos PDFs das provas

Os novos relatórios são organizados assim:

```text
Área de Trabalho/ROSIE PDFs Oficiais/
  AAAA-MM-DD/nome_da_tarefa/sessao_execucao/
    UnipDroidians_Tarefa_AAAAMMDD_HHMMSS_sessao_execucao.pdf
    manifest.json
~/.local/share/rosie_interaction/reports/
  archive/non_official/     # PDFs antigos movidos pelo organizador
  diagnostics/sessao/       # somente exportação de diagnóstico explícita
  evidence/                # originais enviados pela Vision
  events.sqlite3           # histórico persistente
```

Há **um PDF por execução encerrada com atividade registrada**, reunindo as
informações da própria tarefa. A inicialização da Interaction, a seleção da
prova, os anúncios e cada ação isolada não geram novos PDFs. Cancelamento ou falha
após uma tentativa real preservam um relatório marcado **Partial**; **Completed**
indica o resultado do executor, não a pontuação do juiz. Uma execução antiga sem
datas de abertura/encerramento usa `ROSIE PDFs Oficiais/legacy/` e `time_unavailable`.

Uma reexportação sem mudanças conserva o mesmo arquivo. Evidências associadas
depois do encerramento atualizam esse PDF, sem duplicá-lo. O `manifest.json`
identifica tarefa, sessão, execução, resultado e hashes dos dados/PDF. Falha na
renderização mantém a versão anterior; a próxima exportação pode ser repetida.
Arquivos antigos não são apagados nem reorganizados automaticamente.

Todos os PDFs incluem identificação, resultado, inventário e histórico de ações,
percepções e fala. As tabelas têm cabeçalhos repetidos, quebra de texto e páginas
numeradas; imagens preservam a proporção. Os conteúdos específicos são:

| Prova | Conteúdo do relatório |
| --- | --- |
| Verbal Interaction | Perguntas reconhecidas, respostas tentadas, situação de cada pergunta e tempo até o início da resposta, quando medido. |
| Personal Recognition | Nome/ID do operador, contagem registrada, estado final, fotos aceitas pela prova e metadados de identificação da Vision. |
| Navigation and Follow Me | Estado, pontos/configurações registrados, resultados das ações, percepções e declarações, incluindo resultado do giro. |
| Object Recognition and Manipulation | Fotos anotadas associadas à execução, nomes/classes/IDs recebidos, resultados registrados de reconhecimento e transferência. |
| Restaurant / Assisted | Nome e foto vinculada do cliente, mesa salva, chegada confirmada, pedido, itens coletados/entregues, retorno ao bar, falhas e consistência. No assistido, respostas de confirmação e identificação explícita da ajuda humana. |

A referência usada é `Rulebook (1).pdf`, LARC 2026: registro geral de ações/percepções
na p. 17; provas nas pp. 32–43 e 45–48. O PDF não inventa imagens, identificações,
entregas, acertos nem tempos. Fotos sem vínculo validado com a execução são
identificadas, mas não apresentadas como evidência oficial aceita.

**Pendência de evidência no Restaurant:** se um cliente foi detectado, mas a ROSIE
não chegou à mesa, o regulamento exige uma foto que mostre quem foi detectado.
A integração atual de aproximação não fornece essa foto validada ao relatório.
Nessa situação o PDF sinaliza a falta; o log de detecção não substitui a foto.

As datas são armazenadas em UTC e apresentadas em `America/Sao_Paulo`, com o
deslocamento UTC explícito. `ROSIE_REPORT_TIMEZONE` aceita outro fuso IANA válido.
Essa apresentação não altera os tempos de resposta calculados por relógio
monotônico. O conteúdo dos relatórios permanece em inglês para entrega aos juízes.

### 3.2 Contexto de vocabulário do Whisper

**Ativado por padrão**, tanto no microfone antigo quanto no EMEET. O NUC envia
o campo `prompt` ao Whisper remoto na Pandora em cada requisição; não precisa
alterar o serviço da Pandora nem o comando habitual de lançamento.

O vocabulário fica em `ros2/interaction_pkg/rosie_interaction/silero_whisper_stt.py`,
na constante `WHISPER_VOCABULARY`.
Fontes oficiais consultadas em 26/11/2026:
[objetos](https://robocupathomelatinamerica.github.io/2026_JoaoPessoa/Photos/objects/index.csv),
[nomes](https://robocupathomelatinamerica.github.io/2026_JoaoPessoa/csv/people.csv) e
[ambientes/móveis](https://robocupathomelatinamerica.github.io/2026_JoaoPessoa/Photos/arena/floor-plan-locations.png).

O contexto é único em toda a Interaction, com ou sem tarefa ativa: objetos e
marcas (Indaiá Guaraná, Tambaú sauce, Bom Bril, Scotch-Brite, Yakult etc.),
ambientes, móveis, nomes dos procedimentos e nomes oficiais de pessoas
(Theodore, Charlotte, Avery, Rowan, Riley etc.). Não muda ao iniciar Human.

Teste estático, sem iniciar a Interaction e sem publicar comandos ROS:
`external/rosie-vad/venv/bin/python tools/rosie_whisper_mic_probe.py`.
Usa o mesmo contexto unificado por padrão; `--context general` e o antigo
`--context human` são equivalentes. `--context off` testa sem vocabulário.

São dicas de grafia, não uma lista fechada, exemplos de respostas ou correção
forçada. O áudio ainda determina o resultado, inclusive para nomes fora da lista;
a exigência de wake word permanece. Não há histórico de transcrições no prompt.
O ganho real com sotaques precisa ser avaliado com áudio do microfone.
`ROSIE_WHISPER_VOCAB_HINT=0` desliga a dica e envia prompt vazio; `1` ativa.

Para comparar sem repetir a fala, salve os trechos com
`ROSIE_STT_DEBUG_AUDIO=1` (máximo de três WAVs por execução). Depois de parar a
Interaction, use os caminhos exatos impressos em `[STT DEBUG]`:

```bash
cd ~/ROSIE/src/home-ROSIE-interaction
python3 tools/rosie_compare_whisper_vocabulary.py /tmp/rosie_stt_audio_EXEMPLO/segment_001.wav
```

Substitua o caminho de exemplo pelo arquivo salvo. O script usa o mesmo WAV,
o modelo e os parâmetros de busca do servidor, com e sem a dica geral; não envia
comandos ao robô. Os tempos exibidos medem a requisição HTTP e a inferência.

## 4. Verificação isolada de STT, TTS e comunicação de voz (robô parado)

Abra terminais de observação (com os dois `source` da seção 2) e acompanhe conforme necessário:

```bash
ros2 topic echo /rosie/interaction/transcript       # texto bruto reconhecido pelo Whisper
ros2 topic echo /rosie/interaction/text             # comando aceito pelo filtro de escuta
ros2 topic echo /rosie/interaction/say              # texto solicitado ao Piper
ros2 topic echo /rosie/interaction/speaking         # Bool: TTS em reprodução / não reproduzindo
ros2 topic echo /rosie/interaction/speech_finished  # texto cuja reprodução foi concluída
```

Cada `ros2 topic echo` ocupa seu próprio terminal até `Ctrl+C`. **Não** interprete `speech_finished` como prova de que alguém ouviu claramente o som; confira o dispositivo real.

**Teste manual de TTS (não é teste de uma prova):**

```bash
ros2 topic pub --once /rosie/interaction/say std_msgs/msg/String \
  "{data: 'Hello, I am Rosie. Please tell me your name.'}"
```

**Teste de STT:** fale em inglês com e sem “Rosie”, observando `/transcript` e `/text`. Em escuta normal, comandos sem Wake Word geralmente não chegam a `/text`; respostas contextuais têm exceções. Na prova Verbal, cada pergunta exige o chamado na mesma fala. Observe eco, corte da frase, latência e reação do Piper. A cadeia esperada é **microfone → Whisper → Interaction/Qwen3 → Piper → alto-falante**.

**Limite conhecido:** os 10 segundos da Verbal precisam ser medidos do fim da pergunta humana até a fala realmente audível. Os testes automatizados não demonstram esse prazo.

## 5. Encerrar a Interaction e consultar logs

1. Solicite `/rosie/interaction/stop_procedure`, se houver prova ativa, e aguarde o resultado de cancelamento seguro. **Não use `Ctrl+C` como substituto de parada de emergência de motores.**
2. No terminal **A**, use `Ctrl+C` para encerrar o launch e seus processos.
3. Para consultar relatórios: `ls -lah "$HOME/Desktop/ROSIE PDFs Oficiais"` (ou o diretório exportado).
4. Para conferir a versão Git sem alterá-la:

```bash
cd "$HOME/ROSIE/src/home-ROSIE-interaction"
git status --short --branch
git log -1 --oneline
```

## 6. Diagnóstico rápido

| Sintoma | Conferir primeiro |
| --- | --- |
| `ROSIE_LLAMA_DIR is not configured` | `export ROSIE_LLAMA_DIR=...` **no terminal A**. |
| `FileNotFoundError: llama-server` ou GGUF | `test -f "$ROSIE_LLAMA_DIR/build/bin/llama-server"` e `test -f "$ROSIE_LLAMA_DIR/models/Qwen3-1.7B-Q4_K_M.gguf"` (ou `ROSIE_QWEN_MODEL`). |
| Interaction não aparece em `ros2 node list` | Os dois `source`, logs do terminal A, build e visibilidade da rede ROS 2. |
| Sem transcrição | Verifique microfone, Silero e conexão HTTP com a Pandora; modelos e servidor Whisper são verificados na Pandora. |
| Sem áudio | Python Piper, `.onnx` + `.onnx.json`, `aplay -l` e logs do TTS. |
| Qwen não responde | Servidor na Pandora em `192.168.0.30:8080`, conectividade e modelo carregado. |
| Prova não inicia | `procedure_status`, serviços da prova, parâmetros e servidores externos. |
| Preflight mostra interfaces ausentes | Confirmar quais módulos estão iniciados e se os pacotes de interfaces ROS 2 da equipe estão carregados. |

O executável `interaction_node` consulta o Qwen em segundo plano, com apenas
uma consulta pendente e sem fila de comandos. No início deve aparecer
`Asynchronous Qwen inference ready (one request, no command queue)`.
Os resultados voltam ao executor ROS antes de qualquer envio de Action/Service,
publicação de fala ou gravação de relatório. Parada e início de outra prova
invalidam resultados antigos; repetir um pedido durante a consulta gera apenas
um registro de descarte no log, sem nova fala nem execução posterior.

- Com uma ação física ativa, pedidos comuns são recusados antes de consultar o
  Qwen; não são guardados para quando a ação terminar. `Stop`, `cancel`, controles
  de prova e respostas contextuais continuam seguindo seus caminhos locais.
- Pedidos avulsos têm validade de **30 segundos**, desde o fim da fala quando
  há timestamp do microfone, ou desde o recebimento do texto. Entradas antigas
  e respostas aplicadas após esse prazo são descartadas antes do despacho.
  O orçamento restante também limita novas chamadas HTTP do mesmo pedido.
- Falhas de transporte, HTTP 429 e HTTP 5xx bloqueiam novas consultas por
  **15 segundos** depois de serem processadas pela Interaction. Não há retry
  automático nem execução posterior dos pedidos recusados. Esse intervalo
  reduz a pressão de retentativas, mas **não confirma que o Qwen ficou ocioso**.
- Ocupação e recuperação geram apenas logs de descarte. Avisos de expiração
  permanecem limitados a um a cada **15 segundos**.
- Durante a fala, comandos comuns são descartados; parada, cancelamento e
  consulta de status mantêm seus caminhos locais. Áudio antigo e mensagens de
  texto anteriores ao término da fala não são reaproveitados.
- O TTS reproduz uma fala por vez. Frases recebidas durante síntese ou reprodução
  aguardam em ordem de chegada, incluindo anúncios de tarefas e avisos de falha.
  O microfone permanece bloqueado até esvaziar a sequência. `speech_finished`
  só é publicado depois da reprodução bem-sucedida de cada frase; falhas reais
  de síntese/reprodução são registradas, sem repetição automática.
- O operador deve repetir um pedido descartado quando a ROSIE estiver livre.
  A velocidade de fala está em **0,85x**.

Uma consulta já enviada ao servidor pode continuar até seu timeout, mas seu
resultado cancelado não executa ações. Cancelar também impede uma segunda
chamada HTTP do mesmo pedido, caso ela ainda não tenha sido enviada.
Os limites de resposta da prova Verbal continuam incluindo o intervalo desde
o fim da pergunta; essa separação mantém os callbacks disponíveis, mas não
garante redução do tempo de inferência em uma CPU ocupada.

Se o log já mostrou `interaction_node ... process has died`, o reconhecimento
do Whisper pode continuar imprimindo comandos sem que eles sejam executados.
Após instalar uma correção, encerre o launch antigo com Ctrl+C e inicie-o
novamente: `source install/setup.bash` sozinho não reinicia processos.

### Referências internas

- `ros2/interaction_pkg/launch/interaction_nuc.launch.py` — processos do NUC e endereço da Pandora.
- `ros2/interaction_pkg/launch/*_*.launch.py` — seleção das provas.
- `docs/ROSIE_17_ETAPA18_OPERACAO_E_TESTES.md` — bateria de áudio e provas.
- `docs/ROSIE_16_ETAPA17_AUDITORIA_FUNCIONAL.md` — contratos e pendências.
- `tools/rosie_preflight.py` — verificação somente leitura do grafo.

**Observação:** a documentação antiga do README sobre `rosie_face` é histórica; a Face não é parte da inicialização ativa deste repositório.


## Atualização — 08/11/2026

Para o estado mais recente do desenvolvimento, decisões, dependências, testes e pendências, consultar [ROSIE_04_TRANSFERENCIA_CONTEXTO_2026-11-08.md](ROSIE_04_TRANSFERENCIA_CONTEXTO_2026-11-08.md). Informações históricas de estado neste documento não substituem o checkpoint mais recente.


## Configuracao oficial da equipe - 08/11/2026

- ROS 2: Humble.
- ROS_DOMAIN_ID: 10.
- ROS_LOCALHOST_ONLY: 0 para comunicacao com outros computadores.
- Qwen3: 192.168.0.30:8080 (Pandora).
- Whisper: 127.0.0.1:8091.
- Dependencias externas: external/.
- Silero: external/rosie-vad/.
- TTS: external/rosie-tts/.
- Os modelos e executaveis externos nao sao versionados no Git.
- Antes de remover atalhos legados da Home, verificar as referencias no codigo.
- As etapas e decisoes anteriores permanecem preservadas.

## Inicializacao consolidada - 08/11/2026

A Interaction utiliza o inicializador:

    ros2 launch rosie_interaction interaction_nuc.launch.py

Executar a partir da raiz do repositorio Interaction.

O script configura ROS 2 Humble, workspace, Qwen3,
Whisper, Silero VAD, TTS e dependencias Python.

Configuracao oficial:
- ROS_DOMAIN_ID=10
- ROS_LOCALHOST_ONLY=0
- Qwen3: porta 8080
- Whisper: porta 8091
- Dependencias externas: external/
- Modelos e ambientes externos nao versionados no Git.

A inicializacao tradicional continua disponivel.
O inicializador consolidado e recomendado para os
testes praticos da Interaction.

## Fechamento operacional - 08/11/2026

### Resultado dos dias 07 e 08/11

- Silero VAD integrado ao Whisper Server.
- Melhorias na escuta contextual e no reconhecimento de voz.
- Controle de captura durante a resposta falada da ROSIE.
- Qwen3, STT e TTS integrados e validados no NUC.
- Dependencias organizadas em external/.
- Ambientes virtuais corrigidos apos a reorganizacao.
- Atalhos antigos da Home removidos.
- ROS_DOMAIN_ID=10 (dominio oficial da equipe).
- ROS_LOCALHOST_ONLY=0.
- Qwen3 na porta 8080.
- Whisper na porta 8091.
- Interface de voz validada com perguntas reais.
- Interfaces de outros modulos permanecem dependentes
  da disponibilidade dos respectivos sistemas.

### Inicializacao oficial no NUC

O ROS 2 e as variaveis ROSIE estao configurados
no arquivo ~/.bashrc do NUC.

Executar no terminal:

    cd ~/ROSIE
    source install/setup.bash

    VAD_PY="$HOME/ROSIE/src/home-ROSIE-interaction/external/rosie-vad/venv/bin/python"

    VAD_SITE="$("$VAD_PY" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"

    PYTHONPATH="$VAD_SITE${PYTHONPATH:+:$PYTHONPATH}" ros2 launch rosie_interaction interaction_nuc.launch.py

O PYTHONPATH e configurado somente para o processo
de inicializacao da Interaction, sem modificar os
demais repositorios.

O script auxiliar start_interaction_vad.sh foi
descontinuado por redundancia.

### Portabilidade

As dependencias externas nao sao versionadas no Git.
Ao instalar em outro dispositivo, preparar os modelos
e ambientes externos conforme a documentacao.

O GitHub preserva os arquivos versionados, mas nao
substitui backups dos modelos externos.

### Proxima etapa

Iniciar os testes fisicos na faculdade.
Preservar a implementacao validada e as decisoes
documentadas anteriormente.

### Aproximação no Personal Recognition e início sem porta

Após atualizar a Vision, reconstruir os contratos e os nós:
```bash
cd ~/ROSIE
source install/setup.bash
colcon build --packages-select rosie_vision_interfaces rosie_perception rosie_interaction --symlink-install
source install/setup.bash
```

Personal Recognition anuncia e executa o giro, anuncia e executa a contagem,
diz a quantidade e anuncia a identificação. Depois dessa fala, reconhece o
operador em uma nova imagem e anuncia o resultado. Ao terminar o anúncio, usa
`/rosie/vision/approach_person` com o nome cadastrado do operador, sem ponto
nomeado do grupo. A Vision precisa estar com navegação habilitada, Nav2 disponível
e profundidade/TF válidos. Distância de parada padrão: 1 m, configurável por
`personal_recognition.approach_distance`.

Navigation and Follow Me inicia a ida ao primeiro waypoint quando a tarefa é
iniciada; `navigation_follow.wait_for_door` é `false` por padrão.
Para restaurar a condição de porta do regulamento, usar `true` e disponibilizar
WaitForDoorOpen. A sequência e os anúncios estão em
[Fluxos do regulamento](ROSIE_FLUXOS_REGULAMENTO.md).

## Segundo microfone: EMEET com Silero

Use apenas um launch de Interaction por vez. O Whisper continua na Pandora.
O perfil abaixo fixa a entrada EMEET pelo nome PulseAudio e usa Silero ONNX
para separar voz de outros sons. Desde 2026-11-25 substitui o detector RMS
nesse launch. Reutiliza o modelo e Python de `external/rosie-vad`.
Whisper e Qwen continuam na Pandora. O filtro de ruído do EMEET não substitui
a detecção de atividade vocal; conversas ao redor ainda podem passar pelo VAD.

```bash
cd ~/ROSIE
source install/setup.bash
ROSIE_PANDORA_HOST=192.168.0.30 \
ROSIE_QWEN_ON=pandora \
ros2 launch rosie_interaction interaction_nuc_emeet.launch.py
```

O modo original continua em `interaction_nuc.launch.py`. Nenhum ajuste global
no `.bashrc` ou na fonte padrão de áudio é necessário.

Neste segundo perfil, o texto anterior à primeira wake word reconhecida é
ignorado ao construir o comando. A transcrição original continua disponível
como evidência. O áudio completo ainda é enviado ao Whisper; este modo não
possui um detector acústico dedicado de wake word. Aliases também são aceitos,
o que pode causar ativações com palavras comuns (por exemplo, “rules”).
Respostas contextuais esperadas e a janela de diálogo continuam como antes.

Limiares iniciais: `ROSIE_VAD_START_THRESHOLD=0.50` para começar e
`ROSIE_VAD_END_THRESHOLD=0.35` para manter a fala; pausa de aproximadamente 0,6 s
(19 quadros de 32 ms), pré-captura de 0,32 s e trecho limitado a 20 s.
São valores iniciais, ainda sujeitos à validação acústica com o EMEET.
Limiares mais altos tornam a detecção mais restritiva e podem perder falas
baixas/curtas. Variáveis `ROSIE_ENERGY_*` não se aplicam a este perfil.
O bloqueio durante TTS e o descarte enquanto
Whisper está ocupado permanecem ativos, sem fila de comandos de áudio.

O mesmo áudio é encaminhado ao YAMNet antes de passar pelo Silero. Essa ramificação
é independente do VAD e só é armada quando a Human aguarda um convidado; ambos
respeitam o bloqueio durante a fala da ROSIE. A instalação e os limites da
integração estão em [Campainha no NUC](DOORBELL.md).

Para outra unidade EMEET, informe `ROSIE_EMEET_SOURCE` com o nome mostrado por
`pactl list short sources` (não use o índice numérico). A ausência dessa fonte
gera erro de captura, sem escolher silenciosamente outro microfone.


### Verificar Qwen remoto sem movimentar o robô

No NUC:

```bash
curl --noproxy '*' --connect-timeout 3 --max-time 5 http://192.168.0.30:8080/health
curl --noproxy '*' --connect-timeout 3 --max-time 5 http://192.168.0.30:8080/v1/models
python3 src/home-ROSIE-interaction/tools/rosie_preflight.py --profile competition --check-qwen
```

O preflight segue `ROSIE_QWEN_ON`, `ROSIE_PANDORA_HOST` e
`ROSIE_QWEN_SERVER_PORT`; `--qwen-health-url` permite uma URL explícita.
Uma porta TCP acessível não confirma o modelo carregado ou sua execução na GPU.
Confira essas informações no serviço da Pandora. Se o Qwen já está em execução
lá, não inicie uma segunda instância na mesma porta. O launch do NUC não usa SSH
nem configura o servidor remoto. Encerre a Interaction anterior antes de usar o
novo perfil, para liberar a instância local que o launch anterior iniciou.

### Sequência de fala nas tarefas

Personal Recognition aguarda `/rosie/interaction/speech_finished` para a fala de
abertura antes de procurar o operador e perguntar seu nome. A janela para a
resposta abre apenas após o término da pergunta. O procedimento de objetos com
manipulação também aguarda a abertura antes de navegar e o anúncio de chegada
antes de consultar a cena. A navegação desse procedimento não emite anúncios
genéricos concorrentes.

A ausência da confirmação de uma dessas falas por 50 segundos encerra a etapa
com falha, em vez de avançar por um atraso fixo. Cancelar durante essa espera
impede que um evento tardio dispare a próxima ação. Os comandos e o Whisper continuam sem fila. O TTS agora conserva as falas
pendentes para não perder anúncios durante uma tarefa. O controle das etapas e o TTS ficam no NUC;
Whisper e Qwen continuam acessados por HTTP na Pandora.


### Raciocínio do Qwen nas perguntas (21/11/2026)

Perguntas diretas e da Verbal Interaction usam `enable_thinking=false` e não
incluem `max_tokens` na requisição. O servidor da Pandora ainda pode impor seu
próprio limite de geração e de contexto. A interpretação de comandos de ação
mantém seus parâmetros anteriores; não recebe esta mudança.

Permanecem os timeouts: até 20 s por chamada de pergunta comum (também sujeita
à validade geral de 30 s), e até 7 s por chamada na Verbal, limitado pelo tempo
restante do orçamento de 10 s desde o fim da fala humana. O pensamento foi
desativado para reduzir a latência; isso não garante acerto nem o cumprimento
do prazo da competição. Os prompts
continuam pedindo respostas finais curtas em inglês. `reasoning_content` não é
falado; blocos `<think>...</think>` são removidos do início da resposta e um bloco
incompleto não é usado como resposta final. Não há nova fila nem repetição
automática de chamadas em caso de desconhecimento.


### Identificação de pessoas pelo nome

Para pessoas cadastradas, a Interaction compara apenas o nome confirmado pela
Vision (`identified=true`), sem depender da estabilidade de `person_id` ou
`track_id`. A comparação ignora maiúsculas/minúsculas e espaços extras. Uma
observação antiga ou dois rostos com o mesmo nome no quadro não confirmam um
alvo único. Isso vale para Personal Recognition e o preparo do Follow; no
Restaurante, clientes já atendidos são excluídos pelo nome reconhecido e as
fotos são associadas pelo nome e pelo instante de captura, sem exigir o ID anterior.
A busca e a aproximação usam o nome quando a Vision já reconheceu o cliente.

Pessoas ainda não cadastradas continuam selecionadas pelo `track_id`, necessário
para direcionar o registro. O sucesso da action RegisterPerson continua sendo
obrigatório; seu ID retornado fica apenas como metadado, sem bloquear o fluxo.
