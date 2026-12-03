# ROSIE — Checklist e pendências

> Atualização de 19/11/2026 — Navigation and Follow Me: a configuração de WP3/TF
> mencionada neste histórico foi substituída pela parada indicada pelo operador,
> seguida de confirmação terminal da Action. Os pontos cadastrados agora são
> entrada, WP1, WP2 e saída. Consulte o fluxo vigente em
> [ROSIE_FLUXOS_REGULAMENTO.md](ROSIE_FLUXOS_REGULAMENTO.md#navigation-and-follow-me--páginas-3840).

**UnipDroidians / RoboCup@Home 2026** | Fotografia: **06/11/2026**

**Legenda:** ✅ implementado/validado conforme descrito; 🔄 parcial; ⬜ pendente; ⏸️ aguardando equipamento/terceiro. **“✅ simulado” não significa hardware validado.**

## Audio / TTS — em validacao no NUC (07/11/2026)

| Item | Estado | Evidencia / pendencia |
|---|---|---|
| Git | `9582eb0` sincronizado, branch de teste limpa | Snapshot confirmado por print antes deste patch; `main` e tag teorica inalteradas. |
| Encerramento TTS | Patch preparado, ainda nao aplicado no NUC | Evitar erro `publisher's context is invalid` no `Ctrl+C` durante Piper; nunca ocultar erros do publisher com ROS ativo. |
| Voz continua | Pendente | Conversa longa, latencia, periodos de silencio sem falso travamento e teste com ruido artificial; microfone da equipe indisponivel. |
| Cooldown | Experimental | 1,5 s testado; padrao 6 s mantido. Sem mudar Whisper/Piper nem Face. |

## Consolidacao de campo — 07/11/2026 (mais atual que o historico abaixo)

| Area | Confirmado | Proximo limite real |
|---|---|---|
| Git | Branch `test/interaction-field-validation` limpa, HEAD `1f619cc`, push feito no NUC | Esta entrega de watchdog ainda precisa de `git apply`, testes ROS 2, commit e push |
| Manipulation | 4/4 Actions simuladas, Goals rejeitados 4/4, cancelamento e sucesso 8/8, respostas tardias/retomada 4/4 | Timeout de **Result nunca recebido** era lacuna; patch de watchdog + resultado incerto aguardam aplicacao no NUC |
| Testes automatizados | 1.402 OK no NUC antes do patch; 1.411 OK em mock no ambiente local apos patch | Regressao e build ROS 2 Humble apos aplicar no NUC; nenhum teste fisico considerado aprovado |
| Audio | STT/Whisper, Qwen3 e TTS/Piper responderam no NUC; cooldown 1,5s experimentado | estabilidade longa, latencia, ruido e microfone oficial pendentes |

**Politica de Results incertos para as quatro Actions:** o watchdog so alerta e pede cancelamento apos 180 s sem progresso (configuravel por `ROSIE_MANIPULATION_SILENCE_TIMEOUT_SECONDS`); mesmo depois de solicitar cancelamento, **is_active continua true** ate chegar Result terminal. Nunca admitir novos Goals por timeout local isolado. Se nao chegar Result, registrar bloqueio e pedir verificacao manual segura; nao assumir que o hardware parou. Falhas de Goal ACK/Result sem conclusao comprovada seguem a mesma politica. `0` desativa o watchdog; valores invalidos recaem em 180s.

**Restricoes Git:** commits `fix: ...`, `test: ...`, `docs: ...` (sem `(interaction)`). Nao alterar outros repositorios nem a Face. `main` e tag teorica permanecem intactas. Registrar evidencias simuladas separadamente das fisicas.

## Atualizacao de testes — NUC, 07/11/2026 (substitui o status antigo quando divergir)

| Area | Evidencia confirmada | Ainda pendente |
|---|---|---|
| Git e teoria | PR #10 em `main`, tag `interaction-theory-rc1`; branch `test/interaction-field-validation`, remoto sincronizado em `2587d0d` | Commit deste novo patch ainda nao efetuado no NUC |
| Inicializacao e voz | Whisper/STT captou voz, Qwen3 respondeu, Piper/TTS falou; launch integrado foi executado | Microfone oficial, ruidos reais, conversa longa, latencia, eventual falha ao encerrar TTS |
| Interfaces ROS 2 | 1.394 testes no patch anterior, OK (5 skipped); import Navigation protegido sem interfaces externas | Alinhar `NavigateToLocation` com Ricardo |
| Manipulation / contratos | 4 Actions do Joao compiladas/importadas; clientes criados; servidor ausente identificado; quatro Goals receberam respostas de teste, incluindo falha e entrega parcial | Goals rejeitados, cancelamento e timeouts fisicos, servidor real; alvo tray-point sob confirmacao de Joao |
| Consistencia `PickAndPlaceMany` | **Bug reproduzido no NUC:** ROS status `SUCCEEDED` com `result.success=False` resultava callback `succeeded` | Patch corrigido: 1.402 testes OK em simulacao local (Python 3.13); validar suite no NUC e commitar depois |

**Procedimento de regressao (NUC, raiz do repo):**
`PYTHONPATH=ros2/interaction_pkg python3 -m unittest discover -s ros2/interaction_pkg/test -p 'test_interaction*.py' -q`
seguido de `git diff --check` e `colcon build --packages-up-to rosie_interaction --symlink-install` na raiz do workspace.

## Interaction — Salomão

| ID | Status | Item e próximo passo |
|---|---|---|
| I01 | ✅ | Intenções NLU/Qwen3 definidas/validadas em testes. |
| I02 | 🔄 | ROS 2 Visão/Navegação/Manipulação integrado; Actions físicas ainda exigem validação. Visão→Interaction para JPEG testada em computadores reais. |
| I03 | ✅ | Eventos de falas, comandos, percepções e resultados das Actions em SQLite; logs em teste real. |
| I04 | 🔄 | PDFs Object/Personal com imagens reais; faltam deduplicação, categorias oficiais, multidão, vinculação automática por prova e validação final. |
| I05 | 🔄 | Avisos verbais e `target_lost` implementados; validar durante provas completas. |
| I06 | ✅ | Exclusividade, cancelamento e conflitos em testes simulados. |
| I07 | ✅ | Service ROS 2 de JPEG entre máquinas, salvamento e exportação dos PDFs validados na prática. |
| I08 | ✅ | Revisão de regras e fluxos iniciais das cinco provas; interfaces finais ainda devem ser conferidas. |
| I09 | 🔄 | Quatro máquinas de estados criadas; integração progressiva. |
| I10 | ⬜ | Revisão final, PR para `main`, depois da validação; não antecipar. |
| I11 | ⬜ | Ranqueamento de tarefas opcional, prioridade baixa. |
| I12 | ✅ | Cumprimentos naturais respondidos por regras locais, sem depender do Qwen3. |
| I13 | ✅/🔄 | Launches independentes e ativação por voz/Service implementados; validação física pendente. |
| I14 | 🔄 | Execução das provas: Navigation/Follow, Personal, Object e Restaurant em várias etapas; Restaurant etapa 5 implementada (retorno ao bar e anúncio). Próxima: coleta/entrega. |
| I15 | 🔄 | Provas individualizadas e cancelamento; botão físico ainda não validado. |
| I16 | 🔄 | Escuta sem Wake Word em Personal e Restaurant; generalizar conforme necessidade. |
| I17 | ⏸️ | Escuta adaptativa, STT/Whisper, tempos de fala e silêncio: depende do microfone oficial. |
| I18 | ⬜ | Verbal Interaction: seis perguntas, temporização e relatórios; reaproveitar Interaction. |
| I19 | 🔄 | **1.050 testes simulados aprovados** no checkpoint `10808b7`; faltam ponta a ponta reais e PDFs por procedimento. |
| I20 | 🔄 | JPEG/relatórios entre hardwares validados; faltam testes gerais reais de navegação, manipulação e microfone. |
| I21 | ⬜ | Documentação final de instalação, comandos, parâmetros, recovery e runbooks. Este checkpoint não substitui a documentação técnica. |
| I22 | ⬜ | Face da ROSIE em Raspberry Pi, última etapa, separada do repositório Interaction; Python/Pygame, ROS 2, sem internet. |

## Estado resumido das cinco provas

- **Navigation and Follow Me:** execução por etapas ligada à navegação, operador, parada e WP3; testes simulados. Porta aberta em aberto com Ricardo; início manual temporário.
- **Personal Recognition:** apresentação, cadastro, reidentificação, contagem e evidências em código; **giro 180° ainda pendente** com Ricardo.
- **Object Recognition and Manipulation:** navegação, identificações de objeto, evidências, manipulação com salvaguardas; testes físicos pendentes.
- **Restaurant:** ✅ etapa 1 aproximar, ✅ etapa 2 salvar bar, ✅ etapa 3 salvar mesa, ✅ etapa 4 pedido e confirmação, ✅ etapa 5 voltar ao bar e anunciar. **Etapa 6 coleta = próxima**, etapa 7 retornar/entregar, etapa 8 relatórios/finalização.
- **Verbal Interaction:** launch existente; controle completo das seis perguntas ainda pendente.

## Datas e próximas ações

- **16/11/2026:** objetivo interno — Interaction pronta para testes integrados.
- **22/11/2026:** viagem informada; restam poucos dias para validar fisicamente.
- **Imediato:** Restaurant etapa 6, depois entrega e fechamento; não iniciar face antes de resolver as prioridades.
- **Verificar:** `AddLocation` no hardware, classes/manipulação, retorno/entrega e giro de 180°.
- **Antes de PR:** código limpo, testes, integração de hardware e docs; manter branch atualizada e push em repositório **privado** autorizado.

## Evidência de checkpoint do ZIP

```text
branch: feature/interaction-intents
HEAD: 10808b7 feat: return restaurant orders to bar and announce to barman
suites: Ran 1050 tests ... OK
último git status: limpo (no ZIP enviado)
```

**Limite desta evidência:** o estado do remote GitHub, da máquina da ROSIE e dos pacotes ROS 2 instalados precisa ser rechecado em cada retomada.


<!-- VOICE_UPGRADE_2026_11_08 -->
## Validação de voz — 08/11/2026

- [ ] `base.en` instalado no NUC; comparar transcrição e duração de processamento usando o mesmo WAV para `tiny.en` e `base.en`.
- [ ] Aplicar correção da wake word `Rosy`/`Rozy` com testes positivos/negativos e sem mudar configuração padrão de cooldown.
- [ ] Auditar motivo das transcrições descartadas com `ROSIE_STT_DIAGNOSTICS=1` (uso temporário, desligar depois).
- [ ] Verificar latência a frio do Qwen3 com aquecimento do servidor, mantendo dados de comparação.
- [ ] `colcon build --packages-up-to rosie_interaction --symlink-install`, executar testes da Interaction; atualizar commit/status.
- [ ] Validar microfone oficial e ruído real de competição (pendente; não afirmar aprovado no NUC doméstico).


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
