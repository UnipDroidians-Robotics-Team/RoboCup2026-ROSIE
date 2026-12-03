# Interaction — wake word isolada e diálogo curto (09/11/2026)

## Objetivo

Permitir que, quando a Interaction estiver ociosa, a pessoa diga somente
"Rosie!" e ouça "Yes, how can I help you?". Depois da confirmação real do
TTS, pode falar **um** comando sem repetir a wake word.

## Fluxo ROS 2

1. `stt_node.py` reconhece a wake word sem comando, publica um evento `String`
   em `/rosie/interaction/wake_only` e **não** publica texto sintético em
   `/rosie/interaction/text`.
2. `interaction_node.py` aceita o evento apenas se não houver prova ativa e
   `TaskController` não estiver ocupado. Envia a frase ao TTS em `/say`.
3. Somente após a mesma frase chegar em `/speech_finished` (TTS bem-sucedido)
   publica `String(data="dialogue")` em `/expect_response`.
4. O STT aceita uma fala sem wake word durante uma janela de **5 segundos**,
   após o cooldown normal da fala, e envia o texto para o fluxo existente.
   A janela termina no primeiro comando válido ou ao expirar.
5. A seleção de provas, navegação, manipulação e demais proteções existentes
   continuam sob responsabilidade do `interaction_node.py` e dos executores.

## Segurança e limites

- Ouvindo "Rosie" durante uma prova ou movimento: não inicia outro diálogo.
- Ouvindo áudio enquanto o TTS está falando: STT bloqueia, sem transcrever.
- O cooldown de `ROSIE_STT_COOLDOWN_SECONDS=1.5` e de
  `ROSIE_STT_VERBAL_COOLDOWN_SECONDS=1.5` **não foi alterado**.
- Os modos `verbal_active` e `expect_response=true` para as provas mantêm
  prioridade, sem receber a janela nova.
- Uma fala adicional sem wake word só é autorizada dentro da janela curta;
  isso não equivale a escuta permanente.
- Os comandos ainda passam pela validação existente, inclusive para iniciar
  provas e para movimento. Não foi habilitada nenhuma nova operação física.
- Se o TTS falhar, a janela **não** é aberta.
- A janela não deve ser usada como confirmação de execução de Actions.

## Configuração opcional

Por padrão, `ROSIE_WAKE_DIALOGUE_WINDOW_SECONDS=5.0` (limitado entre 1 e 10
segundos). Não é necessário alterar o `.bashrc`, a porta 8080/8091 ou a
configuração de domínio ROS 2.

## Validação

Testes simulados no Simbionte: wake isolada, proteção com provas ativas,
repetição de wake, cooldown, bloqueio por TTS, uma única resposta, expiração,
falha de TTS e preservação da escuta contextual de prova.

**Pendente:** voz real e microfone oficial no NUC. Não inferir aprovação
acústica dos testes de lógica.
