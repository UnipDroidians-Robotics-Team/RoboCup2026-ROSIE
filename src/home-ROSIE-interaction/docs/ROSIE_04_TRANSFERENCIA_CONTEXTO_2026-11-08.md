# ROSIE Interaction — checkpoint de transferência e operação do NUC

**Atualização:** 08/11/2026  
**Projeto:** UnipDroidians — RoboCup@Home (categoria novata)  
**Componente:** `home-ROSIE-interaction`  
**Finalidade:** permitir retomar o desenvolvimento em outra conversa a partir do ZIP do repositório, preservando decisões, restrições, evidências e pendências sem reiniciar etapas.

> **Precedência:** este arquivo registra os fatos e decisões conhecidos até 08/11/2026, mas não substitui os fontes reais. Na nova conversa, inspecionar o ZIP e o Git antes de gerar patches. Resultados de testes no NUC e testes automatizados não significam validação física integral. Se houver discrepância entre esta nota e arquivos mais recentes, conferir histórico e código antes de decidir.

## 1. Instruções permanentes para a próxima conversa

- Conversar em português brasileiro, de modo direto e objetivo; priorizar conclusão de funções e o prazo do projeto, evitando baterias de testes repetitivas sem benefício.
- **Preservar o plano de desenvolvimento estabelecido; não reinterpretar a prioridade de um commit como autorização para alterar etapas.** Trabalhar incrementalmente, com patches pequenos, testes pertinentes e commits organizados no padrão `tipo: descrição`, sem sufixo `(interaction)`.
- **Não desenvolver face.** A face é responsabilidade de Ricardo; Interaction publica eventos de fala. Não modificar os repositórios de Navigation, Vision ou Manipulation; reportar incompatibilidades aos responsáveis (Ricardo/João, conforme interface).
- Se pacotes, servidores, Actions ou Services de outras equipes estiverem ausentes no NUC, a Interaction deve reportar indisponibilidade e permanecer operacional nas funções independentes. Não transformar ausência temporária em mudança de arquitetura.
- Evitar modificações de risco em ROSIE física: o NUC é ambiente de validação independente. Não fazer disparos não intencionais de movimento, giro, manipulação, nem supor Nav2 ativo.
- Não executar `git reset --hard`, force-push, exclusão de tags ou branches sem inspeção. Não apagar diretórios do sistema como `Desktop`, `Documents`, `Downloads`, nem diretórios de outras equipes.
- Preservar decisões sobre as cinco provas e documentar lacunas reais. Confirmar o que está no código antes de alegar implementação.

## 2. Linha do tempo e situação de Git

- Etapa 16: funcionalidade Restaurant/IDs de bandeja consolidada. Checkpoint anterior apontava commit `6502ae2` e bateria de 1.340 testes (1.335 aprovados, 5 ignorados) antes dos trabalhos atuais; essa contagem NÃO substitui uma suíte nova.
- Etapa 17: auditoria funcional da teoria e interfaces. A versão teórica recebeu a referência `interaction-theory-rc1` no commit `baeaae6`, conforme registros prévios. O usuário decidiu que o PR da teoria seria **definitivo, não Draft**, de `feature/interaction-intents` para `main`, antes da branch de testes. Não presumir status de merge sem consultar o Git.
- Branch efetivamente observada em 08/11/2026: `test/interaction-field-validation` seguindo `origin/test/interaction-field-validation`. O usuário já trabalha nela no NUC.
- Em 08/11/2026, após o commit de voz/integração, `git status` indicou branch **`[ahead 1]`**, com só `.gitignore` modificado ao final da mudança de dependências. Portanto, **o push final e o commit da organização/documentação ainda precisam de confirmação por novo terminal**.
- Arquivos do último commit de voz/integração mostrados em `git add` antes da limpeza: `docs/ROSIE_00_RETOMADA.md`, `docs/ROSIE_02_CHECKLIST.md`, `docs/ROSIE_03_INTEGRACAO_VOZ.md`, `ros2/interaction_pkg/launch/interaction_vad.launch.py`, `ros2/interaction_pkg/rosie_interaction/stt_node.py`, `ros2/interaction_pkg/rosie_interaction/silero_whisper_stt.py`, `ros2/interaction_pkg/test/test_interaction_silero_whisper_stt.py`, `ros2/interaction_pkg/test/test_interaction_stt_reporting.py`.
- Na data do checkpoint houve 8 testes unitários aprovados para a correção contextual da escuta e um teste real do pipeline de voz no NUC. Não confundir com aprovação de toda a suíte ou testes físicos.
- Repositório conhecido: `UnipDroidians-Robotics-Team/home-ROSIE-interaction` (privado). Se um assistente não tiver acesso ao GitHub, confiar no ZIP real entregue pelo usuário, não inventar acesso remoto.

