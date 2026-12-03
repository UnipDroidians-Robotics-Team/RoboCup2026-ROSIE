# ROSIE — Etapa 14: inspeção ROS 2 antes dos testes reais

**Data:** 06/11/2026 · **Responsável:** Interaction (Salomão) · **Ação:** diagnóstico *somente leitura*.

## Objetivo e limite

Identificar nomes e tipos publicados de tópicos, Actions e Services sem enviar Goals, chamar Services, iniciar a navegação ou movimentar o braço. O preflight não confirma que um servidor aceita Goals, nem a execução física de nenhum movimento. Um serviço aparecer na listagem **não** valida as operações internas dele.

## Ricardo: validação da versão estável (question e navigate)

Depois de `source /opt/ros/humble/setup.bash` e de `source install/setup.bash` no workspace de ROS 2, com os nós desejados **em execução**:

```bash
python3 tools/rosie_preflight.py --profile ricardo --check-qwen \
  --json-out /tmp/rosie_preflight_ricardo.json
```

- Checa entrada de texto, solicitação ao TTS e Action `/rosie/navigation/navigate_to_location` (tipo `rosie_map_interfaces/action/NavigateToLocation`). O Service de status é **opcional** neste perfil: a tag estável pode oferecer Q&A e navegação sem todos os Services de prova posteriores.
- Sinais `speaking`, `speech_finished` e `transcript` são avisos opcionais, porque dependem de quais nós do áudio estão ativos. Se faltarem, os testes de áudio **não** estão validados.
- `--check-qwen` consulta apenas o endpoint local `http://127.0.0.1:8080/health`. Não envia perguntas nem verifica precisão de respostas.
- O script é independente: pode ser copiado isoladamente para o computador do Ricardo, mesmo que ele execute uma tag estável anterior. Não é preciso clonar repositórios de João/Ricardo. Mas os pacotes de definição de Actions/Services usados pelos clientes devem estar disponíveis na instalação ROS 2 do ambiente.

## Todos os procedimentos (ambiente integrado)

```bash
python3 tools/rosie_preflight.py --profile competition --check-qwen \
  --json-out /tmp/rosie_preflight_competition.json
```

Requer descoberta dos contratos utilizados nos procedimentos: Navigation, Vision, Manipulation, world map e evidências. Uma falha neste modo significa *interface não visível ou tipo incompatível*, não que a ROSIE tenha falhado numa prova.

### Interpretação

- `PASS`: interface encontrada, **tipo declarado esperado**.
- `MISSING`: interface exigida não aparece no grafo ROS 2.
- `WRONG_TYPE`: nome encontrado com tipo incompatível.
- `OPTIONAL_MISSING`: aviso sobre funcionalidade opcional ou nó ainda desligado.
- `ERROR`: `ros2 ... list -t` não funcionou ou expirou; **não** inferir que a Action está ausente.
- `discovery_ok`: todos os requisitos de descoberta do perfil foram encontrados. **Não é prova física, não é teste Q&A e não habilita a bandeja.**

Exit codes: `0` descoberta completa; `2` requisito ausente/incompatível; `3` falha no comando de descoberta. Em `--check-qwen`, a saúde HTTP é informativa e separada do resultado de descoberta.

## Pendências explicitamente não resolvidas

1. Giro de 180° para Personal Recognition: contrato do Ricardo ainda pendente.
2. Bandeja fixa: `tray_point_1/2/3` acordados com João; `PickObject(object_id=...)` e a localização persistente precisam de confirmação semântica do servidor. Apenas detectar `/rosie/manipulation/pick_object` **não** libera execução física.
3. Testes com microfone oficial, eco/cooldown, TTS e limites de 10 s da Verbal Interaction.
4. Segurança de base e braço, confirmação de entrega sobre mesa e provas end-to-end no hardware.
5. Face expressiva está sob responsabilidade de Ricardo; Interaction já emite eventos de TTS.

## Sem dependências adicionais de Python

O script usa apenas biblioteca padrão Python 3.10 e o comando `ros2` que já faz parte do ambiente de testes. Os `unittest` do preflight usam simulações das saídas da CLI, sem Qwen, Whisper ou robô.
