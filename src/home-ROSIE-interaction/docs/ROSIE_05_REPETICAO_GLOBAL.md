# ROSIE Interaction — repetição global de fala

## Objetivo

Permitir que qualquer pessoa peça à ROSIE para repetir **o último texto cuja reprodução TTS terminou**, sem reiniciar comandos ou repetir ações físicas. Isso também vale para cumprimentos, perguntas, respostas, avisos e mensagens durante provas.

## Fluxo

1. Interaction publica fala em `/rosie/interaction/say`.
2. O nó TTS publica o mesmo texto em `/rosie/interaction/speech_finished` ao terminar.
3. `SpeechRepeat` armazena a última frase **concluída**, não apenas solicitada.
4. Em `/rosie/interaction/text`, frases como `Rosie, can you repeat, please?` ou `Could you say that again?` são reconhecidas por padrões locais, antes de Qwen3 e do dispatcher.
5. O texto é reenviado exclusivamente ao TTS; **nenhuma Action/Service/intent** é acionada novamente.
6. Quando o TTS repetido terminar, a Interaction não o repassa aos executores de prova como um novo gatilho de transição.

## Wake Word

- Normalmente, repetir exige `Rosie` no começo, quando fora de conversa contextual.
- Até 20 segundos após uma mensagem terminar no TTS, o STT aceita **somente frases inequívocas de repetição** sem Wake Word (mantendo o cooldown atual do microfone).
- Durante uma pergunta contextual, `Can you repeat?` é permitido sem Wake Word. Após a repetição a janela contextual é reativada; no Restaurant o relógio do timeout de resposta também é reiniciado.
- Não são aceitas expressões ambíguas, como simplesmente `What?`.

## Limitações

- Testado com TTS e STT simulados. Precisa de validação com microfone oficial e tópicos ROS 2 reais.
- Apenas a última frase concluída é armazenada; não há histórico de conversas completo nem reexecução de fala anterior a essa.
- Uma frase sem `speech_finished` não é assumida como realmente reproduzida.
- O STT ainda mantém o cooldown configurado; um pedido feito durante o bloqueio de áudio será ignorado.
