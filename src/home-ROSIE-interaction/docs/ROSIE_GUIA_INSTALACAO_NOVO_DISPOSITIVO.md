# ROSIE Interaction — Instalação do repositório em um novo dispositivo

**Equipe:** UnipDroidians Robotics Team  
**Aplicação:** preparar um novo Ubuntu 22.04 / ROS 2 Humble / Python 3.10 para executar o pacote `rosie_interaction`.  
**Versão de referência:** `main` após o PR #10 (`interaction-theory-rc1` preserva o marco de desenvolvimento teórico); branch `test/interaction-field-validation` para ensaios e correções.

**Layout do NUC (usado em todos os comandos):** workspace `$HOME/ROSIE`; pasta de código `$HOME/ROSIE/src`; repositório `$HOME/ROSIE/src/home-ROSIE-interaction`. No PC de desenvolvimento, o workspace é `$HOME/UnipDroidian/Home/ROSIE`; **não** substitua esse caminho no PC sem planejar a migração.

> **Obrigatório:** antes de trabalhar com o repositório, consulte o [`home-ROSIE-guide`](https://github.com/UnipDroidians-Robotics-Team/home-ROSIE-guide), que define o workspace e o ambiente oficial da equipe. Este documento **não substitui** a instalação do ROS 2, Nav2, DDS/rede, drivers, microfone, câmera nem interfaces mantidas pelos colegas. Também **não instala ou desenvolve a Face**.

## 1. Pré-requisitos do dispositivo

- Linux compatível com a infraestrutura da equipe (referência Ubuntu 22.04); ROS 2 Humble já instalado e funcionando, com `rclpy`, `colcon` e a rede ROS 2 configurados.
- Git e **chave SSH autorizada no GitHub** para o repositório privado `UnipDroidians-Robotics-Team/home-ROSIE-interaction`.
- Pacotes/interface ROS 2 necessários para o sistema distribuído: `rosie_evidence_interfaces` (incluído neste repositório), `rosie_map_interfaces` (no workspace da equipe), `rosie_vision_interfaces` (Visão), `rosie_manipulation_interfaces` (Manipulação), além de `nav2_msgs`, `std_msgs`, `std_srvs`, `action_msgs`, `tf2_ros`, `sensor_msgs` etc.
- Para a **Interaction completa com voz no próprio dispositivo**, disponibilizar: `llama-server` + modelo Qwen3 `.gguf`; acesso HTTP ao Whisper na Pandora, Silero ONNX e seu venv local; ambiente Python Piper com `piper`, voz `.onnx` e arquivo `.onnx.json`, utilitário `aplay` e microfone/alto-falante operacionais.
- Para PDF/evidências: bibliotecas Python `reportlab` e Pillow; SQLite faz parte da biblioteca padrão Python.

Não suponha que todas essas dependências chegam pelo `git clone`. O diretório `external/` versiona apenas `COLCON_IGNORE`; ele **não** contém os modelos nem os binários de IA.

## 2. Clonar o repositório na estrutura do NUC (SSH)

**A clonagem neste guia usa exclusivamente SSH** (`git@github.com:...`), não URLs HTTPS. Antes de clonar, confirme que o usuário do NUC tem uma chave SSH pública cadastrada na conta GitHub com acesso à organização e ao repositório privado:

```bash
ls -l "$HOME/.ssh/id_ed25519.pub"  # se não existir, gere/cadastre uma chave SSH
ssh -T git@github.com             # conexão de autenticação; não abre shell GitHub
```

Se ainda não houver chave apropriada: execute `ssh-keygen -t ed25519`, cadastre **somente a chave pública** (`cat "$HOME/.ssh/id_ed25519.pub"`) em *GitHub → Settings → SSH and GPG keys* e teste novamente. Nunca compartilhe a chave privada. Uma autenticação correta normalmente exibe uma mensagem informando que você foi autenticado, mas o GitHub não oferece acesso a shell; por isso, `ssh -T` pode retornar código 1 mesmo com autenticação correta.

Num terminal do NUC, após validar o acesso SSH:

```bash
mkdir -p "$HOME/ROSIE/src"
cd "$HOME/ROSIE/src"

git clone git@github.com:UnipDroidians-Robotics-Team/home-ROSIE-interaction.git
cd home-ROSIE-interaction

git branch --show-current
git log -1 --oneline
```

O clone padrão acompanha `main`, a versão teórica integrada. Para testar a nova versão **de campo** (sem modificar `main`), em vez de alterar a base:

```bash
git fetch origin
git switch --track origin/test/interaction-field-validation
# Se a branch local já existir, usar: git switch test/interaction-field-validation
```

A tag `interaction-theory-rc1` fica disponível como referência histórica de auditoria. Não é preciso recriar tags, branches nem iniciar um novo PR no dispositivo.

## 3. Garantir as interfaces ROS 2 do workspace

Este repositório fornece:

```text
home-ROSIE-interaction/
├── ros2/interaction_pkg/               # pacote rosie_interaction
├── ros2/rosie_evidence_interfaces/     # Service SubmitEvidence
├── ros2/rosie_face/                    # conteúdo histórico: NÃO executar aqui
├── external/COLCON_IGNORE
├── tools/rosie_preflight.py
└── docs/
```

As definições de Navigation/World, Vision e Manipulation pertencem a outros módulos da equipe. **Não crie stubs nem copie definições improvisadas para fazer o build passar.** Traga os pacotes corretos pelo fluxo do `home-ROSIE-guide` ou confirme que eles já foram instalados/sourced. Para ver pacotes encontrados no ambiente:

```bash
source /opt/ros/humble/setup.bash
ros2 pkg prefix nav2_msgs
ros2 pkg prefix rosie_map_interfaces
ros2 pkg prefix rosie_vision_interfaces
ros2 pkg prefix rosie_manipulation_interfaces
```

Se algum dos pacotes da equipe não existir, obtenha-o com o respectivo responsável/guia antes de tentar executar a prova associada. É possível que o build de `rosie_interaction` finalize sem todos os servidores externos; isso **não valida** as interfaces nem o hardware.

## 4. Preparar os componentes externos de IA e áudio

Este passo é necessário em um **dispositivo que realmente executará o launch completo**. Se o dispositivo for apenas cliente/observador ROS 2, primeiro defina seu papel com a equipe; não é necessário replicar modelos grandes sem motivo.

### 4.1 llama.cpp / Qwen3

Instalação de referência por CPU (se a equipe já fornece binário/modelo validado, **prefira copiar a mesma versão**):

```bash
cd "$HOME/ROSIE/src/home-ROSIE-interaction/external"
git clone git@github.com:ggml-org/llama.cpp.git
cd llama.cpp
cmake -B build
cmake --build build --config Release -t llama-server
```

Coloque o modelo **GGUF efetivamente aprovado pela equipe** em `models/`. O código assume, como padrão:

```text
external/llama.cpp/models/Qwen3-1.7B-Q4_K_M.gguf
```

Se usar outro caminho/nome, defina `ROSIE_QWEN_MODEL` (veja seção 5). **O modelo não está incluído no clone e o comando acima não o baixa.** Não troque a quantização/modelo já homologado sem comparar latência e qualidade.

### 4.2 STT — Silero no NUC, Whisper na Pandora

No NUC não se instala whisper.cpp, `whisper-stream`, `whisper-server`, CUDA nem
modelos Whisper. Instale apenas o venv do Silero (`numpy`, `onnxruntime`,
`requests`) e o modelo ONNX, conforme a seção 3.3 do [README](../README.md).
A captura local envia áudio para `http://192.168.0.30:8091/inference`.

Preserve a instalação validada do Whisper na Pandora. O launch
`interaction_pandora.launch.py` e suas variáveis `ROSIE_WHISPER_DIR` e
`ROSIE_WHISPER_MODEL` são exclusivos do servidor. A documentação histórica
sobre SDL2 e Whisper local não descreve mais a implantação do NUC.

### 4.3 Piper / TTS

O código usa `PiperVoice` no ambiente Python configurado e reproduz o WAV com `aplay`. Um layout compatível com os padrões atuais é:

```text
~/rosie-tts/
├── venv/bin/python
├── voices/en_US-amy-medium.onnx
├── voices/en_US-amy-medium.onnx.json
└── samples/
```

Instalação de exemplo (caso o dispositivo ainda não tenha o ambiente Piper aprovado):

```bash
mkdir -p "$HOME/ROSIE/src/home-ROSIE-interaction/external/rosie-tts/voices" "$HOME/ROSIE/src/home-ROSIE-interaction/external/rosie-tts/samples"
python3 -m venv "$HOME/ROSIE/src/home-ROSIE-interaction/external/rosie-tts/venv"
"$HOME/ROSIE/src/home-ROSIE-interaction/external/rosie-tts/venv/bin/python" -m pip install piper-tts
```

Copie a voz **e seu JSON pareado** da versão usada pela equipe para `~/rosie-tts/voices/` (ou configure outro caminho com `ROSIE_TTS_VOICE`). Teste o módulo sem executar a Interaction:

```bash
"$HOME/ROSIE/src/home-ROSIE-interaction/external/rosie-tts/venv/bin/python" -c 'from piper import PiperVoice; print("Piper OK")'
aplay -l
arecord -l
```

Se `python3 -m venv` não existir, instale o pacote de suporte ao `venv` correspondente ao Python do dispositivo. Se `aplay` estiver ausente, instale o utilitário ALSA da distribuição. Para PDF com evidências, confirme `python3 -c 'import reportlab, PIL'` no Python usado pela Interaction; providencie essas dependências no ambiente ROS 2 conforme as regras da equipe. **Não use `sudo pip` nem substitua o Python do ROS 2 por um virtualenv incompatível.**

## 5. Compilar e carregar a Interaction

A partir da **raiz do workspace**, não da pasta `ros2/interaction_pkg`:

```bash
cd "$HOME/ROSIE"
source /opt/ros/humble/setup.bash

colcon build --packages-up-to rosie_interaction --symlink-install
source install/setup.bash

ros2 pkg executables rosie_interaction
```

Executáveis esperados: `interaction_node`, `procedure_request`, `stt_node`, `tts_node` (podem aparecer em outra ordem). `--packages-up-to` compila o pacote e dependências descobertas pelo `colcon`; não instala modelos externos.

> Se o `colcon` relatar uma dependência da equipe ausente, obtenha o pacote correto. Não altere os repositórios de Navigation, Vision ou Manipulation sem autorização dos responsáveis.

## 6. Configurar os caminhos para ESTE dispositivo

Os exemplos abaixo pressupõem o layout indicado acima. Ajuste se o hardware tiver caminhos diferentes:

```bash
cd "$HOME/ROSIE"
source /opt/ros/humble/setup.bash
source install/setup.bash

export ROSIE_LLAMA_DIR="$HOME/ROSIE/src/home-ROSIE-interaction/external/llama.cpp"
export ROSIE_PANDORA_HOST="192.168.0.30"
export ROSIE_QWEN_ON="pandora"
export ROSIE_QWEN_MODEL="Qwen3-1.7B-Q4_K_M.gguf"
export ROSIE_TTS_PYTHON="$HOME/ROSIE/src/home-ROSIE-interaction/external/rosie-tts/venv/bin/python"
export ROSIE_TTS_VOICE="$HOME/ROSIE/src/home-ROSIE-interaction/external/rosie-tts/voices/en_US-amy-medium.onnx"

# Caso os modelos estejam fora dos caminhos padrão:
# export ROSIE_QWEN_MODEL="/CAMINHO/REAL/modelo.gguf"

# Somente quando o YAML real da arena tiver sido revisado:
# export ROSIE_RESTAURANT_PARAMS="$HOME/rosie_config/competition_params.yaml"
```

Verifique os arquivos na máquina que executa cada serviço. Os dois primeiros
comandos abaixo só se aplicam à máquina que serve o Qwen, não ao NUC no modo remoto:

```bash
test -f "$ROSIE_LLAMA_DIR/build/bin/llama-server" && echo 'llama-server OK'
test -f "$ROSIE_LLAMA_DIR/models/Qwen3-1.7B-Q4_K_M.gguf" && echo 'Qwen GGUF padrao OK'
test -f "$ROSIE_TTS_VOICE" && test -f "$ROSIE_TTS_VOICE.json" && echo 'Piper voz e JSON OK'
```

Se os modelos foram configurados por variáveis opcionais, confira **esses caminhos reais** em vez dos padrões. `ROSIE_LLAMA_DIR` só é obrigatório na máquina que executa Qwen. No NUC remoto, os clientes acessam `192.168.0.30:8080`; `127.0.0.1:8080` só é usado no modo local explícito (`ROSIE_QWEN_ON=nuc`). Definir `ROSIE_QWEN_MODEL` no NUC não muda o modelo remoto já carregado na Pandora.

### YAML seguro de arena

O exemplo `ros2/interaction_pkg/config/competition_params.example.yaml` vem com waypoints e classes em branco e proteção de bandeja `false`. Crie uma cópia fora do repositório:

```bash
mkdir -p "$HOME/rosie_config"
cp "$HOME/ROSIE/src/home-ROSIE-interaction/ros2/interaction_pkg/config/competition_params.example.yaml" \
   "$HOME/rosie_config/competition_params.yaml"
```

**Não ative** `restaurant.tray_execution_enabled` nem `restaurant.tray_object_id_verified` até João confirmar o contrato dos IDs numéricos e a validação física. Complete classes e locais com dados reais fornecidos pela equipe. Não versione dados sensíveis, logs nem arquivos de arena sem revisão.

## 7. Conferência após instalar (sem movimentação)

```bash
cd "$HOME/ROSIE/src/home-ROSIE-interaction"
PYTHONPATH=ros2/interaction_pkg python3 -m unittest discover \
  -s ros2/interaction_pkg/test -p 'test_interaction*.py' -q
```

A última execução documentada antes da fase física teve **1.386 testes, cinco skipped, zero falhas** no ambiente do desenvolvedor. Uma contagem diferente pode decorrer de novos commits na branch de testes. Os testes automatizados usam simulações; não equivalem a homologação acústica ou mecânica.

**Inicie a infraestrutura principal somente depois das verificações:**

```bash
cd "$HOME/ROSIE"
source /opt/ros/humble/setup.bash
source install/setup.bash
export ROSIE_LLAMA_DIR="$HOME/ROSIE/src/home-ROSIE-interaction/external/llama.cpp"
ros2 launch rosie_interaction interaction_nuc.launch.py
```

Em outro terminal, carregue os dois ambientes (`source`) e consulte:

```bash
ros2 service call /rosie/interaction/procedure_status std_srvs/srv/Trigger '{}'
```

Para operação, provas, diagnóstico de STT/TTS/Qwen3, relatórios e encerramento, leia **`ROSIE_GUIA_INICIALIZACAO.md`**. Não selecione uma prova que movimente o robô até os servidores, parâmetros e dispositivos estarem comprovadamente prontos.

## 8. Checklist de entrega do novo dispositivo

- [ ] `home-ROSIE-guide` seguido; caminhos e rede ROS 2 acordados com a equipe.
- [ ] Clone privado por **SSH** na pasta `$HOME/ROSIE/src/home-ROSIE-interaction`.
- [ ] Branch adequada (`main` para versão teórica ou `test/interaction-field-validation` para campo).
- [ ] Interfaces ROS 2 externas da equipe presentes no ambiente.
- [ ] `colcon build --packages-up-to rosie_interaction --symlink-install` sem erro.
- [ ] Modelos e binários externos presentes; versões/SHAs registrados para repetibilidade.
- [ ] Piper com `.onnx` + `.json`, `aplay`, `arecord` e dispositivo correto.
- [ ] Variáveis de ambiente conferidas para o usuário local.
- [ ] Unittest e inspeção ROS 2 executados sem afirmar homologação física.
- [ ] STT, TTS, Qwen3 e provas físicas programados para validação controlada.

### Referências técnicas externas para construção dos componentes opcionais

- llama.cpp: https://github.com/ggml-org/llama.cpp/blob/master/docs/build.md
- llama-server: https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md
- Whisper Server (Pandora): https://github.com/ggml-org/whisper.cpp/tree/master/examples/server
- Piper Python: https://github.com/rhasspy/piper (projeto histórico; confirmar pacote `piper-tts` e API `PiperVoice` usados no ambiente da equipe)

**Nota de manutenção:** as versões de bibliotecas externas podem mudar; para novos dispositivos da competição, prefira reproduzir os commits, modelos e configurações **já validados pela UnipDroidians** em vez de atualizar tudo automaticamente.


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
