# ROSIE Interaction — Confirmação educada do início das provas

Data: 09/11/2026. Branch: `feature/interaction-dialogue-improvements`.
Base: commit `5b36c42` (PR #11 já integrado à `main`).

## Motivação

A Interaction já cumprimenta usuários e os executores já anunciam etapas,
falhas e resultados. Evitar introduções duplicadas e frases que possam ser
interpretadas como uma tarefa fisicamente concluída.

## Escopo implementado

- Padronizada **uma única** mensagem de aceite nas provas Personal Recognition,
  Navigation and Follow Me, Object Recognition and Manipulation e Restaurant:
  `Sure, I'm starting the <nome da prova> task.`
- A mensagem é enviada apenas depois que o `start()` do executor retorna
  sucesso, respeitando as validações e os bloqueios de seleção anteriores.
- O tratamento de tarefas não configuradas, recusadas ou indisponíveis não
  ganha nenhuma confirmação positiva.
- **Verbal Interaction permanece sem fala introdutória** para não consumir
  tempo e não interferir nas seis perguntas; a resposta textual do serviço
  continua disponível.
- Nenhum anúncio novo de conclusão: somente os executores podem relatar
  o resultado após confirmação dos respectivos fluxos e ações ROS 2.

## Itens intencionalmente não alterados

- Interpretação dos comandos e início/stop das cinco provas.
- Namespaces de serviços, Actions e tópicos ROS 2.
- Wake word isolada, janela de diálogo, STT/TTS e cooldown de 1,5 s.
- Navigation, Vision e Manipulation, seus contratos e movimentação.
- Procedimentos de segurança, callbacks de cancelamento e relatórios.

## Verificação

Testes unitários simulados incluem os quatro inícios, recusas por parâmetros
inválidos, distinção entre solicitação e resultado e proteção de Verbal.
Executar no Simbionte sem microfone nem ROSIE:

```bash
env -u ROSIE_STT_COOLDOWN_SECONDS \
    -u ROSIE_STT_VERBAL_COOLDOWN_SECONDS \
    PYTHONPATH=ros2/interaction_pkg \
    python3 -m unittest discover \
    -s ros2/interaction_pkg/test -p 'test_interaction*.py' -q
```

**Pendente:** ouvir a fala real e confirmar a sequência acústica de cada
prova no NUC, sem interpretar testes simulados como homologação física.