## 3. Ambiente e estrutura local

- Ubuntu 22.04, ROS 2 Humble, Python 3.10; workspace do NUC: `$HOME/ROSIE`; fonte Interaction: `$HOME/ROSIE/src/home-ROSIE-interaction`.
- Build padrão: `cd "$HOME/ROSIE" && source /opt/ros/humble/setup.bash && colcon build --packages-select rosie_interaction --symlink-install && source install/setup.bash`.
- `external/` é o local preferido para dependências externas **NÃO versionadas** do repositório Interaction. São independentes da organização dos outros repositórios da equipe.
- Dependências observadas sob `external/`: `llama.cpp`, `whisper.cpp`, `rosie-vad` (ambiente Python do Silero + modelo), `rosie-tts` (áudio/TTS). Modelos, builds e dependências externas pesadas são ignorados pelo Git e não entram em `git archive`.
- Em 08/11/2026, `rosie-vad` e `rosie-tts` foram movidos fisicamente de `$HOME/` para `external/`; na Home restaram **links simbólicos de compatibilidade** (`$HOME/ROSIE/src/home-ROSIE-interaction/external/rosie-vad`, `$HOME/ROSIE/src/home-ROSIE-interaction/external/rosie-tts`), confirmados em `ls -ld`. `.gitignore` inclui `/external/rosie-vad/` e `/external/rosie-tts/`, e `git check-ignore -v` confirmou as duas regras.
- **Não excluir os links ainda:** `venv/bin/python` e utilitários/scripts de TTS podem conter caminhos absolutos antigos, mesmo após mover as pastas. Primeiro auditar imports, scripts/shebangs, `pyvenv.cfg`, modelos, guias e launch; migrar as referências; reconstruir o venv se necessário; só então retirar links.
- Os arquivos de sistema (`Desktop`, `Documents`, `Downloads`, etc.) não entram no escopo de limpeza. `ROSIE_BACKUPS` na Home contém backups/patches/arquivos de teste; apagar somente depois de confirmar que nenhum dado único é necessário e de verificar push/estado do Git. **GitHub não armazena dependências ignoradas nem commits não enviados.**
- Guias históricos estavam em `$HOME/Documents/ROSIE_GUIA_INICIALIZACAO.md` e `$HOME/Documents/ROSIE_GUIA_INSTALACAO_NOVO_DISPOSITIVO.md`. **Devem ser copiados/atualizados para `docs/` do repositório, se ainda não estiverem lá, para tornar o ZIP autossuficiente em instruções.** Não mover a pasta `Documents`.

### Variáveis e caminhos conhecidos (conferir no código/launch real)

```bash
cd "$HOME/ROSIE"
source /opt/ros/humble/setup.bash
source install/setup.bash
export ROS_DOMAIN_ID=10
export ROS_LOCALHOST_ONLY=1
export ROSIE_LLAMA_DIR="$HOME/ROSIE/src/home-ROSIE-interaction/external/llama.cpp"
export ROSIE_WHISPER_DIR="$HOME/ROSIE/src/home-ROSIE-interaction/external/whisper.cpp"
export ROSIE_QWEN_MODEL="Qwen3-1.7B-Q4_K_M.gguf"
export ROSIE_WHISPER_MODEL="ggml-small.en.bin"
export ROSIE_STT_COOLDOWN_SECONDS=1.5
export ROSIE_STT_VERBAL_COOLDOWN_SECONDS=1.5
# Pendente: migrar referências que ainda usam $HOME/ROSIE/src/home-ROSIE-interaction/external/rosie-vad ou $HOME/ROSIE/src/home-ROSIE-interaction/external/rosie-tts.
# O ambiente `rosie-vad` pode precisar de reconstrução após a mudança física.
ros2 launch rosie_interaction interaction_vad.launch.py
```

