# ROSIE — I18: Verbal Interaction (sem quinta FSM)

**Marco:** 06/11/2026, sobre a etapa 12, commit do Salomão `c193f6e`.

## Decisão de arquitetura

Reaproveitar `STT/Whisper -> Interaction -> Qwen3 -> TTS/Piper` da operação
normal. Não criar um quinto executor/FSM. Um controlador leve
`verbal_session.VerbalSession` é responsável apenas pela execução da prova.
A face não pertence mais ao escopo de desenvolvimento da Interaction: Ricardo
fornecerá seu próprio modelo e requisitará sinais da Interaction conforme
necessidade. O TTS **já** publica `/rosie/interaction/speaking` (`std_msgs/Bool`)
com início/fim de fala e `/rosie/interaction/speech_finished` (`std_msgs/String`)
com o texto concluído. A integração da face fica com Ricardo.

## Fonte: regulamento 2026, seção 6.1, pp. 32–34

- Seis perguntas, sobre **dois temas anunciados no warm-up**.
- Pergunta feita **uma vez só**, resposta direta e **sem pedir confirmação**.
- Sem resposta em **até 10 segundos**: pergunta perdida; a resposta deve ser
  claramente compreensível, preferencialmente uma frase completa.
- Limite total **5 minutos**; máximo **600 pontos** (6 x 100).
- Logs de reconhecimento são obrigatórios; avaliação de correção é do árbitro.

## Implementação

- A Service `/rosie/interaction/start_verbal_interaction` (já existente via
  seleção de provas) agora inicia efetivamente um controlador de seis perguntas.
- A Interaction publica `/rosie/interaction/verbal_active` (`std_msgs/String`,
  `true`/`false`). Enquanto `true`, o STT aceita as perguntas em inglês
  **sem Wake Word**, mantém a escuta entre perguntas e usa cooldown pós-TTS
  específico de 0,5 s (variável `ROSIE_STT_VERBAL_COOLDOWN_SECONDS`).
- O controlador encaminha a transcrição diretamente a **um** Qwen3, sem chamar
  a classificação NLU anterior, poupando uma chamada LLM.
- Resposta gerada por `responder_pergunta(..., timeout=7.0, competition=True)`
  com limite de 96 tokens e orientação para dar frase curta e autossuficiente.
- O controlador conta no máximo seis transcrições válidas, registra latência
  observada a partir do recebimento do texto e só publica resposta gerada em
  até 10 segundos **a partir da transcrição recebida**.
- Sessão se encerra após 6 questões, 5 minutos ou cancelamento; desativa o
  modo de escuta especial e libera a seleção de provas.
- Resultados persistidos em tabela SQLite `verbal_runs`; novo PDF
  `UnipDroidians_VerbalInteraction_*.pdf` inclui pergunta, resposta, status e
  latência. Nenhuma pontuação de juiz nem pergunta não observada é inventada.
- O fluxo normal (cumprimentos, Restaurant, Q&A etc.) permanece inalterado.

## Operação no robô

```bash
# Após iniciar o launch normalmente, sem pergunta inicial de Wake Word:
ros2 service call /rosie/interaction/start_verbal_interaction std_srvs/srv/Trigger '{}'

# Durante a prova, no ambiente controlado, o STT publica frases em:
# /rosie/interaction/text

ros2 service call /rosie/interaction/procedure_status std_srvs/srv/Trigger '{}'

# Parar se necessário:
ros2 service call /rosie/interaction/stop_procedure std_srvs/srv/Trigger '{}'

# Exportar logs:
ros2 service call /rosie/interaction/export_reports std_srvs/srv/Trigger '{}'
```

**Modo simulado sem microfone/Qwen:** injete perguntas por
`/rosie/interaction/text` apenas com o Qwen3 ativo se quiser respostas reais.
Os testes `unittest` usam um modelo simulado e não precisam do servidor.

## Limitações e validações pendentes

1. O prazo regulamentar começa **na pergunta audível do operador**, mas o
   cronômetro local mede a partir do **texto que chegou do STT**. Até termos
   timestamps precisos de áudio e testes com microfone, não é possível afirmar
   que a regra dos 10 s está plenamente cumprida de ponta a ponta.
2. Perguntas que o STT não detectar **não chegam ao controlador** e não podem
   ser contabilizadas ou numeradas com certeza. O relatório distingue questões
   reconhecidas de questões não observadas, sem afirmar que todas foram feitas.
3. Nem o código nem os testes validam se a resposta é **correta** ou se foi
   inteligível para o operador; isso depende da prova real.
4. O cooldown de 0,5 s é um valor inicial a validar com o **microfone oficial**
   e a supressão de eco de Piper/Whisper. Pode perder perguntas ou captar eco.
5. O caminho Qwen continua síncrono e pode reter o callback ROS por até ~7 s.
   Validar latências e cancelamento na integração em hardware.
6. Uma tag histórica `interaction-v1.0.0` ainda é a referência estável anterior;
   esta etapa é de desenvolvimento, **não foi validada fisicamente**.

## Testes

```bash
PYTHONPATH=ros2/interaction_pkg python3 -m unittest discover \
  -s ros2/interaction_pkg/test -p 'test_interaction*.py' -q
```

Etapa 13: **1.282 testes** (1260 existentes + 22 novos), com ignorados
ambientais possíveis. Validação automatizada, **não física**.
