# Campainha e voz no EMEET — 2026-11-25

O launch `interaction_nuc_emeet.launch.py` usa Silero para voz e habilita uma
ramificação YAMNet no NUC. Whisper e Qwen permanecem na Pandora. O comando
habitual de ativação não mudou e não requer editar `.bashrc`.

```
EMEET / parec, mono PCM16 16 kHz
  ├── Silero ONNX → trechos de fala → Whisper remoto → wake word → Interaction
  └── YAMNet TFLite → /rosie/interaction/doorbell → Human navega a Reception
```

A captura é única. O áudio do YAMNet é copiado antes de qualquer decisão do
Silero, de segmentação ou de ocupação do Whisper. O classificador não precisa
de wake word. Comandos e respostas de voz preservam as regras de wake word.

## Instalação

Na sessão de implementação, o download foi bloqueado por falha de DNS; **a
integração foi testada com classificadores simulados, não com campainha real**.
O Silero já está instalado e funciona independentemente desse download.

No NUC com acesso à internet:

```bash
bash ~/ROSIE/src/home-ROSIE-interaction/tools/install_yamnet.sh
```

O instalador usa o modelo indicado na documentação Google AI Edge:
https://developers.google.com/edge/mediapipe/solutions/audio/audio_classifier
Resolve a revisão do repositório `litert-community/MediaPipe-AudioClassifier-YAMNet`,
verifica tamanho e SHA-256 do LFS e salva a origem/revisão em
`external/rosie-yamnet/source.json`. Instala somente `tflite-runtime==2.14.0`
no venv da voz, sem atualizar as dependências existentes. O venv precisa de
numpy 1.x. Uma inferência em silêncio valida os tensores e o runtime, sem abrir
microfone, publicar ROS ou movimentar o robô. Os assets não entram no Git.

Depois, reinicie a Interaction:

```bash
cd ~/ROSIE
source install/setup.bash
ros2 launch rosie_interaction interaction_nuc_emeet.launch.py
```

Se faltar modelo/runtime, haverá `YAMNet unavailable; speech remains active`.
Com o modelo carregado: `YAMNet ready on NUC`. Não há instalação nem download
automático durante o launch.

## Integração com a Human

A Interaction publica uma permissão temporária em
`/rosie/interaction/doorbell_window` (String, token único por espera) somente
na etapa `doorbell`, após o anúncio inicial em StartHuman. Na primeira
recepção, a equipe já deixa a ROSIE nesse ponto: não há navegação inicial.
Na segunda recepção, a ROSIE retorna a StartHuman antes de anunciar a espera.
Ela expira em dois segundos
sem renovação; saída da etapa, cancelamento ou fim da tarefa desarmam a detecção.
TTS e cooldown também descartam o áudio da campainha para evitar autoativação.

Um evento String JSON em `/rosie/interaction/doorbell` contém `token`, `label`,
`score` e `captured_at` (relógio monotônico do NUC, não UTC). A Interaction valida
etapa, token e idade, registra `human_doorbell` e aceita no máximo um evento por
convidado. O console exibe `[DOORBELL] ... Human guest arrival`.

**A campainha agora autoriza a ida de StartHuman a Reception.** A Human anuncia
que ouviu a campainha, aguarda o término da fala e envia NavigateToLocation para
`human.reception_location` (padrão `Reception`). Depois do sucesso terminal da
navegação, espera uma observação nova do convidado na Vision e envia ApproachPerson.
Não seleciona pessoas nem se aproxima durante a espera da campainha ou durante
o trajeto. Falha na navegação encerra o procedimento sem aproximação.

Após acomodar o primeiro convidado, retorna a StartHuman e exige um novo evento
para atender o segundo. Campainhas antigas, repetidas ou recebidas em outras
etapas não iniciam deslocamentos. Cancelamento continua disponível. A espera
respeita o limite global de sete minutos e não usa o timeout de 120 s das actions.
Não há desvio automático para Vision se YAMNet estiver ausente: instale e valide
o detector antes da prova. O evento não comprova identidade, abertura da porta
ou pontuação oficial. Nenhum waypoint `Door` é usado.

Essa sequência segue a opção com campainha do §5.1: aguardar no ponto inicial
e reagir ao som. Os nomes StartHuman e Reception são os rótulos do mapa da equipe.

## Limites e ajustes

- Um worker de inferência com uma thread do TFLite, áudio de 0,975 s e passo
  de 0,48 s. Os valores são janelas de áudio, não tempos medidos de inferência.
- Buffer de PCM limitado a uma janela; somente a janela pendente mais recente
  é mantida. Trabalho antigo é descartado; sem fila crescente nem WAVs gravados.
- `Doorbell` e `Ding-dong` são as únicas classes aceitas. `Knock` não está habilitada.
- `ROSIE_DOORBELL_THRESHOLD=0.5` e `ROSIE_DOORBELL_HITS=2`: duas janelas consecutivas
  acima do limiar. São valores iniciais, ainda sem calibração no EMEET.
- `ROSIE_DOORBELL_ENABLED=0` desativa somente YAMNet.
- `ROSIE_YAMNET_MODEL` permite outro caminho para o mesmo contrato de modelo
  (float32, 15600 amostras, 521 escores AudioSet). Não usar pesos de outra arquitetura.
- A supressão interna do EMEET pode atenuar campainhas antes dos dois ramos;
  verificar com gravações reais e ruído ambiente.

Para avaliar uma gravação sem iniciar ROS:

```bash
cd ~/ROSIE
source install/setup.bash
src/home-ROSIE-interaction/external/rosie-vad/venv/bin/python \
  -m rosie_interaction.doorbell_audio \
  src/home-ROSIE-interaction/external/rosie-yamnet/yamnet.tflite \
  --wav /caminho/campainha_mono_16k_pcm16.wav
```

Comparar silêncio, conversa, música, campainhas distintas e distâncias. Medir
CPU/RAM e atraso com os módulos do robô ativos antes de validar para prova.
