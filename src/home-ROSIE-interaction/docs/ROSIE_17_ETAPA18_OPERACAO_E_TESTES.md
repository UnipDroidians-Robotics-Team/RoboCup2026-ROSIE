# ROSIE Interaction — Etapa 18: operação, congelamento e bateria de testes

> Atualização de 19/11/2026 — Navigation and Follow Me: a configuração de WP3/TF
> mencionada neste histórico foi substituída pela parada indicada pelo operador,
> seguida de confirmação terminal da Action. Os pontos cadastrados agora são
> entrada, WP1, WP2 e saída. Consulte o fluxo vigente em
> [ROSIE_FLUXOS_REGULAMENTO.md](ROSIE_FLUXOS_REGULAMENTO.md#navigation-and-follow-me--páginas-3840).

**Base:** Etapa 16 `6502ae2`, mais o patch controlado da Etapa 17 e esta preparação da Etapa 18.
**Escopo:** `home-ROSIE-interaction` apenas. Não executar a face, nem alterar Navigation, Vision ou Manipulation.
**Estado:** *candidato ao congelamento teórico*; testes de microfone, alto-falante, Qwen local e robô **não homologados** por estes documentos.

## 1. Pré-condições e ordem de validação

1. Manter a versão estável de Ricardo `interaction-v1.0.0` (`efc2dbf`) intacta; combinar explicitamente antes de apontar o robô para a branch de desenvolvimento.
2. Conferir `git status --short --branch`, `git log -1 --oneline`; aplicar os patches sequencialmente sobre `6502ae2`, **somente com árvore limpa**; rodar testes e `colcon` no Linux.
3. Preparar ROS 2 Humble/Ubuntu 22.04/Python 3.10 conforme `home-ROSIE-guide`. Verificar o workspace inteiro e a origem dos tipos externos, mas **não modificar** repositórios dos colegas.
4. Inspecionar e preencher uma **cópia fora do repositório** de `ros2/interaction_pkg/config/competition_params.example.yaml`, depois que nomes da arena e classes forem fornecidos. As flags da bandeja continuam `false`.
5. Conferir o grafo ROS 2 com o preflight **somente leitura**; depois validar o áudio isoladamente, em seguida o ciclo completo STT→Qwen→TTS. Só então iniciar provas com movimento, com o robô fisicamente protegido.
6. Congelar tag `interaction-theory-rc1` **após** a bateria teórica no Linux e a documentação; criar branch `test/interaction-field-validation` a partir do mesmo commit, após autorização de Salomão. Um tag teórico **não comprova** testes físicos.
7. Os testes físicos e suas correções ficam exclusivamente na branch de validação; Draft PR para `main` sem merge prematuro.

## 2. Testes automatizados (sem hardware)

Na raiz do repositório, com `PYTHONPATH` apontando para o pacote:

```bash
PYTHONPATH=ros2/interaction_pkg python3 -m unittest discover \
  -s ros2/interaction_pkg/test -p 'test_interaction*.py' -q
```

A suíte original da Etapa 16 registrou 1.340 testes (1.335 OK, 5 skipped) na máquina do desenvolvedor. As contagens pós-patch precisam ser **reproduzidas em Ubuntu/Python 3.10**; resultados de Python 3.13 sem ROS 2 não equivalem a `colcon` ou hardware. O arquivo `test_interaction_stage18_audio.py` cobre comandos de voz simulados, transições do STT e falhas do subprocesso Piper, mas não mede qualidade acústica.

Para build, na raiz do *workspace* ROSIE, após instalar dependências e carregar `/opt/ros/humble/setup.bash`:

```bash
colcon build --packages-up-to rosie_interaction --symlink-install
source install/setup.bash
ros2 pkg executables rosie_interaction
ros2 launch rosie_interaction interaction.launch.py
```

`colcon build` não deve ser interpretado como aprovação funcional da Navigation/Vision/Manipulation. Se faltar pacote de interface, anotar nome/versão e conferir com o responsável, sem criar definições substitutas.

## 3. Inicialização e configuração real

O launch `interaction.launch.py` inicia **uma** instância de `llama-server` (Qwen3), `tts_node` (Piper), `interaction_node` e `stt_node` (Whisper). Requer variáveis e dependências acessíveis **no processo que inicia o launch**:

| Configuração | Finalidade | Regra |
| --- | --- | --- |
| `ROSIE_LLAMA_DIR` | Raiz de llama.cpp com `build/bin/llama-server` | Obrigatória |
| `ROSIE_QWEN_MODEL` | Arquivo `.gguf` selecionado | Opcional; padrão em `$ROSIE_LLAMA_DIR/models/` |
| `ROSIE_WHISPER_DIR` | Diretório com `build/bin/whisper-stream` | Configurar explicitamente se não estiver no caminho relativo esperado pelo código instalado |
| `ROSIE_WHISPER_MODEL` | Modelo Whisper `.bin` ou caminho absoluto | Padrão `ggml-tiny.en.bin`; só trocar após testes |
| `ROSIE_WHISPER_THREADS` | Threads de Whisper | Padrão `4` |
| `ROSIE_WHISPER_LENGTH_MS` | Tamanho da janela de captação | Padrão `5000`, ajustar após medir latência |
| `ROSIE_WHISPER_VTH` | Limiar de detecção da voz | Padrão `0.6`; ajustar com microfone real |
| `ROSIE_TTS_PYTHON` | Python do virtualenv Piper | Padrão `~/rosie-tts/venv/bin/python` |
| `ROSIE_TTS_VOICE` | Arquivo `.onnx` da voz | Padrão `~/rosie-tts/voices/en_US-amy-medium.onnx` |
| `ROSIE_TTS_OUTPUT` | Arquivo `.wav` temporário | Padrão `~/rosie-tts/samples/rosie_amy_test.wav` |
| `ROSIE_STT_COOLDOWN_SECONDS` | Bloqueio STT após TTS normal | Padrão `6.0` s; manter até medir |
| `ROSIE_STT_VERBAL_COOLDOWN_SECONDS` | Bloqueio STT após TTS na Verbal | Padrão `0.5` s; testar perdas/eco |
| `ROSIE_RESTAURANT_PARAMS` | YAML com parâmetros do nó Interaction | Nome legado: **também pode** carregar configurações das demais provas |

Conferir `arecord -l` e `aplay -l` no computador que executará áudio. O Piper sintetiza WAV, depois chama `aplay`; não supor que o dispositivo ALSA escolhido é o microfone/alto-falante oficial. As mensagens TTS `/speaking`/`speech_finished` refletem o subprocesso, **não** confirmam que a voz foi audível.

Use uma **cópia** do YAML configurada para a arena, com nomes e classes oficiais informados por colegas. A ausência de valores é intencional: Navigation e Object não devem avançar sem esses parâmetros. Não preencher `allowed_classes` nem liberar bandeja por suposição.

```bash
# Exemplo: o arquivo final deve existir e estar revisado antes do launch.
export ROSIE_RESTAURANT_PARAMS="$HOME/rosie_config/competition_params.yaml"
# Configurar também ROSIE_LLAMA_DIR, ROSIE_WHISPER_DIR e demais variáveis reais.
ros2 launch rosie_interaction interaction.launch.py
```

Launches das provas (`navigation_follow`, `personal_recognition`, `object_manipulation`, `restaurant`, `verbal_interaction`) iniciam **apenas o seletor** `procedure_request`. Nunca usá-los isoladamente como substitutos do launch principal. Para diagnóstico, usar primeiro `/rosie/interaction/procedure_status` sem movimentação.

## 4. Inspeção ROS 2 antes de movimentos

Com o ROS 2 carregado e nós relevantes iniciados:

```bash
python3 tools/rosie_preflight.py --profile competition --check-qwen \
  --json-out /tmp/rosie_preflight_competition.json
ros2 service list -t
ros2 action list -t
ros2 topic list -t
ros2 service call /rosie/interaction/procedure_status std_srvs/srv/Trigger '{}'
```

O preflight **descobre endpoints/tipos**, mas não comprova Result correto, hardware, qualidade do STT, clareza do TTS nem contrato por `object_id`. Se um tipo externo estiver ausente, comparar com definições reais antes de qualquer envio de Action.

## 5. Bateria de voz obrigatória — sem movimentação

**Condição:** robô parado, com ambiente controlado, microfone e alto-falante oficiais conectados, logs de início/fim e relógio externo. Registrar modelo selecionado, dispositivo, versão do Whisper/Piper, CPU, ruído, distância do operador e número de repetição. Separar transcrição bruta (`/transcript`), comando filtrado (`/text`), solicitação de fala (`/say`), atividade (`/speaking`) e fim da reprodução (`/speech_finished`).

Inspecionar tópicos em terminais diferentes, antes de iniciar as provas:

```bash
ros2 topic echo /rosie/interaction/transcript
ros2 topic echo /rosie/interaction/text
ros2 topic echo /rosie/interaction/say
ros2 topic echo /rosie/interaction/speaking
ros2 topic echo /rosie/interaction/speech_finished
```

**TTS isolado (parado):** após confirmar que nenhum procedimento está em andamento:

```bash
ros2 topic pub --once /rosie/interaction/say std_msgs/msg/String \
  "{data: 'Hello, I am Rosie. Please tell me your name.'}"
```

Conferir sequência `speaking=true → aplay real → speaking=false → speech_finished=<texto>` e entendimento por pessoa a 1 m e 3 m, volume normal e ruído ambiente. Repetir frase curta, números, nomes, item de pedido, frase longa e sons difíceis. Ao interromper saída/retirar dispositivo, verificar log de falha e `speaking=false`, **sem** `speech_finished` falso. A correção da Etapa 18 trata somente falha ao iniciar o subprocesso Piper; não adapta voz nem ganho.

**STT isolado:** sem TTS em reprodução, dizer 10 comandos com "Rosie" e 10 sem Wake Word, três vezes, em ambiente silencioso e ruidoso. Sem Wake Word fora de sessão contextual/Verbal, o texto pode constar em `/transcript`, mas **não** deve ser executado via `/text`. Testar sotaques, voz masculina/feminina, nomes, números, 1–3 produtos, repetições, falas incompletas, silêncio/eco e volume real. Confirmar janela de contexto após uma pergunta do robô e apenas um comando por resposta.

**Ciclo completo:** iniciar pelo menos três perguntas simples sem selecionar provas; conferir captura Whisper, classificação/intenção Qwen, texto publicado para Piper e resposta audível. Testar "Can you repeat, please?" após o TTS, confirmando que **apenas o texto é repetido** e nenhuma Action física é reexecutada. Após aviso de prova ativa, conferir que comandos não relacionados não provocam movimento.

**Verbal Interaction:** executar as **seis** perguntas em sessão até 300 s, sem Wake Word, com cronômetro independente. Para cada pergunta registrar: fim da fala humana, publicação do `/transcript`, chegada em `/text`, solicitação `/say`, `speaking=true`, primeira sílaba **efetivamente audível**, final de `aplay`, `speech_finished`, texto, exatidão e perda de pergunta. Medir tempo fim da pergunta → **início de fala audível** e fim da pergunta → **resposta audível completa**. O `VerbalSession` atual cronometra a chamada Qwen **após** a transcrição e registra `answered` para texto pronto, não para áudio audível; portanto o limite de **10 s end-to-end ainda não está comprovado**. Interromper a sessão e conferir relatório parcial no SQLite/PDF.

**Métricas recomendadas para decisão (metas internas, não regras oficiais):** taxa de reconhecimento correto por tipo, falsas ativações, perda de respostas contextuais, latência mediana/pior caso/p95, compreensão auditiva em 1 m e 3 m, falhas e tempo de recuperação. Avaliar `tiny.en` versus alternativa **somente após** obter resultados reais; não alterar `--length`, `-vth`, cooldown ou modelo com base em intuição.

## 6. Bateria das cinco provas — integração gradual

| Prova | Cenários mínimos | Dependência/bloqueio |
| --- | --- | --- |
| Navigation and Follow Me | Pré-condições WP1/WP2/WP3/saída, cadastro, FollowPerson, StopFollowing, `target_lost`, retorno, emergência e botão físico | Interface real Vision/Navigation, pose TF, parâmetros da arena |
| Personal Recognition | Saudações/nomes via voz, RegisterPerson Result, pausa 60 s, giro, pessoa identificada, multidão e PDF com JPEG anotado | **Contrato `/spin` recebido e integrado em simulação**; movimento físico supervisionado pendente |
| Object Recognition and Manipulation | Navegação de coleta, frame JPEG anotado, whitelist, autorização explícita, entrega parcial, timeout e cancelamento | Manipulation real; habilitar apenas classe/objeto aprovado em ambiente controlado |
| Restaurant | Aceno, pedido 1–3 e repetidos, confirmação STT/TTS, barman, três slots, IDs únicos, mesa e relatório | **Guards `false`** até João validar resgate por ID, garra e suporte físico |
| Verbal Interaction | Seis perguntas, 300 s, zero Wake Word, supressão do eco, limite de 10 s, relatório | Microfone e alto-falante oficiais, Qwen e Piper reais |

*Regra transversal:* status de envio de goal, feedback da Action ou evento `speaking=false` não são prova isolada de êxito físico. Apenas Result terminal válido + observação do ambiente confirmam execução. Cancelamentos e situações inseguras exigem supervisão física.

## 7. Contratos pendentes e critérios de bloqueio

- **Ricardo:** contrato confirmado de `/spin` (`nav2_msgs/action/Spin`); conferir no Nav2 ativo do robô, giro físico supervisionado e imagens de multidão. O código já conecta `turn_started()/turn_finished()` à Action; não implementar face.
- **João:** validar `PickObject.Result.object_id` inteiro positivo e único, recuperação pela última posição, `PlaceObject(target="tray_point_N")`, garra vazia, `PlaceObject(target="table")` e entrega sobre mesa. Não inverter o `object_name` para um slot; ID de Visão é textual e separado.
- **Equipe:** confirmar waypoint 1/2/3, saída, lista oficial de classes/objetos, nomes de bar/mesa, botão de início/parada e segurança de movimento. O sistema não conhece nomes antecipadamente.
- **Áudio:** identificar microfone/saída reais, estabilidade de Whisper/Piper, ecos e latência fim-a-fim, com logs; qualquer ultrapassagem de 10 s da Verbal abre correção **na branch física**.
- **Infraestrutura:** confirmar que os servidores externos disponibilizam interfaces reais compatíveis e que o grafo ROS 2 está íntegro. Falha no preflight não autoriza mover o robô.

## 8. Evidências e rastreabilidade

Para cada caso de teste, registrar em uma planilha/anotação de campo: ID do teste; data; branch/commit; prova/áudio; microfone, alto-falante e modelo; condição inicial; comando/frase; transcrição; Action/Service enviado; resultado terminal; fala solicitada e audível; tempos; evidências SQLite/JPEG/PDF; resultado **OK / falhou / não executado**; responsável; correção proposta. Guardar logs do launch e do preflight; não expor imagens/dados pessoais sem autorização.

**Liberar o congelamento teórico quando:** (1) código/patches revisados e aplicados pelo usuário; (2) testes automatizados aprovados em Ubuntu 22.04/Python 3.10, skips compreendidos; (3) build e imports ROS 2 locais conferidos; (4) parâmetros seguros mantidos; (5) documentação e bloqueios externos registrados; (6) `git status` limpo após commits. Não exigir aprovação física de algo ainda sem servidor/hardware; deixar marcado como bloqueado.

**Não liberar homologação física** sem resultados completos dos testes reais, inclusive STT/TTS e Verbal. Somente após esses resultados e revisão do PR discutir merge em `main`.

## 9. Giro 180° — validação posterior ao congelamento

**Contrato recebido de Ricardo:** Nav2 ativo, Action `/spin` com tipo
`nav2_msgs/action/Spin`, `target_yaw=+3.1415927` rad (180° à esquerda),
`time_allowance.sec=30`. Um ângulo negativo gira à direita. O feedback
`angular_distance_traveled` é somente diagnóstico, **não comprova sucesso**.

O Patch 3 inicia a Action uma única vez quando a espera de 60 s da Personal
Recognition termina. O estado de identificação somente é atingido com
resultado terminal `SUCCEEDED` (e código 0 onde existir). Se houver rejeição,
falha ou timeout, a prova falha; ao pedir cancelamento, Interaction não libera a
seleção até receber o resultado terminal. Testes automatizados usam Action
simulada e não movimentam ROSIE.

**Checklist físico (branch de testes):** Ricardo libera a área, confirma o Nav2
ativo e o action type, confere segurança de obstáculos e E-stop, supervisiona
um giro de 180°, acompanha feedback e resultado, testa rejeição/timeout/cancel
sem liberar a prova prematuramente. Não fazer giro real na validação teórica.