- Qwen3 (llama.cpp): servidor HTTP em `127.0.0.1:8080`, modelo `Qwen3-1.7B-Q4_K_M.gguf`.
- Whisper.cpp: servidor HTTP em `127.0.0.1:8091`, modelo `ggml-small.en.bin`, idioma `en`, 4 threads nos testes.
- Silero VAD ONNX: `silero_vad_v6.2.1.onnx`, captura `arecord` mono 16 kHz, `S16_LE`, blocos de 512 amostras; limites testados início ~0,50, fim ~0,35, silêncio ~608 ms. Esses números pertencem ao teste de referência; conferir o arquivo integrado atual antes de afirmar que são os valores de produção.
- As dependências `onnxruntime`, `numpy`, `requests`, `rclpy` foram verificadas. Inicialmente, `/usr/bin/python3.10` não enxergava `onnxruntime`; um `PYTHONPATH` apontando para o `purelib` do venv resolveu o import de teste. **Não assumir portabilidade de um venv simplesmente movido.**
- O `interaction_vad.launch.py` inicializa Qwen3, Whisper, TTS, `interaction_node` e o STT SIlERO/Whisper externo; o `interaction.launch.py` histórico mantém o STT original. Validar estratégia de inicialização final conforme código atual e guias.

## 4. Evidências de voz no NUC, 08/11/2026

- VAD isolado: quatro frases capturadas integralmente, conforme reprodução auditiva pelo usuário; teste separado de ruído curto não gerou arquivo.
- Whisper offline nos quatro arquivos: usuário considerou sucesso total, ressalvando pronúncia inglesa própria (`your`, `capital`) quando houve transcrição ambígua. Tempos medidos para quatro áudios de teste: ~5,27 / 5,65 / 5,07 / 5,09 s de processamento; sob pipeline contínuo, ~5,1–5,3 s em diferentes transcrições.
- Primeiro bridge de integração apresentou falha de captura de microfone; bridge v2 passou a publicar texto ROS 2. Queda do servidor Whisper gerou `Connection refused` e foi diagnosticada como servidor desconectado. A reprodução de voz persistiu após corrigir ambiente ROS e imports.
- Testes integrados reais: capturaram perguntas com wake word `Rosie`, publicaram `/rosie/interaction/text`, geraram resposta via Qwen3 e solicitaram TTS. Observados pedidos `what's your name?`, `what can you do?`, indisponibilidade de navegação, `what is the capital of Brazil?`, `what is your team?`. Em logs, `/rosie/interaction/text` recebeu os comandos sem a wake word; `/rosie/interaction/say`, `/speaking`, `/speech_finished`, `/verbal_active` também estiveram presentes.
- Com correção contextual, durante TTS/cooldown o VAD registra `capture suppressed` e reabre com `Ready for wake word`; testes unitários da lógica de cooldown/reabertura aprovaram 8/8. O usuário confirmou que **as saídas de áudio só ocorreram em resposta às perguntas**, não a ruídos ou falas externas.
- **Ponto técnico a confirmar:** vários logs do `tts_node` dizem `Playing WAVE '/home/unipdroidians/rosie-tts/samples/rosie_amy_test.wav'`. Isso comprova reprodução de WAV, mas **não comprova que o conteúdo falado seja sintetizado a partir da resposta dinâmica**. Não declarar TTS conversacional totalmente validado até conferir se o áudio reproduz o texto gerado. A prioridade acordada é conversa natural e resistência a ruídos, não otimização prematura de latência.
- Em uma rodada de ruído/áudio externo, apareceram transcrições de fala não dirigida à ROSIE e avisos `Whisper queue full`; não há evidência de que tenham disparado TTS. Permanecem possíveis melhorias de saturação/recuperação, somente se necessárias para a confiabilidade. Evitar novas maratonas de testes desnecessárias.
- Warnings de Navigation/Vision/Manipulation indisponíveis no NUC foram esperados; erro de import `nav2_msgs` (Spin) foi registrado em testes anteriores. Não usar isso para bloquear as funções independentes.

