# ROSIE — Integração de voz Silero VAD + Whisper Server

**Estado:** integração preparada para teste no NUC; ainda não aprovada em execução ponta a ponta após incorporação. O pipeline externo V2 foi exercitado no NUC, mas o Launch incluído aqui é novo.

## Intenção e limites

- Preservar `interaction.launch.py`, `speech_to_text_stream.py` e o comportamento das demais provas. Novo Launch opt-in: `interaction_vad.launch.py`.
- Capturar continuamente em PCM16 mono 16 kHz, segmentar usando Silero VAD, transcrever usando Whisper `small.en` via servidor local.
- Reutilizar o `STTNode` existente para wake word, publicação em `/rosie/interaction/transcript` e `/rosie/interaction/text`, janelas de resposta, repetição e proteção contra eco do TTS.
- Não bloquear o microfone por janelas fixas de 5 ou 15 segundos. O fim de fala usa VAD (padrão ~608 ms abaixo do limiar), e o cooldown pós-TTS nesse Launch é 1,5 s (substituível por variável de ambiente). **Silero VAD não é uma solução de separação de locutores nem de supressão de ruído.**
- Modelos e executáveis permanecem locais e **não** fazem parte do commit. Sem arquivos de áudio gravados pelo módulo integrado.

## Pré-requisitos confirmados anteriormente no NUC

- ROS 2 Humble com workspace compilado e sourced; pacote `rosie_interaction`.
- `ROSIE_LLAMA_DIR` e `ROSIE_WHISPER_DIR` configurados no ambiente ROSIE.
- Qwen3 GGUF, `llama-server`, Whisper `ggml-small.en.bin`, `whisper-server`, modelo `~/rosie-vad/models/silero_vad_v6.2.1.onnx`, Python `~/rosie-vad/venv/bin/python` com `numpy`, `onnxruntime`, `requests` e `rclpy` e gravador `arecord` funcionando.

## Aplicação controlada

**Antes de aplicar:** validar base/branch e preservar alterações não commitadas. O patch foi gerado a partir dos 14 arquivos enviados em 08/11/2026; se arquivos diferirem, interromper e revisar em vez de forçar.

```bash
cd "$HOME/ROSIE/src/home-ROSIE-interaction" || exit 1
git status --short --branch
git apply --check "$HOME/Downloads/ROSIE_VOZ_INTEGRACAO.patch"
git apply "$HOME/Downloads/ROSIE_VOZ_INTEGRACAO.patch"
git diff --check
python3 -m compileall -q ros2/interaction_pkg/rosie_interaction/silero_whisper_stt.py \
  ros2/interaction_pkg/launch/interaction_vad.launch.py \
  ros2/interaction_pkg/rosie_interaction/stt_node.py
python3 -m unittest discover -s ros2/interaction_pkg/test -p 'test_interaction_silero_whisper_stt.py' -v
```

**Importante:** `git apply` não inclui novos arquivos no `git diff` até que sejam adicionados ao index; conferi-los com `git status --short`. As operações acima não fazem commit nem push.

## Validação no NUC (sem servidores duplicados)

Antes de executar, encerrar apenas instâncias de teste anteriormente abertas em outros terminais. Não iniciar outra instância de `whisper-server` ou `llama-server` nas mesmas portas. Não executar outro cliente que abra o mesmo microfone simultaneamente.

```bash
cd "$HOME/ROSIE" || exit 1
source install/setup.bash
export ROS_DOMAIN_ID=10
export ROS_LOCALHOST_ONLY=1
: "${ROSIE_LLAMA_DIR:?Defina ROSIE_LLAMA_DIR no ambiente ROSIE}"
: "${ROSIE_WHISPER_DIR:?Defina ROSIE_WHISPER_DIR no ambiente ROSIE}"
ss -lntp | grep -E ':8080|:8091' || true
```

Se as portas estiverem livres, construir e executar:

```bash
colcon build --packages-up-to rosie_interaction --symlink-install
source install/setup.bash
ros2 launch rosie_interaction interaction_vad.launch.py
```

Usar **um terminal por monitoramento** (com `source install/setup.bash` e domínio 91), para evitar confusão com o shell do Launch:

```bash
ros2 topic echo /rosie/interaction/transcript std_msgs/msg/String
ros2 topic echo /rosie/interaction/text std_msgs/msg/String
ros2 topic echo /rosie/interaction/speaking std_msgs/msg/Bool
```

## Ensaio mínimo: uma frase por vez

1. Dizer: `Rosie, what's your name?` e aguardar fim da resposta falada. A transcrição deve ter wake word; `/text` deve receber a pergunta sem wake word.
2. Após indicar `Ready for wake word`, dizer: `Rosie, what can you do?`. Deve responder **na primeira tentativa**, sem esperar janelas de 5 ou 15 s.
3. Dizer: `Rosie, can you explain what happens when the navigation system is unavailable during the competition?` e avaliar transcrição integral da frase longa.
4. Reproduzir ruído moderado por 10 s **sem chamar Rosie**: não deve surgir comando em `/text`. Um evento VAD isolado não constitui acionamento indevido se a wake word não for aceita.
5. Com ruído moderado, repetir o comando curto e anotar: se transcreveu, se respondeu na primeira tentativa, erros, e tempo até começar a resposta.

**Aprovação real:** pipeline novo deve produzir texto, Qwen e fala; não reiniciar após algumas chamadas; cooldown pós-TTS de aproximadamente 1,5 s; sem comandos espúrios em ruído; captura íntegra em frases longas. O microfone oficial e o cenário da competição continuam pendentes.

## Diagnóstico de falhas

- `Connection refused :8091`: verificar se o `whisper-server` iniciado pelo Launch permanece ativo. Verificar porta com `ss -lntp | grep ':8091'` e saída do processo. Não lançar duas cópias do servidor.
- `No module named onnxruntime/rclpy`: usar o Python `~/rosie-vad/venv/bin/python` e conferir seu acesso a ROS 2; os pacotes não estão necessariamente no Python do sistema.
- Falha ao carregar modelo: conferir `ROSIE_WHISPER_DIR`, `ROSIE_LLAMA_DIR`, `ROSIE_QWEN_MODEL`, `ROSIE_WHISPER_MODEL` e `ROSIE_SILERO_MODEL` antes de copiar arquivos.
- Wake word não reconhecida: inspecionar `/rosie/interaction/transcript`, confirmar pronúncia, lembrar que só `/text` recebe o comando já sem wake word.
- Dupla captura do microfone: verificar se não há `stt_node` legado/`whisper-stream` em paralelo.
- Qwen ausente no ROSIE: variáveis definidas no ambiente do Launch, sem caminhos absolutos de usuário incorporados no repositório.

## Commit

Apenas **depois** da execução e testes no NUC, usar a branch atual e o padrão de mensagens da equipe (sem prefixo de escopo proibido). O plano da equipe não foi modificado por este patch. As regras de PR/revisão continuam válidas.


## Atualização — 08/11/2026

Para o estado mais recente do desenvolvimento, decisões, dependências, testes e pendências, consultar [ROSIE_04_TRANSFERENCIA_CONTEXTO_2026-11-08.md](ROSIE_04_TRANSFERENCIA_CONTEXTO_2026-11-08.md). Informações históricas de estado neste documento não substituem o checkpoint mais recente.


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