## 5. Arquitetura, provas e interfaces preservadas

- Base: ROS 2 + Qwen3/llama.cpp (respostas/intents) + Whisper (STT) + Piper/TTS; Interaction integra Navigation, Vision e Manipulation por Actions/Services, com tolerância a indisponibilidade no NUC.
- Quatro FSMs: `Navigation and Follow Me`, `Personal Recognition`, `Object Recognition and Manipulation`, `Restaurant`.
- `Verbal Interaction`: controlador de sessão de seis perguntas, limite geral de 5 minutos, sem quinta FSM; registra SQLite/PDF; dispensa wake word durante sessão verbal segundo regras estabelecidas. Tempo regulatório de respostas e áudio reais ainda exigem validação no hardware oficial.
- Launches de provas: `navigation_follow.launch.py`, `personal_recognition.launch.py`, `object_manipulation.launch.py`, `restaurant.launch.py`, `verbal_interaction.launch.py`; launches individuais selecionam a prova, não devem duplicar servidores principais. Verificar a topologia real no repositório recebido.
- Integração com Ricardo: giro de Personal Recognition fornecido via Nav2 Action `/spin` (`nav2_msgs/action/Spin`), `target_yaw` em radianos, 180° ≈ `3.14159265`; exige Nav2 disponível e verificação na integração. Não alterar módulo Navigation nem movimentar robô sem controle.
- Eventos de TTS para a face externa: `/rosie/interaction/speaking` (`std_msgs/Bool`) e `/rosie/interaction/speech_finished` (`std_msgs/String`); não construir face.
- Contrato Restaurant com João: bandeja fixa com `tray_point_1`, `_2`, `_3`, `PickObject(object_name=<classe>, object_id=0)` para coletar, `PlaceObject(target=tray_point_N)` para armazenar, salvar ID numérico positivo e único da unidade após resultado, retornar e `PickObject(object_name=<classe>, object_id=<ID>)` usando a última posição conhecida do servidor de João, `PlaceObject(target="table")` para entrega. Até três unidades inclusive repetidas. Flags `restaurant.tray_execution_enabled` e `restaurant.tray_object_id_verified` iniciam **false**, até validação real. Não mexer na implementação de João.
- Evidências multimodais/SQLite/PDF previamente validadas em simulação ou integrações parciais; execução física de provas ainda não homologada. Não reabrir escopo sem falha concreta.

## 6. Situação das provas e próximos passos (ordem do plano)

| Frente | Situação documental | Pendente / restrição |
|---|---|---|
| Navigation & Follow Me | FSM e fluxo teórico anteriores | Teste com Nav2, botões, seguimento e hardware reais |
| Personal Recognition | Fluxo, JPEG/PDF e registro documentados | Spin 180° com Nav2, multidão, integração e hardware |
| Object Recognition & Manipulation | Objetos e integração testados em simulação | Classes oficiais, servidor real, manipulação física |
| Restaurant | Contrato de IDs de bandeja consolidado | Validar servidor de João, flags de segurança e prova física |
| Verbal Interaction | Sessão de seis perguntas, Qwen/STT/TTS em integração no NUC | Confirmar TTS verbal dinâmico, condições de prova e hardware oficial |

**Prioridade atual do commit de voz:** conseguir conversar com ROSIE de modo natural sem que ruídos externos provoquem respostas indevidas. **Otimização de latência só depois deste commit**, sem alterar o plano geral.

**Antes de encerrar esta sessão / commitar organização:**

1. Auditar referências antigas `rosie-vad`, `rosie-tts`, locais de amostras e Python do venv; não apagar links até migração validada. Não alterar repositórios de terceiros.
2. Garantir `.gitignore` para externos e docs correspondentes, incluindo guias de inicialização e instalação nova quando versionados.
3. Atualizar `docs/ROSIE_00_RETOMADA.md`, `docs/ROSIE_02_CHECKLIST.md` e `docs/ROSIE_03_INTEGRACAO_VOZ.md` com links para este checkpoint e fatos mais recentes **sem sobrescrever o histórico que ainda é válido**. Substituir descrições de estado já superadas, como "Etapa 17 não começou".
4. Registrar `git diff --check`, testar somente o necessário e fazer commit(s) organizados; conferir `git status -sb` e `git push` para branch correta.
5. Só após confirmar backup do que não entra no Git e sincronização remota, excluir `$HOME/ROSIE_BACKUPS` se o usuário assim mantiver a decisão. `external/` não deve ser apagada. Não apagar pastas padrão da Home.

## 7. Regras de transferência para nova conversa

- O ZIP de `git archive --format=zip HEAD` **contém documentos e fontes versionados**, porém não contém diretório `.git`, builds, modelos ou dependências ignoradas em `external/`. É adequado para análise de código/contexto, não para executar imediatamente sem instalar as dependências.
- Na nova conversa, o assistente deve ler primeiro este checkpoint, os documentos de retomada/checklist e o código real, depois confirmar o HEAD/branch e o que já foi feito, sem perguntar novamente o que está documentado.
- Se houver alterações locais ainda não commitadas, um `git archive HEAD` não as inclui; confirmar `git status` antes de gerar ZIP. Não tentar reconstruir a branch a partir de arquivos incompletos.
- Comandos mínimos de entrega do snapshot:

```bash
cd "$HOME/ROSIE/src/home-ROSIE-interaction"
git status --short --branch
git log -1 --oneline
git archive --format=zip --output="$HOME/Downloads/ROSIE_INTERACTION_TRANSFERENCIA.zip" HEAD
```

**Mensagem de retomada:** "Sou o Salomão, da UnipDroidians. Leia `docs/ROSIE_04_TRANSFERENCIA_CONTEXTO_2026-11-08.md`, o restante de `docs/` e os fontes do ZIP. Preserve plano, etapas, decisões, limitações físicas, escopo da Interaction e commits já realizados; retome a partir do estado comprovado do repositório. Não reconstrua o projeto nem altere repositórios dos colegas." 

---

**Observação de integridade:** As datas/commits aqui registrados são evidências históricas; o estado atual de `HEAD`, histórico, branches e remoto deve ser aferido no NUC após o último commit e push. Este arquivo foi redigido a partir das evidências compartilhadas em conversa e não é relatório de inspeção direta de todo o código.


## Configuracao oficial da equipe - 08/11/2026

- ROS 2: Humble.
- ROS_DOMAIN_ID: 10.
- ROS_LOCALHOST_ONLY: 0 para comunicacao com outros computadores.
- Qwen3: 127.0.0.1:8080.
- Whisper: 127.0.0.1:8091.
- Dependencias externas: external/.
- Silero: external/rosie-vad/.
- TTS: external/rosie-tts/.
- Os modelos e executaveis externos nao sao versionados no Git.
- Antes de remover atalhos legados da Home, verificar as referencias no codigo.
- As etapas e decisoes anteriores permanecem preservadas.


## Encerramento da organizacao do NUC

- ROS_DOMAIN_ID oficial da equipe: 10.
- ROS_LOCALHOST_ONLY: 0.
- Qwen3: 127.0.0.1:8080.
- Whisper: 127.0.0.1:8091.
- Dependencias externas organizadas em external/.
- rosie-vad e rosie-tts localizados em external/.
- Ambientes virtuais ajustados para os novos caminhos.
- Atalhos antigos da Home removidos.
- Dependencias externas nao sao versionadas no Git.
- Para outros dispositivos, preparar as dependencias externas
  conforme o guia de instalacao.
- Proxima atividade: testes praticos da Interaction na faculdade.
- Preservar o planejamento, as decisoes anteriores e o escopo
  da Interaction, sem alterar repositorios dos demais integrantes.

## Inicializacao consolidada - 08/11/2026

A Interaction utiliza o inicializador:

    ros2 launch rosie_interaction interaction_vad.launch.py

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

    PYTHONPATH="$VAD_SITE${PYTHONPATH:+:$PYTHONPATH}" ros2 launch rosie_interaction interaction_vad.launch.py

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


## Atualização 09/11/2026 — Personal Recognition: nome opcional (patch para Simbionte)

- A pergunta pelo nome continua disponível. Nome válido continua sendo passado
  normalmente à Action `RegisterPerson`, sem mudar endpoints ou mensagens ROS 2.
- Se o operador optar explicitamente por não informar o nome ou não responder
  dentro da janela existente de 15 s, a Interaction tenta o registro visual
  mesmo assim. Após duas respostas não compreendidas, também prossegue sem nome.
- O campo `RegisterPerson.Goal.name` exige valor não vazio no cliente da
  Interaction: nesse caso é enviado o rótulo técnico `Operator`, **não** um
  nome civil e **não** uma prova de obtenção de bônus por nome.
- Internamente `procedure.operator_name` permanece vazio quando não foi
  informado nome real. A identificação posterior continua exigindo o
  `person_id` de registro e observação nova após giro terminal confirmado.
- Para comprovar a imagem anotada no modo sem nome, a Vision precisa fornecer
  o rótulo `Operator` para o operador nas informações de evidência; isso deve
  ser confirmado no NUC com o responsável pela Vision. Não deduzir evidência
  a partir de um nome inventado, movimento ou resultado apenas aceito.
- Testes simulados de regressão (snapshot do commit `e93849d` mais este patch):
  **1.431 testes aprovados**, sem executar ROS 2 real, microfone ou robô.
- Limite ainda pendente: contrato da Vision para o rótulo neutro e evidência
  visual real; a aproximação à multidão e demais pendências são separadas.
- Aplicação no NUC somente após commit/push no Simbionte e pull controlado;
  dependências em `external/` e diretórios de build não vão para o Git.

## Desenvolvimento posterior ao PR #11 — 09/11/2026 (Simbionte)

- PR #11 integrado à `main` no commit de merge `b46b9cc`.
- Desenvolvimento novo em `feature/interaction-dialogue-improvements`,
  a partir da `main`; manter intacta a versão teórica consolidada.
- Patch incremental em preparação: wake word isolada "Rosie" aciona apenas
  saudação falada quando não houver prova nem ação ativa; a próxima fala
  é aceita sem wake por até cinco segundos após o cooldown normal do TTS.
- Não alterar cooldown 1,5 s, modos Verbal/Restaurant/Personal Recognition,
  interfaces de Navigation/Vision/Manipulation, nem operações físicas.
- Detalhes e contrato ROS 2: `docs/ROSIE_20_WAKE_WORD_DIALOGO_CURTO.md`.
- Testes locais de lógica não são aprovação do microfone/robô no NUC.

## Atualização 09/11/2026 — confirmações educadas de início (Simbionte)

- Após o commit `5b36c42`, a branch `feature/interaction-dialogue-improvements`
  mantém o comportamento da wake word isolada já versionado.
- Confirmação falada padronizada somente para início **aceito** das quatro
  provas que permitem introdução. Não afirmar tarefa concluída.
- Verbal Interaction preserva início silencioso; falhas e saídas dos executores
  não são modificadas. Contratos ROS 2 e cooldown de 1,5 s preservados.
- Documento específico: `docs/ROSIE_21_CONFIRMACAO_INICIO_EDUCADA.md`.
- Testes unitários realizados no Simbionte não homologam voz ou movimentos.
